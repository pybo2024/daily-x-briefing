"""Auto-generate a fresh ~2-minute weekly briefing JSON (US stocks + AI + Crypto).

Priority:
1. If an explicit curated script for today already exists (weekly/data/YYYY-MM-DD_weekly.json),
   reuse it unless --force is specified.
2. Otherwise aggregate:
   - Optional local Drive weekly digest (if --drive-dir is provided)
   - Past 7 days RSS headlines across US Stocks/Macro, AI/Tech, and Crypto
   - Live weekly market snapshot & sparklines via fetch_weekly_market.py
   and synthesize a crisp 500-600 Chinese-char script via Gemini API (GEMINI_API_KEY).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import feedparser

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from weekly.collect_drive import collect_weekly_drive
from weekly.fetch_weekly_market import fetch_weekly_snapshot

SHANGHAI_TZ = timezone(timedelta(hours=8))

RSS_FEEDS: list[tuple[str, str]] = [
    ("us_stock", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("us_stock", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("ai", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("ai", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("crypto", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("crypto", "https://cointelegraph.com/rss"),
]


def fetch_weekly_headlines(limit_per_cat: int = 10) -> dict[str, list[dict[str, str]]]:
    """Fetch recent headlines grouped by category."""
    grouped: dict[str, list[dict[str, str]]] = {"us_stock": [], "ai": [], "crypto": []}
    for cat, url in RSS_FEEDS:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:8]:
                title = (entry.get("title") or "").strip()
                summary = re.sub(r"<[^>]+>", "", (entry.get("summary") or "")).strip()[:220]
                if title and len(grouped[cat]) < limit_per_cat:
                    grouped[cat].append({"title": title, "summary": summary})
        except Exception as exc:
            print(f"[RSS] Skipped {url}: {exc}")
    return grouped


def _call_gemini_json(prompt: str, api_key: str) -> dict[str, Any]:
    """Call Gemini REST API with JSON response mode (no extra SDK dependency)."""
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    text = raw["candidates"][0]["content"]["parts"][0]["text"]
    # Strip markdown code fence if returned despite responseMimeType
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(text)


def build_prompt(
    *,
    week_label: str,
    date_range: str,
    market: list[dict[str, Any]],
    headlines: dict[str, list[dict[str, str]]],
    drive_entries: list[dict[str, Any]],
) -> str:
    return f"""你是面向 X (Twitter) 的专业美股财经、AI 与加密货币短视频编导。
请基于以下本周真实行情与资讯，提炼一份严格控制在 **2 分钟口播时长（总口播约 520–620 中文字）** 的周报 JSON 脚本。

【时间范围】{date_range}（标签：{week_label}）

【本周核心行情】
{json.dumps(market, ensure_ascii=False, indent=2)}

【本周精选推文素材（如有，优先保留其中核心观点）】
{json.dumps(drive_entries[:12], ensure_ascii=False, indent=2)}

【本周三板块 RSS 头条】
{json.dumps(headlines, ensure_ascii=False, indent=2)}

【严格输出要求】
1. 必须输出合法 JSON，顶层字段：
   - week_label: "{week_label}"
   - date_range: "{date_range}"
   - title: "美股 · AI · 加密 一周复盘"
   - subtitle: 15字以内的本周主题副标题
   - intro_narration: 55-75字开场白（概括本周大盘、AI、加密温度）
   - items: 严格 5 条（2条 us_stock + 2条 ai + 1条 crypto），每条包含：
     - category: "us_stock" | "ai" | "crypto"
     - tag: 8字以内小标签（如 "美股节奏 · 机构风向"）
     - title: 16字以内有力主标题
     - subtitle: 28字以内一句话核心解读
     - metric_value: 醒目短数字（如 "+3.8%"、"$32B"、"8,700"）
     - metric_label: 6字以内指标名
     - metric_is_up: true 或 false
     - highlights: 2-4个在 narration 中原样出现的关键词短语（用于字幕高亮）
     - source: 简短信源说明
     - narration: 85-105字口播稿，有锐度、有因果、不说空话
     - shots: 1个对象数组：[{{"company": "精准英文Wikipedia词条名（如 Nvidia, Micron Technology, SpaceX, Tesla, Apple Inc., Bitcoin, New York Stock Exchange）", "query": "英文图片搜索词", "layout": "auto", "object_position": "center 22%", "caption_badge": "10字以内角标"}}]
       注意：company 必须是无歧义的英文公司/人物/机构全名（例如用 "Micron Technology" 而非 "Micron"，用 "Apple Inc." 而非 "Apple"），方便精准抓取该公司自身实图！
   - next_week_watchlist: 3条下周重点关注（每条含 day, title, category）
   - outro_narration: 45-60字结尾口播
   - outro_cta: "关注我 · 每周 2 分钟看懂美股、AI 与加密"
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-generate weekly 2-min video script JSON")
    parser.add_argument("--out", type=Path, default=None, help="Output script JSON path")
    parser.add_argument("--drive-dir", type=Path, default=None, help="Optional local Drive 美股发推/ mirror")
    parser.add_argument("--force", action="store_true", help="Overwrite even if today's script already exists")
    args = parser.parse_args()

    now = datetime.now(SHANGHAI_TZ)
    today_str = now.strftime("%Y-%m-%d")
    start_day = (now - timedelta(days=6)).strftime("%Y.%m.%d")
    end_day = now.strftime("%m.%d")
    week_num = now.isocalendar().week
    week_label = f"WEEKLY BRIEF · W{week_num:02d}"
    date_range = f"{start_day} – {end_day}"

    out_path = args.out or (REPO_ROOT / "weekly" / "data" / f"{today_str}_weekly.json")
    if out_path.exists() and not args.force:
        print(f"[SCRIPT] Using existing curated weekly script: {out_path}")
        return

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        # Fallback to latest existing weekly script if GEMINI_API_KEY is not configured
        existing = sorted((REPO_ROOT / "weekly" / "data").glob("*_weekly.json"))
        if existing:
            print(f"[SCRIPT] GEMINI_API_KEY missing; falling back to latest script {existing[-1]}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(existing[-1].read_text(encoding="utf-8"), encoding="utf-8")
            return
        raise RuntimeError("GEMINI_API_KEY is required to auto-generate a new weekly script")

    print(f"[SCRIPT] Generating weekly script for {date_range} ({week_label})...")
    market = fetch_weekly_snapshot()
    headlines = fetch_weekly_headlines()
    drive_entries: list[dict[str, Any]] = []
    if args.drive_dir and args.drive_dir.exists():
        digest = collect_weekly_drive(args.drive_dir, max_days=7)
        drive_entries = digest.get("entries") or []

    prompt = build_prompt(
        week_label=week_label,
        date_range=date_range,
        market=market,
        headlines=headlines,
        drive_entries=drive_entries,
    )
    script = _call_gemini_json(prompt, api_key)
    if market:
        script["weekly_market_snapshot"] = market

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[SCRIPT] Saved fresh weekly script -> {out_path} ({len(script.get('items', []))} items)")


if __name__ == "__main__":
    main()
