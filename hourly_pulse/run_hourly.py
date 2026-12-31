#!/usr/bin/env python3
"""Hourly US Stocks / AI / Macro news pulse & X tweet drafter.

Pipeline:
1. Search past 1 hour using google-genai with Google Search Grounding.
2. Deduplicate against hourly_pulse/seen_events.json (keep latest 50).
   Exit silently if no high-impact news or duplicate.
3. Generate 2 tweet drafts (Option A: 快讯解读型, Option B: 交易员视角)
   enforcing X weighted char limit (<= 265), fullwidth Chinese punctuation,
   no em-dash/hashtags/bait, max 1 $TICKER at end.
4. Fetch 1-2 HD images:
   - Priority 1: og:image / twitter:image from source URLs (>= 400x250).
   - Priority 2: Imagen 3 (imagen-3.0-generate-002) fallback if < 1 valid image.
5. Output to Telegram Bot (sendMediaGroup + sendMessage with <pre> copy blocks)
   and Google Drive (美股发推/YYYY年/M月/YYYY-MM-DD/YYYY-MM-DD_hourly_alerts.md + images),
   reusing existing repo OAuth Refresh Token secrets.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import mimetypes
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    requests = None  # type: ignore

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None  # type: ignore

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None  # type: ignore
    types = None  # type: ignore

BJT = timezone(timedelta(hours=8))
BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "seen_events.json"
MAX_SEEN = 50
DEFAULT_ROOT_FOLDER_ID = "1WQJi_JuqApWBUFCL1Uy4X8S0nN9XT1V_"
MIN_IMG_WIDTH = 400
MIN_IMG_HEIGHT = 250
MAX_WEIGHTED_CHARS = 276
URL_WEIGHT = 23

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# X weighted character calculator & sanitizer
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"#[^\s#，。！？；：、（）【】《》“”‘’,.!?;:()\[\]\"']+")
_CASHTAG_RE = re.compile(r"\$[A-Za-z][A-Za-z0-9_]{0,8}(?:\.[A-Za-z0-9_]{1,2})?(?![A-Za-z0-9_])")


def x_weighted_length(text: str) -> int:
    """Exact-ish X weighted length: URL=23, CJK/fullwidth=2, ASCII/digit/space=1."""
    if not text:
        return 0
    total = 0
    pos = 0
    for m in _URL_RE.finditer(text):
        segment = text[pos : m.start()]
        total += _chars_weight(segment) + URL_WEIGHT
        pos = m.end()
    total += _chars_weight(text[pos:])
    return total


def _chars_weight(segment: str) -> int:
    w = 0
    for ch in segment:
        code = ord(ch)
        # ASCII / Latin-1 / General punctuation treated as weight 1 in X
        if (
            0x0000 <= code <= 0x10FF
            or 0x2000 <= code <= 0x200D
            or 0x2010 <= code <= 0x201F
            or 0x2032 <= code <= 0x2037
        ):
            w += 1
        else:
            w += 2
    return w


def sanitize_tweet(text: str) -> str:
    """Enforce X formatting rules deterministically."""
    t = text.strip()
    # Replace em-dash and double hyphen
    t = t.replace("——", "，").replace("—", "，")
    # Convert common halfwidth punctuation next to Chinese chars to fullwidth
    t = re.sub(r"(?<=[\u4e00-\u9fff]),", "，", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\.", "。", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff]):", "：", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff]);", "；", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\!", "！", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\?", "？", t)
    # Remove hashtags
    t = _HASHTAG_RE.sub("", t)
    # Remove engagement bait lines
    t = re.sub(r"(你怎么看|大家怎么看|欢迎评论区|评论区聊聊|你觉得呢)[？?！!]*", "", t)
    # Never start with @ or orphaned leading punctuation
    t = re.sub(r"^[@，。！？；：、\s]+", "", t)
    # Keep at most 1 cashtag, moved to the end
    cashtags = _CASHTAG_RE.findall(t)
    primary_tag = ""
    if cashtags:
        primary_tag = cashtags[0].upper()
        t = _CASHTAG_RE.sub("", t)

    # Normalize spaces & duplicate punctuation globally (including after cashtag/bait removal)
    t = re.sub(r"[ \t]+([，。！？；：、])", r"\1", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"([，；：、]){2,}", r"\1", t)
    t = re.sub(r"[，；：、]+([。！？…])", r"\1", t)
    t = re.sub(r"([。！？])[ \t]*[。！？]+", r"\1", t)
    t = re.sub(r"…[ \t]*[。，；：、]+", "…", t)
    t = re.sub(r"[。！？][ \t]*…+", "…", t)
    t = t.strip().rstrip("，；：、 ")
    if primary_tag:
        t = re.sub(r"(?<=[\u4e00-\u9fff])\.$", "。", t)
        if t and t[-1] not in "。！？…":
            t += "。"
        t = f"{t} {primary_tag}"

    # Ensure punctuation before every newline (skip lines ending in URL/cashtag)
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    fixed_lines: list[str] = []
    for idx, ln in enumerate(lines):
        ln = re.sub(r"^[。，；：、]+", "", ln).strip() if idx > 0 else ln
        if not ln:
            continue
        if (
            idx < len(lines) - 1
            and ln[-1] not in "。！？；：，…"
            and not _URL_RE.search(ln.split()[-1])
        ):
            ln += "。"
        fixed_lines.append(ln)
    t = "\n".join(fixed_lines).strip()

    # Enforce strict <= MAX_WEIGHTED_CHARS
    while x_weighted_length(t) > MAX_WEIGHTED_CHARS and len(t) > 10:
        # Preserve trailing cashtag if present
        m = re.search(r"\s(\$[A-Za-z][A-Za-z0-9._]{0,9})$", t)
        if m:
            tag = m.group(1)
            body = t[: m.start()].rstrip("，。；：！？… ")
            body = body[:-1].rstrip("，。；：！？… ")
            t = f"{body}… {tag}"
        else:
            t = t.rstrip("，。；：！？… ")[:-1].rstrip("，。；：！？… ") + "…"
    return t


# ---------------------------------------------------------------------------
# Deduplication state
# ---------------------------------------------------------------------------

def load_seen() -> dict[str, dict[str, Any]]:
    if not SEEN_FILE.exists():
        return {}
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[WARN] Failed to read {SEEN_FILE}: {exc}")
        return {}


def save_seen(seen: dict[str, dict[str, Any]]) -> None:
    # Keep latest MAX_SEEN entries sorted by timestamp ascending
    items = sorted(seen.items(), key=lambda kv: str(kv[1].get("ts", "")))
    trimmed = dict(items[-MAX_SEEN:])
    SEEN_FILE.write_text(
        json.dumps(trimmed, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def make_event_id(fingerprint: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", fingerprint).strip("_").lower()
    digest = hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:8]
    short = (slug[:20] if slug else "event")
    return f"{short}_{digest}"


# ---------------------------------------------------------------------------
# Gemini Search Grounding + Structured extraction
# ---------------------------------------------------------------------------

def fetch_and_draft_with_gemini(
    api_key: str,
    seen: dict[str, dict[str, Any]],
    now_bjt: datetime,
) -> dict[str, Any] | None:
    if genai is None or types is None:
        raise RuntimeError("google-genai SDK is not installed. Run: pip install google-genai")

    client = genai.Client(api_key=api_key)
    model_name = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"

    recent_titles = [
        f"- {v.get('title', '')} ({v.get('ts', '')})"
        for v in list(seen.values())[-15:]
    ]
    recent_block = "\n".join(recent_titles) if recent_titles else "（暂无历史记录）"

    prompt = f"""当前北京时间：{now_bjt.strftime('%Y-%m-%d %H:%M')}。
