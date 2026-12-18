# 上海外企 2027 春招投递看板 & 自动岗位监控（杨开慧定制版）

> **0 元免费 · 每天运行 0 Token 消耗**
> 数据仅提取自 Excel 中的 **「已筛选」（40 家）** 与 **「公司补充」（22 家）** 两个工作表，未读取其他工作表。

---

## 目录结构

```text
shanghai-2027-job-hub/
├── web/
│   └── index.html                 # 纯本地单页 Web 投递看板（双击即可打开）
├── data/
│   └── companies.json             # 62 家公司结构化数据（「已筛选」40 + 「公司补充」22）
├── monitor/
│   ├── monitor.py                 # Python 岗位自动监控 + 去重 + 邮件/微信提醒
│   ├── extract_from_excel.py      # 以后更新 Excel 时一键重新提取 sites.json
│   ├── config.json                # 关键词 / 超时 / 邮件默认收件人配置
│   ├── sites.json                 # 去重后的 59 个官网网址（默认启用 14 个重点公司入口）
│   ├── requirements.txt           # Python 依赖清单
│   └── state/
│       ├── seen_jobs.json         # 已见岗位去重库（JSON）
│       ├── seen_jobs.csv          # 已见岗位历史记录（可用 Excel 打开）
│       └── last_run.json          # 最近一次运行状态诊断报告
├── scripts/
│   ├── run_monitor.bat            # Windows 执行入口
│   ├── setup_windows_task.ps1     # Windows 每日定时任务一键脚本
│   └── setup_macos_launchd.sh     # macOS 每日定时任务一键脚本
├── .github/workflows/
│   └── job-monitor.yml            # GitHub Actions 免费云端每日定时任务
├── .env.example                   # 邮箱授权码与微信推送配置模板
└── README.md
```

---

## 一、使用「本地 Web 投递看板」（立即可用）

1. 直接双击打开 **`web/index.html`**（用 Chrome / Edge / Safari 均可，**无需安装任何环境、无需联网、无需启动服务器**）。
2. 已内置全部功能：
   - 顶部统计看板：**总公司数（62）/ 已投递数 / 面试中数 / 拿 Offer 数** + 分状态进度条（点击可快速筛选）。
   - **卡片 / 表格** 一键切换视图。
   - 快速筛选：**行业品类**（宠物 / 美妆个护 / 时尚运动 / 时尚奢品 / 快消生活 / 科技生活）、**来源表**（已筛选 / 公司补充）、**是否含 AC 群面**、**WLB / 年假**、**投递进度**、**重点关注 / 星标** + 关键词搜索。
   - 每家公司卡片含：**直达官网** 按钮（多网址公司会显示多个直达链接）、状态下拉框、5 项流程勾选（网申/测评/HR面/业务面/终面）、**自动保存的备忘录 / 面试记录框**。
   - 点击卡片上的「AC 标记」标签可手动切换（`非AC/无群面` / `1v1为主` / `AC待确认` / `含AC/群面`）；点「详情 / 日期」可填投递日期和下次面试日期。
   - 右上角支持 **一键导出最新 CSV**（UTF-8 BOM，Excel 打开中文不乱码）和 **备份 / 导入 JSON**。
3. **关于数据安全**：所有修改自动保存在当前浏览器的 `localStorage` 里。因为清浏览器缓存或换电脑会导致 `localStorage` 丢失，建议每周点一次「备份 JSON」。

---

## 二、配置 163 邮箱免费提醒（推荐）

默认收件人已配置为 **`yangkaihui0113@163.com`**（你可以在 `.env` 里改）。

1. 登录 163 邮箱网页版 → **设置** → **POP3/SMTP/IMAP**。
2. 开启 **IMAP/SMTP服务**，按提示完成手机验证，拿到一串 **授权码**（注意：**不是你的邮箱登录密码！**）。
3. 将项目根目录的 `.env.example` 复制一份改名为 **`.env`**，填入：
   ```env
   SMTP_HOST=smtp.163.com
   SMTP_PORT=465
   SMTP_USER=yangkaihui0113@163.com
   SMTP_PASS=粘贴你刚才拿到的163授权码
   EMAIL_TO=yangkaihui0113@163.com
   ```
   > **安全提醒**：`.env` 已写入 `.gitignore`，不会被上传到 GitHub。切勿把真实授权码提交到公开代码仓库。

4. （可选）如果想同时推微信，二选一免费注册后把 Token/Key 填进 `.env` 即可：
   - **PushPlus**：<https://www.pushplus.plus>（填 `PUSHPLUS_TOKEN`）
   - **Server酱**：<https://sct.ftqq.com>（填 `SERVERCHAN_KEY`）

---

## 三、本地安装与试跑 Python 监控脚本

