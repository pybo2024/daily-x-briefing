#!/usr/bin/env python3
"""Fetch a blogger's weekly X posts via Apify, summarize with Gemini, and upload Markdown to Google Drive."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ACTOR_ID = "altimis~scweet"
FALLBACK_ACTOR_ID = "xquik~x-tweet-scraper"
DEFAULT_DRIVE_ROOT_ID = "1WQJi_JuqApWBUFCL1Uy4X8S0nN9XT1V_"
BJT = dt.timezone(dt.timedelta(hours=8))


def parse_dt_bjt(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y").astimezone(BJT)


def normalize_scweet_item(raw: dict) -> dict:
    """Normalize altimis~scweet output row into the archive script's common tweet schema."""
    tw = raw.get("tweet") if isinstance(raw.get("tweet"), dict) else {}
    raw_id = str(tw.get("rest_id") or raw.get("id") or "")
    tid = raw_id.removeprefix("tweet-")
    created_at = tw.get("created_at") or raw.get("created_at") or ""
    media = tw.get("media") if isinstance(tw.get("media"), list) else []
    view_raw = raw.get("view_count") if raw.get("view_count") is not None else tw.get("view_count")
    try:
        view_count = int(view_raw) if view_raw is not None and str(view_raw).strip() != "" else 0
    except (ValueError, TypeError):
        view_count = 0
    return {
        "id": tid,
        "url": raw.get("tweet_url") or tw.get("tweet_url") or "",
        "createdAt": created_at,
        "text": raw.get("text") or tw.get("text") or "",
        "likeCount": int(raw.get("favorite_count") or tw.get("favorite_count") or 0),
        "retweetCount": int(raw.get("retweet_count") or tw.get("retweet_count") or 0),
        "replyCount": int(raw.get("reply_count") or tw.get("reply_count") or 0),
        "quoteCount": int(raw.get("quote_count") or tw.get("quote_count") or 0),
        "viewCount": view_count,
        "media": media,
        "isReply": bool(raw.get("is_reply")),
        "isQuote": bool(raw.get("is_quote") or tw.get("is_quote_status")),
    }


def apify_search(
    token: str,
    terms: list[str],
    max_items: int = 50,
    retries: int = 2,
    actor_id: str = ACTOR_ID,
    since_date: str = "",
    until_date: str = "",
) -> list[dict]:
    url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items?timeout=150"
    if actor_id == "altimis~scweet":
        body_dict: dict = {
            "scrape": "tweets",
            "search_terms": terms,
            "search_sort": "Latest",
            "max_items": max(100, max_items),
        }
        if since_date:
            body_dict["since"] = since_date
        if until_date:
            body_dict["until"] = until_date
    else:
        body_dict = {
            "searchTerms": terms,
            "maxItems": min(max_items, 50),
            "queryType": "Latest",
        }
    payload = json.dumps(body_dict).encode("utf-8")
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=160) as resp:
                rows = json.loads(resp.read().decode("utf-8"))
            if not isinstance(rows, list):
                return []
            if actor_id == "altimis~scweet":
                return [normalize_scweet_item(r) for r in rows if isinstance(r, dict)]
            return rows
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt + 1 < retries:
                wait_s = 5 * (attempt + 1)
                print(f"[Archive] Apify request error ({exc}), retrying in {wait_s}s...")
                time.sleep(wait_s)
            else:
                raise
    return []


def fetch_weekly_tweets(
    handle: str,
    start_date: dt.date,
    end_date: dt.date,
    apify_token: str,
    actor_id: str = ACTOR_ID,
) -> list[dict]:
    """Fetch weekly tweets; scweet runs in a single fast range query, xquik runs day-by-day."""
    seen: dict[str, dict] = {}
    if actor_id == "altimis~scweet":
        q = f"from:{handle} -filter:replies"
        batch = apify_search(
            apify_token,
            [q],
            max_items=200,
            actor_id=actor_id,
            since_date=(start_date - dt.timedelta(days=1)).isoformat(),
            until_date=(end_date + dt.timedelta(days=1)).isoformat(),
        )
        for it in batch:
            tid = str(it.get("id") or "")
            if tid:
                seen[tid] = it
    else:
        cur = start_date
        while cur <= end_date:
            nxt = cur + dt.timedelta(days=1)
            q = f"from:{handle} since:{cur.isoformat()} until:{nxt.isoformat()} -filter:replies"
            batch = apify_search(apify_token, [q], max_items=50, actor_id=actor_id)
            for it in batch:
                tid = str(it.get("id") or "")
                if tid:
                    seen[tid] = it
            cur = nxt

    items = [
        it for it in seen.values()
        if it.get("createdAt") and start_date <= parse_dt_bjt(it["createdAt"]).date() <= end_date
    ]
    items.sort(key=lambda x: parse_dt_bjt(x["createdAt"]))
    return items


