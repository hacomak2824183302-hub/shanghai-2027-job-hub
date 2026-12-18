"""
从原始 Excel 文件的「已筛选」和「公司补充」两个工作表重新提取监控配置与看板数据。
仅读取这两个工作表，不触碰其他 sheet。

用法:
    python monitor/extract_from_excel.py "path/to/上海200家外企2027春招投递清单_杨开慧定制版-v5.xlsx"
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import openpyxl

TARGET_SHEETS = ("已筛选", "公司补充")

PRIORITY_KEYWORDS = (
    "耐克", "nike",
    "阿迪", "adidas",
    "乐高", "lego",
    "玛氏", "mars",
    "雀巢", "purina",
    "硕腾", "zoetis",
    "礼蓝", "elanco",
    "puig", "普伊格",
    "拜尔斯道夫", "beiersdorf",
    "娇韵诗", "clarins",
    "奇华顿", "givaudan",
    "微软", "microsoft",
    "戴森", "dyson",
)


def normalize_urls(cell_text: str, hyperlink: str | None) -> list[str]:
    urls: list[str] = []
    if hyperlink and hyperlink.startswith(("http://", "https://")):
        urls.append(hyperlink.strip())
    if cell_text:
        parts = [p.strip() for p in re.split(r"[\s/|,;]+", cell_text) if p.strip()]
        for part in parts:
            if "." not in part:
                continue
            full = part if part.startswith(("http://", "https://")) else f"https://{part}"
            if full not in urls:
                urls.append(full)
    # Remove bare duplicates when hyperlink already covers the same URL
    deduped: list[str] = []
    seen_norm = set()
    for u in urls:
        key = re.sub(r"^https?://(www\.)?", "", u).rstrip("/").lower()
        if key not in seen_norm:
            seen_norm.add(key)
            deduped.append(u)
    return deduped


def is_priority(name: str) -> bool:
    lower = name.lower()
    return any(kw in lower for kw in PRIORITY_KEYWORDS)


def extract(xlsx_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    raw_rows: list[dict[str, Any]] = []
    sites: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for sheet_name in TARGET_SHEETS:
        if sheet_name not in wb.sheetnames:
            print(f"[警告] 未找到工作表: {sheet_name}")
            continue
        ws = wb[sheet_name]
        # Header is row 3, data starts row 4
        for row_idx in range(4, ws.max_row + 1):
            rank = ws.cell(row_idx, 1).value
            name = ws.cell(row_idx, 2).value
            if not name:
                continue
            name_str = str(name).strip()
            category = str(ws.cell(row_idx, 3).value or "").strip()
            roles = str(ws.cell(row_idx, 4).value or "").strip()
            url_cell = ws.cell(row_idx, 15)
            url_text = str(url_cell.value or "").strip()
            hyperlink = url_cell.hyperlink.target if url_cell.hyperlink else None
            urls = normalize_urls(url_text, hyperlink)
            priority = is_priority(name_str)

            raw_rows.append({
                "source": sheet_name,
                "rank": rank,
                "name": name_str,
                "category": category,
                "roles": roles,
                "urls": urls,
                "priority": priority,
            })

            for u in urls:
                norm = re.sub(r"^https?://(www\.)?", "", u).rstrip("/").lower()
                if norm in seen_urls:
                    continue
                seen_urls.add(norm)
                sites.append({
                    "company": name_str,
                    "source": sheet_name,
                    "category": category,
                    "url": u,
                    "strategy": "auto",
                    "priority": priority,
                    "enabled": priority,
                    "notes": "",
                })

    return raw_rows, sites


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python monitor/extract_from_excel.py <xlsx文件路径>")
        sys.exit(1)

    xlsx_path = Path(sys.argv[1]).expanduser().resolve()
    if not xlsx_path.exists():
        print(f"找不到文件: {xlsx_path}")
        sys.exit(1)

    raw_rows, sites = extract(xlsx_path)
    out_sites = Path(__file__).parent / "sites.json"
    out_sites.write_text(json.dumps(sites, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已从 {TARGET_SHEETS} 提取 {len(raw_rows)} 条记录，去重后写入 {len(sites)} 个网址到 {out_sites}")
    print(f"其中重点监控（默认启用）: {sum(1 for s in sites if s['enabled'])} 个")


if __name__ == "__main__":
    main()