请你使用 Google Search 实时检索过去 1 小时内（最多放宽至过去 2 小时内刚爆发且仍在发酵的新进展），与以下四大方向相关的**真正具备市场定价影响力的突发重磅消息**：
1. 美股市场异动、重磅财报或指引突变；
2. AI 大模型发布、算力链/芯片重大突破或监管政策；
3. 美联储货币政策、官员重磅讲话、关键宏观数据超预期；
4. 跨市场重磅财经突发（原油、黄金、美债、地缘冲击）。
同时请额外检索 X（`site:x.com`）上权威财经与科技媒体账号（如 `Reuters`、`Bloomberg`、`WSJ`、`CNBC`、`FirstSquawk`、`DeItaone`、`KobeissiLetter`、`OpenAI`、`nvidia`）关于该事件的最新原推链接（必须是真实搜到的 `/status/数字ID` 链接，绝不要编造）。

以下是最近已推送过的事件，请严格避开“炒冷饭”：
{recent_block}

【静默跳过红线】：
如果过去 1 小时内没有真正具备市场定价影响力的重磅新进展，或者属于上述已推送事件的重复报道，请直接只返回：
```json
{{"has_news": false, "reason": "简短说明原因"}}
```

【若有重磅消息，请严格只返回以下 JSON 格式】：
```json
{{
  "has_news": true,
  "fingerprint": "简短英文或中文事件指纹，如 nvda_q3_guidance_cut",
  "title": "一句话中文标题（不超过28字）",
  "facts": "客观事实依据（2-3句，包含具体数据、时间与机构；未获官方确认必须标注据报道/传闻）",
  "sources": [
    {{"title": "信源名称", "url": "https://..."}}
  ],
  "image_prompt": "Minimalist editorial financial concept illustration prompt in English, 16:9, no text, no logos, no watermarks, clean dark slate and amber aesthetic",
  "x_search_query": "EXACTLY 2 short English keywords for X search (e.g. Trump chip, Ueda AI, Imperial Brands)",
  "option_a": "在此填写直接可发布的完整中文推文（80至100字，不要写“方案A”等前缀）。要求：先交代突发事实与关键数据，再自然收尾点明定价影响，不要用模板化套话或省略号。",
  "option_b": "在此填写直接可发布的完整中文推文（80至100字，不要写“方案B”等前缀）。要求：从交易员视角点出情绪变化、关键验证点与风控思路，收尾干脆利落。"
}}
```

