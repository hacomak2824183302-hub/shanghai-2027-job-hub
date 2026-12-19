"""
2027 上海外企春招官网岗位自动监控脚本（0 token，纯 Python 规则抓取 + 去重 + 邮件/微信提醒）

已内置多策略适配器：
  - workday_cxs     : 直连 Workday 公开 CXS JSON API（耐克、玛氏、乐高、硕腾、礼蓝、戴森、Puig 等）
  - successfactors  : 解析 SAP SuccessFactors 上海搜索页（奇华顿等）
  - moka            : 尝试 Moka 校招公开接口 + HTML 回退（雀巢普瑞纳等）
  - microsoft_api   : 微软搜索接口尝试 + HTML 回退
  - auto / html     : JSON-LD JobPosting + HTML 岗位链接扫描（可选 Playwright 兜底）

常用命令:
    python monitor/monitor.py --init             # 首次建库（不发提醒）
    python monitor/monitor.py                    # 日常运行（发现新岗才发提醒）
    python monitor/monitor.py --dry-run          # 试跑不写入状态文件、不发提醒
    python monitor/monitor.py --loose-campus     # 放宽校招词（上海 + 岗位词即算匹配）
    python monitor/monitor.py --use-playwright   # 动态 JS 页面启用无头浏览器兜底
    python monitor/monitor.py --all              # 扫描 sites.json 全部网址
    python monitor/monitor.py --test-notify      # 测试 163 邮箱 / PushPlus / Server酱
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
import re
import smtplib
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None


ROOT_DIR = Path(__file__).resolve().parent.parent
MONITOR_DIR = Path(__file__).resolve().parent
CONFIG_PATH = MONITOR_DIR / "config.json"
SITES_PATH = MONITOR_DIR / "sites.json"

SH_TZ = timezone(timedelta(hours=8))

BLOCKED_SIGNALS = (
    "access denied",
    "attention required",
    "cloudflare",
    "verify you are human",
    "enable javascript and cookies",
    "request blocked",
    "captcha",
    "px-captcha",
    "datadome",
)

JS_SHELL_SIGNALS = (
    "you need to enable javascript",
    "please enable javascript",
    "__next_data__",
    "window.__nuxt__",
)


@dataclass
class JobItem:
    job_id: str
    company: str
    title: str
    location: str
    url: str
    source_url: str
    matched_role: str
    matched_campus: str
    posted_on: str
    first_seen: str


@dataclass
class SiteResult:
    company: str
    url: str
    strategy: str
    status: str  # ok | empty | js_required | blocked | error
    candidates_found: int
    shanghai_role_count: int
    matched_count: int
    message: str


def now_sh_str() -> str:
    return datetime.now(SH_TZ).strftime("%Y-%m-%d %H:%M:%S")


def load_env() -> None:
    env_file = ROOT_DIR / ".env"
    if load_dotenv and env_file.exists():
        load_dotenv(env_file)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def keyword_hits(text: str, keywords: list[str]) -> list[str]:
    """匹配关键词：对短英文缩写（如 PR）使用词边界，避免误匹配 Product/Project/Program。"""
    hits: list[str] = []
    for kw in keywords:
        if re.fullmatch(r"[A-Za-z0-9]{1,3}", kw):
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(kw)}(?![A-Za-z0-9])", text, re.IGNORECASE):
                hits.append(kw)
        elif kw.isascii():
            if re.search(re.escape(kw), text, re.IGNORECASE):
                hits.append(kw)
        else:
            if kw in text:
                hits.append(kw)
    return hits


def make_job_id(company: str, title: str, url: str) -> str:
    norm_url = re.sub(r"[#?].*$", "", url.strip().lower()).rstrip("/")
    norm_title = re.sub(r"\s+", " ", title.strip().lower())
    raw = f"{company.strip().lower()}|{norm_title}|{norm_url}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


# ---------------------------------------------------------------------------
# Workday CXS JSON API 适配器（公开发布、无需登录、最快最准）
# ---------------------------------------------------------------------------
def fetch_workday_cxs(
    session: requests.Session,
    site: dict[str, Any],
    keywords: dict[str, list[str]],
    timeout: int,
) -> tuple[list[dict[str, str]], str]:
    """查询 Workday CXS 上海岗位列表，并对匹配岗位词的条目拉取完整 JD 检查校招关键词。"""
    host = site["wd_host"]
    tenant = site["wd_tenant"]
    wd_site = site["wd_site"]
    candidate_sites = [wd_site] + list(site.get("wd_site_fallbacks", []))

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": f"https://{host}",
        "Referer": f"https://{host}/{wd_site}",
    }

    last_err = ""
    working_site = None
    first_page_data = None
    for sname in dict.fromkeys(candidate_sites):
        api_url = f"https://{host}/wday/cxs/{tenant}/{sname}/jobs"
        payload = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "Shanghai"}
        try:
            r = session.post(api_url, json=payload, headers={**headers, "Referer": f"https://{host}/{sname}"}, timeout=timeout)
            if r.status_code == 200:
                d = r.json()
                if isinstance(d, dict) and "jobPostings" in d:
                    working_site = sname
                    first_page_data = d
                    break
                last_err = f"{sname}: 返回结构不含 jobPostings"
            else:
                last_err = f"{sname}: HTTP {r.status_code}"
        except Exception as exc:
            last_err = f"{sname}: {exc}"

    if not working_site or first_page_data is None:
        raise RuntimeError(f"Workday CXS 不可用 ({last_err})")

    postings: list[dict[str, Any]] = list(first_page_data.get("jobPostings") or [])
    total = int(first_page_data.get("total") or len(postings))
    api_url = f"https://{host}/wday/cxs/{tenant}/{working_site}/jobs"

    # 最多翻 4 页（80 条上海岗位），兼顾速度与覆盖
    offset = 20
    while offset < min(total, 80):
        payload = {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": "Shanghai"}
        try:
            r = session.post(api_url, json=payload, headers={**headers, "Referer": f"https://{host}/{working_site}"}, timeout=timeout)
            if r.status_code != 200:
                break
            chunk = (r.json() or {}).get("jobPostings") or []
            if not chunk:
                break
            postings.extend(chunk)
            offset += 20
        except Exception:
            break

    role_kws = keywords.get("role", [])
    loc_kws = keywords.get("location", [])
    out: list[dict[str, str]] = []
    detail_fetched = 0

    for p in postings:
        title = clean_text(str(p.get("title") or ""))
        if not title:
            continue
        loc = clean_text(str(p.get("locationsText") or "")) or "未标注"
        posted_on = clean_text(str(p.get("postedOn") or ""))
        ext_path = str(p.get("externalPath") or "")
        job_url = f"https://{host}/{working_site}{ext_path}" if ext_path else f"https://{host}/{working_site}"
        ctx = f"{title} {loc} {posted_on}"

        # 若列表已明确在上海且标题含岗位词，再拉取 JD 详情补全校招词判定（每家最多查 15 个详情避免耗时）
        if (keyword_hits(loc, loc_kws) or keyword_hits(title, loc_kws)) and keyword_hits(title, role_kws) and ext_path and detail_fetched < 15:
            detail_url = f"https://{host}/wday/cxs/{tenant}/{working_site}{ext_path}"
            try:
                dr = session.get(detail_url, headers={"Accept": "application/json"}, timeout=timeout)
                if dr.status_code == 200:
                    info = (dr.json() or {}).get("jobPostingInfo") or {}
                    jd_html = str(info.get("jobDescription") or "")
                    jd_text = clean_text(BeautifulSoup(jd_html, "html.parser").get_text(" "))
                    ctx = f"{ctx} {jd_text[:2500]}"
                    if info.get("jobPostingId") and not posted_on:
                        posted_on = clean_text(str(info.get("startDate") or ""))
                    if info.get("location"):
                        loc = clean_text(str(info.get("location")))
                    detail_fetched += 1
            except Exception:
                pass

        out.append({
            "title": title,
            "location": loc,
            "url": job_url,
            "posted_on": posted_on,
            "context": ctx,
        })

    note = f"Workday CXS ({working_site}) 共 {total} 条上海搜索结果，读取 {len(postings)} 条（深查JD {detail_fetched} 条）"
    return out, note


# ---------------------------------------------------------------------------
# SAP SuccessFactors 搜索页适配器（如 jobs.givaudan.com）
# ---------------------------------------------------------------------------
def fetch_successfactors(
    session: requests.Session,
    url: str,
    timeout: int,
) -> tuple[list[dict[str, str]], str]:
    r = session.get(url, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text or "", "html.parser")
    out: list[dict[str, str]] = []
    seen = set()

    for row in soup.select("tr.data-row, li.job-tile, div.job-result-item"):
        a = row.select_one("a.jobTitle-link, a.job-title-link, a[href*='/job/']")
        if not a or not a.get("href"):
            continue
        title = clean_text(a.get_text(" "))
        if not title:
            continue
        job_url = urljoin(url, a["href"].strip())
        if job_url in seen:
            continue
        seen.add(job_url)
        loc_el = row.select_one(".jobLocation, .job-location, span[class*='location']")
        date_el = row.select_one(".jobDate, .job-date, span[class*='date']")
        loc = clean_text(loc_el.get_text(" ")) if loc_el else "Shanghai / 上海"
        posted_on = clean_text(date_el.get_text(" ")) if date_el else ""
        out.append({
            "title": title,
            "location": loc or "未标注",
            "url": job_url,
            "posted_on": posted_on,
            "context": f"{title} {loc} {posted_on}",
        })

    # 回退到通用 a[href*="/job/"]
    if not out:
        for a in soup.select("a[href*='/job/']"):
            href = a.get("href", "").strip()
            title = clean_text(a.get_text(" "))
            if not href or len(title) < 4:
                continue
            job_url = urljoin(url, href)
            if job_url in seen:
                continue
            seen.add(job_url)
            parent_text = clean_text(a.parent.get_text(" ")) if a.parent else title
            loc = "Shanghai / 上海" if re.search(r"shanghai|上海", parent_text, re.I) else "未标注"
            out.append({
                "title": title,
                "location": loc,
                "url": job_url,
                "posted_on": "",
                "context": parent_text[:400],
            })
    return out, f"SuccessFactors 解析 {len(out)} 条岗位"


# ---------------------------------------------------------------------------
# Moka 校园招聘公开接口尝试（如 nestlegcr）
# ---------------------------------------------------------------------------
def fetch_moka_campus(
    session: requests.Session,
    org_id: str,
    base_url: str,
    timeout: int,
) -> tuple[list[dict[str, str]], str]:
    api_url = "https://app.mokahr.com/api/outer/ats-jc-apply/website/jobs"
    payload = {
        "orgId": org_id,
        "site": "campus",
        "needStat": False,
        "limit": 50,
        "offset": 0,
        "query": "",
    }
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Referer": base_url,
    }
    r = session.post(api_url, json=payload, headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    jobs = (data.get("data") or {}).get("jobs") if isinstance(data.get("data"), dict) else data.get("jobs")
    if not isinstance(jobs, list):
        jobs = []
    out: list[dict[str, str]] = []
    for j in jobs:
        if not isinstance(j, dict):
            continue
        title = clean_text(str(j.get("title") or ""))
        if not title:
            continue
        jid = j.get("id")
        locs = j.get("locations") or []
        loc_parts = []
        if isinstance(locs, list):
            for l in locs:
                if isinstance(l, dict):
                    loc_parts.append(str(l.get("city") or l.get("address") or l.get("name") or ""))
                else:
                    loc_parts.append(str(l))
        loc_str = ", ".join(x for x in loc_parts if x) or "未标注"
        dept = clean_text(str((j.get("department") or {}).get("name") if isinstance(j.get("department"), dict) else j.get("department") or ""))
        job_url = f"{base_url}#/job/{jid}" if jid else base_url
        posted_on = clean_text(str(j.get("publishedAt") or j.get("createdAt") or ""))[:10]
        out.append({
            "title": title,
            "location": loc_str,
            "url": job_url,
            "posted_on": posted_on,
            "context": f"{title} {loc_str} {dept} 校招 2027",
        })
    return out, f"Moka 校招接口返回 {len(out)} 条岗位"


# ---------------------------------------------------------------------------
# 通用 JSON-LD / HTML / Microsoft / Playwright
# ---------------------------------------------------------------------------
def extract_jsonld_jobs(soup: BeautifulSoup, base_url: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = tag.string or tag.get_text()
        if not raw or "JobPosting" not in raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue

        items = payload if isinstance(payload, list) else [payload]
        expanded: list[Any] = []
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("@graph"), list):
                expanded.extend(it["@graph"])
            else:
                expanded.append(it)

        for it in expanded:
            if not isinstance(it, dict):
                continue
            t = it.get("@type", "")
            types = t if isinstance(t, list) else [t]
            if "JobPosting" not in types:
                continue
            title = clean_text(str(it.get("title") or ""))
            if not title:
                continue
            url = urljoin(base_url, str(it.get("url") or base_url))
            loc_parts: list[str] = []
            jloc = it.get("jobLocation")
            locs = jloc if isinstance(jloc, list) else ([jloc] if jloc else [])
            for l in locs:
                if isinstance(l, dict):
                    addr = l.get("address")
                    if isinstance(addr, dict):
                        for k in ("addressLocality", "addressRegion", "addressCountry"):
                            if addr.get(k):
                                loc_parts.append(str(addr[k]))
                    elif addr:
                        loc_parts.append(str(addr))
                elif l:
                    loc_parts.append(str(l))
            desc = clean_text(BeautifulSoup(str(it.get("description") or ""), "html.parser").get_text(" "))
            results.append({
                "title": title,
                "location": ", ".join(dict.fromkeys(loc_parts)) or "未标注（详见链接）",
                "url": url,
                "posted_on": clean_text(str(it.get("datePosted") or ""))[:10],
                "context": f"{title} {' '.join(loc_parts)} {desc[:600]}",
            })
    return results


def extract_anchor_candidates(soup: BeautifulSoup, base_url: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    seen = set()
    job_url_hint = re.compile(r"(job|career|position|opening|role|opportunit|requisition|campus|graduat|vacanc|talent|/j/)", re.I)

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_url = urljoin(base_url, href)
        title = clean_text(a.get_text(" "))
        if len(title) < 4 or len(title) > 160:
            continue
        parent = a.parent
        context_text = title
        if parent:
            pt = clean_text(parent.get_text(" "))
            if len(pt) <= 500:
                context_text = pt
        if not job_url_hint.search(full_url) and len(title) < 10:
            continue
        key = (title.lower(), full_url.lower())
        if key in seen:
            continue
        seen.add(key)

        loc = "未标注（详见链接）"
        if re.search(r"shanghai|上海", context_text, re.I):
            loc = "Shanghai / 上海"

        results.append({
            "title": title,
            "location": loc,
            "url": full_url,
            "posted_on": "",
            "context": context_text,
        })
    return results


def fetch_adidas_xml(session: requests.Session, url: str, timeout: int) -> tuple[list[dict[str, str]], str]:
    """尝试读取 adidas 官方职位页面或 RSS/XML。"""
    r = session.get(url, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text or "", "html.parser")
    # 寻找 Job XML-Feed 链接
    xml_link = None
    for a in soup.find_all("a", href=True):
        txt = clean_text(a.get_text(" ")).lower()
        href = a["href"].strip()
        if "xml" in txt or "feed" in txt or href.lower().endswith((".xml", ".rss")):
            if "job" in txt or "job" in href.lower() or "feed" in href.lower():
                xml_link = urljoin(url, href)
                break
    out: list[dict[str, str]] = extract_jsonld_jobs(soup, url) + extract_anchor_candidates(soup, url)
    note = f"adidas 上海页解析 {len(out)} 条"
    if xml_link:
        try:
            xr = session.get(xml_link, timeout=timeout)
            if xr.status_code == 200 and "<" in xr.text:
                xsoup = BeautifulSoup(xr.text, "html.parser")
                items = xsoup.find_all(["job", "item", "entry"])
                for it in items:
                    title_el = it.find("title")
                    link_el = it.find("url") or it.find("link")
                    city_el = it.find(["city", "location", "region"])
                    desc_el = it.find(["description", "summary", "content"])
                    title = clean_text(title_el.get_text(" ")) if title_el else ""
                    if not title:
                        continue
                    loc = clean_text(city_el.get_text(" ")) if city_el else ""
                    desc = clean_text(desc_el.get_text(" ")) if desc_el else ""
                    if not re.search(r"shanghai|上海", f"{title} {loc} {desc[:200]}", re.I):
                        continue
                    href = link_el.get("href") if (link_el and link_el.get("href")) else (link_el.get_text(" ") if link_el else url)
                    out.append({
                        "title": title,
                        "location": loc or "Shanghai / 上海",
                        "url": urljoin(url, clean_text(href)),
                        "posted_on": "",
                        "context": f"{title} {loc} {desc[:800]}",
                    })
                note = f"adidas XML Feed 解析上海岗位，累计候选 {len(out)} 条"
        except Exception:
            pass
    return out, note


def fetch_with_playwright(url: str, timeout_ms: int, user_agent: str) -> str:
    from playwright.sync_api import sync_playwright  # type: ignore

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=user_agent, locale="zh-CN")
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(4500)
            return page.content()
        finally:
            browser.close()


def detect_page_issue(html_text: str, status_code: int, candidates_count: int) -> str | None:
    lower = html_text.lower()
    if status_code in (401, 403, 429):
        return "blocked"
    if any(sig in lower for sig in BLOCKED_SIGNALS) and candidates_count == 0:
        return "blocked"
    visible = clean_text(BeautifulSoup(html_text, "html.parser").get_text(" "))
    if (len(visible) < 350 or any(sig in lower for sig in JS_SHELL_SIGNALS)) and candidates_count < 3:
        return "js_required"
    return None


def filter_candidates(
    company: str,
    source_url: str,
    candidates: list[dict[str, str]],
    keywords: dict[str, list[str]],
    require_campus: bool,
) -> tuple[list[JobItem], list[JobItem]]:
    """返回 (严格匹配校招词的岗位列表, 全部上海+岗位词的对口岗位列表)。"""
    strict_matched: list[JobItem] = []
    sh_role_all: list[JobItem] = []
    seen_strict: set[str] = set()
    seen_all: set[str] = set()
    now_str = now_sh_str()

    loc_kws = keywords.get("location", [])
    role_kws = keywords.get("role", [])
    campus_kws = keywords.get("campus", [])

    # 过滤掉明显不是岗位名的导航/通用词
    noise_re = re.compile(r"^(home|careers|search jobs|view all|learn more|read more|see all|back to|apply now|login|sign in|cookie|privacy|job search|all jobs|explore|find jobs)$", re.I)

    for c in candidates:
        title = clean_text(c.get("title", ""))
        if not title or noise_re.match(title):
            continue
        ctx = clean_text(c.get("context", "")) or title
        url = c.get("url", source_url)
        location = c.get("location", "未标注（详见链接）")
        posted_on = c.get("posted_on", "")

        loc_hits = keyword_hits(location, loc_kws) or keyword_hits(ctx, loc_kws)
        role_hits = keyword_hits(title, role_kws)
        if not role_hits:
            # 对上海明确命中的条目，允许在 context 里仅做宽匹配参考但优先标题命中
            continue
        if not loc_hits:
            continue

        campus_hits = keyword_hits(ctx, campus_kws)
        jid = make_job_id(company, title, url)

        item = JobItem(
            job_id=jid,
            company=company,
            title=title,
            location=location,
            url=url,
            source_url=source_url,
            matched_role=", ".join(role_hits[:4]),
            matched_campus=", ".join(campus_hits[:3]) if campus_hits else "",
            posted_on=posted_on,
            first_seen=now_str,
        )

        if jid not in seen_all:
            seen_all.add(jid)
            sh_role_all.append(item)

        if (not require_campus or campus_hits) and jid not in seen_strict:
            seen_strict.add(jid)
            strict_matched.append(item)

    return strict_matched, sh_role_all


def scan_site(
    session: requests.Session,
    site: dict[str, Any],
    config: dict[str, Any],
    use_playwright: bool,
    require_campus: bool,
) -> tuple[list[JobItem], list[JobItem], SiteResult]:
    company = site["company"]
    url = site["url"]
    strategy = site.get("strategy", "auto")
    http_cfg = config.get("http", {})
    timeout = int(http_cfg.get("timeout_seconds", 20))
    ua = http_cfg.get("user_agent", "Mozilla/5.0")
    keywords = config.get("keywords", {})

    # 1. Workday CXS JSON API
    if strategy == "workday_cxs":
        try:
            cands, note = fetch_workday_cxs(session, site, keywords, timeout)
            strict, role_all = filter_candidates(company, url, cands, keywords, require_campus)
            st = "ok" if (strict or role_all) else "empty"
            return strict, role_all, SiteResult(company, url, strategy, st, len(cands), len(role_all), len(strict), note)
        except Exception as exc:
            return [], [], SiteResult(company, url, strategy, "error", 0, 0, 0, str(exc))

    # 2. SAP SuccessFactors
    if strategy == "successfactors":
        try:
            cands, note = fetch_successfactors(session, url, timeout)
            strict, role_all = filter_candidates(company, url, cands, keywords, require_campus)
            st = "ok" if (strict or role_all) else "empty"
            return strict, role_all, SiteResult(company, url, strategy, st, len(cands), len(role_all), len(strict), note)
        except Exception as exc:
            return [], [], SiteResult(company, url, strategy, "error", 0, 0, 0, f"SuccessFactors 失败: {exc}")

    # 3. Moka 校招公开接口
    if strategy == "moka":
        org_id = site.get("moka_org_id", "")
        if org_id:
            try:
                cands, note = fetch_moka_campus(session, org_id, url, timeout)
                strict, role_all = filter_candidates(company, url, cands, keywords, require_campus)
                st = "ok" if (strict or role_all) else "empty"
                return strict, role_all, SiteResult(company, url, strategy, st, len(cands), len(role_all), len(strict), note)
            except Exception as exc:
                api_err = f"Moka 接口回退: {exc}"
        else:
            api_err = "缺少 moka_org_id"
    else:
        api_err = ""

    # 4. adidas 上海页 + XML Feed
    if strategy == "adidas":
        try:
            cands, note = fetch_adidas_xml(session, url, timeout)
            strict, role_all = filter_candidates(company, url, cands, keywords, require_campus)
            st = "ok" if (strict or role_all) else "empty"
            return strict, role_all, SiteResult(company, url, strategy, st, len(cands), len(role_all), len(strict), note)
        except Exception as exc:
            api_err = f"adidas 解析回退: {exc}"

    # 5. 通用 HTTP HTML 抓取
    html_text = ""
    status_code = 0
    try:
        resp = session.get(url, timeout=timeout, allow_redirects=True)
        status_code = resp.status_code
        html_text = resp.text or ""
    except Exception as exc:
        if not use_playwright:
            return [], [], SiteResult(company, url, strategy, "error", 0, 0, 0, f"请求失败: {exc}")

    soup = BeautifulSoup(html_text, "html.parser") if html_text else BeautifulSoup("", "html.parser")
    candidates = extract_jsonld_jobs(soup, url) + extract_anchor_candidates(soup, url)
    issue = detect_page_issue(html_text, status_code, len(candidates)) if html_text else "error"

    if use_playwright and (issue in ("js_required", "error") or len(candidates) < 3):
        try:
            rendered = fetch_with_playwright(url, timeout * 1500, ua)
            r_soup = BeautifulSoup(rendered, "html.parser")
            r_cands = extract_jsonld_jobs(r_soup, url) + extract_anchor_candidates(r_soup, url)
            if len(r_cands) > len(candidates):
                candidates = r_cands
                html_text = rendered
                status_code = 200
                issue = detect_page_issue(html_text, status_code, len(candidates))
        except ImportError:
            return [], [], SiteResult(company, url, strategy, "js_required", len(candidates), 0, 0, "需要安装 playwright：pip install playwright && playwright install chromium")
        except Exception as exc:
            if not candidates:
                return [], [], SiteResult(company, url, strategy, "error", 0, 0, 0, f"Playwright 抓取失败: {exc}")

    strict, role_all = filter_candidates(company, url, candidates, keywords, require_campus)

    if issue == "blocked" and not role_all:
        return [], [], SiteResult(company, url, strategy, "blocked", len(candidates), 0, 0, f"疑似反爬/访问受限 (HTTP {status_code})，请手动打开官网查看")
    if issue == "js_required" and not role_all:
        msg = "页面主要靠 JS 动态渲染，静态 HTTP 无法看到岗位列表；可尝试加 --use-playwright"
        if api_err:
            msg = f"{api_err}；{msg}"
        return [], [], SiteResult(company, url, strategy, "js_required", len(candidates), 0, 0, msg)
    if status_code >= 400 and not role_all:
        return [], [], SiteResult(company, url, strategy, "error", 0, 0, 0, f"HTTP {status_code}")

    st = "ok" if (strict or role_all) else "empty"
    msg = f"扫描 {len(candidates)} 条链接/结构化岗位"
    if api_err:
        msg += f"（{api_err}）"
    return strict, role_all, SiteResult(company, url, strategy, st, len(candidates), len(role_all), len(strict), msg)


def save_seen_csv(csv_path: Path, seen_map: dict[str, dict[str, Any]]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    headers = ["first_seen", "posted_on", "company", "title", "location", "url", "matched_role", "matched_campus", "source_url"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for item in sorted(seen_map.values(), key=lambda x: x.get("first_seen", ""), reverse=True):
            writer.writerow({k: item.get(k, "") for k in headers})


def build_email_html(new_jobs: list[JobItem], results: list[SiteResult], max_items: int) -> str:
    shown = new_jobs[:max_items]
    rows_html = []
    for j in shown:
        tag = f"<br><span style='font-size:11px;color:#4f7c71;'>校招词：{html.escape(j.matched_campus)}</span>" if j.matched_campus else ""
        date_txt = f"<br><span style='font-size:11px;color:#8b969c;'>{html.escape(j.posted_on)}</span>" if j.posted_on else ""
        rows_html.append(
            f"""
            <tr>
              <td style="padding:10px 12px;border-bottom:1px solid #ece7e2;font-weight:600;color:#2a3338;">{html.escape(j.company)}</td>
              <td style="padding:10px 12px;border-bottom:1px solid #ece7e2;color:#2a3338;">{html.escape(j.title)}{tag}</td>
              <td style="padding:10px 12px;border-bottom:1px solid #ece7e2;color:#636f76;">{html.escape(j.location)}{date_txt}</td>
              <td style="padding:10px 12px;border-bottom:1px solid #ece7e2;">
                <a href="{html.escape(j.url)}" style="display:inline-block;padding:5px 11px;background:#4f7c71;color:#fff;text-decoration:none;border-radius:999px;font-size:12px;">直达投递 ↗</a>
              </td>
            </tr>
            """
        )

    need_attention = [r for r in results if r.status in ("blocked", "js_required", "error")]
    attn_html = ""
    if need_attention:
        lis = "".join(
            f"<li style='margin:4px 0;color:#636f76;'><strong>{html.escape(r.company)}</strong>：{html.escape(r.status)} — {html.escape(r.message)}（<a href='{html.escape(r.url)}' style='color:#4f7c71;'>打开官网</a>）</li>"
            for r in need_attention
        )
        attn_html = f"""
        <div style="margin-top:18px;padding:12px 14px;background:#faf3e9;border-radius:10px;border:1px solid #ebd7bb;">
          <div style="font-size:13px;font-weight:600;color:#9b6b33;margin-bottom:6px;">以下站点本轮未完整抓取（建议抽空人工点开确认）</div>
          <ul style="margin:0;padding-left:18px;font-size:12px;">{lis}</ul>
        </div>
        """

    extra_note = f"<p style='font-size:12px;color:#8b969c;'>（共 {len(new_jobs)} 条，邮件内展示前 {len(shown)} 条，完整记录请查看 state/seen_jobs.csv）</p>" if len(new_jobs) > len(shown) else ""

    return f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;max-width:760px;margin:0 auto;padding:22px;background:#faf7f5;color:#2a3338;">
      <div style="background:#ffffff;border-radius:16px;padding:22px;border:1px solid #e9e4df;">
        <div style="font-size:12px;color:#4f7c71;font-weight:700;letter-spacing:.03em;">2027 上海外企春招自动监控</div>
        <h2 style="margin:6px 0 8px;font-size:20px;">发现 {len(new_jobs)} 个新上线匹配岗位 ✿</h2>
        <p style="margin:0 0 14px;font-size:13px;color:#636f76;">监控时间：{now_sh_str()}（北京时间）</p>
        <table style="width:100%;border-collapse:collapse;font-size:13px;">
          <thead>
            <tr style="background:#f5f1ed;text-align:left;color:#636f76;">
              <th style="padding:10px 12px;">公司名</th>
              <th style="padding:10px 12px;">岗位名称</th>
              <th style="padding:10px 12px;">地点</th>
              <th style="padding:10px 12px;">投递链接</th>
            </tr>
          </thead>
          <tbody>{"".join(rows_html) if rows_html else "<tr><td colspan='4' style='padding:14px;color:#8b969c;'>本轮无新岗位</td></tr>"}</tbody>
        </table>
        {extra_note}
        {attn_html}
      </div>
    </div>
    """


