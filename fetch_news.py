"""Fetch daily AI/Tech and US Stock/Finance headlines and summarize with Gemini."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import feedparser

RSS_SOURCES = [
    ("AI 科技", "Hacker News", "https://hnrss.org/frontpage?count=12"),
    ("AI 科技", "TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("美股财经", "Yahoo Finance", "https://finance.yahoo.com/news/rssindex"),
    (
        "美股财经",
        "CNBC Top News",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
    ),
]

GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]

RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 15)


def _clean_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def fetch_rss_items(limit_per_feed: int = 5) -> list[dict[str, str]]:
    """Collect recent headlines across AI/Tech and Finance RSS feeds."""
    collected: list[dict[str, str]] = []
    for category, source_name, url in RSS_SOURCES:
        try:
            parsed = feedparser.parse(url)
            for entry in parsed.entries[:limit_per_feed]:
                title = _clean_text(getattr(entry, "title", ""))
                summary = _clean_text(getattr(entry, "summary", ""))
                published = _clean_text(
                    getattr(entry, "published", "") or getattr(entry, "updated", "")
                )
                if title:
                    collected.append(
                        {
                            "category": category,
                            "source": source_name,
                            "title": title,
                            "summary": summary[:600],
                            "published": published,
                            "link": getattr(entry, "link", ""),
                        }
                    )
        except Exception as exc:
            print(f"[RSS] Failed {source_name}: {exc}")
    return collected


def _strip_json_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    return text.strip()


def _summarize_with_gemini(
    rss_items: list[dict[str, str]], today_str: str, api_key: str
) -> dict[str, Any] | None:
    """Call Gemini REST API to curate 5 structured Chinese briefing items."""
    headlines_text = "\n".join(
        f"- [{it['category']} | {it['source']}"
        + (f" | {it['published']}" if it.get("published") else "")
        + f"] {it['title']} — {it['summary']}"
        for it in rss_items
    )

    prompt = f"""你是一位严谨专业的美股财经与 AI 科技早报主编。今天是 {today_str}。
请严格根据以下最新抓取的原始资讯，精选并编译成一份适合 4:5 竖屏短视频的中文早报 JSON（严格输出合法 JSON，不要 markdown 代码块）。

核心红线（事实准确性与数量级校验，违反将导致严重事故）：
A. **严禁脑补或使用过时训练记忆**：所有新闻的事实、数字、公司状态（是否已上市、当前市值/估值、融资轮次、营收规模、股价）必须 100% 来源于下方「原始资讯」。原始资讯中没有明确给出的估值、市值、融资金额或百分比，**严禁凭借训练记忆自行补全或猜测**（例如绝不能凭旧年份记忆把已上市或万亿市值公司写成“估值刚破百亿”）。
B. **严禁混淆财经口径**：必须严格区分 **估值/市值（Valuation / Market Cap）**、**营收/年化营收（Revenue / ARR / Run Rate）**、**融资/IPO 募资额（Funding / IPO Proceeds）**、**资本开支/算力承诺（CapEx / Commitments）** 与 **单月/单季增量**，绝不可将营收、募资或投资额错写成「估值」或「市值」。
C. **严格核对中英文金额数量级换算**：
   - `1 million` = `100 万`；`10 million` = `1000 万`；`100 million` = `1 亿`
   - `1 billion` = `10 亿`；`10 billion` = `100 亿（百亿）`；`100 billion` = `1000 亿（千亿）`
   - `1 trillion` = `1 万亿`（例如 `$1.5T` = `1.5 万亿美元`，绝不可错写为百亿或千亿）
   - 在标题、`metric_value` 与正文中使用金额前，先核对英文原单位（M / B / T）再换算，并写清口径。
D. **信息不完整则不硬写数字**：如果某条原始资讯摘要过短、数字口径模糊或缺少上下文，请只转述原文明确给出的事实，或改选另一条信息完整的原始资讯，不要强行凑数字或拔高标题。
E. **术语规范**：遇到美国购物节 `"Black Friday"` 时译为「黑五购物季」或「感恩节次日」，不要直译为「黑色星期五」。
F. **标点与自然断句规范**：`title`、`summary`、`hero_card`、`detail_cards` 凡包含两个分句、因果、转折或并列层次，**必须使用中文逗号「，」或冒号「：」自然断句**，严禁把两句话直接粘连在一起不加标点。
   - 正例：「英伟达推迟财报领跌科技股，纳指跌超2%」、「OpenAI备战明年IPO，内部要求适应上市压力」
   - 反例（禁止）：「英伟达推迟提交财报领跌科技股纳指跌超2%」、「OpenAI备战明年IPO内部要求适应上市压力」