> 注意：请确保本机已安装 **Python 3.9+**（Windows 用户如果在终端敲 `python` 弹出微软商店或无输出，请去 python.org 安装并勾选 **Add Python to PATH**）。

```bash
# 1. 进入项目目录并安装依赖
cd shanghai-2027-job-hub
pip install -r monitor/requirements.txt

# 2. （先测试提醒通道是否能收到邮件）
python monitor/monitor.py --test-notify

# 3. 试跑一轮（不写入去重库、不发通知，先看终端输出）
python monitor/monitor.py --dry-run

# 4. 首次建库（把现有匹配岗位记入 seen_jobs.json，不轰炸发邮件）
python monitor/monitor.py --init

# 5. 日常运行（只有发现新上线岗位才发提醒）
python monitor/monitor.py
```

### 常用可选参数
| 参数 | 作用 |
| :--- | :--- |
| `--all` | 监控 `sites.json` 中全部 59 个网址（默认仅监控 14 个重点公司入口） |
| `--loose-campus` | 放宽“校招关键词”限制，只要满足 **上海 + 岗位关键词** 就提醒 |
| `--use-playwright` | 对纯前端 JS 渲染官网启用无头浏览器兜底（需先执行 `pip install playwright && playwright install chromium`） |

### 关于重点公司的网页抓取说明（坦诚提醒）
很多外企招聘官网（如 Nike、adidas、Mars、LEGO、Zoetis、Elanco、Puig 等）采用 Workday / SuccessFactors / Phenom / 前端动态渲染，甚至有反爬限制。本脚本会**如实区分并报告每个站点的状态**：
- `ok`：成功抓取并匹配到岗位
- `empty`：成功抓取页面，但当前没有匹配关键词的岗位
- `js_required`：页面主要是 JS 动态渲染，静态请求看不到岗位列表（可加 `--use-playwright` 重试，或在 `sites.json` 里替换为更具体的中国/上海列表页）
- `blocked`：疑似反爬拦截（脚本会在提醒邮件底部列出，方便你手动点开看，**不会假装“今日无新岗”**）

---

## 四、每天自动定时运行（三种方案任选其一）

### 方案 A：GitHub Actions 免费云端（最省心，不用开电脑！）
1. 登录 GitHub，新建一个 **Private（私有）** 仓库（推荐私有，免费版每月有 **2,000 分钟** 额度，每天跑 1 次远超够用）。
2. 把本文件夹里的全部文件上传到仓库（确认 `.env` **没有**被上传）。
3. 进入仓库 **Settings → Secrets and variables → Actions → New repository secret**，依次添加：
   - `SMTP_USER`：`yangkaihui0113@163.com`
   - `SMTP_PASS`：你的 163 SMTP 授权码
   - `EMAIL_TO`：`yangkaihui0113@163.com`
   - （可选）`PUSHPLUS_TOKEN` / `SERVERCHAN_KEY`
4. 进入仓库 **Actions** 页面 → 允许工作流 → 选择 **Shanghai 2027 Job Monitor** → 点 **Run workflow** 先手动跑一次测试（第一次可将 `init_mode` 选 `true`）。
5. 之后每天 **北京时间 09:00（UTC 01:00）** 会自动运行，并自动把更新后的 `monitor/state/seen_jobs.json` 和 `seen_jobs.csv` 提交回仓库保存去重记录。

> 如想改运行时间，修改 `.github/workflows/job-monitor.yml` 里的 `cron: "0 1 * * *"`（UTC 时间 = 北京时间减 8 小时）。

### 方案 B：Windows 本地每天定时跑
打开 PowerShell，进入项目根目录执行：
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_windows_task.ps1
```
默认每天 **09:00** 自动运行（可用 `-Time "08:30"` 自定义时间），日志输出在 `monitor\state\windows_task.log`。
（电脑在设定时间点需处于开机状态。）

### 方案 C：macOS 本地每天定时跑
在终端进入项目根目录执行：
```bash
chmod +x scripts/setup_macos_launchd.sh
./scripts/setup_macos_launchd.sh
```
默认每天 **09:00** 自动运行，日志输出在 `monitor/state/macos_launchd.log`。

*(也可以改用 `crontab -e` 添加：`0 9 * * * cd /你的绝对路径/shanghai-2027-job-hub && /usr/bin/python3 monitor/monitor.py >> monitor/state/cron.log 2>&1`)*

---

## 五、以后更新了 Excel 怎么办？

直接运行：
```bash
python monitor/extract_from_excel.py "上海200家外企2027春招投递清单_杨开慧定制版-v6.xlsx"
```
脚本只会读取 **「已筛选」** 与 **「公司补充」** 两个工作表并自动刷新 `monitor/sites.json`。
