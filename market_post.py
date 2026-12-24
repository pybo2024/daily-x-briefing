"""End-to-end US market pulse generator: fetch quotes, summarize, render PNG card, and post to X."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from fetch_market import (
    build_market_snapshot,
    detect_session,
    is_nyse_trading_day,
    now_et,
)
from post_to_x import X_MAX_WEIGHTED_CHARS, _truncate_weighted, post_image_to_x, x_weighted_length
from post_to_telegram import send_photo_to_telegram
from render_market_card import render_market_card


def _limit_cashtags(text: str, max_cashtags: int = 1) -> str:
    """Keep at most max_cashtags $SYMBOL tokens; strip '$' from extra cashtags."""
    count = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        if count <= max_cashtags:
            return match.group(0)
        return match.group(1)

    return re.sub(r"\$([A-Za-z]{1,6})\b", _repl, text)


def _trim_to_sentence(text: str, max_weight: int) -> str:
    """Trim text to fit max_weight at a clean sentence/clause boundary (no mid-sentence '...')."""
    if x_weighted_length(text) <= max_weight:
        return text

    # Collect prefix within max_weight
    chars: list[str] = []
    used = 0
    for ch in text:
        w = 1 if ord(ch) <= 0x10FF else 2
        if used + w > max_weight:
            break
        chars.append(ch)
        used += w
    prefix = "".join(chars)

    # Prefer ending at a full sentence/semicolon stop, then comma
    for stops in ("。！？；", "，"):
        cut = max((prefix.rfind(s) for s in stops), default=-1)
        if cut >= len(prefix) // 3:
            trimmed = prefix[: cut + 1].rstrip()
            if trimmed[-1] in "；，":
                trimmed = trimmed[:-1] + "。"
            if x_weighted_length(trimmed) <= max_weight:
                return trimmed

    return _truncate_weighted(text, max_weight)


def format_market_tweet(
    snapshot: dict[str, Any], max_weighted_len: int = X_MAX_WEIGHTED_CHARS
) -> str:
    """Format a concise, 280-weighted-char-safe Chinese tweet for standard X accounts."""
    session_cn = snapshot.get("session_cn", "盘面速览")
    et_date = snapshot.get("et_date", "")
    summary = snapshot.get("summary", {})

    reason = _limit_cashtags(str(summary.get("tweet_reason", "")).strip(), max_cashtags=1)
    takeaway = _limit_cashtags(str(summary.get("tweet_takeaway", "")).strip(), max_cashtags=0)
    fallback_body = _limit_cashtags(str(summary.get("tweet_summary", "")).strip(), max_cashtags=1)

    header = f"📊 美股{session_cn} ({et_date})"

    if reason and takeaway:
        takeaway_line = f"💡 {takeaway}"
        candidate = f"{header}\n\n{reason}\n\n{takeaway_line}"
        if x_weighted_length(candidate) <= max_weighted_len:
            return candidate
        # Trim reason at a clean sentence boundary so both reason and takeaway read completely
        fixed = f"{header}\n\n\n\n{takeaway_line}"
        reason_budget = max_weighted_len - x_weighted_length(fixed)
        if reason_budget >= 30:
            trimmed_reason = _trim_to_sentence(reason, reason_budget)
            return f"{header}\n\n{trimmed_reason}\n\n{takeaway_line}"

    body = fallback_body or reason or takeaway
    candidate = f"{header}\n\n{body}"
    if x_weighted_length(candidate) <= max_weighted_len:
        return candidate

    overhead = x_weighted_length(f"{header}\n\n")
    budget = max(40, max_weighted_len - overhead)
    trimmed_body = _trim_to_sentence(body, budget)
    return _truncate_weighted(f"{header}\n\n{trimmed_body}", max_weighted_len)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate US market pulse card (open/intraday/close) and optionally post to X"
    )
    parser.add_argument(
        "--session",
        choices=["auto", "premarket", "open", "intraday", "close"],
        default="auto",
        help="Market session to summarize (default: auto by ET clock)",
    )
    parser.add_argument(
        "--skip-non-trading",
        action="store_true",
        help="Exit cleanly if today (ET) is not an NYSE trading day",
    )
    parser.add_argument(
        "--skip-intraday",
        action="store_true",
        help="Exit cleanly if the resolved session is intraday",
    )
    parser.add_argument(
        "--skip-premarket",
        action="store_true",
        help="Exit cleanly if the resolved session is premarket",
    )
    parser.add_argument("--post-to-x", action="store_true", help="Upload card PNG and tweet to X")
    parser.add_argument(
        "--telegram-only",
        action="store_true",
        help="Only push the card image to Telegram (no X post), any session",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview tweet without calling X API")
    parser.add_argument(
        "--skip-if-unconfigured",
        action="store_true",
        help="Exit cleanly if X API credentials are not set",
    )
    args = parser.parse_args()

    et_now = now_et()
    if args.skip_non_trading and not is_nyse_trading_day(et_now.date()):
        print(f"[Market] {et_now.date()} is not an NYSE trading day. Skipping.")
        return

    session = detect_session(et_now) if args.session == "auto" else args.session
    if args.skip_intraday and session == "intraday":
        print("[Market] Intraday session is disabled (--skip-intraday). Skipping.")
        return
    if args.skip_premarket and session == "premarket":
        print("[Market] Premarket session is disabled (--skip-premarket). Skipping.")
        return
    root = Path(__file__).parent
    tag = f"{et_now.strftime('%Y-%m-%d')}_{session}"

    snapshot_path = root / "data" / f"{tag}_market.json"
    card_path = root / "output" / f"{tag}_market.png"

    snapshot = build_market_snapshot(session=session, output_path=snapshot_path)
    render_market_card(snapshot, card_path)
    tweet_text = format_market_tweet(snapshot)

    print(f"[Market] Tweet preview ({x_weighted_length(tweet_text)}/{X_MAX_WEIGHTED_CHARS}):\n{tweet_text}")

    if args.post_to_x or args.dry_run:
        post_image_to_x(
            card_path,
            tweet_text,
            dry_run=args.dry_run,
            skip_if_unconfigured=args.skip_if_unconfigured,
        )

    # Premarket card (image only) is also pushed to Telegram.
    if args.telegram_only or (args.post_to_x and session == "premarket"):
        send_photo_to_telegram(card_path)


if __name__ == "__main__":
    main()