def summarize_with_gemini(handle: str, start_date: dt.date, end_date: dt.date, items: list[dict]) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not items:
        return None

    corpus_lines = []
    for it in items:
        t = parse_dt_bjt(it["createdAt"]).strftime("%m-%d %H:%M")
        likes = int(it.get("likeCount") or 0)
        txt = (it.get("text") or "").strip().replace("\n", " ")
        corpus_lines.append(f"[{t} | ❤️{likes}] {txt}")
    corpus = "\n".join(corpus_lines)[:28000]

    prompt = (
        f"以下是 X 博主 @{handle} 在 {start_date.isoformat()} 至 {end_date.isoformat()}（北京时间）"
        f"发布的全部 {len(items)} 条推文。请用简洁、客观、有信息密度的中文整理出“## 本周核心观点与交易复盘摘要”，"
        f"按 3–5 个核心主题分点总结（每个主题 2–3 条要点），保留具体价格点位、标的符号与交易纪律细节，"
        f"不要虚构原文未提及的内容，直接输出 Markdown：\n\n{corpus}"
    )

    models = [
        m.strip()
        for m in [os.environ.get("GEMINI_SUMMARY_MODEL", ""), "gemini-3.8-flash", "gemini-3.5-flash-lite"]
        if m.strip()
    ]
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 2048},
    }).encode("utf-8")
    for model in dict.fromkeys(models):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            if not text.startswith("## "):
                text = "## 本周核心观点与交易复盘摘要\n\n" + text
            return text
        except Exception as exc:
            print(f"[Archive] Gemini summary failed on {model} ({exc})")
    return None


def extract_media_urls(item: dict) -> list[tuple[str, str]]:
    """Return list of (media_type, media_url_https) attached to a tweet."""
    ext = item.get("extendedEntities") or {}
    ent = item.get("entities") or {}
    raw = item.get("media") or ext.get("media") or ent.get("media") or []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in raw:
        if isinstance(m, str):
            url = m.strip()
            if url and url not in seen:
                seen.add(url)
                out.append(("photo", url))
            continue
        if not isinstance(m, dict):
            continue
        url = (m.get("mediaUrl") or m.get("media_url_https") or m.get("media_url") or "").strip()
        if url and url not in seen:
            seen.add(url)
            out.append((str(m.get("type") or "photo"), url))
    return out


def drive_list_folder_files(access_token: str, folder_id: str) -> dict[str, str]:
    """Return {filename: file_id} for all non-trashed files in a Drive folder."""
    existing: dict[str, str] = {}
    page_token = ""
    while True:
        q = urllib.parse.quote(f"'{folder_id}' in parents and trashed = false")
        url = (
            f"https://www.googleapis.com/drive/v3/files?q={q}"
            f"&pageSize=1000&fields=nextPageToken,files(id,name)"
        )
        if page_token:
            url += f"&pageToken={urllib.parse.quote(page_token)}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for f in data.get("files", []):
            existing[f["name"]] = f["id"]
        page_token = data.get("nextPageToken") or ""
        if not page_token:
            break
    return existing


