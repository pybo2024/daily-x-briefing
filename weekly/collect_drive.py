"""Parse a local mirror of Google Drive '美股发推/' daily folders into a weekly digest JSON."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


def parse_walkthrough_md(md_path: Path) -> list[dict[str, Any]]:
    """Extract individual post entries from a daily walkthrough markdown file."""
    text = md_path.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^##\s+", text)
    entries: list[dict[str, Any]] = []
    date_str = md_path.parent.name

    for sec in sections[1:]:
        lines = sec.strip().splitlines()
        if not lines:
            continue
        title = lines[0].strip()
        if title.lower() in ("changes made", "what was tested & validation results"):
            continue
        body = "\n".join(lines[1:])

        # Extract tweet draft inside fenced ```text ... ``` block (supports indentation)
        code_match = re.search(r"^\s*```(?:text)?\s*\n(.*?)\n\s*```", body, re.DOTALL | re.MULTILINE)
        tweet_text = (
            "\n".join(line.strip() for line in code_match.group(1).strip().splitlines())
            if code_match
            else body[:500].strip()
        )

        # Extract cashtags like $NVDA, $QQQ
        cashtags = sorted(set(re.findall(r"\$[A-Z]{1,6}\b", tweet_text + " " + title)))

        # Extract referenced image filenames if mentioned
        imgs = sorted(set(re.findall(r"[\w\-]+\.(?:png|jpg|jpeg|webp)", body, re.IGNORECASE)))
        existing_imgs = [
            str((md_path.parent / img).resolve())
            for img in imgs
            if (md_path.parent / img).exists()
        ]

        entries.append(
            {
                "date": date_str,
                "title": title,
                "tweet_text": tweet_text,
                "cashtags": cashtags,
                "images": existing_imgs,
            }
        )
    return entries


def collect_weekly_drive(drive_root: Path, max_days: int = 7) -> dict[str, Any]:
    """Scan up to `max_days` most recent YYYY-MM-DD folders under `drive_root`."""
    date_dirs = sorted(
        [d for d in drive_root.iterdir() if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)],
        key=lambda d: d.name,
    )[-max_days:]

    all_entries: list[dict[str, Any]] = []
    for d in date_dirs:
        for md in sorted(d.glob("*_walkthrough.md")):
            all_entries.extend(parse_walkthrough_md(md))

    return {
        "date_range": [date_dirs[0].name, date_dirs[-1].name] if date_dirs else [],
        "total_entries": len(all_entries),
        "entries": all_entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect weekly Drive walkthrough entries")
    parser.add_argument("--drive-dir", type=Path, required=True, help="Local directory mirroring 美股发推/")
    parser.add_argument("--days", type=int, default=7, help="Number of recent date folders to include")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path")
    args = parser.parse_args()

    digest = collect_weekly_drive(args.drive_dir, max_days=args.days)
    payload = json.dumps(digest, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        print(f"Saved {digest['total_entries']} entries to {args.out}")
    else:
        print(payload)


if __name__ == "__main__":
    main()
