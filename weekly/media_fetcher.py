"""Smart media fetcher & adaptive layout selector for weekly dynamic videos.

Priority order for each shot:
1. Local curated image (e.g. from Google Drive '美股发推/' weekly archive).
2. High-res real photo fetched by entity/keyword query (Wikimedia Commons -> Openverse).
3. Graceful fallback (returns None so Remotion renders a sleek dark financial backdrop).

Adaptive layout rule:
- High-res photo (width >= 900, height >= 700, 0.55 <= aspect <= 1.85) -> "cinematic" (Style 1)
- Smaller image, screenshot, or wide chart -> "split" (Style 4, rounded top media frame)
"""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PIL import Image

LayoutMode = Literal["cinematic", "split"]

USER_AGENT = "DailyXBriefingWeeklyBot/1.0 (https://github.com/pybo2024/daily-x-briefing)"

MIN_CINEMATIC_WIDTH = 900
MIN_CINEMATIC_HEIGHT = 700
MIN_CINEMATIC_ASPECT = 0.55
MAX_CINEMATIC_ASPECT = 1.85


@dataclass
class ResolvedMedia:
    filename: str | None  # Relative to remotion/public/assets/
    width: int
    height: int
    layout: LayoutMode
    source_note: str


def inspect_image_size(path: Path) -> tuple[int, int]:
    """Return (width, height) of a local image using Pillow."""
    with Image.open(path) as img:
        return img.size


def decide_layout(
    width: int,
    height: int,
    *,
    preferred: str = "auto",
    is_chart: bool = False,
) -> LayoutMode:
    """Choose Style 1 ('cinematic') for crisp high-res photos, Style 4 ('split') otherwise."""
    pref = (preferred or "auto").strip().lower()
    if pref in ("cinematic", "split"):
        return pref  # type: ignore[return-value]
    if is_chart or width <= 0 or height <= 0:
        return "split"

    aspect = width / height
    if (
        width >= MIN_CINEMATIC_WIDTH
        and height >= MIN_CINEMATIC_HEIGHT
        and MIN_CINEMATIC_ASPECT <= aspect <= MAX_CINEMATIC_ASPECT
    ):
        return "cinematic"
    return "split"


def _http_get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_image(url: str, dest: Path, timeout: int = 20) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "svg" in ctype or "html" in ctype:
                return False
            data = resp.read()
        if len(data) < 8_000:
            return False
        dest.write_bytes(data)
        # Validate image integrity with Pillow
        with Image.open(dest) as img:
            img.verify()
        return True
    except Exception:
        dest.unlink(missing_ok=True)
        return False


def _search_wikimedia(query: str, company: str | None = None) -> list[tuple[str, int, int]]:
    """Search Wikimedia Commons for high-res raster images, prioritizing official company photos."""
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "12",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": "1400",
        }
    )
    url = f"https://commons.wikimedia.org/w/api.php?{params}"
    try:
        data = _http_get_json(url)
    except Exception:
        return []

    pages = (data.get("query") or {}).get("pages") or {}
    scored: list[tuple[int, int, str, int, int]] = []
    company_lc = (company or "").strip().lower()

    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = (info.get("mime") or "").lower()
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            continue
        w = int(info.get("thumbwidth") or info.get("width") or 0)
        h = int(info.get("thumbheight") or info.get("height") or 0)
        img_url = info.get("thumburl") or info.get("url")
        if not img_url or w < 640 or h < 480:
            continue
        aspect = w / max(h, 1)
        if aspect < 0.45 or aspect > 2.4:
            continue

        title_lc = (page.get("title") or "").lower()
        meta = info.get("extmetadata") or {}
        artist_lc = ((meta.get("Artist") or {}).get("value") or "").lower()
        desc_lc = ((meta.get("ImageDescription") or {}).get("value") or "").lower()
        combined = f"{title_lc} {artist_lc} {desc_lc}"

        score = 0
        if w >= MIN_CINEMATIC_WIDTH and h >= MIN_CINEMATIC_HEIGHT:
            score += 40
        if company_lc and company_lc in title_lc:
            score += 50
        if company_lc and company_lc in artist_lc:
            score += 40
        if "official" in combined:
            score += 35
        if "headquarters" in title_lc or "logo" in title_lc:
            score += 20
        # Penalize noisy diagrams/maps/scans
        if any(bad in title_lc for bad in ("map", "diagram", "stamp", "patent", "chart")):
            score -= 30

        scored.append((score, w * h, img_url, w, h))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(img_url, w, h) for _, _, img_url, w, h in scored]


def _search_openverse(query: str) -> list[tuple[str, int, int]]:
    """Fallback search via Openverse public API for CC-licensed high-res photos."""
    params = urllib.parse.urlencode(
        {
            "q": query,
            "page_size": "8",
            "mature": "false",
        }
    )
    url = f"https://api.openverse.org/v1/images/?{params}"
    try:
        data = _http_get_json(url)
    except Exception:
        return []

    candidates: list[tuple[str, int, int]] = []
    for item in data.get("results") or []:
        img_url = item.get("url")
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        if not img_url or w < 640 or h < 480:
            continue
        aspect = w / max(h, 1)
        if aspect < 0.45 or aspect > 2.4:
            continue
        candidates.append((img_url, w, h))

    candidates.sort(key=lambda c: (c[1] >= MIN_CINEMATIC_WIDTH and c[2] >= MIN_CINEMATIC_HEIGHT, c[1] * c[2]), reverse=True)
    return candidates


