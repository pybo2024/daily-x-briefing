"""Generate daily US market schedule / Sunday next-week preview card & 280-char X draft.

Saves the 1600x900 PNG card and copy-ready Markdown draft locally (output/)
and uploads both to Google Drive under:
    美股发推/数据财报前瞻/YYYY-MM-DD/

Does NOT auto-publish to X — designed for manual copy-paste publishing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas_market_calendars as mcal

from fetch_news import GEMINI_MODELS, RETRYABLE_HTTP_CODES, RETRY_DELAYS, _strip_json_fences
from post_to_x import X_MAX_WEIGHTED_CHARS, get_x_credentials, x_weighted_length
from render_schedule_card import render_schedule_card

BJT_TZ = ZoneInfo("Asia/Shanghai")
ET_TZ = ZoneInfo("America/New_York")

DEFAULT_DRIVE_ROOT_ID = "1WQJi_JuqApWBUFCL1Uy4X8S0nN9XT1V_"
DRIVE_SUBFOLDER_NAME = "数据财报前瞻"

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# Use active Gemini models only (avoid deprecated 2.5 models that return 404).
SCHEDULE_GEMINI_MODELS: tuple[str, ...] = tuple(
    m for m in GEMINI_MODELS if not m.startswith("gemini-2.5-")
) or ("gemini-3.8-flash", "gemini-3.5-flash-lite")

FF_CALENDAR_URLS: tuple[str, ...] = (
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
)

NASDAQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def fetch_us_macro_calendar(start_day: date, end_day: date) -> list[dict[str, str]]:
    """Best-effort fetch of USD High/Medium macro events with exact Beijing Time."""
    seen: set[tuple[str, str]] = set()
    events: list[tuple[datetime, dict[str, str]]] = []
    for url in FF_CALENDAR_URLS:
        req = urllib.request.Request(url, headers={"User-Agent": NASDAQ_HEADERS["User-Agent"]})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                rows = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"[MacroCal] Fetch failed for {url}: {exc}")
            continue
        if not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            if r.get("country") != "USD" or r.get("impact") not in ("High", "Medium"):
                continue
            raw_dt = str(r.get("date") or "").strip()
            title = str(r.get("title") or "").strip()
            if not raw_dt or not title:
                continue
            try:
                ev_dt = datetime.fromisoformat(raw_dt)
            except ValueError:
                continue
            ev_et = ev_dt.astimezone(ET_TZ)
            if not (start_day <= ev_et.date() <= end_day):
                continue
            ev_bjt = ev_dt.astimezone(BJT_TZ)
            key = (ev_bjt.isoformat(), title)
            if key in seen:
                continue
            seen.add(key)
            events.append(
                (
                    ev_bjt,
                    {
                        "bjt_date": ev_bjt.date().isoformat(),
                        "bjt_weekday": WEEKDAY_CN[ev_bjt.weekday()],
                        "bjt_time": ev_bjt.strftime("%H:%M"),
                        "impact": str(r.get("impact") or ""),
                        "title": title,
                        "forecast": str(r.get("forecast") or "").strip(),
                        "previous": str(r.get("previous") or "").strip(),
                    },
                )
            )
    events.sort(key=lambda pair: pair[0])
    out = [item for _, item in events]
    print(f"[MacroCal] Fetched {len(out)} USD High/Medium events ({start_day} .. {end_day})")
    return out


def _parse_market_cap(raw: str) -> float:
    """Convert Nasdaq market cap string like '$1,234,567,890' to float."""
    cleaned = re.sub(r"[^0-9.]", "", str(raw or ""))
    try:
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0


def fetch_nasdaq_earnings(target_day: date, limit: int = 12) -> list[dict[str, str]]:
    """Best-effort fetch of top US earnings for a given date from Nasdaq public calendar."""
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={target_day.isoformat()}"
    req = urllib.request.Request(url, headers=NASDAQ_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[Nasdaq] Earnings fetch failed for {target_day}: {exc}")
        return []

    rows = ((payload.get("data") or {}).get("rows")) or []
    if not isinstance(rows, list):
        return []

    parsed: list[tuple[float, dict[str, str]]] = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("symbol"):
            continue
        cap = _parse_market_cap(r.get("marketCap", ""))
        parsed.append(
            (
                cap,
                {
                    "date": target_day.isoformat(),
                    "symbol": str(r.get("symbol", "")).strip(),
                    "name": str(r.get("name", "")).strip(),
                    "time": str(r.get("time", "")).strip(),
                    "market_cap": str(r.get("marketCap", "")).strip(),
                    "eps_forecast": str(r.get("epsForecast", "")).strip(),
                },
            )
        )
    parsed.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in parsed[:limit]]


def get_nyse_trading_days(start_day: date, end_day: date) -> set[date]:
    """Return set of NYSE trading dates between start_day and end_day inclusive."""
    nyse = mcal.get_calendar("NYSE")
    sched = nyse.schedule(start_date=start_day.isoformat(), end_date=end_day.isoformat())
    return {ts.date() for ts in sched.index}


def get_us_dst_info(target_day: date) -> dict[str, str]:
    """Return US Eastern time DST status and corresponding Beijing open/close times."""
    noon_et = datetime(target_day.year, target_day.month, target_day.day, 12, 0, tzinfo=ET_TZ)
    offset_hours = int((noon_et.utcoffset() or timedelta(hours=-5)).total_seconds() // 3600)
    if offset_hours == -4:
        return {
            "tz_name": "美东夏令时 (EDT, UTC-4)",
            "diff_hours": "12",
            "open_bjt": "21:30",
            "close_bjt": "04:00",
        }
    return {
        "tz_name": "美东冬令时 (EST, UTC-5)",
        "diff_hours": "13",
        "open_bjt": "22:30",
        "close_bjt": "05:00",
    }


def resolve_watermark_handle(explicit: str = "") -> str:
    """Resolve X @handle watermark from CLI/env or X API get_me()."""
    raw = (explicit or os.environ.get("WATERMARK_HANDLE") or "").strip()
    if raw:
        return raw if raw.startswith("@") else f"@{raw}"

    creds, _missing = get_x_credentials()
    if not creds:
        return ""
    try:
        import tweepy

        client = tweepy.Client(
            consumer_key=creds["api_key"],
            consumer_secret=creds["api_secret"],
            access_token=creds["access_token"],
            access_token_secret=creds["access_token_secret"],
        )
        me = client.get_me()
        username = getattr(getattr(me, "data", None), "username", None)
        if username:
            handle = f"@{username.lstrip('@')}"
            print(f"[Watermark] Auto-detected X handle: {handle}")
            return handle
    except Exception as exc:
        print(f"[Watermark] Could not auto-detect X handle via get_me(): {exc}")
    return ""


def _call_gemini(prompt: str, api_key: str, *, use_search: bool = True) -> dict[str, Any] | None:
    """Call Gemini REST API (with Google Search grounding by default) and parse JSON."""
    base_payload: dict[str, Any] = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.25},
    }
    if use_search:
        base_payload["tools"] = [{"google_search": {}}]
    else:
        base_payload["generationConfig"]["responseMimeType"] = "application/json"

    body_bytes = json.dumps(base_payload).encode("utf-8")

    for model in SCHEDULE_GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        max_attempts = 1 + len(RETRY_DELAYS)
        for attempt in range(1, max_attempts + 1):
            req = urllib.request.Request(
                url,
                data=body_bytes,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    resp_json = json.loads(resp.read().decode("utf-8"))
                parts = resp_json["candidates"][0]["content"]["parts"]
                raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                cleaned = _strip_json_fences(raw_text)
                # Extract first JSON object if grounded response includes leading prose
                start = cleaned.find("{")
                end = cleaned.rfind("}")
                if start != -1 and end != -1 and end > start:
                    cleaned = cleaned[start : end + 1]
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict) and parsed.get("items") and parsed.get("tweet_text"):
                    print(f"[Schedule] Gemini ({model}, search={use_search}) succeeded.")
                    return parsed
                break
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="ignore")[:300]
                print(f"[Gemini:{model}] Attempt {attempt}/{max_attempts} HTTP {exc.code}: {err_body}")
                if exc.code in RETRYABLE_HTTP_CODES and attempt < max_attempts:
                    time.sleep(RETRY_DELAYS[attempt - 1])
                    continue
                break
            except Exception as exc:
                print(f"[Gemini:{model}] Attempt {attempt}/{max_attempts} Error: {exc}")
                if attempt < max_attempts:
                    time.sleep(RETRY_DELAYS[attempt - 1])
                    continue
                break
    return None


def _tighten_tweet_with_gemini(tweet: str, api_key: str) -> str | None:
    """Ask Gemini once to compress an over-length tweet strictly under 265 weighted chars."""
    prompt = f"""把下面这条中文美股日程推文压缩到 **严格不超过 260 加权字符**（中文算 2，英文数字算 1），保留核心时间点、最重要的 1-2 个事件和最锐利的判断。

