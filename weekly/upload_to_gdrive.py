"""Archive generated weekly videos into Google Drive under 美股发推/YYYY年/M月/YYYY-MM-DD/.

Supports two backends automatically:
1. Local `gdrive` CLI (when available and signed in).
2. Google Drive REST API via OAuth refresh token secrets (zero extra pip dependencies):
   - GDRIVE_CLIENT_ID
   - GDRIVE_CLIENT_SECRET
   - GDRIVE_REFRESH_TOKEN
   - GDRIVE_ROOT_FOLDER_ID (defaults to 美股发推/ folder ID)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_ROOT_FOLDER_ID = "1WQJi_JuqApWBUFCL1Uy4X8S0nN9XT1V_"
SHANGHAI_TZ = timezone(timedelta(hours=8))


def _date_hierarchy(date_folder: str) -> list[str]:
    """Return ['YYYY年', 'M月', 'YYYY-MM-DD'] for a YYYY-MM-DD date string."""
    parts = date_folder.split("-")
    if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
        return [f"{int(parts[0])}年", f"{int(parts[1])}月", date_folder]
    return [date_folder]


def _ensure_subfolder_cli(parent_id: str, folder_name: str) -> str | None:
    ls_proc = subprocess.run(
        ["gdrive", "readonly", "ls", parent_id, "--json"],
        capture_output=True,
        text=True,
    )
    if ls_proc.returncode != 0:
        return None
    try:
        items = json.loads(ls_proc.stdout)
        if isinstance(items, dict):
            items = items.get("files") or items.get("items") or []
        for item in items:
            if item.get("name") == folder_name and "folder" in str(item.get("mimeType", "")):
                return item.get("id")
    except Exception:
        pass

    mk_proc = subprocess.run(
        ["gdrive", "mutate", "mkdir", folder_name, "--parent", parent_id],
        capture_output=True,
        text=True,
    )
    if mk_proc.returncode != 0:
        return None
    ls_after = subprocess.run(
        ["gdrive", "readonly", "ls", parent_id, "--json"],
        capture_output=True,
        text=True,
    )
    if ls_after.returncode != 0:
        return None
    try:
        items = json.loads(ls_after.stdout)
        if isinstance(items, dict):
            items = items.get("files") or items.get("items") or []
        for item in items:
            if item.get("name") == folder_name and "folder" in str(item.get("mimeType", "")):
                return item.get("id")
    except Exception:
        return None
    return None


def _upload_via_gdrive_cli(file_path: Path, root_folder_id: str, date_folder: str) -> bool:
    if not shutil.which("gdrive"):
        return False

    segments = _date_hierarchy(date_folder)
    current_id = root_folder_id
    for seg in segments:
        next_id = _ensure_subfolder_cli(current_id, seg)
        if not next_id:
            return False
        current_id = next_id

    up_proc = subprocess.run(
        ["gdrive", "mutate", "upload", str(file_path), "--parent", current_id],
        capture_output=True,
        text=True,
    )
    if up_proc.returncode == 0:
        rel = "/".join(segments)
        print(f"[GDRIVE] Uploaded {file_path.name} -> 美股发推/{rel}/ via gdrive CLI")
        return True
    print(f"[GDRIVE] gdrive CLI upload failed: {up_proc.stderr.strip()}")
    return False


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


def _ensure_date_folder_api(token: str, root_folder_id: str, date_folder: str) -> str:
    current_id = root_folder_id
    for seg in _date_hierarchy(date_folder):
        current_id = _ensure_single_folder_api(token, current_id, seg)
    return current_id


def _upload_resumable_api(token: str, file_path: Path, parent_id: str) -> str:
    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    file_bytes = file_path.read_bytes()

    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name",
        data=json.dumps({"name": file_path.name, "parents": [parent_id]}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(len(file_bytes)),
        },
        method="POST",
    )
    with urllib.request.urlopen(init_req, timeout=30) as resp:
        upload_url = resp.headers["Location"]

    put_req = urllib.request.Request(
        upload_url,
        data=file_bytes,
        headers={
            "Content-Type": mime_type,
            "Content-Length": str(len(file_bytes)),
        },
        method="PUT",
    )
    with urllib.request.urlopen(put_req, timeout=300) as resp:
        created = json.loads(resp.read().decode("utf-8"))
        return created.get("id", "")


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload weekly video to Google Drive 美股发推/YYYY年/M月/YYYY-MM-DD/")
    parser.add_argument("--file", type=Path, required=True, help="Local file (e.g. MP4) to upload")
    parser.add_argument("--date", default="", help="Date subfolder YYYY-MM-DD (defaults to today in Asia/Shanghai)")
    parser.add_argument(
        "--root-folder-id",
        default=os.environ.get("GDRIVE_ROOT_FOLDER_ID", DEFAULT_ROOT_FOLDER_ID),
        help="Google Drive root folder ID (美股发推/)",
    )
    parser.add_argument(
        "--skip-if-unconfigured",
        action="store_true",
        help="Exit 0 with guidance if Drive credentials are not configured",
    )
    args = parser.parse_args()

    file_path = args.file.resolve()
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    date_folder = args.date.strip() or datetime.now(SHANGHAI_TZ).strftime("%Y-%m-%d")

    # 1. Try local gdrive CLI first
    if _upload_via_gdrive_cli(file_path, args.root_folder_id, date_folder):
        return

    # 2. Try OAuth refresh token secrets (GitHub Actions)
    client_id = os.environ.get("GDRIVE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN", "").strip()
    if client_id and client_secret and refresh_token:
        token = _get_oauth_access_token(client_id, client_secret, refresh_token)
        folder_id = _ensure_date_folder_api(token, args.root_folder_id, date_folder)
        file_id = _upload_resumable_api(token, file_path, folder_id)
        rel = "/".join(_date_hierarchy(date_folder))
        print(f"[GDRIVE] Uploaded {file_path.name} -> 美股发推/{rel}/ (file_id={file_id})")
        return

    msg = (
        "[GDRIVE] Skipping Google Drive upload: configure GDRIVE_CLIENT_ID, "
        "GDRIVE_CLIENT_SECRET, and GDRIVE_REFRESH_TOKEN in GitHub Secrets to enable "
        "automatic archiving to 美股发推/YYYY年/M月/YYYY-MM-DD/."
    )
    if args.skip_if_unconfigured:
        print(msg)
        return
    raise RuntimeError(msg)


if __name__ == "__main__":
    main()
