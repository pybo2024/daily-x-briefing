#!/usr/bin/env python3
"""Cloud Run Streamable HTTP MCP Server for X (Twitter) Reading & Publishing Workflow.

Designed for Gemini Web / Mobile Custom Apps (Connected Apps -> Custom apps).
Runs stateless Streamable HTTP MCP at /mcp-<MCP_SECRET_PATH> plus GET /health.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import hmac
import json
import os
import re
import secrets
from typing import Any
from urllib.parse import urlencode
import urllib.request

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

import x_thread

GITHUB_REPO = os.environ.get("GITHUB_REPO", "pybo2024/daily-x-briefing").strip()
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main").strip()
GCP_PROJECT = os.environ.get("GCP_PROJECT", "gen-lang-client-0733894106").strip()

_RAW_SECRET = os.environ.get("MCP_SECRET_PATH", "").strip()
if not _RAW_SECRET:
    if os.environ.get("ALLOW_INSECURE_DEV") == "1":
        _RAW_SECRET = "dev-local-test"
    else:
        raise RuntimeError(
            "MCP_SECRET_PATH environment variable is required. "
            "Generate one with: python3 -c 'import secrets; print(secrets.token_hex(16))'"
        )

MCP_PATH = f"/mcp-{_RAW_SECRET}"

ALLOWED_WORKFLOWS = {
    "quick_post.yml",
    "daily_briefing.yml",
    "market_pulse.yml",
    "weekly_video.yml",
}

INSTRUCTIONS = """\
X (Twitter) 读推与发推工作流 + GCP 节点流量监控 MCP 服务。

可用能力：
1. fetch_x_post: 免登录抓取任意 X/Twitter 推文、作者完整串推、长文 Note、X Article、引用推文与公开回复。
2. check_tweet_copy: 按账号规范校验推文文案（加权字数 <= 280、全角中文标点、不以 @ 开头、最多 1 个 $SYMBOL、0 个 #Hashtag）。
3. publish_x_post: 校验通过后，触发 GitHub Actions quick_post.yml 发布推文到 X。
   注意：除非用户明确要求「直接发/立即发布/走 API 发布」，默认只用 check_tweet_copy 输出可直接复制的文案，节省 X API 额度。
