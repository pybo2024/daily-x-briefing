"""Send a market card PNG to a Telegram chat via Bot API (image only)."""

from __future__ import annotations

import json
import os
import uuid
import urllib.request
from pathlib import Path


def send_photo_to_telegram(image_path: Path, caption: str = "") -> bool:
    """Upload ``image_path`` with sendPhoto. Never raises; returns success flag."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set. Skipping.")
        return False

    boundary = uuid.uuid4().hex
    parts: list[bytes] = []

    def field(name: str, value: str) -> None:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )

    field("chat_id", chat_id)
    if caption:
        field("caption", caption)
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; '
            f'filename="{image_path.name}"\r\nContent-Type: image/png\r\n\r\n'
        ).encode()
        + image_path.read_bytes()
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            ok = bool(json.loads(resp.read().decode()).get("ok"))
        print(f"[Telegram] sendPhoto ok={ok}")
        return ok
    except Exception as exc:  # token is never printed
        print(f"[Telegram] sendPhoto failed: {type(exc).__name__}")
        return False