def build_plain_text(new_jobs: list[JobItem], max_items: int) -> str:
    lines = [f"2027 上海外企春招自动监控（{now_sh_str()}）", f"共发现 {len(new_jobs)} 个新岗位：", ""]
    for idx, j in enumerate(new_jobs[:max_items], 1):
        lines.append(f"{idx}. [{j.company}] {j.title}")
        lines.append(f"   地点: {j.location}  {j.posted_on}")
        lines.append(f"   链接: {j.url}")
    if len(new_jobs) > max_items:
        lines.append(f"... 还有 {len(new_jobs) - max_items} 条，请查看 monitor/state/seen_jobs.csv")
    return "\n".join(lines)


def send_smtp_email(subject: str, html_body: str, text_body: str, notify_cfg: dict[str, Any]) -> bool:
    host = os.getenv("SMTP_HOST") or notify_cfg.get("smtp_host_default", "smtp.163.com")
    port = int(os.getenv("SMTP_PORT") or notify_cfg.get("smtp_port_default", 465))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    to_addr = (os.getenv("EMAIL_TO") or notify_cfg.get("email_to_default") or "").strip()

    if not user or not password or not to_addr or password == "YOUR_163_SMTP_AUTH_CODE":
        print("[提醒跳过] 未配置 SMTP_USER / SMTP_PASS 授权码（可在 .env 或 GitHub Secrets 中配置）")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = str(Header(subject, "utf-8"))
    msg["From"] = user
    msg["To"] = to_addr
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=20) as server:
            server.login(user, password)
            server.sendmail(user, [to_addr], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(user, [to_addr], msg.as_string())

    print(f"[邮件已发送] -> {to_addr}")
    return True


def send_pushplus(title: str, content_html: str) -> bool:
    token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    if not token:
        return False
    resp = requests.post(
        "https://www.pushplus.plus/send",
        json={"token": token, "title": title, "content": content_html, "template": "html"},
        timeout=15,
    )
    data = resp.json()
    ok = data.get("code") == 200
    print(f"[PushPlus {'已发送' if ok else '发送失败'}] {data.get('msg', '')}")
    return ok


def send_serverchan(title: str, desp_text: str) -> bool:
    key = os.getenv("SERVERCHAN_KEY", "").strip()
    if not key:
        return False
    resp = requests.post(
        f"https://sctapi.ftqq.com/{key}.send",
        data={"title": title, "desp": desp_text},
        timeout=15,
    )
    data = resp.json()
    ok = data.get("code") == 0
    print(f"[Server酱 {'已发送' if ok else '发送失败'}] {data.get('message', '')}")
    return ok


def dispatch_notifications(
    subject: str,
    new_jobs: list[JobItem],
    results: list[SiteResult],
    notify_cfg: dict[str, Any],
) -> None:
    max_items = int(notify_cfg.get("max_jobs_per_message", 40))
    html_body = build_email_html(new_jobs, results, max_items)
    text_body = build_plain_text(new_jobs, max_items)

    sent_any = False
    try:
        sent_any = send_smtp_email(subject, html_body, text_body, notify_cfg) or sent_any
    except Exception as exc:
        print(f"[邮件发送失败] {exc}")

    try:
        sent_any = send_pushplus(subject, html_body) or sent_any
    except Exception as exc:
        print(f"[PushPlus 失败] {exc}")

    try:
        sent_any = send_serverchan(subject, text_body) or sent_any
    except Exception as exc:
        print(f"[Server酱 失败] {exc}")

    if not sent_any:
        print("[提示] 尚未启用任何有效通知通道，本次新岗位已在终端打印并保存至去重文件。")


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="2027 上海外企春招官网岗位监控脚本")
    parser.add_argument("--init", action="store_true", help="首次运行建立基准去重库，不发提醒")
    parser.add_argument("--dry-run", action="store_true", help="仅试跑输出，不写入状态文件、不发提醒")
    parser.add_argument("--all", action="store_true", help="扫描 sites.json 内全部网址（默认仅扫 enabled=true 重点公司）")
    parser.add_argument("--use-playwright", action="store_true", help="对 JS 动态渲染站点启用无头浏览器兜底")
    parser.add_argument("--loose-campus", action="store_true", help="放宽校招关键词，只要 上海 + 岗位词 匹配即提醒")
    parser.add_argument("--test-notify", action="store_true", help="发送一条测试通知验证 163 邮箱/微信通道")
    args = parser.parse_args()

    config = load_json(CONFIG_PATH, {})
    notify_cfg = config.get("notify", {})

    if args.test_notify:
        sample = [
            JobItem(
                job_id="test-001",
                company="测试示例公司 (Demo)",
                title="2027 Graduate Brand Marketing Specialist",
                location="Shanghai / 上海",
                url="https://example.com/careers",
                source_url="https://example.com/careers",
                matched_role="Marketing, Brand, Specialist",
                matched_campus="2027, Graduate",
                posted_on="Today",
                first_seen=now_sh_str(),
            )
        ]
        dispatch_notifications("【测试】2027 上海外企春招监控提醒通道测试", sample, [], notify_cfg)
        return

    all_sites: list[dict[str, Any]] = load_json(SITES_PATH, [])
    target_sites = all_sites if args.all else [s for s in all_sites if s.get("enabled")]
    if not target_sites:
        print("sites.json 中没有启用的站点。")
        sys.exit(1)

    state_cfg = config.get("state", {})
    seen_json_path = ROOT_DIR / state_cfg.get("seen_json", "monitor/state/seen_jobs.json")
    seen_csv_path = ROOT_DIR / state_cfg.get("seen_csv", "monitor/state/seen_jobs.csv")
    last_run_path = ROOT_DIR / state_cfg.get("last_run_json", "monitor/state/last_run.json")

    seen_map: dict[str, dict[str, Any]] = load_json(seen_json_path, {})
    require_campus = False if args.loose_campus else bool(config.get("require_campus_keyword", True))
    delay = float(config.get("http", {}).get("delay_between_sites_seconds", 1.2))
    ua = config.get("http", {}).get("user_agent", "Mozilla/5.0")

    session = requests.Session()
    session.headers.update({
        "User-Agent": ua,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })

    print(f"=== 开始监控（{now_sh_str()}）共 {len(target_sites)} 个网址 | 校招词必填: {require_campus} | Playwright: {args.use_playwright} ===")

    found_strict: list[JobItem] = []
    found_sh_role: list[JobItem] = []
    results: list[SiteResult] = []
    for idx, site in enumerate(target_sites, 1):
        print(f"[{idx}/{len(target_sites)}] 检查 {site['company']} ({site.get('strategy','auto')}) -> {site['url']}")
        strict, role_all, res = scan_site(session, site, config, args.use_playwright, require_campus)
        print(f"    状态: {res.status} | 候选: {res.candidates_found} | 上海对口岗位: {res.shanghai_role_count} | 严格校招匹配: {res.matched_count} | {res.message}")
        results.append(res)
        found_strict.extend(strict)
        found_sh_role.extend(role_all)
        if idx < len(target_sites):
            time.sleep(delay)

    new_jobs = [j for j in found_strict if j.job_id not in seen_map]
    print(f"\n=== 汇总：上海对口岗位 {len(found_sh_role)} 条 | 严格校招匹配 {len(found_strict)} 条 | 新上线 {len(new_jobs)} 条 ===")

    status_counts: dict[str, int] = {}
    for r in results:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1
    print(f"站点状态统计: {status_counts}")

    for j in found_sh_role[:30]:
        tag = f" [校招:{j.matched_campus}]" if j.matched_campus else ""
        print(f"  [SH-ROLE] [{j.company}] {j.title} | {j.location} | {j.posted_on}{tag} | {j.url}")

    if not args.dry_run:
        for j in new_jobs:
            seen_map[j.job_id] = asdict(j)
        save_json(seen_json_path, seen_map)
        save_seen_csv(seen_csv_path, seen_map)
        save_json(last_run_path, {
            "ran_at": now_sh_str(),
            "sites_checked": len(target_sites),
            "require_campus_keyword": require_campus,
            "status_counts": status_counts,
            "shanghai_role_total": len(found_sh_role),
            "matched_this_run": len(found_strict),
            "new_this_run": len(new_jobs),
            "shanghai_role_jobs": [asdict(j) for j in found_sh_role],
            "sites": [asdict(r) for r in results],
        })
        print(f"已更新去重文件: {seen_json_path} & {seen_csv_path}")

    if args.init:
        print("[初始化完成] 已将当前岗位写入基准库，本次不发送提醒。")
    elif args.dry_run:
        print("[试跑完成] --dry-run 模式未写入状态文件，未发送提醒。")
    elif new_jobs:
        dispatch_notifications(
            f"【2027春招新岗位】发现 {len(new_jobs)} 个上海匹配岗位",
            new_jobs,
            results,
            notify_cfg,
        )
    elif notify_cfg.get("send_empty_digest"):
        dispatch_notifications("【2027春招日报】今日无新增匹配岗位", [], results, notify_cfg)
    else:
        print("没有发现新岗位，今日不打扰提醒。")


if __name__ == "__main__":
    main()