def sync_tweet_images_to_drive(
    access_token: str,
    parent_folder_id: str,
    start_date: dt.date,
    end_date: dt.date,
    items: list[dict],
) -> tuple[str | None, dict[str, list[tuple[str, str]]]]:
    """Download attached tweet photos and upload to images_START_to_END/ subfolder.

    Returns (images_folder_id, {tweet_id: [(filename, drive_view_url), ...]}).
    """
    media_entries: list[tuple[str, str, str, str]] = []
    for it in items:
        tid = str(it.get("id") or "")
        if not tid:
            continue
        medias = extract_media_urls(it)
        if not medias:
            continue
        stamp = parse_dt_bjt(it["createdAt"]).strftime("%Y-%m-%d_%H%M")
        for idx, (_mtype, murl) in enumerate(medias, 1):
            parsed = urllib.parse.urlparse(murl)
            ext = Path(parsed.path).suffix.lower()
            if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                ext = ".jpg"
            fname = f"{stamp}_{tid}_{idx}{ext}"
            media_entries.append((tid, fname, murl, ext))

    if not media_entries:
        return None, {}

    img_folder_name = f"images_{start_date.isoformat()}_to_{end_date.isoformat()}"
    img_folder_id = drive_ensure_folder(access_token, parent_folder_id, img_folder_name)
    existing = drive_list_folder_files(access_token, img_folder_id)

    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }
    tweet_images: dict[str, list[tuple[str, str]]] = defaultdict(list)
    uploaded = 0
    reused = 0
    for tid, fname, murl, ext in media_entries:
        if fname in existing:
            fid = existing[fname]
            tweet_images[tid].append((fname, f"https://drive.google.com/file/d/{fid}/view"))
            reused += 1
            continue
        try:
            dl_req = urllib.request.Request(murl, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(dl_req, timeout=25) as resp:
                img_bytes = resp.read()
            fid = drive_upload_bytes(
                access_token,
                img_folder_id,
                fname,
                img_bytes,
                mime_type=mime_map.get(ext, "image/jpeg"),
                existing_file_id=None,
            )
            existing[fname] = fid
            tweet_images[tid].append((fname, f"https://drive.google.com/file/d/{fid}/view"))
            uploaded += 1
        except Exception as exc:
            print(f"[Archive] Failed to archive image {fname} ({murl}): {exc}")

    print(
        f"[Archive] Images in {img_folder_name}/ ({img_folder_id}): "
        f"{uploaded} uploaded, {reused} existing"
    )
    return img_folder_id, dict(tweet_images)


def render_markdown(
    handle: str,
    start_date: dt.date,
    end_date: dt.date,
    items: list[dict],
    summary: str | None = None,
    tweet_images: dict[str, list[tuple[str, str]]] | None = None,
    img_folder_name: str | None = None,
) -> str:
    tweet_images = tweet_images or {}
    by_day: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        by_day[parse_dt_bjt(it["createdAt"]).strftime("%Y-%m-%d")].append(it)

    total_likes = sum(int(it.get("likeCount") or 0) for it in items)
    total_views = sum(int(it.get("viewCount") or 0) for it in items)
    total_images = sum(len(v) for v in tweet_images.values())
    top10 = sorted(items, key=lambda x: int(x.get("likeCount") or 0), reverse=True)[:10]

    lines = [
        f"# @{handle} 周度发言整理（{start_date.isoformat()} 至 {end_date.isoformat()}）",
        "",
        f"- **统计周期**：{start_date.isoformat()} – {end_date.isoformat()}（北京时间，不含回复帖）",
        f"- **收录推文数**：{len(items)} 条",
        f"- **总点赞 / 总浏览**：❤️ {total_likes:,} / 👁️ {total_views:,}",
        f"- **每日分布**：" + (" | ".join(f"{d}（{len(by_day[d])}条）" for d in sorted(by_day)) or "无"),
    ]
    if total_images > 0 and img_folder_name:
        lines.append(f"- **已归档配图**：{total_images} 张（保存在同目录 `{img_folder_name}/` 文件夹）")
    lines.append("")

    if summary:
        lines.extend([summary.strip(), ""])

    lines.extend(["## 本周高赞 Top 10", ""])
    for idx, it in enumerate(top10, 1):
        tid = str(it.get("id") or "")
        t = parse_dt_bjt(it["createdAt"]).strftime("%m-%d %H:%M")
        likes = int(it.get("likeCount") or 0)
        views = int(it.get("viewCount") or 0)
        url = it.get("url") or it.get("twitterUrl") or ""
        txt = (it.get("text") or "").strip().replace("\n", "\n> ")
        lines.append(f"### {idx}. [{t}] ❤️ {likes} · 👁️ {views:,}")
        lines.append(f"> {txt}")
        imgs = tweet_images.get(tid, [])
        if imgs:
            lines.append("")
            for img_i, (fname, flink) in enumerate(imgs, 1):
                if img_folder_name:
                    lines.append(f"![配图 {img_i}]({img_folder_name}/{fname})")
                lines.append(f"- 云盘原图 {img_i}：[{fname}]({flink})")
        if url:
            lines.append(f"- 原推：{url}")
        lines.append("")

    lines.extend(["---", "", "## 每日完整发言归档", ""])
    for day in sorted(by_day):
        posts = by_day[day]
        lines.append(f"### {day}（共 {len(posts)} 条）")
        lines.append("")
        for i, it in enumerate(posts, 1):
            tid = str(it.get("id") or "")
            t = parse_dt_bjt(it["createdAt"]).strftime("%H:%M")
            likes = int(it.get("likeCount") or 0)
            views = int(it.get("viewCount") or 0)
            url = it.get("url") or it.get("twitterUrl") or ""
            txt = (it.get("text") or "").strip()
            lines.append(f"#### {i}. {t}（❤️ {likes} · 👁️ {views:,}）")
            lines.append("")
            lines.append(txt)
            imgs = tweet_images.get(tid, [])
            if imgs:
                lines.append("")
                for img_i, (fname, flink) in enumerate(imgs, 1):
                    if img_folder_name:
                        lines.append(f"![配图 {img_i}]({img_folder_name}/{fname})")
                    lines.append(f"- 云盘原图 {img_i}：[{fname}]({flink})")
            if url:
                lines.append("")
                lines.append(f"链接：{url}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def refresh_drive_access_token() -> str:
    data = urllib.parse.urlencode({
        "client_id": os.environ["GDRIVE_CLIENT_ID"],
        "client_secret": os.environ["GDRIVE_CLIENT_SECRET"],
        "refresh_token": os.environ["GDRIVE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode("utf-8")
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

    meta = json.dumps({
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
        "parents": [parent_id],
    }).encode("utf-8")
    req2 = urllib.request.Request(
        "https://www.googleapis.com/drive/v3/files?fields=id",
        data=meta,
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req2, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["id"]


def drive_upload_bytes(
    access_token: str,
    folder_id: str,
    fname: str,
    content: bytes,
    mime_type: str,
    existing_file_id: str | None = None,
) -> str:
    if existing_file_id:
        upd = urllib.request.Request(
            f"https://www.googleapis.com/upload/drive/v3/files/{existing_file_id}?uploadType=media",
            data=content,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": mime_type},
            method="PATCH",
        )
        with urllib.request.urlopen(upd, timeout=30) as resp:
            resp.read()
        return existing_file_id

    boundary = "----BloggerWeeklyArchiveBoundary"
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
        return json.loads(resp.read().decode("utf-8"))["id"]


def drive_upload_or_update(access_token: str, folder_id: str, file_path: Path) -> str:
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
        fid = drive_upload_bytes(
            access_token, folder_id, fname, content, "text/markdown; charset=utf-8", existing_file_id=files[0]["id"]
        )
        return f"updated:{fid}"
    fid = drive_upload_bytes(
        access_token, folder_id, fname, content, "text/markdown; charset=utf-8", existing_file_id=None
    )
    return f"created:{fid}"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--handle", default="TingHu888")
    p.add_argument("--start-date", default="", help="YYYY-MM-DD (default: 6 days before end-date)")
    p.add_argument("--end-date", default="", help="YYYY-MM-DD (default: today BJT)")
    p.add_argument("--folder-name", default="", help="Drive subfolder under 美股发推/ (default: <handle>周报)")
    args = p.parse_args()

    handle = args.handle.strip().lstrip("@")
    today_bjt = dt.datetime.now(BJT).date()
    end_date = dt.date.fromisoformat(args.end_date) if args.end_date.strip() else today_bjt
    start_date = dt.date.fromisoformat(args.start_date) if args.start_date.strip() else (end_date - dt.timedelta(days=6))
    folder_name = args.folder_name.strip() or f"{handle}周报"

    apify_token = os.environ["APIFY_TOKEN"].strip()
    items: list[dict] = []
    try:
        items = fetch_weekly_tweets(handle, start_date, end_date, apify_token, actor_id=ACTOR_ID)
    except Exception as exc:
        print(f"[Archive] Primary actor {ACTOR_ID} failed for @{handle} ({exc})")

    if not items:
        print(f"[Archive] Primary actor returned 0 tweets for @{handle}, falling back to {FALLBACK_ACTOR_ID}...")
        try:
            items = fetch_weekly_tweets(handle, start_date, end_date, apify_token, actor_id=FALLBACK_ACTOR_ID)
        except Exception as exc:
            print(f"[Archive] Fallback actor {FALLBACK_ACTOR_ID} failed for @{handle} ({exc})")
    print(f"[Archive] Fetched {len(items)} tweets for @{handle} ({start_date} .. {end_date})")
    if not items:
        print(f"[Archive] Skipping Drive upload for @{handle} to avoid overwriting existing archive with 0 tweets.")
        return

    access_token = refresh_drive_access_token()
    root_id = os.environ.get("GDRIVE_ROOT_FOLDER_ID", DEFAULT_DRIVE_ROOT_ID).strip() or DEFAULT_DRIVE_ROOT_ID
    folder_id = drive_ensure_folder(access_token, root_id, folder_name)

    img_folder_name = f"images_{start_date.isoformat()}_to_{end_date.isoformat()}"
    _img_fid, tweet_images = sync_tweet_images_to_drive(
        access_token, folder_id, start_date, end_date, items
    )

    summary = summarize_with_gemini(handle, start_date, end_date, items)
    md = render_markdown(
        handle,
        start_date,
        end_date,
        items,
        summary=summary,
        tweet_images=tweet_images,
        img_folder_name=img_folder_name,
    )

    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"{handle}_周报_{start_date.isoformat()}_to_{end_date.isoformat()}.md"
    out_path.write_text(md, encoding="utf-8")
    print(f"[Archive] Wrote {out_path} ({len(md)} bytes)")

    status = drive_upload_or_update(access_token, folder_id, out_path)
    print(f"[Archive] Google Drive {folder_name}/ ({folder_id}) -> {out_path.name} ({status})")

    img_count = sum(len(v) for v in tweet_images.values())
    summary_path = out_dir / "archive_summary.jsonl"
    rec = {
        "handle": handle,
        "folder": folder_name,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "tweets": len(items),
        "images": img_count,
        "run_id": os.environ.get("GITHUB_RUN_ID", "").strip() or "manual",
    }
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