硬性要求：
- 全角中文标点，不要出现英文逗号/分号/冒号紧贴中文
- 最多保留 1 个 `$SYMBOL`（其余股票代码不带 `$`）
- 禁止 `#Hashtag`、禁止以 `@` 开头、禁止"你怎么看？"等互动话术
- 只输出压缩后的纯文本，不要任何解释或代码块

原推文：
{tweet}
"""
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
    ).encode("utf-8")
    for model in SCHEDULE_GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = _strip_json_fences(text).strip()
            if text:
                return text
        except Exception:
            continue
    return None


def sanitize_tweet(text: str, api_key: str = "") -> str:
    """Enforce X account copy rules: <=280 weighted chars, full-width CJK punct, <=1 cashtag, 0 hashtags."""
    s = text.strip().replace("\r\n", "\n")
    # Remove any hashtags
    s = re.sub(r"(?<!\S)#[^\s#]+", "", s).strip()
    # Never start with '@'
    if s.startswith("@"):
        s = "看 " + s
    # Keep at most 1 $SYMBOL cashtag
    seen_cashtag = False

    def _dedup_cashtag(match: re.Match[str]) -> str:
        nonlocal seen_cashtag
        if not seen_cashtag:
            seen_cashtag = True
            return match.group(0)
        return match.group(1)

    s = re.sub(r"\$([A-Z]{1,6})\b", _dedup_cashtag, s)

    # Fix accidental ASCII punctuation adjacent to CJK characters
    punct_map = {",": "，", ";": "；", ":": "：", "?": "？", "!": "！"}
    for asc, full in punct_map.items():
        s = re.sub(rf"([\u4e00-\u9fff]){re.escape(asc)}", rf"\1{full}", s)
        s = re.sub(rf"{re.escape(asc)}([\u4e00-\u9fff])", rf"{full}\1", s)

    # Clean repeated spaces/blank lines
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()

    if x_weighted_length(s) > X_MAX_WEIGHTED_CHARS and api_key:
        tighter = _tighten_tweet_with_gemini(s, api_key)
        if tighter and x_weighted_length(tighter) <= X_MAX_WEIGHTED_CHARS:
            return sanitize_tweet(tighter, api_key="")

    # Deterministic sentence-boundary trim if still > 280
    if x_weighted_length(s) > X_MAX_WEIGHTED_CHARS:
        lines = s.splitlines()
        while lines and x_weighted_length("\n".join(lines)) > X_MAX_WEIGHTED_CHARS:
            lines.pop()
        if lines and x_weighted_length("\n".join(lines)) >= 80:
            s = "\n".join(lines).rstrip("，、；：")
            if s and s[-1] not in "。！？":
                s += "。"
        else:
            out: list[str] = []
            used = 0
            for ch in s:
                w = 1 if ord(ch) <= 0x10FF else 2
                if used + w > X_MAX_WEIGHTED_CHARS - 2:
                    break
                out.append(ch)
                used += w
            s = "".join(out).rstrip("，、；： ")
            for sep in ("。", "！", "？", "；"):
                idx = s.rfind(sep)
                if idx >= len(s) // 2:
                    s = s[: idx + 1]
                    break
    return s


def build_daily_prompt(
    target_day: date,
    earnings_ctx: list[dict[str, str]],
    macro_ctx: list[dict[str, str]] | None = None,
) -> str:
    next_day = target_day + timedelta(days=1)
    wd_today = WEEKDAY_CN[target_day.weekday()]
    wd_next = WEEKDAY_CN[next_day.weekday()]
    dst = get_us_dst_info(target_day)
    macro_json = json.dumps(macro_ctx or [], ensure_ascii=False, indent=2)
    earnings_json = json.dumps(earnings_ctx, ensure_ascii=False, indent=2) if earnings_ctx else "[]"

    return f"""你是一位美股交易员和财经编辑。请使用 Google Search 联网核实 **{target_day.isoformat()}（{wd_today}，美东当日交易日）** 对应的美股宏观经济数据、美联储官员讲话/议息、重点美股财报与电话会、以及重大监管/公司事件。

