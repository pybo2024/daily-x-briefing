# US Market Pulse 自动发推系统交接文档

本文档记录 `pybo2024/daily-x-briefing` 中**美股盘前 / 开盘 / 盘中 / 收盘自动总结发推**与**临时纯文字发推**的完整架构、定时调度与运行偏好，便于在新会话或新项目中直接接手维护。

---

## 1. 核心偏好与约束
- **X 账号类型**：普通账号（非 Premium 蓝标），严格限制在 **280 加权字符**（约 140 汉字）以内；单条推文最多 **1 个 `$SYMBOL` Cashtag**（X API 限制）。
- **内容风格**：结构化为「**异动新闻原因 + `💡` 简短锐评**」配 `4:5 (1080×1350)` 暗黑交易终端风静态行情卡片 PNG（含四大指数日内分时 Sparkline 与个股动量条）。超长时按完整中文句号/分号边界截断，绝不出现半句话 `…`。
- **术语约束**：遇到美国购物节 `"Black Friday"` 时译为「黑五购物季」或「感恩节次日」，避免误译为「黑色星期五」。
- **跟踪标的**：
  - **开盘 / 盘中 / 收盘**：三大指数 + VIX（`^GSPC`, `^IXIC`, `^DJI`, `^VIX`）、**Mag 7**（`NVDA`, `AAPL`, `MSFT`, `AMZN`, `GOOGL`, `META`, `TSLA`）、**半导体**（`SOXX`, `AVGO`, `AMD`, `TSM`, `MU`, `ASML`, `INTC`）、**加密概念 & BTC**（`BTC-USD`, `MSTR`, `COIN`, `MARA`, `RIOT`, `HOOD`）。
  - **盘前速览（`premarket`）**：顶部切换为股指期货 + 原油（`ES=F`, `NQ=F`, `YM=F`, `CL=F`），个股优先读取 `preMarketPrice`，板块聚焦 **Mag 7 + AI 芯片 + AI 应用与基建龙头**（`PLTR`, `ORCL`, `ARM`, `SMCI`, `VRT`, `APP`）；兜底文案暂保留原样。
  - **后台 AI & 费城半导体异动扫描池（`AI_SCANNER_POOL`）**：并发扫描 AI 网安（`CRWD`, `FTNT`, `PANW`, `ZS`, `NET`）、AI 软件（`PLTR`, `APP`, `ORCL`, `NOW`, `SNOW`）、AI 基建电力（`ANET`, `VRT`, `VST`, `CEG`, `ARM`, `SMCI`）以及费城半导体指数（SOX）其余核心成分股（`QCOM`, `TXN`, `ADI`, `AMAT`, `LRCX`, `KLAC`, `MRVL`, `NXPI`, `ON`, `MCHP`, `MPWR`, `TER`, `SWKS`, `QRVO`, `GFS`, `STM`, `COHR`, `ENTG`, `ONTO`, `LSCC`, `RMBS`, `SNPS`, `CDNS`, `ALAB`, `CRDO`）；当个股涨跌幅 `|Δ| ≥ 3%` 时自动取 Top 6 抓新闻喂给 Gemini，并自动在 Mag 7 主矩阵上方展示单行 `// 异动扫描` 条（Top 4，无异动自动隐藏）。

---

## 2. 核心文件一览
| 文件 | 职责 |
| :--- | :--- |
| `fetch_market.py` | 美东交易日校验（`pandas-market-calendars` 自动跳过周末和美股休市日）、`yfinance` 实时/盘前行情与异动新闻抓取、Gemini 分时段总结与确定性兜底 |
| `render_market_card.py` + `templates/market_card.html` | Playwright 渲染 `1080×1350` 静态行情卡片 PNG |
| `market_post.py` | 端到端入口：拉行情 → 渲染卡片 → 句末安全截断拼装推文 → 调 `post_to_x.py` 发布 |
| `post_to_x.py` | 支持 `--video`（MP4）、`--image`（PNG/JPG）、`--text-only`（纯文字）三种 X 发帖模式 |
| `.github/workflows/market_pulse.yml` | 美股盘面自动发推工作流（仅 `workflow_dispatch`，由外部 Cron 精准触发） |
| `.github/workflows/quick_post.yml` | 临时突发消息纯文字发推工作流（`workflow_dispatch` 传入 `text`） |
| `.github/workflows/daily_briefing.yml` | 每日 AI 科技 & 美股财经 4:5 早报短视频工作流 |
| `render_schedule_card.py` + `us_schedule.py` | 每日美股宏观数据/财报日程（周一至周五）与下周前瞻（周日）1600×900 卡片生成、280 字符内推文起草及 Google Drive 上传（`美股发推/数据财报前瞻/YYYY年/M月/YYYY-MM-DD/`） |
| `.github/workflows/us_schedule.yml` | 美股数据财报前瞻工作流（`workflow_dispatch`，由 `cron-job.org` 定时触发，不自动发推） |

---

## 3. 定时调度配置（`cron-job.org`）
所有任务均通过 `POST` 调用 GitHub Actions `workflow_dispatch`（避免 GitHub 自带 `schedule` 延迟与夏令时偏移），美股盘面任务时区统一设为 **`America/New_York`**（夏令时/冬令时自动切换），早报与数据财报前瞻时区设为 **`Asia/Shanghai`**：

| 任务名称 | 调度时间 | 对应北京时间（冬令时） | 触发工作流 / 参数 |
| :--- | :--- | :--- | :--- |
| **US Market Pulse - Premarket** | 周一至周五 `08:30 ET` | `21:30` | `market_pulse.yml` (`session=premarket`) |
| **US Market Pulse - Open** | 周一至周五 `09:40 ET` | `22:40` | `market_pulse.yml` (`session=open`) |
| **US Market Pulse - Intraday** | 周一至周五 `13:00 ET` | 次日 `02:00` | `market_pulse.yml` (`session=intraday`)（已停用，工作流 --skip-intraday）|
| **US Market Pulse - Close** | 周一至周五 `16:10 ET` | 次日 `05:10` | `market_pulse.yml` (`session=close`) |
| **Daily X Briefing** | 每日 `07:17 CST` | `07:17` | `daily_briefing.yml` |
| **US Schedule & Earnings Preview** | 周日至周五 `08:00 CST` | `08:00` | `us_schedule.yml` (`mode=auto`：周一至周五当日日程、周日下周前瞻) |

---

## 4. 凭据与维护提醒
- **GitHub Repository Secrets**（均已配置）：`GEMINI_API_KEY`、`X_API_KEY`、`X_API_SECRET`、`X_ACCESS_TOKEN`、`X_ACCESS_TOKEN_SECRET`。
- **外部 Cron 使用的 GitHub PAT**：具备 `actions: write` 权限，有效期至 **2027-11-27**，到期前需在 `cron-job.org` 5 个任务的 Header 中更新。
- **分支保护**：仓库 `main` 分支开启了保护，后续改动需通过功能分支提交 PR 合并。
- **未来升级 X Premium（蓝标）**：若升级为蓝标账号并希望发长文，只需调大 `post_to_x.py` 中的 `X_MAX_WEIGHTED_CHARS` 并放宽 `fetch_market.py` 中 Prompt 的字数限制即可。
- **推文自动归档（Google Drive）**：每次在会话中发布推文后，自动按年/月/日归档至 Google Drive `美股发推/YYYY年/M月/YYYY-MM-DD/YYYY-MM-DD_walkthrough.md`（根目录 ID：`1WQJi_JuqApWBUFCL1Uy4X8S0nN9XT1V_`，已配置持久化技能 `x-tweet-archive`）。