【X 推文格式铁律（option_a 与 option_b 必须严格遵守）】：
1. 单条正文总加权字符数（中文=2，英文/数字/空格=1）必须控制在 225 以内（因为脚本会在末尾自动附带 24 字符的 X 原推链接，确保总长绝不超 276、绝不被截断）；
2. 全程使用中文全角标点，换行前必须有标点；
3. 禁用破折号（——）、禁用 #话题 标签、禁用“你怎么看？”类互动诱饵；
4. 绝不以 @ 开头；
5. 美股代码（如 $NVDA、$QQQ）最多只带 1 个，且放在句末；
6. 严禁编造消息；若引用未获官方文件确认的报道，必须明确写明“据报道”或“据传闻”。
"""

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )

    raw_text = (response.text or "").strip()
    if not raw_text:
        print("[INFO] Gemini returned empty response.")
        return None

    # Extract JSON block
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
    json_str = m.group(1) if m else raw_text
    # Fallback: find outermost braces
    if not json_str.strip().startswith("{"):
        start = json_str.find("{")
        end = json_str.rfind("}")
        if start != -1 and end > start:
            json_str = json_str[start : end + 1]

    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as exc:
        print(f"[WARN] Failed to parse Gemini JSON: {exc}\nRaw: {raw_text[:500]}")
        return None

    if not data.get("has_news"):
        print(f"[SILENT] No qualifying breaking news: {data.get('reason', 'none')}")
        return None

    # Harvest REAL grounding metadata URLs & titles from Google Search
    grounding_urls: list[str] = []
    grounding_sources: list[dict[str, str]] = []
    try:
        candidates = getattr(response, "candidates", None) or []
        if candidates:
            gm = getattr(candidates[0], "grounding_metadata", None)
            chunks = getattr(gm, "grounding_chunks", None) or []
            for ch in chunks:
                web = getattr(ch, "web", None)
                uri = getattr(web, "uri", None) if web else None
                wtitle = getattr(web, "title", None) if web else None
                if uri and uri.startswith("http"):
                    grounding_urls.append(uri)
                    grounding_sources.append({
                        "title": str(wtitle or "权威信源").strip(),
                        "url": uri.strip(),
                    })
    except Exception:
        pass

    if grounding_urls:
        data["_grounding_urls"] = grounding_urls
        data["_grounding_sources"] = grounding_sources
    return data


# ---------------------------------------------------------------------------
# Image fetching (og:image / twitter:image) + Imagen 3 fallback
# ---------------------------------------------------------------------------

def _validate_image_bytes(img_bytes: bytes) -> bytes | None:
    if Image is None:
        return img_bytes if len(img_bytes) > 10_000 else None
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            w, h = im.size
            if w < MIN_IMG_WIDTH or h < MIN_IMG_HEIGHT:
                print(f"[IMG] Filtered small image ({w}x{h})")
                return None
            # Convert to clean JPEG bytes
            rgb = im.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=90)
            return buf.getvalue()
    except Exception as exc:
        print(f"[IMG] Invalid image bytes: {exc}")
        return None


def _download_url(url: str, timeout: int = 12) -> bytes | None:
    if requests is not None:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, allow_redirects=True)
        if resp.status_code == 200:
            return resp.content
        return None
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_og_images(urls: list[str], max_images: int = 2) -> list[bytes]:
    results: list[bytes] = []
    seen_img_urls: set[str] = set()

    for page_url in urls:
        if len(results) >= max_images:
            break
        try:
            html_bytes = _download_url(page_url, timeout=10)
            if not html_bytes:
                continue
            html_text = html_bytes.decode("utf-8", errors="ignore")
            img_candidates: list[str] = []

            if BeautifulSoup is not None:
                soup = BeautifulSoup(html_text, "html.parser")
                for attr, val in [
                    ("property", "og:image"),
                    ("name", "twitter:image"),
                    ("property", "og:image:secure_url"),
                ]:
                    tag = soup.find("meta", attrs={attr: val})
                    if tag and tag.get("content"):
                        img_candidates.append(tag["content"].strip())
            else:
                for pat in [
                    r'property=["\']og:image["\']\s+content=["\']([^"\']+)["\']',
                    r'name=["\']twitter:image["\']\s+content=["\']([^"\']+)["\']',
                ]:
                    for m in re.finditer(pat, html_text, re.IGNORECASE):
                        img_candidates.append(m.group(1).strip())

            for img_url in img_candidates:
                img_url = urllib.parse.urljoin(page_url, img_url)
                if not img_url.startswith("http") or img_url in seen_img_urls:
                    continue
                seen_img_urls.add(img_url)
                try:
                    raw = _download_url(img_url, timeout=12)
                    if not raw:
                        continue
                    valid = _validate_image_bytes(raw)
                    if valid:
                        results.append(valid)
                        print(f"[IMG] Fetched OG image from {img_url}")
                        break
                except Exception as exc:
                    print(f"[IMG] Failed to download {img_url}: {exc}")
        except Exception as exc:
            print(f"[IMG] Failed to inspect page {page_url}: {exc}")

    return results


# ---------------------------------------------------------------------------
# Telegram Bot delivery
# ---------------------------------------------------------------------------

_X_STATUS_RE = re.compile(r"^https?://(?:(?:www|mobile)\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)", re.IGNORECASE)


def _verify_x_status_url(url: str, timeout: int = 8) -> tuple[str, str] | None:
    """Verify an X/Twitter status URL really exists via public oEmbed API (no login needed)."""
    m = _X_STATUS_RE.match(url.strip())
    if not m or requests is None:
        return None
    handle, status_id = m.group(1), m.group(2)
    canonical = f"https://x.com/{handle}/status/{status_id}"
    try:
        resp = requests.get(
            "https://publish.twitter.com/oembed",
            params={"url": canonical, "omit_script": "1"},
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = resp.json()
            author = str(data.get("author_name") or handle).strip()
            return canonical, f"X @{handle} ({author})"
        print(f"[SRC] X oEmbed rejected ({resp.status_code}): {canonical}")
        return None
    except Exception as exc:
        print(f"[SRC] X oEmbed check failed ({exc}): {canonical}")
        return None


def _resolve_and_check_url(url: str, timeout: int = 8) -> str | None:
    """Resolve redirects and reject explicit 404/410/400 dead links.
    Note: 403/429/503 (e.g., bot protection on news sites) are kept as-is.
    """
    if not url.startswith("http"):
        return None
    if requests is None:
        return url
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
            allow_redirects=True,
            stream=True,
        )
        final_url = resp.url or url
        status = resp.status_code
        resp.close()
        if status in (400, 404, 410):
            print(f"[SRC] Dropped dead link ({status}): {final_url}")
            return None
        return final_url
    except Exception as exc:
        print(f"[SRC] Check failed ({exc}) for {url}")
        return None


def _verify_sources(
    grounding_sources: list[dict[str, str]],
    model_sources: list[dict[str, str]],
    max_sources: int = 3,
) -> list[dict[str, str]]:
    """Prefer real Google Search grounding URLs; prioritize verified X news tweet links first."""
    x_verified: list[dict[str, str]] = []
    web_verified: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for candidate_list, label in ((grounding_sources, "grounding"), (model_sources, "model")):
        for s in candidate_list:
            if len(x_verified) >= max_sources:
                break
            if not isinstance(s, dict):
                continue
            url = str(s.get("url") or "").strip()
            title = str(s.get("title") or "权威信源").strip()
            if not url or url in seen_urls:
                continue
            # If it's an X status URL directly, verify via oEmbed
            if _X_STATUS_RE.match(url):
                res = _verify_x_status_url(url)
                if res and res[0] not in seen_urls:
                    canonical, x_title = res
                    seen_urls.update((url, canonical))
                    x_verified.append({"title": x_title, "url": canonical})
                    print(f"[SRC] Verified X ({label}): {canonical}")
                continue
            # Otherwise resolve redirects (in case grounding redirect points to x.com)
            final_url = _resolve_and_check_url(url)
            if not final_url or final_url in seen_urls:
                continue
            if _X_STATUS_RE.match(final_url):
                res = _verify_x_status_url(final_url)
                if res and res[0] not in seen_urls:
                    canonical, x_title = res
                    seen_urls.update((url, final_url, canonical))
                    x_verified.append({"title": x_title, "url": canonical})
                    print(f"[SRC] Verified X redirect ({label}): {canonical}")
                continue
            seen_urls.update((url, final_url))
            web_verified.append({"title": title, "url": final_url})
            print(f"[SRC] Verified web ({label}): {final_url}")
    return (x_verified + web_verified)[:max_sources]


APIFY_ACTOR_ID = os.environ.get("APIFY_ACTOR_ID", "feedminer~x-tweet-scraper").strip() or "feedminer~x-tweet-scraper"
APIFY_FALLBACK_ACTOR_ID = "altimis~scweet"
_MEDIA_HANDLES = (
    "Reuters",
    "business",
    "markets",
    "WSJ",
    "CNBC",
    "FirstSquawk",
    "DeItaone",
    "KobeissiLetter",
    "zerohedge",
    "FT",
    "unusual_whales",
    "NBCNews",
    "axios",
)


def _extract_x_status_from_row(it: dict[str, Any]) -> str | None:
    """Extract canonical https://x.com/<handle>/status/<id> across feedminer/scweet/xquik schemas."""
    for url_key in ("tweet_url", "twitterUrl", "url"):
        raw_u = str(it.get(url_key) or "").strip()
        m = _X_STATUS_RE.match(raw_u)
        if m:
            return f"https://x.com/{m.group(1)}/status/{m.group(2)}"
    tw = it.get("tweet") if isinstance(it.get("tweet"), dict) else {}
    raw_id = str(tw.get("rest_id") or it.get("id") or it.get("tweetId") or "").strip().removeprefix("tweet-")
    author = it.get("author") if isinstance(it.get("author"), dict) else {}
    handle = str(
        author.get("userName")
        or author.get("username")
        or author.get("screen_name")
        or it.get("username")
        or it.get("screen_name")
        or ""
    ).strip().lstrip("@")
    if raw_id.isdigit() and handle:
        return f"https://x.com/{handle}/status/{raw_id}"
    return None