当前时间换算基准：
- 北京时间今晚：{target_day.year}年{target_day.month}月{target_day.day}日（{wd_today}）
- 北京时间明早：{next_day.year}年{next_day.month}月{next_day.day}日（{wd_next}）
- 当前美国时区：{dst['tz_name']}，比北京时间慢 {dst['diff_hours']} 小时（美股开盘为北京时间 {dst['open_bjt']}，收盘为次日 {dst['close_bjt']}）。

美国重磅宏观经济日历（已换算为精确北京时间，凡 High 级事件如 FOMC 议息/点阵图/CPI/PPI/非农/PCE/GDP 必须优先纳入，绝不可遗漏）：
{macro_json}

Nasdaq 财报日历参考（美东 {target_day.isoformat()}，按市值排序，仅供参考并请联网核实具体盘前/盘后时间及重要程度）：
{earnings_json}

请严格返回 **一个合法 JSON 对象**（用 ```json ... ``` 包裹），字段如下：
{{
  "badge": "今晚美股日程 · 北京时间",
  "date_range": "{target_day.year} 年 {target_day.month} 月 {target_day.day} 日晚 — {next_day.month} 月 {next_day.day} 日早",
  "headline": "12-20字主标题，用 ==关键时间或关键词== 标出1处金色高亮，例如：今晚没大数据，明早 ==06:00== 先看新思科技",
  "subtitle": "一句话副标题（15-30字），补充第二重要看点或背景",
  "items": [
    {{
      "day": "{wd_today} {target_day.month}月{target_day.day}日 或 {wd_next} {next_day.month}月{next_day.day}日",
      "time": "精确北京时间，如 21:30 / {dst['open_bjt']} 开盘 / 03:00 / 06:00 电话会",
      "title": "事件或财报标题（含股票代码如 NVDA、SNPS，卡片里最多1个带$符号）",
      "desc": "1行简短背景说明（12-26字，干货直白）",
      "takeaway_label": "核心看点",
      "takeaway": "3-8字极简看点，如 AI芯片设计热不热 / 通胀有没有反弹 / 影响不大",
      "highlight": false
    }}
  ],
  "sources": "来源：美联储、公司财报日程、美国劳工统计局（按实际引用的机构填写）",
  "tweet_text": "配套 X 推文正文，严格 <= 265 加权字符（中文算2，英文数字算1，约125个汉字以内）"
}}

