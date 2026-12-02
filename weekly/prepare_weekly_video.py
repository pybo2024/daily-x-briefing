"""Prepare TTS audio, adaptive media assets, subtle ambient BGM, and Remotion props,
then optionally invoke Remotion CLI to render the final 4:5 (1080x1350) weekly MP4.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
WEEKLY_DIR = Path(__file__).resolve().parent
REMOTION_DIR = WEEKLY_DIR / "remotion"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tts_engine import DEFAULT_RATE, DEFAULT_VOICE, synthesize_narration_segments
from weekly.fetch_weekly_market import fetch_weekly_snapshot
from weekly.media_fetcher import resolve_shot_media

FPS = 30
SCENE_TAIL_PAD_SEC = 0.45


def generate_ambient_bgm(
    out_wav: Path,
    duration_sec: float,
    sample_rate: int = 22050,
    style: str = "weekly",
) -> Path:
    """Synthesize a clean, royalty-free ambient BGM WAV (financial pulse or solemn tribute strings)."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    total_samples = int(sample_rate * max(duration_sec + 2.0, 10.0))

    if style == "tribute":
        # Slow, warm, solemn major-7th / minor-9th string pad (C -> Am7 -> Fmaj7 -> G6), 6s per chord
        chords = [
            (130.81, 196.00, 261.63, 329.63),
            (110.00, 164.81, 220.00, 261.63),
            (87.31, 130.81, 174.61, 220.00),
            (98.00, 146.83, 196.00, 246.94),
        ]
        bar_len = 6.0
    else:
        chords = [
            (110.00, 164.81, 196.00, 246.94),
            (87.31, 130.81, 164.81, 220.00),
            (73.42, 110.00, 146.83, 196.00),
            (82.41, 123.47, 164.81, 220.00),
        ]
        bar_len = 4.0

    frames = bytearray()
    for i in range(total_samples):
        t = i / sample_rate
        chord_idx = int(t // bar_len) % len(chords)
        local_t = t % bar_len
        fade_edge = 0.8 if style == "tribute" else 0.35
        bar_env = min(1.0, local_t / fade_edge) * min(1.0, (bar_len - local_t) / fade_edge)
        pulse = (
            (0.92 + 0.08 * math.sin(2.0 * math.pi * 0.25 * t))
            if style == "tribute"
            else (0.78 + 0.22 * math.sin(2.0 * math.pi * 2.0 * t))
        )
        global_env = min(1.0, t / 2.0) * min(1.0, max(0.0, (duration_sec + 1.5 - t) / 2.5))

        freqs = chords[chord_idx]
        sample = 0.0
        for idx, f in enumerate(freqs):
            weight = 0.38 if idx == 0 else 0.20
            sample += weight * math.sin(2.0 * math.pi * f * t)

        val = sample * bar_env * pulse * global_env * 0.18
        clamped = max(-1.0, min(1.0, val))
        frames.extend(struct.pack("<h", int(clamped * 32767)))

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return out_wav


def sec_to_frames(sec: float) -> int:
    return max(30, int(round(sec * FPS)))


def build_props(
    script_path: Path,
    *,
    voice: str,
    rate: str,
    tts_backend: str,
    refresh_market: bool,
) -> tuple[dict[str, Any], float]:
    script: dict[str, Any] = json.loads(script_path.read_text(encoding="utf-8"))
    base_dir = script_path.parent

    work_dir = WEEKLY_DIR / ".work"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    public_audio_dir = REMOTION_DIR / "public" / "audio"
    public_assets_dir = REMOTION_DIR / "public" / "assets"
    for d in (public_audio_dir, public_assets_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    # 1. Optional live weekly market refresh
    market_snapshot = script.get("weekly_market_snapshot") or []
    if refresh_market or not market_snapshot:
        live = fetch_weekly_snapshot()
        if live:
            market_snapshot = live

    # 2. Synthesize narration segments (Intro + each news item + Outro)
    items: list[dict[str, Any]] = script.get("items") or []
    narration_texts = (
        [script["intro_narration"]]
        + [it["narration"] for it in items]
        + [script["outro_narration"]]
    )
    tts_results = synthesize_narration_segments(
        narration_texts,
        work_dir,
        voice=voice,
        rate=rate,
        tts_backend=tts_backend,
    )

    def copy_audio(src: Path, name: str) -> str:
        dest = public_audio_dir / name
        shutil.copy2(src, dest)
        return f"audio/{name}"

    is_tribute = str(script.get("bgm_style", "")).strip() == "tribute" or str(script.get("composition", "")).strip() == "TributeVideo"
    tail_pad = 1.05 if is_tribute else SCENE_TAIL_PAD_SEC

    # Intro segment
    intro_mp3, intro_dur, intro_cues = tts_results[0]
    intro_frames = sec_to_frames(intro_dur + tail_pad)
    intro_audio_rel = copy_audio(intro_mp3, "intro.mp3")

    # News item segments + adaptive media resolution
    prepared_items: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        seg_mp3, seg_dur, seg_cues = tts_results[idx + 1]
        seg_frames = sec_to_frames(seg_dur + tail_pad)
        seg_audio_rel = copy_audio(seg_mp3, f"item_{idx + 1:02d}.mp3")

        raw_shots = item.get("shots") or []
        resolved_shots: list[dict[str, Any]] = []
        for s_idx, shot in enumerate(raw_shots):
            media = resolve_shot_media(
                local_image=shot.get("local_image"),
                image_url=shot.get("image_url"),
                company=shot.get("company"),
                query=shot.get("query"),
                preferred_layout=shot.get("layout", "auto"),
                is_chart=bool(shot.get("is_chart", False)),
                base_dir=base_dir,
                assets_out_dir=public_assets_dir,
                shot_id=f"item{idx + 1:02d}_shot{s_idx + 1:02d}",
            )
            resolved_shots.append(
                {
                    "image": f"assets/{media.filename}" if media.filename else None,
                    "width": media.width,
                    "height": media.height,
                    "layout": media.layout,
                    "object_position": shot.get("object_position", "center 25%"),
                    "caption_badge": shot.get("caption_badge", ""),
                    "source_note": media.source_note,
                }
            )

        prepared_items.append(
            {
                "id": f"item_{idx + 1:02d}",
                "category": item.get("category", "us_stock"),
                "tag": item.get("tag", ""),
                "title": item.get("title", ""),
                "subtitle": item.get("subtitle", ""),
                "metric_value": item.get("metric_value", ""),
                "metric_label": item.get("metric_label", ""),
                "metric_is_up": item.get("metric_is_up", True),
                "highlights": item.get("highlights", []),
                "source": item.get("source", ""),
                "audio": seg_audio_rel,
                "durationInFrames": seg_frames,
                "cues": [
                    {
                        "startFrame": int(round(st * FPS)),
                        "endFrame": int(round(ed * FPS)),
                        "text": txt,
                    }
                    for st, ed, txt in seg_cues
                ],
                "shots": resolved_shots,
            }
        )

    # Outro segment
    outro_mp3, outro_dur, outro_cues = tts_results[-1]
    outro_frames = sec_to_frames(outro_dur + 0.8)
    outro_audio_rel = copy_audio(outro_mp3, "outro.mp3")

    total_frames = intro_frames + sum(it["durationInFrames"] for it in prepared_items) + outro_frames
    total_sec = total_frames / FPS

    # 3. Synthesize subtle ambient BGM matching full video length
    bgm_wav = public_audio_dir / "bgm.wav"
    bgm_style = str(script.get("bgm_style", "weekly")).strip() or "weekly"
    generate_ambient_bgm(bgm_wav, total_sec, style=bgm_style)

    # Optional intro portrait image (for TributeVideo)
    intro_image_rel: str | None = None
    if script.get("intro_image"):
        intro_media = resolve_shot_media(
            local_image=script.get("intro_image"),
            query=None,
            preferred_layout="cinematic",
            is_chart=False,
            base_dir=base_dir,
            assets_out_dir=public_assets_dir,
            shot_id="intro_portrait",
        )
        if intro_media.filename:
            intro_image_rel = f"assets/{intro_media.filename}"

    composition_id = str(script.get("composition", "WeeklyBriefing")).strip() or "WeeklyBriefing"

    props: dict[str, Any] = {
        "fps": FPS,
        "width": 1080,
        "height": 1350,
        "totalDurationInFrames": total_frames,
        "composition": composition_id,
        "weekLabel": script.get("week_label", "WEEKLY BRIEF"),
        "dateRange": script.get("date_range", ""),
        "title": script.get("title", "美股 · AI · 加密 一周复盘"),
        "subtitle": script.get("subtitle", "2分钟看懂本周核心主线"),
        "bgmAudio": "audio/bgm.wav",
        "introImage": intro_image_rel,
        "outroQuote": script.get("outro_quote", ""),
        "intro": {
            "audio": intro_audio_rel,
            "durationInFrames": intro_frames,
            "marketSnapshot": market_snapshot,
            "cues": [
                {
                    "startFrame": int(round(st * FPS)),
                    "endFrame": int(round(ed * FPS)),
                    "text": txt,
                }
                for st, ed, txt in intro_cues
            ],
        },
        "items": prepared_items,
        "outro": {
            "audio": outro_audio_rel,
            "durationInFrames": outro_frames,
            "watchlist": script.get("next_week_watchlist", []),
            "cta": script.get("outro_cta", "关注我 · 每周2分钟看懂美股、AI 与加密"),
            "cues": [
                {
                    "startFrame": int(round(st * FPS)),
                    "endFrame": int(round(ed * FPS)),
                    "text": txt,
                }
                for st, ed, txt in outro_cues
            ],
        },
    }

    props_path = REMOTION_DIR / "src" / "props.json"
    props_path.write_text(json.dumps(props, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[PROPS] Wrote {props_path} (composition={composition_id}, total {total_sec:.1f}s / {total_frames} frames)")
    return props, total_sec


def render_remotion(
    out_mp4: Path,
    *,
    composition_id: str = "WeeklyBriefing",
    browser_executable: str | None = None,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "npx",
        "remotion",
        "render",
        "src/index.ts",
        composition_id,
        str(out_mp4.resolve()),
        "--codec=h264",
        "--pixel-format=yuv420p",
        "--crf=20",
    ]
    if browser_executable:
        cmd.append(f"--browser-executable={browser_executable}")
    print(f"[REMOTION] Running: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=REMOTION_DIR, check=True)
    print(f"[DONE] Rendered video -> {out_mp4}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build 2-min dynamic 4:5 briefing or tribute video")
    parser.add_argument("--input", type=Path, required=True, help="Path to script JSON")
    parser.add_argument("--output", type=Path, default=None, help="Output MP4 path")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="edge-tts fallback voice")
    parser.add_argument("--rate", default=DEFAULT_RATE, help="Speech rate (e.g. +8%%)")
    parser.add_argument("--tts-backend", default="auto", choices=["auto", "fish-audio", "edge-tts"])
    parser.add_argument("--refresh-market", action="store_true", help="Fetch fresh weekly market data via yfinance")
    parser.add_argument("--skip-render", action="store_true", help="Only prepare assets and props.json")
    parser.add_argument("--browser-executable", default=None, help="Optional Chrome/Chromium path for Remotion")
    args = parser.parse_args()

    props, total_sec = build_props(
        args.input.resolve(),
        voice=args.voice,
        rate=args.rate,
        tts_backend=args.tts_backend,
        refresh_market=args.refresh_market,
    )

    if not args.skip_render:
        out_mp4 = args.output or (REPO_ROOT / "output" / f"{args.input.stem}.mp4")
        render_remotion(
            out_mp4,
            composition_id=props.get("composition", "WeeklyBriefing"),
            browser_executable=args.browser_executable,
        )
    else:
        print(f"[SKIP] Props prepared ({total_sec:.1f}s). Run `npx remotion render` in weekly/remotion/.")


if __name__ == "__main__":
    main()