def _apify_query_once(
    apify_token: str,
    search_terms: list[str],
    actor_id: str,
    kw_tokens: list[str],
    max_items: int = 10,
) -> dict[str, str] | None:
    url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items?timeout=45"
    if actor_id == "altimis~scweet":
        since_date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        body_dict: dict[str, Any] = {
            "scrape": "tweets",
            "search_terms": search_terms,
            "search_sort": "Latest",
            "max_items": max(100, max_items),
            "since": since_date,
        }
    else:
        body_dict = {
            "searchTerms": search_terms,
            "maxItems": max_items,
            "sort": "Latest",
        }
    req = urllib.request.Request(
        url,
        data=json.dumps(body_dict).encode("utf-8"),
        headers={"Authorization": f"Bearer {apify_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=55) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code} {e.reason}: {err_body}") from e
    if not isinstance(rows, list):
        print(f"[SRC] Apify ({actor_id}) returned unexpected payload: {str(rows)[:300]}")
        return None
    if rows and isinstance(rows[0], dict):
        print(f"[SRC] Apify ({actor_id}) returned {len(rows)} row(s); sample keys={list(rows[0].keys())[:12]}")
    else:
        print(f"[SRC] Apify ({actor_id}) returned 0 rows.")
        return None
    for it in rows:
        if not isinstance(it, dict):
            continue
        if it.get("isReply") or it.get("is_reply"):
            continue
        tw = it.get("tweet") if isinstance(it.get("tweet"), dict) else {}
        text = str(it.get("text") or tw.get("text") or "").lower()
        if text and kw_tokens and not all(tok in text for tok in kw_tokens):
            continue
        canonical = _extract_x_status_from_row(it)
        if not canonical:
            continue
        verified = _verify_x_status_url(canonical)
        if verified:
            print(f"[SRC] Verified live X media post via Apify ({actor_id}): {verified[0]}")
            return {"title": verified[1], "url": verified[0]}
    return None


def fetch_x_media_post_via_apify(apify_token: str, query_keywords: str) -> dict[str, str] | None:
    """Search authoritative media posts via Apify (feedminer primary, altimis~scweet fallback)."""
    if not apify_token or not query_keywords.strip():
        return None
    words = query_keywords.strip().split()
    if len(words) < 2:
        return None
    candidates = [" ".join(words[:3])]
    if len(words) > 2:
        candidates.append(" ".join(words[:2]))
    actors = [APIFY_ACTOR_ID]
    if APIFY_FALLBACK_ACTOR_ID != APIFY_ACTOR_ID:
        actors.append(APIFY_FALLBACK_ACTOR_ID)
    for actor_id in actors:
        for kw in candidates:
            kw_tokens = [w.lower() for w in kw.split() if len(w) >= 2]
            if actor_id == "altimis~scweet":
                joined_handles = " OR ".join(f"from:{h}" for h in _MEDIA_HANDLES)
                terms = [f"({joined_handles}) {kw} -filter:replies"]
            else:
                terms = [f"from:{h} {kw}" for h in _MEDIA_HANDLES]
            try:
                hit = _apify_query_once(apify_token, terms, actor_id=actor_id, kw_tokens=kw_tokens, max_items=10)
                if hit:
                    return hit
                print(f"[SRC] Apify ({actor_id}) returned no matching media tweets for: {kw!r}")
            except Exception as exc:
                print(f"[SRC] Apify ({actor_id}) search failed for {kw!r} ({exc})")
    return None


def send_telegram_alert(
    bot_token: str,
    chat_id: str,
    title: str,
    now_bjt: datetime,
    facts: str,
    sources: list[dict[str, str]],
    option_a: str,
    option_b: str,
    images: list[bytes],
) -> None:
    if requests is None:
        raise RuntimeError("requests is not installed. Run: pip install requests")

    base_url = f"https://api.telegram.org/bot{bot_token}"
    time_str = now_bjt.strftime("%Y-%m-%d %H:%M BJT")
    source_lines = []
    for s in sources[:3]:
        s_title = html.escape(str(s.get("title") or "信源"))
        s_url = str(s.get("url") or "").strip()
        if s_url.startswith("http"):
            source_lines.append(f'• <a href="{html.escape(s_url)}">{s_title}</a>')
    sources_html = "\n".join(source_lines) if source_lines else "• 权威财经实时检索"

    def _build_caption(facts_text: str, src_html: str) -> str:
        return (
            f"🚨 <b>{html.escape(title)}</b>\n"
            f"🕒 {time_str}\n\n"
            f"<b>客观事实：</b>\n{html.escape(facts_text)}\n\n"
            f"<b>信源：</b>\n{src_html}"
        )

    facts_safe = facts
    caption_html = _build_caption(facts_safe, sources_html)
    while len(caption_html) > 1000 and len(facts_safe) > 40:
        facts_safe = facts_safe[:-20].rstrip("，。；：、 ") + "…"
        caption_html = _build_caption(facts_safe, sources_html)
    if len(caption_html) > 1000:
        caption_html = _build_caption(facts_safe, "• 权威财经实时检索")

    # 1. sendMediaGroup if images available
    media_sent = False
    if images:
        media_payload = []
        files = {}
        for idx, img_bytes in enumerate(images[:2]):
            field = f"photo{idx}"
            item: dict[str, Any] = {
                "type": "photo",
                "media": f"attach://{field}",
            }
            if idx == 0:
                item["caption"] = caption_html
                item["parse_mode"] = "HTML"
            media_payload.append(item)
            files[field] = (f"alert_{idx+1}.jpg", img_bytes, "image/jpeg")

        r = requests.post(
            f"{base_url}/sendMediaGroup",
            data={"chat_id": chat_id, "media": json.dumps(media_payload, ensure_ascii=False)},
            files=files,
            timeout=30,
        )
        if not r.ok:
            print(f"[TG] sendMediaGroup failed ({r.status_code}): {r.text}")
        else:
            media_sent = True
            print(f"[TG] Sent media group ({len(images[:2])} image(s)).")

    # 2. sendMessage with copy-ready <pre> blocks
    len_a = x_weighted_length(option_a)
    len_b = x_weighted_length(option_b)
    msg_html = (
        f"<b>方案 A（快讯解读型｜{len_a} 字符）：</b>\n"
        f"<pre>{html.escape(option_a)}</pre>\n\n"
        f"<b>方案 B（交易员视角｜{len_b} 字符）：</b>\n"
        f"<pre>{html.escape(option_b)}</pre>"
    )
    if not media_sent:
        msg_html = caption_html + "\n\n" + msg_html

    r2 = requests.post(
        f"{base_url}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": msg_html,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    if not r2.ok:
        raise RuntimeError(f"Telegram sendMessage failed ({r2.status_code}): {r2.text}")
    print("[TG] Sent tweet drafts message.")


# ---------------------------------------------------------------------------
# Google Drive archiving (reuses repo's existing OAuth Refresh Token secrets)
# ---------------------------------------------------------------------------

def _get_oauth_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]


def _drive_api_json(url: str, token: str, payload: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    method = "GET"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _ensure_single_folder_api(token: str, parent_id: str, folder_name: str) -> str:
    q = (
        f"name = '{folder_name}' and '{parent_id}' in parents "
        f"and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name)"}
    )
    res = _drive_api_json(url, token)
    files = res.get("files") or []
    if files:
        return files[0]["id"]
    created = _drive_api_json(
        "https://www.googleapis.com/drive/v3/files?fields=id",
        token,
        payload={
            "name": folder_name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        },
    )
    return created["id"]


def _find_file_in_folder(token: str, parent_id: str, file_name: str) -> str | None:
    q = f"name = '{file_name}' and '{parent_id}' in parents and trashed = false"
    url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name)"}
    )
    res = _drive_api_json(url, token)
    files = res.get("files") or []
    return files[0]["id"] if files else None