严格要求：
1. `items` 精选 **3 到 5 条**，严格按北京时间先后排序，且 **有且仅有 1 条** `"highlight": true`（全天最值得盯的重点）。
2. 所有时间必须是核实后的准确**北京时间**，不可编造未公布的财报或数据。
3. `tweet_text` 写作规范（非常重要）：
   - 必须控制在 **265 加权字符以内**（绝对不能超过 280），短小精悍、一眼看懂；
   - 第一人称真实交易员口吻，自然克制，禁止 AI 套话（禁用"底层逻辑"、"堪称"、"太炸裂"、"值得盯紧"、"不仅……更……"）；
   - 开头 1 句定调 + 极简列出 2-4 个关键北京时间节点 + 1-2 句点出最值得盯的核心逻辑；
   - 全角中文标点（`，。！？：；`），每行末尾必须有中文标点；
   - 最多 **1 个** `$SYMBOL`（给最核心的那只股票，其他股票只写代码不加 `$`）；
   - **0 个 `#Hashtag`**，禁止以 `@` 开头，禁止"你怎么看？"等互动诱饵结尾。
"""


def build_weekly_prompt(
    sunday_bjt: date,
    trading_days: set[date],
    earnings_ctx: list[dict[str, str]],
    macro_ctx: list[dict[str, str]] | None = None,
) -> str:
    mon = sunday_bjt + timedelta(days=1)
    fri = sunday_bjt + timedelta(days=5)
    dst = get_us_dst_info(mon)
    closed_days = [
        f"{(mon + timedelta(days=i)).isoformat()}({WEEKDAY_CN[i]})"
        for i in range(5)
        if (mon + timedelta(days=i)) not in trading_days
    ]
    holiday_note = f"下周美股休市日：{', '.join(closed_days)}" if closed_days else "下周美股周一至周五正常交易，无休市日。"
    macro_json = json.dumps(macro_ctx or [], ensure_ascii=False, indent=2)
    earnings_json = json.dumps(earnings_ctx, ensure_ascii=False, indent=2) if earnings_ctx else "[]"

    return f"""你是一位美股交易员和财经编辑。今天是周日（北京时间 {sunday_bjt.isoformat()}），请使用 Google Search 联网核实 **下周（美东 {mon.isoformat()} 周一 至 {fri.isoformat()} 周五）** 最影响美股大盘与科技/AI板块的重磅宏观数据（CPI/PPI/PCE/非农/零售/GDP/美联储议息或官员讲话）与重点美股财报。

