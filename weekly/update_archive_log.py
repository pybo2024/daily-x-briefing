#!/usr/bin/env python3
"""Append the current run's blogger archive summary table into 美股发推/推主周报归档日志.md in-place."""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from archive_blogger_weekly import (
    DEFAULT_DRIVE_ROOT_ID,
    drive_list_folder_files,
    drive_upload_or_update,
    refresh_drive_access_token,
)

LOG_FILENAME = "推主周报归档日志.md"
HEADER = (
    "# 推主周报归档日志\n\n"
    "> 每周归档完成后自动追加至本文件（原地更新，不新建副本）。\n"
)


def drive_download_text(access_token: str, file_id: str) -> str:
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def main() -> None:
    summary_path = Path("output/archive_summary.jsonl")
    if not summary_path.exists():
        print("[ArchiveLog] No output/archive_summary.jsonl found, skipping.")
        return

    rows = [
        json.loads(line)
        for line in summary_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        print("[ArchiveLog] Summary file is empty, skipping.")
        return

    start_date = rows[0].get("start_date", "")
    end_date = rows[0].get("end_date", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip() or "manual"

    lines = [
        f"\n## {start_date} ~ {end_date}\n",
        "| 推主 | 文件夹 | 推文数 | 配图数 | 来源运行 |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        handle = r.get("handle", "")
        folder = r.get("folder", "")
        tweets = r.get("tweets", 0)
        images = r.get("images", 0)
        rid = r.get("run_id") or run_id
        lines.append(f"| @{handle} | {folder} | {tweets} 条 | {images} 张 | `{rid}` |")
    section = "\n".join(lines) + "\n"

    access_token = refresh_drive_access_token()
    root_id = os.environ.get("GDRIVE_ROOT_FOLDER_ID", DEFAULT_DRIVE_ROOT_ID).strip() or DEFAULT_DRIVE_ROOT_ID
    existing = drive_list_folder_files(access_token, root_id)

    if LOG_FILENAME in existing:
        current = drive_download_text(access_token, existing[LOG_FILENAME]).rstrip() + "\n"
    else:
        current = HEADER

    updated = current + section
    out_path = Path("output") / LOG_FILENAME
    out_path.parent.mkdir(exist_ok=True)
    out_path.write_text(updated, encoding="utf-8")

    status = drive_upload_or_update(access_token, root_id, out_path)
    print(f"[ArchiveLog] Updated {LOG_FILENAME} ({status})")


if __name__ == "__main__":
    main()