def _download_drive_file(token: str, file_id: str) -> str:
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _upload_bytes_resumable(
    token: str,
    file_name: str,
    data_bytes: bytes,
    mime_type: str,
    parent_id: str,
    existing_file_id: str | None = None,
) -> str:
    if existing_file_id:
        init_url = f"https://www.googleapis.com/upload/drive/v3/files/{existing_file_id}?uploadType=resumable&fields=id,name"
        method = "PATCH"
        meta = {"name": file_name}
    else:
        init_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name"
        method = "POST"
        meta = {"name": file_name, "parents": [parent_id]}

    init_req = urllib.request.Request(
        init_url,
        data=json.dumps(meta).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(len(data_bytes)),
        },
        method=method,
    )
    with urllib.request.urlopen(init_req, timeout=30) as resp:
        upload_url = resp.headers["Location"]

    put_req = urllib.request.Request(
        upload_url,
        data=data_bytes,
        headers={"Content-Type": mime_type, "Content-Length": str(len(data_bytes))},
        method="PUT",
    )
    with urllib.request.urlopen(put_req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8")).get("id", "")


def archive_to_gdrive(
    now_bjt: datetime,
    event_id: str,
    title: str,
    facts: str,
    sources: list[dict[str, str]],
    option_a: str,
    option_b: str,
    images: list[bytes],
) -> None:
    client_id = os.environ.get("GDRIVE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN", "").strip()
    root_folder_id = os.environ.get("GDRIVE_ROOT_FOLDER_ID", DEFAULT_ROOT_FOLDER_ID).strip() or DEFAULT_ROOT_FOLDER_ID

    if not (client_id and client_secret and refresh_token):
        print("[GDRIVE] Skipping Drive archive: OAuth credentials not set.")
        return

    token = _get_oauth_access_token(client_id, client_secret, refresh_token)
    date_str = now_bjt.strftime("%Y-%m-%d")
    hhmm = now_bjt.strftime("%H%M")
    folder_id = root_folder_id
    for seg in [f"{now_bjt.year}年", f"{now_bjt.month}月", date_str]:
        folder_id = _ensure_single_folder_api(token, folder_id, seg)

    # Upload images
    uploaded_img_names: list[str] = []
    for idx, img_bytes in enumerate(images[:2], start=1):
        img_name = f"{hhmm}_{event_id}_图{idx}.jpg"
        _upload_bytes_resumable(token, img_name, img_bytes, "image/jpeg", folder_id)
        uploaded_img_names.append(img_name)
        print(f"[GDRIVE] Uploaded image: {img_name}")

    # Append to YYYY-MM-DD_hourly_alerts.md
    md_name = f"{date_str}_hourly_alerts.md"
    existing_id = _find_file_in_folder(token, folder_id, md_name)
    if existing_id:
        existing_md = _download_drive_file(token, existing_id)
    else:
        existing_md = f"# {date_str} 美股/AI/宏观 每小时快讯归档\n\n"

    src_md = "\n".join(
        f"- [{s.get('title', '信源')}]({s.get('url', '')})"
        for s in sources[:5]
        if s.get("url")
    ) or "- （无外链）"
    imgs_md = ", ".join(uploaded_img_names) if uploaded_img_names else "无"

    entry = (
        f"---\n\n"
        f"## [{now_bjt.strftime('%H:%M')} BJT] {title}\n\n"
        f"- **事件指纹**：`{event_id}`\n"
        f"- **配图文件**：{imgs_md}\n\n"
        f"### 客观事实依据\n{facts}\n\n"
        f"### 信源\n{src_md}\n\n"
        f"### 方案 A（快讯解读型｜{x_weighted_length(option_a)} 字符）\n"
        f"```text\n{option_a}\n```\n\n"
        f"### 方案 B（交易员视角｜{x_weighted_length(option_b)} 字符）\n"
        f"```text\n{option_b}\n```\n\n"
    )
    updated_md = (existing_md.rstrip() + "\n\n" + entry).encode("utf-8")
    _upload_bytes_resumable(
        token,
        md_name,
        updated_md,
        "text/markdown; charset=utf-8",
        folder_id,
        existing_file_id=existing_id,
    )
    print(f"[GDRIVE] Updated {md_name} in 美股发推/{now_bjt.year}年/{now_bjt.month}月/{date_str}/")


# ---------------------------------------------------------------------------
# Main entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    now_bjt = datetime.now(BJT)
    print(f"[START] Hourly market pulse run at {now_bjt.strftime('%Y-%m-%d %H:%M:%S BJT')}")

    test_mode = os.environ.get("TEST_MODE", "").strip().lower() in {"1", "true", "yes"}
    if test_mode:
        print("[TEST_MODE] Running simulated alert test (skipping seen_events.json update).")
        title = "【模拟测试】新 Bot 端到端推送验证"
        facts = "这是一条来自 GitHub Actions 的模拟测试快讯，用于验证你的新 Telegram Bot、排版格式、一键复制代码块及 Google Drive 归档链路。"
        sources = [{"title": "模拟测试信源（非真实新闻）", "url": "https://example.com"}]
        option_a = sanitize_tweet("据报道，英伟达次世代算力芯片量产进度好于预期，核心封装产能利用率已升至九成以上。供应链瓶颈缓解有望带动下周算力链估值修复，持续关注美股开盘后的资金承接。 $NVDA")
        option_b = sanitize_tweet("周末供应链传出积极信号，封装良率与产能爬坡超预期，意味着算力硬件逻辑并未证伪。交易上先看周一开盘跳空幅度，不盲目追高，等回踩均线确认承接后再跟进更稳妥。 $NVDA")
        event_id = "test_mode_alert"
        images: list[bytes] = []
        tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
        tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
        if tg_token and tg_chat_id:
            send_telegram_alert(
                bot_token=tg_token,
                chat_id=tg_chat_id,
                title=title,
                now_bjt=now_bjt,
                facts=facts,
                sources=sources,
                option_a=option_a,
                option_b=option_b,
                images=images,
            )
        else:
            print("[ERROR] TEST_MODE requires TG_BOT_TOKEN and TG_CHAT_ID.")
            return 1
        try:
            archive_to_gdrive(
                now_bjt=now_bjt,
                event_id=event_id,
                title=title,
                facts=facts,
                sources=sources,
                option_a=option_a,
                option_b=option_b,
                images=images,
            )
        except Exception as exc:
            print(f"[GDRIVE] Archive error (non-fatal): {exc}")
        return 0

    gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not gemini_api_key:
        print("[ERROR] GEMINI_API_KEY is not set.")
        return 1

    seen = load_seen()
    result = fetch_and_draft_with_gemini(gemini_api_key, seen, now_bjt)
    if not result:
        return 0

    fingerprint = str(result.get("fingerprint") or result.get("title") or "").strip()
    if not fingerprint:
        print("[SILENT] Empty event fingerprint, skipping.")
        return 0

    event_id = make_event_id(fingerprint)
    if event_id in seen:
        print(f"[SILENT] Duplicate event skipped: {event_id}")
        return 0

    title = str(result.get("title") or "美股突发快讯").strip()
    facts = str(result.get("facts") or "").strip()
    # Prefer real Google Search grounding sources over model-generated JSON URLs,
    # and drop any URL that returns 404/410 so broken links are never sent.
    raw_grounding = result.get("_grounding_sources") if isinstance(result.get("_grounding_sources"), list) else []
    raw_model = result.get("sources") if isinstance(result.get("sources"), list) else []
    sources = _verify_sources(raw_grounding, raw_model, max_sources=3)
    option_a = sanitize_tweet(str(result.get("option_a") or ""))
    option_b = sanitize_tweet(str(result.get("option_b") or ""))
    image_prompt = str(result.get("image_prompt") or f"Minimalist financial chart abstract about {title}").strip()

    # Guardrail: reject echoed placeholders or overly short drafts
    bad_markers = ("快讯解读型推文", "交易员视角推文", "在此填写直接可发布")
    for label, draft in (("option_a", option_a), ("option_b", option_b)):
        if x_weighted_length(draft) < 60 or any(m in draft for m in bad_markers):
            print(f"[SILENT] Invalid or placeholder {label} ({x_weighted_length(draft)} chars): {draft!r}")
            return 0

    # If a verified X original post URL is available, append it directly to Option A & B
    # (in-platform X links don't hurt reach like external links and render as quote cards).
    x_source_url = next(
        (
            str(s.get("url") or "").strip()
            for s in sources
            if _X_STATUS_RE.match(str(s.get("url") or "").strip())
        ),
        "",
    )
    if not x_source_url:
        apify_token = os.environ.get("APIFY_TOKEN", "").strip()
        x_query = str(result.get("x_search_query") or "").strip()
        if not x_query:
            x_query = " ".join(fingerprint.replace("_", " ").split()[:3])
            print(f"[SRC] x_search_query empty, falling back to fingerprint keywords: {x_query!r}")
        if not apify_token:
            print("[SRC] APIFY_TOKEN is not set, skipping live X media search.")
        elif x_query:
            print(f"[SRC] No X link from grounding; searching X via Apify for: {x_query!r}")
            apify_src = fetch_x_media_post_via_apify(apify_token, x_query)
            if apify_src:
                x_source_url = apify_src["url"]
                sources = [apify_src] + sources
    if x_source_url:
        def _trim_cleanly(body: str, max_body_weight: int) -> str:
            b = body.strip()
            if x_weighted_length(b) <= max_body_weight:
                return b
            # Prefer trimming at the last complete sentence boundary (。！？)
            best = ""
            for m in re.finditer(r"[。！？]", b):
                cand = b[: m.end()].strip()
                if x_weighted_length(cand) <= max_body_weight:
                    best = cand
            if best and x_weighted_length(best) >= 80:
                return best
            # Fallback: trim at the last clause boundary (，；) and close with 。
            for m in re.finditer(r"[，；]", b):
                cand = b[: m.start()].rstrip("，；：、 ") + "。"
                if x_weighted_length(cand) <= max_body_weight:
                    best = cand
            if best and x_weighted_length(best) >= 60:
                return best
            # Hard fallback: trim character-by-character
            while x_weighted_length(b) > max_body_weight and len(b) > 10:
                b = b.rstrip("，。；：！？… ")[:-1].rstrip("，。；：！？… ") + "…"
            return b

        def _attach_x_url(text: str, url: str) -> str:
            t = text.strip()
            if url in t:
                return t
            combined = f"{t}\n{url}"
            if x_weighted_length(combined) <= MAX_WEIGHTED_CHARS:
                return combined
            # Budget for "\n" (1) + URL (23) = 24 weighted chars
            m = re.search(r"\s(\$[A-Za-z][A-Za-z0-9._]{0,9})$", t)
            if m:
                tag = m.group(1)
                body = t[: m.start()].strip()
                budget = MAX_WEIGHTED_CHARS - (URL_WEIGHT + 1) - (1 + x_weighted_length(tag))
                body = _trim_cleanly(body, budget)
                return f"{body} {tag}\n{url}"
            budget = MAX_WEIGHTED_CHARS - (URL_WEIGHT + 1)
            body = _trim_cleanly(t, budget)
            return f"{body}\n{url}"

        option_a = _attach_x_url(option_a, x_source_url)
        option_b = _attach_x_url(option_b, x_source_url)

    # Collect URLs for OG image scraping
    candidate_urls = [str(s.get("url") or "").strip() for s in sources if isinstance(s, dict)]
    candidate_urls.extend(result.get("_grounding_urls") or [])
    candidate_urls = [
        u for u in dict.fromkeys(candidate_urls)
        if u.startswith("http") and not _X_STATUS_RE.match(u)
    ]

    images = fetch_og_images(candidate_urls, max_images=2)
    if len(images) < 1:
        print("[IMG] No valid OG image found; sending text-only alert (Imagen fallback removed).")

    print(f"[INFO] Final image count: {len(images)}")
    print(f"[INFO] Option A ({x_weighted_length(option_a)}): {option_a}")
    print(f"[INFO] Option B ({x_weighted_length(option_b)}): {option_b}")

    # Deliver to Telegram
    tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
    tg_chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if tg_token and tg_chat_id:
        send_telegram_alert(
            bot_token=tg_token,
            chat_id=tg_chat_id,
            title=title,
            now_bjt=now_bjt,
            facts=facts,
            sources=sources,
            option_a=option_a,
            option_b=option_b,
            images=images,
        )
    else:
        print("[ERROR] TG_BOT_TOKEN or TG_CHAT_ID is not set; aborting before saving seen_events.json.")
        return 1

    # Archive to Google Drive
    try:
        archive_to_gdrive(
            now_bjt=now_bjt,
            event_id=event_id,
            title=title,
            facts=facts,
            sources=sources,
            option_a=option_a,
            option_b=option_b,
            images=images,
        )
    except Exception as exc:
        print(f"[GDRIVE] Archive error (non-fatal): {exc}")

    # Record event in seen_events.json
    seen[event_id] = {
        "title": title,
        "fingerprint": fingerprint,
        "ts": now_bjt.isoformat(),
    }
    save_seen(seen)
    print(f"[DONE] Saved event {event_id} to {SEEN_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