时间换算基准：
- 下周区间：{mon.year}年{mon.month}月{mon.day}日 — {fri.month}月{fri.day}日
- 当前美国时区：{dst['tz_name']}，比北京时间慢 {dst['diff_hours']} 小时（盘后财报对应北京时间次日清晨）。
- {holiday_note}

下周美国重磅宏观经济日历（已换算为精确北京时间，凡 High 级事件必须优先纳入）：
{macro_json}

Nasdaq 下周重点财报参考（按市值筛选，请联网核实具体日期与盘前/盘后）：
{earnings_json}

请严格返回 **一个合法 JSON 对象**（用 ```json ... ``` 包裹），字段如下：
{{
  "badge": "下周美股前瞻 · 北京时间",
  "date_range": "{mon.year} 年 {mon.month} 月 {mon.day} 日 — {fri.month} 月 {fri.day} 日",
  "headline": "12-20字主标题，用 ==关键日期或关键词== 标出1处橙色高亮，例如：下周主线看 ==周三 CPI== 与芯片财报",
  "subtitle": "一句话副标题（15-30字），点出下周整体节奏或风险点",
  "items": [
    {{
      "day": "周一 12月14日（精确到北京时间星期和日期）",
      "time": "北京时间，如 21:30 / 05:00 盘后 / 全天",
      "title": "宏观数据或重点财报标题",
      "desc": "1行简短背景说明（12-26字）",
      "takeaway_label": "核心看点",
      "takeaway": "3-8字极简看点",
      "highlight": false
    }}
  ],
  "sources": "来源：公司财报日程、美联储、美国劳工统计局（按实际引用填写）",
  "tweet_text": "配套 X 推文正文，严格 <= 265 加权字符（中文算2，英文数字算1）"
}}