4. get_publish_runs: 查询最近 quick_post.yml 或简报工作流的运行状态与结果链接。
5. trigger_briefing_workflow: 按需手动触发 market_pulse.yml / daily_briefing.yml / weekly_video.yml。
6. check_gcp_nodes_traffic: 核查 GCP 项目下各 GCE 节点（如 vpn-tw / vpn-jp / vpn-sg）的开关机状态、公网 IP 及出站/入站流量（默认本月累计 MTD，支持 24h / 7d / 30d / 自定义天数）。
"""

mcp = FastMCP(
    name="x-workflow-hub",
    instructions=INSTRUCTIONS,
    stateless_http=True,
    json_response=True,
    streamable_http_path=MCP_PATH,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


# ---------------------------------------------------------------------------
# Tweet validation helpers (aligned with x-tweet-workflow)
# ---------------------------------------------------------------------------

_ASCII_PUNCT_NEAR_CJK = re.compile(r"[\u4e00-\u9fff][,.;:?!]|[,;:?!][\u4e00-\u9fff]")
_CASHTAG_RE = re.compile(r"(?<![A-Za-z0-9_])\$[A-Za-z][A-Za-z0-9._]{0,9}\b")
_HASHTAG_RE = re.compile(r"(?<!\w)#[^\s#]+")
_URL_RE = re.compile(r"https?://\S+")


def _weighted_len(text: str) -> int:
    return sum(1 if ord(ch) <= 0x10FF else 2 for ch in text)


def _tco_weighted_len(text: str) -> int:
    """X counts every URL as 23 weighted chars via t.co shortening."""
    replaced = _URL_RE.sub("x" * 23, text)
    return _weighted_len(replaced)


def _validate_tweet(text: str, quote_url: str = "") -> dict[str, Any]:
    body = text.strip()
    qurl = quote_url.strip()
    full_text = f"{body} {qurl}" if qurl else body

    issues: list[str] = []
    warnings: list[str] = []

    if not body:
        issues.append("推文正文不能为空。")

    if body.startswith("@"):
        issues.append("正文不能以 @ 开头（会被 X 折叠为回复）；请把 @handle 移到句中。")

    raw_wlen = _weighted_len(full_text)
    tco_wlen = _tco_weighted_len(full_text)
    if tco_wlen > 280:
        issues.append(f"超出 X 280 加权字符上限（t.co 折算后 {tco_wlen}/280，原始加权 {raw_wlen}/280）。")
    elif raw_wlen > 280:
        warnings.append(f"含链接原始加权 {raw_wlen}/280，但按 X t.co 23 字符折算为 {tco_wlen}/280（可正常发送）。")

    bad_punct = _ASCII_PUNCT_NEAR_CJK.findall(body)
    if bad_punct:
        issues.append(f"中文正文中混用了半角标点: {bad_punct}，请改为全角中文标点（，。！？：；）。")

    cashtags = _CASHTAG_RE.findall(body)
    if len(cashtags) > 1:
        issues.append(f"检测到 {len(cashtags)} 个 $SYMBOL ({cashtags})；X API 限制最多 1 个，其余代码请去掉 $。")

    hashtags = _HASHTAG_RE.findall(body)
    if hashtags:
        issues.append(f"检测到 #Hashtag ({hashtags})；默认规范禁止堆砌标签，请移除。")

    if qurl:
        if x_thread.status_target(qurl) is None:
            issues.append(f"quote_url 不是有效的 X/Twitter 推文链接: {qurl}")

    return {
        "ok": len(issues) == 0,
        "weighted_length_raw": raw_wlen,
        "weighted_length_tco": tco_wlen,
        "limit": 280,
        "cashtags": cashtags,
        "hashtags": hashtags,
        "issues": issues,
        "warnings": warnings,
        "final_text": full_text,
    }


def _github_headers() -> dict[str, str]:
    if not GITHUB_TOKEN:
        raise RuntimeError("Server 未配置 GITHUB_TOKEN 环境变量，无法调用 GitHub Actions API。")
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "x-workflow-mcp-server",
    }


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


def _render_fxtwitter_article(article: dict[str, Any]) -> str:
    """Render an X Article returned by api.fxtwitter.com into clean Markdown."""
    title = (article.get("title") or "").strip()
    out: list[str] = []
    if title:
        out.append(f"# {title}")

    content = article.get("content") or {}
    blocks = content.get("blocks") if isinstance(content, dict) else None
    if isinstance(blocks, list) and blocks:
        ordered_idx = 0
        for b in blocks:
            if not isinstance(b, dict):
                continue
            btype = b.get("type") or "unstyled"
            text = (b.get("text") or "").strip()
            if not text:
                if btype != "ordered-list-item":
                    ordered_idx = 0
                continue
            if btype == "ordered-list-item":
                ordered_idx += 1
                out.append(f"{ordered_idx}. {text}")
            else:
                ordered_idx = 0
                if btype == "header-one":
                    out.append(f"\n# {text}")
                elif btype == "header-two":
                    out.append(f"\n## {text}")
                elif btype == "header-three":
                    out.append(f"\n### {text}")
                elif btype == "unordered-list-item":
                    out.append(f"- {text}")
                elif btype == "blockquote":
                    out.append(f"> {text}")
                else:
                    out.append(text)
    elif article.get("preview_text"):
        out.append(str(article["preview_text"]).strip())

    return "\n\n".join(out).strip()


def _fetch_via_fxtwitter(screen_name: str, tweet_id: str) -> str | None:
    """Fallback fetcher using api.fxtwitter.com when X syndication is unavailable."""
    handle = screen_name.strip() if screen_name and screen_name != "i" else "i"
    api_url = f"https://api.fxtwitter.com/{handle}/status/{tweet_id}"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; XWorkflowHub/1.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None

    tw = payload.get("tweet") if isinstance(payload, dict) else None
    if not isinstance(tw, dict) or (not tw.get("text") and not tw.get("article")):
        return None

    author = (tw.get("author") or {}).get("screen_name") or handle
    created = tw.get("created_at") or "?"
    likes = tw.get("likes")
    fav_suffix = f" · ♥ {likes}" if isinstance(likes, int) else ""
    lines = [
        f"[x-thread] @{author} / 1 post (fxtwitter fallback) / start={tweet_id}",
        "",
        f"1. {tweet_id} · {created}{fav_suffix}",
        tw.get("text", ""),
    ]

    article = tw.get("article")
    if isinstance(article, dict):
        rendered_article = _render_fxtwitter_article(article)
        if rendered_article:
            lines.extend(["", "[x-article] full content:", rendered_article])

    media = tw.get("media") or {}
    photos = media.get("photos") or []
    for idx, ph in enumerate(photos, 1):
        if isinstance(ph, dict) and ph.get("url"):
            lines.append(f"[photo {idx}] {ph['url']}")

    quote = tw.get("quote")
    if isinstance(quote, dict) and quote.get("text"):
        q_author = (quote.get("author") or {}).get("screen_name") or "?"
        q_id = quote.get("id") or ""
        q_created = quote.get("created_at") or "?"
        lines.extend([
            "",
            "[x-thread] quoted by the thread:",
            f"- @{q_author} ({q_id} · {q_created}):",
            quote.get("text", ""),
        ])

    return "\n".join(lines)


def _fetch_via_vxtwitter(screen_name: str, tweet_id: str) -> str | None:
    """Second fallback fetcher using api.vxtwitter.com when syndication and fxtwitter fail."""
    handle = screen_name.strip() if screen_name and screen_name != "i" else "i"
    api_url = f"https://api.vxtwitter.com/{handle}/status/{tweet_id}"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; XWorkflowHub/1.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None

    if not isinstance(payload, dict) or not payload.get("text"):
        return None

    author = payload.get("user_screen_name") or handle
    created = payload.get("date") or "?"
    likes = payload.get("likes")
    fav_suffix = f" · ♥ {likes}" if isinstance(likes, int) else ""
    lines = [
        f"[x-thread] @{author} / 1 post (vxtwitter fallback) / start={tweet_id}",
        "",
        f"1. {tweet_id} · {created}{fav_suffix}",
        payload.get("text", ""),
    ]

    for idx, media_url in enumerate(payload.get("mediaURLs") or [], 1):
        if isinstance(media_url, str) and media_url:
            lines.append(f"[photo {idx}] {media_url}")

    qrt = payload.get("qrt")
    if isinstance(qrt, dict) and qrt.get("text"):
        q_author = qrt.get("user_screen_name") or "?"
        q_id = qrt.get("tweetID") or ""
        q_created = qrt.get("date") or "?"
        lines.extend([
            "",
            "[x-thread] quoted by the thread:",
            f"- @{q_author} ({q_id} · {q_created}):",
            qrt.get("text", ""),
        ])

    return "\n".join(lines)


@mcp.tool()
async def fetch_x_post(url: str, mode: str = "thread") -> str:
    """Fetch an X (Twitter) post, full author thread, long-form Note, X Article, quoted posts, and public replies.

    Args:
        url: Full X/Twitter status URL (e.g. https://x.com/user/status/123...) or numeric post ID.
        mode: "thread" (default, full thread + quotes + replies + long-form) or "post" (single post, faster).
    """
    target = x_thread.status_target(url.strip())
    if target is None:
        if "/article/" in url:
            return (
                f"错误：暂不支持直接通过 X Article 链接（/i/article/）反查正文：{url}\n"
                "请改传包含该长文章的推文链接（格式：https://x.com/<用户名>/status/<推文ID>），即可拉取完整长文内容。"
            )
        return f"错误：无效的 X/Twitter 链接或推文 ID: {url}"
    screen_name, start_id = target

    def _run() -> str:
        if mode == "post":
            j = x_thread.SYND.fetch(start_id)
            if not j or "__status" in j:
                fb = _fetch_via_fxtwitter(screen_name, start_id) or _fetch_via_vxtwitter(screen_name, start_id)
                if fb:
                    return fb
                return f"错误：推文 {start_id} 无法通过公开接口获取（可能已删除、私密或受限）。"
            p = x_thread.to_tweet(j)
            lines = [
                f"[x-thread] @{p['author']} / 1 post / start={start_id}",
                "",
                f"1. {p['id']} · {p.get('created_at') or '?'}{x_thread._fav_suffix(p)}",
                x_thread.post_text(p),
            ]
            if p["is_note"] or p["is_article"]:
                lines.append("\n[note] 长文在 post 模式下可能截断，如需全文请用 mode='thread'。")
            return "\n".join(lines)

        try:
            thread = x_thread.build(start_id)
        except LookupError:
            fb = _fetch_via_fxtwitter(screen_name, start_id) or _fetch_via_vxtwitter(screen_name, start_id)
            if fb:
                return fb
            return f"错误：推文 {start_id} 无法通过公开接口获取（可能已删除、私密或受限）。"
        return x_thread.render(thread)

    return await asyncio.to_thread(_run)


@mcp.tool()
async def check_tweet_copy(text: str, quote_url: str = "") -> str:
    """Validate tweet copy against X posting rules (weighted length <= 280, full-width Chinese punctuation, no leading @, <=1 cashtag, 0 hashtags).

    Args:
        text: The tweet body text to validate.
        quote_url: Optional X post URL to quote-tweet (appended after a space on the same line).
    """
    result = _validate_tweet(text, quote_url)
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
async def publish_x_post(text: str, quote_url: str = "", dry_run: bool = False) -> str:
    """Publish a tweet to X by dispatching GitHub Actions quick_post.yml in pybo2024/daily-x-briefing.

    Only call this when the user explicitly asks to publish via API. Validates copy first.

    Args:
        text: Final tweet body text.
        quote_url: Optional X status URL to quote-tweet (safely appended after a single space to avoid X API 403).
        dry_run: If true, only validate and return payload without triggering GitHub Actions.
    """
    check = _validate_tweet(text, quote_url)
    if not check["ok"]:
        return json.dumps(
            {"published": False, "reason": "文案校验未通过，已拦截发布。", **check},
            ensure_ascii=False,
            indent=2,
        )

    full_text = check["final_text"]
    if dry_run:
        return json.dumps(
            {
                "published": False,
                "dry_run": True,
                "repo": GITHUB_REPO,
                "workflow": "quick_post.yml",
                "payload_text": full_text,
                "weighted_length_tco": check["weighted_length_tco"],
            },
            ensure_ascii=False,
            indent=2,
        )

    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/quick_post.yml/dispatches"
    payload = {"ref": GITHUB_BRANCH, "inputs": {"text": full_text}}

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(api_url, headers=_github_headers(), json=payload)

    if resp.status_code != 204:
        return json.dumps(
            {
                "published": False,
                "status_code": resp.status_code,
                "error": resp.text[:1000],
            },
            ensure_ascii=False,
            indent=2,
        )

    return json.dumps(
        {
            "published": True,
            "message": "已成功触发 quick_post.yml，请约 30-60 秒后调用 get_publish_runs 确认最终结果。",
            "repo": GITHUB_REPO,
            "actions_url": f"https://github.com/{GITHUB_REPO}/actions/workflows/quick_post.yml",
            "text": full_text,
            "weighted_length_tco": check["weighted_length_tco"],
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
async def get_publish_runs(workflow: str = "quick_post.yml", limit: int = 5) -> str:
    """Check recent GitHub Actions runs for X publishing or briefing workflows.

    Args:
        workflow: Workflow filename (quick_post.yml, daily_briefing.yml, market_pulse.yml, weekly_video.yml) or "all".
        limit: Number of recent runs to return (1-10, default 5).
    """
    limit = max(1, min(limit, 10))
    wf = workflow.strip()
    if wf == "all":
        api_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/runs?per_page={limit}"
    else:
        if wf not in ALLOWED_WORKFLOWS:
            return f"错误：不支持的 workflow `{wf}`，可选：{sorted(ALLOWED_WORKFLOWS)} 或 `all`。"
        api_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{wf}/runs?per_page={limit}"

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(api_url, headers=_github_headers())

    if resp.status_code != 200:
        return json.dumps(
            {"ok": False, "status_code": resp.status_code, "error": resp.text[:1000]},
            ensure_ascii=False,
            indent=2,
        )

    runs = []
    for r in resp.json().get("workflow_runs", [])[:limit]:
        runs.append(
            {
                "id": r.get("id"),
                "name": r.get("name"),
                "status": r.get("status"),
                "conclusion": r.get("conclusion"),
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
                "html_url": r.get("html_url"),
            }
        )
    return json.dumps({"ok": True, "repo": GITHUB_REPO, "runs": runs}, ensure_ascii=False, indent=2)


@mcp.tool()
async def trigger_briefing_workflow(workflow: str = "market_pulse.yml") -> str:
    """Manually trigger one of the scheduled briefing workflows in pybo2024/daily-x-briefing.

    Args:
        workflow: One of market_pulse.yml, daily_briefing.yml, weekly_video.yml.
    """
    wf = workflow.strip()
    allowed = {"market_pulse.yml", "daily_briefing.yml", "weekly_video.yml"}
    if wf not in allowed:
        return f"错误：仅允许触发 {sorted(allowed)}。"

    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{wf}/dispatches"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(api_url, headers=_github_headers(), json={"ref": GITHUB_BRANCH})

    if resp.status_code != 204:
        return json.dumps(
            {"triggered": False, "status_code": resp.status_code, "error": resp.text[:1000]},
            ensure_ascii=False,
            indent=2,
        )

    return json.dumps(
        {
            "triggered": True,
            "workflow": wf,
            "actions_url": f"https://github.com/{GITHUB_REPO}/actions/workflows/{wf}",
        },
        ensure_ascii=False,
        indent=2,
    )


async def _get_gcp_access_token(client: httpx.AsyncClient) -> str:
    env_tok = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok
    resp = await client.get(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={"Metadata-Flavor": "Google"},
        timeout=5.0,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


async def _query_monitoring_bytes(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    metric_type: str,
    start_iso: str,
    end_iso: str,
    alignment_seconds: int,
) -> dict[str, int]:
    totals: dict[str, int] = {}
    page_token = ""
    while True:
        params = {
            "filter": f'metric.type="{metric_type}"',
            "interval.startTime": start_iso,
            "interval.endTime": end_iso,
            "aggregation.alignmentPeriod": f"{alignment_seconds}s",
            "aggregation.perSeriesAligner": "ALIGN_SUM",
        }
        if page_token:
            params["pageToken"] = page_token
        url = f"https://monitoring.googleapis.com/v3/projects/{GCP_PROJECT}/timeSeries?{urlencode(params)}"
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        for ts in data.get("timeSeries") or []:
            name = (ts.get("metric") or {}).get("labels", {}).get("instance_name") or (
                ts.get("resource") or {}
            ).get("labels", {}).get("instance_id", "unknown")
            val = sum(int(p.get("value", {}).get("int64Value", 0)) for p in ts.get("points") or [])
            totals[name] = totals.get(name, 0) + val
        page_token = data.get("nextPageToken") or ""
        if not page_token:
            break
    return totals


@mcp.tool()
async def check_gcp_nodes_traffic(period: str = "mtd", days: int = 0) -> str:
    """Check GCP Compute Engine node status, external IPs, and network traffic (sent/received GB).

    Uses Cloud Run's built-in GCP service account credentials to query Compute Engine & Cloud Monitoring.

    Args:
        period: Time range preset: "mtd" (month-to-date UTC, default), "24h", "7d", or "30d".
        days: Optional positive integer (1-90). If > 0, overrides period to query the last N days.
    """
    now = datetime.datetime.now(datetime.timezone.utc)
    p = period.strip().lower()
    if days and days > 0:
        days = max(1, min(days, 90))
        start = now - datetime.timedelta(days=days)
        label = f"last_{days}d"
        align = 3600 if days <= 2 else 86400
    elif p == "24h":
        start = now - datetime.timedelta(hours=24)
        label = "last_24h"
        align = 3600
    elif p == "7d":
        start = now - datetime.timedelta(days=7)
        label = "last_7d"
        align = 86400
    elif p == "30d":
        start = now - datetime.timedelta(days=30)
        label = "last_30d"
        align = 86400
    else:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        label = "mtd_utc"
        align = 86400

    start_iso = start.isoformat().replace("+00:00", "Z")
    end_iso = now.isoformat().replace("+00:00", "Z")

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            token = await _get_gcp_access_token(client)
            headers = {"Authorization": f"Bearer {token}"}

            inst_url = f"https://compute.googleapis.com/compute/v1/projects/{GCP_PROJECT}/aggregated/instances"
            inst_task = client.get(inst_url, headers=headers)
            sent_task = _query_monitoring_bytes(
                client,
                headers,
                "compute.googleapis.com/instance/network/sent_bytes_count",
                start_iso,
                end_iso,
                align,
            )
            recv_task = _query_monitoring_bytes(
                client,
                headers,
                "compute.googleapis.com/instance/network/received_bytes_count",
                start_iso,
                end_iso,
                align,
            )
            inst_resp, sent_map, recv_map = await asyncio.gather(inst_task, sent_task, recv_task)
            inst_resp.raise_for_status()
            inst_data = inst_resp.json()
    except Exception as exc:
        return json.dumps({"ok": False, "project": GCP_PROJECT, "error": str(exc)}, ensure_ascii=False, indent=2)

    nodes: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    active_nodes: list[str] = []

    for zone_key, zdata in (inst_data.get("items") or {}).items():
        zone = zone_key.split("/")[-1]
        for inst in zdata.get("instances") or []:
            name = inst.get("name", "unknown")
            seen_names.add(name)
            status = inst.get("status", "UNKNOWN")
            if status == "RUNNING":
                active_nodes.append(name)
            nat_ip = None
            for ni in inst.get("networkInterfaces") or []:
                for ac in ni.get("accessConfigs") or []:
                    if ac.get("natIP"):
                        nat_ip = ac["natIP"]
            sent_b = sent_map.get(name, 0)
            recv_b = recv_map.get(name, 0)
            nodes.append(
                {
                    "name": name,
                    "zone": zone,
                    "status": status,
                    "external_ip": nat_ip,
                    "sent_gb": round(sent_b / (1024**3), 3),
                    "received_gb": round(recv_b / (1024**3), 3),
                    "total_gb": round((sent_b + recv_b) / (1024**3), 3),
                }
            )

    # Include any deleted/unlisted instances that still had traffic in the window
    for name in sorted((set(sent_map) | set(recv_map)) - seen_names):
        sent_b = sent_map.get(name, 0)
        recv_b = recv_map.get(name, 0)
        nodes.append(
            {
                "name": name,
                "zone": None,
                "status": "DELETED_OR_OTHER",
                "external_ip": None,
                "sent_gb": round(sent_b / (1024**3), 3),
                "received_gb": round(recv_b / (1024**3), 3),
                "total_gb": round((sent_b + recv_b) / (1024**3), 3),
            }
        )

    nodes.sort(key=lambda x: x["name"])
    total_sent_gb = round(sum(sent_map.values()) / (1024**3), 3)
    total_recv_gb = round(sum(recv_map.values()) / (1024**3), 3)

    result: dict[str, Any] = {
        "ok": True,
        "project": GCP_PROJECT,
        "period": label,
        "start_utc": start_iso,
        "end_utc": end_iso,
        "active_nodes": active_nodes,
        "nodes": nodes,
        "summary": {
            "total_sent_gb": total_sent_gb,
            "total_received_gb": total_recv_gb,
            "total_gb": round(total_sent_gb + total_recv_gb, 3),
            "note": "GCP 计费重点看 sent_gb（出站流量 Egress），入站通常免费。",
        },
    }
    if len(active_nodes) > 1:
        result["warning"] = f"当前有 {len(active_nodes)} 台节点同时处于 RUNNING 状态（{active_nodes}），注意单节点互斥规则以防超支！"

    return json.dumps(result, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# ASGI app: /health + constant-time path gate -> FastMCP Streamable HTTP
# ---------------------------------------------------------------------------


async def health(_request: Request) -> Response:
    return JSONResponse(
        {
            "status": "ok",
            "service": "x-workflow-hub",
            "repo": GITHUB_REPO,
            "github_configured": bool(GITHUB_TOKEN),
        }
    )


mcp_asgi = mcp.streamable_http_app()


@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    async with mcp.session_manager.run():
        yield


base_app = Starlette(
    routes=[Route("/health", health, methods=["GET"])],
    lifespan=lifespan,
)


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        await base_app(scope, receive, send)
        return

    if scope["type"] == "http":
        path = scope.get("path", "")
        if path == "/health":
            await base_app(scope, receive, send)
            return
        if hmac.compare_digest(path, MCP_PATH):
            await mcp_asgi(scope, receive, send)
            return
        resp = JSONResponse({"error": "Not Found"}, status_code=404)
        await resp(scope, receive, send)
        return

    resp = Response("Unsupported scope", status_code=400)
    await resp(scope, receive, send)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    masked = f"/mcp-{_RAW_SECRET[:4]}...{_RAW_SECRET[-4:]}" if len(_RAW_SECRET) >= 8 else "/mcp-***"
    print(f"[x-workflow-hub] Listening on 0.0.0.0:{port} (MCP path: {masked}, health: /health)")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
