"""One-click daily 4:5 X briefing video builder."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg

from fetch_news import build_daily_briefing
from post_to_x import format_briefing_tweet, post_video_to_x
from render_slides import render_all_slides
from tts_engine import (
    DEFAULT_RATE,
    DEFAULT_VOICE,
    synthesize_narration_segments,
    write_ass_subtitles,
)


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg_exe, "-y", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg failed:\n{proc.stderr[-1500:]}")


SLIDE_AUDIO_LEAD_IN_SEC = 0.20


def _build_slide_clip(
    stage_pngs: list[Path],
    audio_mp3: Path,
    duration: float,
    out_mp4: Path,
    lead_in_sec: float = SLIDE_AUDIO_LEAD_IN_SEC,
) -> float:
    """Create one slide video clip with snappy card reveals and synced audio."""
    clip_duration = duration + lead_in_sec
    num_stages = len(stage_pngs)
    # Reveal cards quickly over the first ~1.2s (or 25% of clip duration) so cards stay ahead of voice
    reveal_window = min(1.2, clip_duration * 0.25)
    step_dur = reveal_window / max(num_stages - 1, 1)

    concat_txt = out_mp4.with_suffix(".txt")
    lines: list[str] = []
    for idx, png in enumerate(stage_pngs):
        d = step_dur if idx < num_stages - 1 else max(0.5, clip_duration - step_dur * (num_stages - 1))
        lines.append(f"file '{png.as_posix()}'\n")
        lines.append(f"duration {d:.4f}\n")
    lines.append(f"file '{stage_pngs[-1].as_posix()}'\n")
    concat_txt.write_text("".join(lines), encoding="utf-8")

    lead_in_ms = max(0, int(round(lead_in_sec * 1000)))
    af_filters = []
    if lead_in_ms > 0:
        af_filters.append(f"adelay={lead_in_ms}:all=1")
    af_filters.append(f"apad=whole_dur={clip_duration:.4f}")
    af_filters.append("aresample=async=1:first_pts=0")

    _run_ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
            "-i",
            str(audio_mp3),
            "-vf",
            "fps=30,format=yuv420p",
            "-af",
            ",".join(af_filters),
            "-t",
            f"{clip_duration:.4f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_mp4),
        ]
    )
    return clip_duration


def build_video(
    briefing_json: Path,
    output_mp4: Path,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
    tts_backend: str = "auto",
    fish_reference_id: str | None = None,
    fish_model: str | None = None,
) -> Path:
    data = json.loads(briefing_json.read_text(encoding="utf-8"))
    root = Path(__file__).parent
    work_dir = root / ".build_tmp"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Prepare narration texts: Intro + 5 items (append outro to last item)
    items = data.get("items", [])[:5]
    narrations: list[str] = [data.get("intro_narration", "")]
    for idx, item in enumerate(items):
        text = item.get("narration", "")
        if idx == len(items) - 1 and data.get("outro_narration"):
            text = f"{text} {data['outro_narration']}"
        narrations.append(text)

    print("[1/4] Generating neural TTS voiceover...")
    tts_report: dict[str, object] = {}
    audio_segments = synthesize_narration_segments(
        narrations,
        work_dir,
        voice=voice,
        rate=rate,
        tts_backend=tts_backend,
        fish_reference_id=fish_reference_id,
        fish_model=fish_model,
        report_out=tts_report,
    )

    print("[2/4] Rendering 4:5 editorial card slides...")
    slide_stages = render_all_slides(data, work_dir)

    print("[3/4] Assembling slide clips & global subtitles...")
    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clip_paths: list[Path] = []
    global_cues: list[tuple[float, float, str]] = []
    time_offset = 0.0

    for idx, (stages, (mp3_path, dur, rel_cues)) in enumerate(
        zip(slide_stages, audio_segments)
    ):
        clip_path = clips_dir / f"clip_{idx:02d}.mp4"
        clip_dur = _build_slide_clip(stages, mp3_path, dur, clip_path)
        clip_paths.append(clip_path)
        for s, e, txt in rel_cues:
            global_cues.append(
                (time_offset + SLIDE_AUDIO_LEAD_IN_SEC + s, time_offset + SLIDE_AUDIO_LEAD_IN_SEC + e, txt)
            )
        time_offset += clip_dur

    # X non-Premium video limit is 140s (2m20s); leave 5s safety margin to avoid unnecessary speedup
    max_x_seconds = 135.0
    speed = time_offset / max_x_seconds if time_offset > max_x_seconds else 1.0
    if speed > 1.0:
        print(
            f"[4/4] Total duration {time_offset:.1f}s exceeds {max_x_seconds:.0f}s X limit; "
            f"speeding up {speed:.2f}x to fit under 140s."
        )
        global_cues = [(s / speed, e / speed, txt) for s, e, txt in global_cues]

    tts_report.update(
        {
            "raw_total_duration_sec": round(time_offset, 2),
            "max_x_seconds": max_x_seconds,
            "ffmpeg_speed_factor": round(speed, 3),
            "final_duration_sec": round(time_offset / speed, 2),
        }
    )
    report_path = briefing_json.with_name(f"{briefing_json.stem}_tts_report.json")
    report_path.write_text(json.dumps(tts_report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[TTS Report] backend={tts_report.get('requested_backend')} "
        f"(model={tts_report.get('fish_model')}), "
        f"fish={tts_report.get('fish_segments')}/{tts_report.get('total_segments')}, "
        f"edge_fallback={tts_report.get('edge_fallback_segments')}/{tts_report.get('total_segments')}, "
        f"rate={tts_report.get('rate')}, raw={tts_report['raw_total_duration_sec']}s, "
        f"ffmpeg_speed={tts_report['ffmpeg_speed_factor']:.2f}x, "
        f"final={tts_report['final_duration_sec']}s"
    )

    ass_path = write_ass_subtitles(global_cues, work_dir / "subtitles.ass")

    merged_raw = work_dir / "merged_raw.mp4"
    concat_inputs: list[str] = []
    filter_parts: list[str] = []
    for i, p in enumerate(clip_paths):
        concat_inputs.extend(["-i", str(p)])
        filter_parts.append(f"[{i}:v:0][{i}:a:0]")
    concat_filter = "".join(filter_parts) + f"concat=n={len(clip_paths)}:v=1:a=1[v][a]"
    _run_ffmpeg(
        [
            *concat_inputs,
            "-filter_complex",
            concat_filter,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(merged_raw),
        ]
    )

    print("[4/4] Burning Chinese subtitles & exporting final X-ready MP4...")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    # Use relative path for ass filter on Windows to avoid drive-letter colon escaping issues
    ass_rel = ass_path.relative_to(root).as_posix()
    vf_filter = f"setpts=PTS/{speed:.6f},ass={ass_rel}" if speed > 1.0 else f"ass={ass_rel}"
    af_args: list[str] = []
    if speed > 1.0:
        # FFmpeg atempo supports 0.5..2.0 per stage
        rem = speed
        atempo_parts: list[str] = []
        while rem > 2.0:
            atempo_parts.append("atempo=2.0")
            rem /= 2.0
        atempo_parts.append(f"atempo={rem:.6f}")
        af_args = ["-af", ",".join(atempo_parts)]

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(merged_raw),
            "-vf",
            vf_filter,
            *af_args,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg subtitle burn failed:\n{proc.stderr[-1500:]}")

    return output_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="One-click daily X briefing video generator")
    parser.add_argument("--input", type=Path, default=None, help="Path to briefing JSON")
    parser.add_argument("--output", type=Path, default=None, help="Output MP4 path")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="edge-tts voice name")
    parser.add_argument("--rate", default=DEFAULT_RATE, help="Speech rate, e.g. +8%%")
    parser.add_argument(
        "--tts-backend",
        choices=["auto", "fish-audio", "edge-tts"],
        default="auto",
        help="TTS backend ('auto' uses Fish Audio if FISH_AUDIO_API_KEY is set, else edge-tts)",
    )
    parser.add_argument("--fish-reference-id", default=None, help="Fish Audio voice reference_id")
    parser.add_argument("--fish-model", default=None, help="Fish Audio model header (e.g. s2.1-pro-free)")
    parser.add_argument("--post-to-x", action="store_true", help="Auto-post video to X (Twitter)")
    parser.add_argument("--dry-run-x", action="store_true", help="Preview X post without uploading")
    args = parser.parse_args()

    root = Path(__file__).parent
    today_tag = datetime.now().strftime("%Y-%m-%d")

    if args.input is None:
        briefing_json = root / "data" / f"{today_tag}.json"
        print("[0/4] Preparing today's briefing JSON...")
        build_daily_briefing(briefing_json, root / "data" / "sample_briefing.json")
    else:
        briefing_json = args.input

    output_mp4 = args.output or (root / "output" / f"{today_tag}_daily_briefing.mp4")
    final_path = build_video(
        briefing_json,
        output_mp4,
        voice=args.voice,
        rate=args.rate,
        tts_backend=args.tts_backend,
        fish_reference_id=args.fish_reference_id,
        fish_model=args.fish_model,
    )
    print(f"DONE! Video saved to: {final_path}")

    if args.post_to_x or args.dry_run_x:
        data = json.loads(briefing_json.read_text(encoding="utf-8"))
        tweet_text = format_briefing_tweet(data)
        post_video_to_x(final_path, tweet_text, dry_run=args.dry_run_x)


if __name__ == "__main__":
    main()