严格要求：
1. `items` 精选下周最重磅的 **4 到 5 条**，按北京时间先后排序，**有且仅有 1 条** `"highlight": true`。
2. 所有时间必须换算为准确的**北京时间**，不可编造未安排的数据或财报。
3. `tweet_text` 必须严格控制在 **265 加权字符以内**，真实交易员口吻、全角中文标点、最多 1 个 `$SYMBOL`、0 个 `#Hashtag`、不以 `@` 开头、无互动诱饵结尾。
"""


# --- Google Drive upload helpers (reusing OAuth refresh token pattern) ---


def refresh_drive_access_token() -> str:
    data = urllib.parse.urlencode(
        {
            "client_id": os.environ["GDRIVE_CLIENT_ID"],
            "client_secret": os.environ["GDRIVE_CLIENT_SECRET"],
            "refresh_token": os.environ["GDRIVE_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]


def drive_ensure_folder(access_token: str, parent_id: str, name: str) -> str:
    q = urllib.parse.quote(
        f"'{parent_id}' in parents and name = '{name}' and "
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files?q={q}&fields=files(id,name)",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        files = json.loads(resp.read().decode("utf-8")).get("files", [])
    if files:
        return files[0]["id"]

    meta = json.dumps(
        {
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        }
    ).encode("utf-8")
    req2 = urllib.request.Request(
        "https://www.googleapis.com/drive/v3/files?fields=id",
        data=meta,
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req2, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["id"]


def drive_upload_or_update(
    access_token: str, folder_id: str, file_path: Path, mime_type: str
) -> tuple[str, str]:
    """Upload or update file_path in folder_id. Returns (status_str, file_id)."""
    fname = file_path.name
    content = file_path.read_bytes()
    q = urllib.parse.quote(f"'{folder_id}' in parents and name = '{fname}' and trashed = false")
    req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files?q={q}&fields=files(id,name)",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        files = json.loads(resp.read().decode("utf-8")).get("files", [])

    if files:
        fid = files[0]["id"]
        upd = urllib.request.Request(
            f"https://www.googleapis.com/upload/drive/v3/files/{fid}?uploadType=media",
            data=content,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": mime_type},
            method="PATCH",
        )
        with urllib.request.urlopen(upd, timeout=30) as resp:
            resp.read()
        return f"updated:{fid}", fid

    boundary = "----USScheduleUploadBoundary"
    meta = json.dumps({"name": fname, "parents": [folder_id]}).encode("utf-8")
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
        + meta
        + f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode("utf-8")
        + content
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    cre = urllib.request.Request(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id",
        data=body,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": f"multipart/related; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(cre, timeout=30) as resp:
        fid = json.loads(resp.read().decode("utf-8"))["id"]
    return f"created:{fid}", fid


def build_draft_markdown(
    target_day: date,
    mode: str,
    spec: dict[str, Any],
    tweet_text: str,
    png_name: str,
    png_drive_url: str | None = None,
) -> str:
    wlen = x_weighted_length(tweet_text)
    cashtags = re.findall(r"\$[A-Z]{1,6}\b", tweet_text)
    mode_label = "下周美股前瞻" if mode == "weekly" else "今晚美股日程"
    lines = [
        f"# {mode_label}（{target_day.isoformat()} · 北京时间）",
        "",
        f"- **模式**：`{mode}`",
        f"- **加权字数**：`{wlen}/280`",
        f"- **Cashtag**：{', '.join(cashtags) if cashtags else '无'}（上限 1 个）",
        f"- **配图文件**：`{png_name}`" + (f"（[Google Drive 查看/下载]({png_drive_url})）" if png_drive_url else ""),
        "",
        "## 可直接复制发推文案",
        "",
        "```text",
        tweet_text,
        "```",
        "",
        "## 日程明细",
        "",
        f"**主标题**：{spec.get('headline', '').replace('==', '')}  ",
        f"**副标题**：{spec.get('subtitle', '')}",
        "",
        "| 日期 | 北京时间 | 事件 / 财报 | 简介 | 核心看点 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for it in spec.get("items") or []:
        mark = "⭐ " if it.get("highlight") else ""
        lines.append(
            f"| {it.get('day', '')} | {it.get('time', '')} | "
            f"{mark}{it.get('title', '')} | {it.get('desc', '')} | {it.get('takeaway', '')} |"
        )
    lines.extend(["", f"_{spec.get('sources', '')}_", ""])
    return "\n".join(lines)


def write_github_summary(md_text: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    try:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(md_text + "\n")
    except OSError as exc:
        print(f"[Summary] Failed to write GITHUB_STEP_SUMMARY: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate US market schedule card & X draft.")
    ap.add_argument("--mode", choices=["auto", "daily", "weekly"], default="auto")
    ap.add_argument("--date", default="", help="Beijing date YYYY-MM-DD (defaults to today BJT)")
    ap.add_argument("--watermark", default="", help="X @handle watermark (auto-detected if empty)")
    ap.add_argument("--no-drive", action="store_true", help="Skip uploading to Google Drive")
    ap.add_argument("--output-dir", default="output", help="Local output directory")
    args = ap.parse_args()

    target_day = (
        date.fromisoformat(args.date.strip())
        if args.date.strip()
        else datetime.now(BJT_TZ).date()
    )

    mode = args.mode
    if mode == "auto":
        wd = target_day.weekday()
        if wd == 5:
            print(f"[Schedule] {target_day} is Saturday (BJT); skipping auto run.")
            return 0
        mode = "weekly" if wd == 6 else "daily"

    if mode == "daily":
        trading_days = get_nyse_trading_days(target_day, target_day)
        if target_day not in trading_days:
            print(f"[Schedule] NYSE is closed on {target_day}; skipping daily schedule.")
            return 0
        macro_ctx = fetch_us_macro_calendar(target_day, target_day)
        earnings_ctx = fetch_nasdaq_earnings(target_day, limit=12)
        prompt = build_daily_prompt(target_day, earnings_ctx, macro_ctx)
        slug = "us_schedule"
    else:
        mon = target_day + timedelta(days=1)
        fri = target_day + timedelta(days=5)
        trading_days = get_nyse_trading_days(mon, fri)
        macro_ctx = fetch_us_macro_calendar(mon, fri)
        earnings_ctx = []
        for i in range(5):
            d = mon + timedelta(days=i)
            if d in trading_days:
                earnings_ctx.extend(fetch_nasdaq_earnings(d, limit=6))
        prompt = build_weekly_prompt(target_day, trading_days, earnings_ctx, macro_ctx)
        slug = "next_week_preview"

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")

    spec = _call_gemini(prompt, api_key, use_search=True)
    if spec is None:
        print("[Schedule] Grounded search call failed; retrying without search tool...")
        spec = _call_gemini(prompt, api_key, use_search=False)
    if spec is None:
        raise RuntimeError("Failed to generate schedule content from Gemini.")

    watermark = resolve_watermark_handle(args.watermark)
    spec["footer_handle"] = watermark
    spec.setdefault("footer_tip", "建议收藏定闹钟")

    tweet_text = sanitize_tweet(str(spec.get("tweet_text", "")), api_key=api_key)
    print(f"[Schedule] Final tweet ({x_weighted_length(tweet_text)}/280):\n{tweet_text}\n")

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / f"{target_day.isoformat()}_{slug}.png"
    md_path = out_dir / f"{target_day.isoformat()}_{slug}.md"

    render_schedule_card(spec, png_path)
    print(f"[Schedule] Rendered PNG: {png_path}")

    png_drive_url: str | None = None
    drive_ok = not args.no_drive and all(
        os.environ.get(k) for k in ("GDRIVE_CLIENT_ID", "GDRIVE_CLIENT_SECRET", "GDRIVE_REFRESH_TOKEN")
    )

    if drive_ok:
        access_token = refresh_drive_access_token()
        root_id = os.environ.get("GDRIVE_ROOT_FOLDER_ID", DEFAULT_DRIVE_ROOT_ID).strip() or DEFAULT_DRIVE_ROOT_ID
        year_folder_name = f"{target_day.year}年"
        month_folder_name = f"{target_day.month}月"
        date_folder_name = target_day.isoformat()
        category_id = drive_ensure_folder(access_token, root_id, DRIVE_SUBFOLDER_NAME)
        year_folder_id = drive_ensure_folder(access_token, category_id, year_folder_name)
        month_folder_id = drive_ensure_folder(access_token, year_folder_id, month_folder_name)
        date_folder_id = drive_ensure_folder(access_token, month_folder_id, date_folder_name)

        png_status, png_fid = drive_upload_or_update(access_token, date_folder_id, png_path, "image/png")
        png_drive_url = f"https://drive.google.com/file/d/{png_fid}/view"
        drive_rel = f"美股发推/{DRIVE_SUBFOLDER_NAME}/{year_folder_name}/{month_folder_name}/{date_folder_name}"
        print(f"[Drive] PNG uploaded -> {drive_rel}/{png_path.name} ({png_status})")

        md_text = build_draft_markdown(target_day, mode, spec, tweet_text, png_path.name, png_drive_url)
        md_path.write_text(md_text, encoding="utf-8")
        md_status, _md_fid = drive_upload_or_update(
            access_token, date_folder_id, md_path, "text/markdown; charset=utf-8"
        )
        print(f"[Drive] Markdown uploaded -> {drive_rel}/{md_path.name} ({md_status})")
    else:
        md_text = build_draft_markdown(target_day, mode, spec, tweet_text, png_path.name, None)
        md_path.write_text(md_text, encoding="utf-8")
        print(f"[Schedule] Saved local Markdown: {md_path} (Drive upload skipped)")

    write_github_summary(md_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