def _fetch_wikipedia_pageimage(entity: str) -> str | None:
    """Fetch the primary real photo from a Wikipedia article (avoids homonym mismatches like Micron -> nebula)."""
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "titles": entity.strip(),
            "redirects": "1",
            "prop": "pageimages",
            "piprop": "thumbnail|original",
            "pithumbsize": "1280",
        }
    )
    url = f"https://en.wikipedia.org/w/api.php?{params}"
    try:
        data = _http_get_json(url)
    except Exception:
        return None

    pages = (data.get("query") or {}).get("pages") or {}
    for page in pages.values():
        if "missing" in page:
            continue
        orig = (page.get("original") or {}).get("source") or ""
        thumb = (page.get("thumbnail") or {}).get("source") or ""
        # Skip vector SVG logos rendered as flat PNGs when we want real company/person photos
        if orig.lower().endswith(".svg") or ".svg/" in thumb.lower():
            continue
        candidate = thumb or orig
        if candidate:
            return candidate
    return None


def resolve_shot_media(
    *,
    local_image: str | None,
    image_url: str | None = None,
    company: str | None = None,
    query: str | None,
    preferred_layout: str,
    is_chart: bool,
    base_dir: Path,
    assets_out_dir: Path,
    shot_id: str,
) -> ResolvedMedia:
    """Resolve a shot's image into assets_out_dir and determine cinematic vs split layout."""
    assets_out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Local curated image (e.g. Drive archive)
    if local_image:
        src = Path(local_image)
        if not src.is_absolute():
            src = (base_dir / local_image).resolve()
        if src.exists() and src.is_file():
            ext = src.suffix.lower() or ".png"
            dest_name = f"{shot_id}{ext}"
            dest = assets_out_dir / dest_name
            shutil.copy2(src, dest)
            w, h = inspect_image_size(dest)
            layout = decide_layout(w, h, preferred=preferred_layout, is_chart=is_chart)
            print(f"[MEDIA] {shot_id}: local '{src.name}' ({w}x{h}) -> {layout}")
            return ResolvedMedia(
                filename=dest_name,
                width=w,
                height=h,
                layout=layout,
                source_note=f"local:{src.name}",
            )

    # 2. Direct curated official image URL (highest priority for brand accuracy)
    if image_url:
        slug = hashlib.md5(image_url.encode("utf-8")).hexdigest()[:8]
        dest_name = f"{shot_id}_official_{slug}.jpg"
        dest = assets_out_dir / dest_name
        if _download_image(image_url, dest):
            w, h = inspect_image_size(dest)
            layout = decide_layout(w, h, preferred=preferred_layout, is_chart=is_chart)
            print(f"[MEDIA] {shot_id}: official url ({w}x{h}) -> {layout}")
            return ResolvedMedia(
                filename=dest_name,
                width=w,
                height=h,
                layout=layout,
                source_note="official:url",
            )

    # 3. Wikipedia entity pageimage (exact company/person disambiguation)
    if company and company.strip():
        wiki_img = _fetch_wikipedia_pageimage(company.strip())
        if wiki_img:
            slug = hashlib.md5(wiki_img.encode("utf-8")).hexdigest()[:8]
            dest_name = f"{shot_id}_wiki_{slug}.jpg"
            dest = assets_out_dir / dest_name
            if _download_image(wiki_img, dest):
                w, h = inspect_image_size(dest)
                layout = decide_layout(w, h, preferred=preferred_layout, is_chart=is_chart)
                print(f"[MEDIA] {shot_id}: wikipedia '{company.strip()}' ({w}x{h}) -> {layout}")
                return ResolvedMedia(
                    filename=dest_name,
                    width=w,
                    height=h,
                    layout=layout,
                    source_note=f"wikipedia:{company.strip()}",
                )

    # 4. Online high-res photo lookup (company official queries first -> Wikimedia -> Openverse)
    queries_to_try: list[str] = []
    if company and company.strip():
        comp = company.strip()
        if query and comp.lower() in query.lower():
            queries_to_try.append(query.strip())
        queries_to_try.append(f"{comp} official")
        queries_to_try.append(f"{comp} headquarters")
    if query and query.strip() and query.strip() not in queries_to_try:
        queries_to_try.append(query.strip())
        words = query.strip().split()
        if len(words) > 2:
            queries_to_try.append(" ".join(words[:2]))
        if len(words) > 1:
            queries_to_try.append(words[0])

    for q in queries_to_try:
        slug = hashlib.md5(q.encode("utf-8")).hexdigest()[:8]
        dest_name = f"{shot_id}_{slug}.jpg"
        dest = assets_out_dir / dest_name
        for provider_name, candidates in (
            ("wikimedia", _search_wikimedia(q, company=company)),
            ("openverse", _search_openverse(q)),
        ):
            for img_url, _, _ in candidates[:4]:
                if _download_image(img_url, dest):
                    w, h = inspect_image_size(dest)
                    layout = decide_layout(w, h, preferred=preferred_layout, is_chart=is_chart)
                    print(f"[MEDIA] {shot_id}: {provider_name} '{q}' ({w}x{h}) -> {layout}")
                    return ResolvedMedia(
                        filename=dest_name,
                        width=w,
                        height=h,
                        layout=layout,
                        source_note=f"{provider_name}:{q}",
                    )

    # 5. Graceful fallback (no external image available)
    print(f"[MEDIA] {shot_id}: no image found for query={query!r}, falling back to dark backdrop")
    return ResolvedMedia(
        filename=None,
        width=0,
        height=0,
        layout="cinematic",
        source_note="fallback:backdrop",
    )