输出结构要求：
1. 必须包含 5 条新闻（`items` 数组长度必须为 5）：覆盖 AI/科技热点与美股/财经动态，第 5 条可以是行业快讯或「事实边界/风险提示」（基于现有信息客观表述，不编造未出现的数据）。
2. 每条新闻包含：
   - `tag`: 简短分类标签（如 "AI 算力 · 美股风向"）
   - `title`: 12~19 字中文主标题（含中文标点；严格忠于原文事实与数量级，多层次语句必须用「，」或「：」断句，同时确保 5 条标题合入 X 推文不超 280 加权字符）
   - `summary`: 18~28 字一句话摘要（用于总览页，自然加逗号断句）
   - `narration`: 45~65 字自然口语播报稿（适合女声朗读，避免英文缩写堆砌）
   - `hero_card`: {{"badge": "8~12字小标签", "title": "14~22字核心结论", "subtitle": "18~30字补充说明", "metric_value": "2~6字关键数字或状态", "metric_label": "4~6字指标名"}}
   - `detail_cards`: 2 个对象，每个 {{"label": "4字标签", "text": "18~30字要点"}}
   - `source`: "信源：具体媒体名"
3. 顶层字段：
   - `date`: "{today_str}"
   - `edition`: "AI 科技 · 美股财经早报"
   - `subtitle_badge`: "5 条硬核进展 · 1 条市场边界"
   - `source_footer`: "信源：公开财经与科技媒体 · 每日晨间编发"
   - `intro_narration`: 35~50 字开场白，概括今天 5 大看点
   - `outro_narration`: "以上就是今天的全部早报内容，感谢收看，我们明天见。"

原始资讯如下：
{headlines_text}
"""

    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        }
    ).encode("utf-8")

    for model in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        max_attempts = 1 + len(RETRY_DELAYS)
        for attempt in range(1, max_attempts + 1):
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(_strip_json_fences(raw_text))
                items = parsed.get("items") if isinstance(parsed, dict) else None
                if isinstance(items, list) and len(items) >= 5:
                    parsed["items"] = items[:5]
                    parsed["date"] = today_str
                    parsed["is_fallback"] = False
                    parsed.setdefault("edition", "AI 科技 · 美股财经早报")
                    parsed.setdefault("subtitle_badge", "5 条硬核进展 · 1 条市场边界")
                    parsed.setdefault("source_footer", "信源：公开财经与科技媒体 · 每日晨间编发")
                    parsed.setdefault(
                        "outro_narration", "以上就是今天的全部早报内容，感谢收看，我们明天见。"
                    )
                    print(f"[0/4] Gemini ({model}) generated 5 fresh briefing items:")
                    for idx, it in enumerate(parsed["items"], start=1):
                        hero = it.get("hero_card") or {}
                        print(
                            f"  {idx}. {it.get('title', '')} "
                            f"[{hero.get('metric_label', '')}: {hero.get('metric_value', '')}] "
                            f"({it.get('source', '')})"
                        )
                    return parsed
                print(
                    f"[Gemini:{model}] Unexpected JSON shape: "
                    f"keys={list(parsed.keys()) if isinstance(parsed, dict) else type(parsed)}"
                )
                break
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="ignore")[:300]
                print(f"[Gemini:{model}] Attempt {attempt}/{max_attempts} HTTP {exc.code}: {err_body}")
                if exc.code in RETRYABLE_HTTP_CODES and attempt < max_attempts:
                    delay = RETRY_DELAYS[attempt - 1]
                    print(f"[Gemini:{model}] Retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                break
            except Exception as exc:
                print(f"[Gemini:{model}] Attempt {attempt}/{max_attempts} Error: {exc}")
                if attempt < max_attempts:
                    delay = RETRY_DELAYS[attempt - 1]
                    print(f"[Gemini:{model}] Retrying in {delay}s...")
                    time.sleep(delay)
                    continue
                break
    return None


def build_daily_briefing(output_path: Path, sample_path: Path) -> Path:
    """Create today's briefing JSON; uses Gemini + live RSS if GEMINI_API_KEY is set."""
    today_str = datetime.now().strftime("%Y.%m.%d")
    rss_items = fetch_rss_items(limit_per_feed=5)
    print(f"[0/4] Fetched {len(rss_items)} RSS headlines.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if rss_items:
        raw_path = output_path.with_name(f"{output_path.stem}_raw_headlines.json")
        raw_path.write_text(json.dumps(rss_items, ensure_ascii=False, indent=2), encoding="utf-8")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    print(f"[0/4] GEMINI_API_KEY configured: {bool(api_key)}")

    briefing_data: dict[str, Any] | None = None
    if api_key and rss_items:
        print("[0/4] Summarizing live RSS headlines via Gemini API...")
        briefing_data = _summarize_with_gemini(rss_items, today_str, api_key)

    if briefing_data is None:
        print("[0/4] Using sample_briefing.json fallback.")
        briefing_data = json.loads(sample_path.read_text(encoding="utf-8"))
        briefing_data["date"] = today_str
        briefing_data["is_fallback"] = True

    output_path.write_text(json.dumps(briefing_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


if __name__ == "__main__":
    root = Path(__file__).parent
    today_file = root / "data" / f"{datetime.now().strftime('%Y-%m-%d')}.json"
    result = build_daily_briefing(today_file, root / "data" / "sample_briefing.json")
    print(f"Briefing JSON ready: {result}")
