"""TTS engine supporting Fish Audio (s2.1-pro-free) with automatic edge-tts fallback."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

import edge_tts
import imageio_ffmpeg

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_RATE = "+0%"
DEFAULT_FISH_MODEL = "s2.1-pro-free"
FISH_TTS_URL = "https://api.fish.audio/v1/tts"
FISH_RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
FISH_RETRY_DELAYS = (3, 8)


def get_audio_duration(audio_path: Path) -> float:
    """Measure audio duration in seconds using bundled ffmpeg."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(audio_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not match:
        return 5.0
    h, m, s = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return h * 3600 + m * 60 + s


def trim_trailing_silence(audio_path: Path, pad_sec: float = 0.25) -> float:
    """Trim excessive trailing silence from a TTS segment and return updated duration."""
    orig_dur = get_audio_duration(audio_path)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    tmp_path = audio_path.with_name(f"{audio_path.stem}_trim{audio_path.suffix}")
    af_filter = (
        f"areverse,silenceremove=start_periods=1:start_duration=0.05:start_threshold=-42dB,"
        f"areverse,apad=pad_dur={pad_sec:.2f}"
    )
    proc = subprocess.run(
        [ffmpeg_exe, "-y", "-i", str(audio_path), "-af", af_filter, str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if proc.returncode == 0 and tmp_path.exists():
        trimmed_dur = get_audio_duration(tmp_path)
        if trimmed_dur >= 0.4 and trimmed_dur < orig_dur - 0.3:
            tmp_path.replace(audio_path)
            print(
                f"[TTS] Trimmed trailing silence on {audio_path.name}: "
                f"{orig_dur:.2f}s -> {trimmed_dur:.2f}s"
            )
            return trimmed_dur
        tmp_path.unlink(missing_ok=True)
    return orig_dur


def split_caption_chunks(text: str, max_chars: int = 18) -> list[str]:
    """Split Chinese/English narration into readable short caption lines without breaking English words or numbers."""
    raw_parts = re.split(r"[，。！？；：、\n]+", text.strip())
    token_pattern = re.compile(r"[A-Za-z0-9$%.\-+]+|\s+|.")

    def _visual_width(s: str) -> float:
        return sum(0.58 if ord(ch) < 128 else 1.0 for ch in s)

    chunks: list[str] = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if _visual_width(part) <= max_chars:
            chunks.append(part)
            continue

        tokens = token_pattern.findall(part)
        current = ""
        current_w = 0.0
        for tok in tokens:
            tok_w = _visual_width(tok)
            if current and current_w + tok_w > max_chars:
                cleaned = current.strip()
                if cleaned:
                    chunks.append(cleaned)
                current = tok.lstrip()
                current_w = _visual_width(current)
            else:
                current += tok
                current_w += tok_w
        cleaned = current.strip()
        if cleaned:
            chunks.append(cleaned)
    return chunks or [text.strip()]


def _rate_to_speed_factor(rate: str) -> float:
    """Convert edge-tts style rate (e.g. '+0%', '+8%', '-10%') into speed multiplier."""
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)%\s*", rate or "")
    if not match:
        return 1.0
    factor = 1.0 + float(match.group(1)) / 100.0
    return max(0.5, min(2.0, factor))


def _synth_fish_audio(
    text: str,
    out_mp3: Path,
    *,
    api_key: str,
    reference_id: str = "",
    model: str = DEFAULT_FISH_MODEL,
    speed: float = 1.0,
    endpoint: str | None = None,
) -> None:
    """Call Fish Audio POST /v1/tts endpoint with retry backoff and save MP3 audio."""
    target_url = endpoint or FISH_TTS_URL
    body: dict[str, Any] = {
        "text": text,
        "format": "mp3",
        "mp3_bitrate": 128,
        "language": "zh",
        "latency": "normal",
        "prosody": {"speed": speed},
    }
    if reference_id:
        body["reference_id"] = reference_id

    payload = json.dumps(body).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": model,
    }
    max_attempts = 1 + len(FISH_RETRY_DELAYS)
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(target_url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                audio_bytes = resp.read()
            if len(audio_bytes) < 256:
                raise RuntimeError(
                    f"Fish Audio returned empty/invalid audio ({len(audio_bytes)} bytes)"
                )
            out_mp3.write_bytes(audio_bytes)
            return
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")[:300]
            last_exc = RuntimeError(f"Fish Audio HTTP {exc.code}: {err_body}")
            if exc.code in FISH_RETRYABLE_HTTP_CODES and attempt < max_attempts:
                delay = FISH_RETRY_DELAYS[attempt - 1]
                print(
                    f"[TTS] Fish Audio attempt {attempt}/{max_attempts} HTTP {exc.code}; "
                    f"retrying in {delay}s..."
                )
                time.sleep(delay)
                continue
            raise last_exc from exc
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                delay = FISH_RETRY_DELAYS[attempt - 1]
                print(
                    f"[TTS] Fish Audio attempt {attempt}/{max_attempts} failed ({exc}); "
                    f"retrying in {delay}s..."
                )
                time.sleep(delay)
                continue
            raise
    if last_exc is not None:
        raise last_exc


async def _synth_segment_async(
    text: str, out_mp3: Path, voice: str = DEFAULT_VOICE, rate: str = DEFAULT_RATE
) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_mp3))


def synthesize_narration_segments(
    texts: Iterable[str],
    work_dir: Path,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
    *,
    tts_backend: str = "auto",
    fish_reference_id: str | None = None,
    fish_model: str | None = None,
    report_out: dict[str, Any] | None = None,
) -> list[tuple[Path, float, list[tuple[float, float, str]]]]:
    """Synthesize each slide's narration and compute relative subtitle cues.

    - tts_backend='fish-audio': strictly uses Fish Audio (with retry backoff) and raises on failure
      instead of silently falling back to edge-tts.
    - tts_backend='auto': uses Fish Audio when FISH_AUDIO_API_KEY is configured, falling back to
      edge-tts if Fish Audio fails or is unconfigured.
    - tts_backend='edge-tts': always uses edge-tts.

    Returns list of (mp3_path, duration_sec, [(rel_start, rel_end, caption_text), ...]).
    """
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    fish_api_key = os.environ.get("FISH_AUDIO_API_KEY", "").strip()
    ref_id = (
        fish_reference_id
        if fish_reference_id is not None
        else os.environ.get("FISH_AUDIO_REFERENCE_ID", "")
    ).strip()
    model = (fish_model or os.environ.get("FISH_AUDIO_MODEL", "")).strip() or DEFAULT_FISH_MODEL
    speed = _rate_to_speed_factor(rate)

    backend = (tts_backend or os.environ.get("TTS_BACKEND", "auto")).strip().lower()
    strict_fish = backend == "fish-audio"
    if strict_fish:
        if not fish_api_key:
            raise RuntimeError("tts_backend='fish-audio' requires FISH_AUDIO_API_KEY")
        use_fish = True
    elif backend == "edge-tts":
        use_fish = False
    else:
        use_fish = bool(fish_api_key)

    if use_fish:
        ref_desc = "configured" if ref_id else "default"
        mode_desc = "strict" if strict_fish else "auto-fallback"
        print(
            f"[1/4] Using Fish Audio TTS (mode={mode_desc}, model={model}, "
            f"reference_id={ref_desc}, speed={speed:.2f})"
        )
    else:
        print(f"[1/4] Using edge-tts ({voice}, rate={rate})")

    results: list[tuple[Path, float, list[tuple[float, float, str]]]] = []
    segment_backends: list[str] = []
    segment_durations: list[float] = []
    for idx, text in enumerate(texts):
        mp3_path = audio_dir / f"seg_{idx:02d}.mp3"
        synthesized = False
        used_backend = "edge-tts"
        if use_fish:
            try:
                _synth_fish_audio(
                    text,
                    mp3_path,
                    api_key=fish_api_key,
                    reference_id=ref_id,
                    model=model,
                    speed=speed,
                )
                synthesized = True
                used_backend = "fish-audio"
            except Exception as exc:
                if strict_fish:
                    raise RuntimeError(
                        f"Strict Fish Audio TTS failed on segment {idx} after retries: {exc}"
                    ) from exc
                print(
                    f"[TTS] Fish Audio failed on segment {idx} ({exc}); "
                    f"falling back to edge-tts ({voice})..."
                )

        if not synthesized:
            asyncio.run(_synth_segment_async(text, mp3_path, voice=voice, rate=rate))
            used_backend = "edge-tts"

        duration = trim_trailing_silence(mp3_path)
        segment_backends.append(used_backend)
        segment_durations.append(round(duration, 2))

        chunks = split_caption_chunks(text)
        total_weight = sum(max(len(c), 1) for c in chunks)
        cues: list[tuple[float, float, str]] = []
        cursor = 0.0
        for chunk in chunks:
            seg_dur = duration * (max(len(chunk), 1) / total_weight)
            cues.append((cursor, min(cursor + seg_dur, duration), chunk))
            cursor += seg_dur

        results.append((mp3_path, duration, cues))

    if report_out is not None:
        fish_count = sum(1 for b in segment_backends if b == "fish-audio")
        edge_count = sum(1 for b in segment_backends if b == "edge-tts")
        report_out.update(
            {
                "requested_backend": backend,
                "strict_fish": strict_fish,
                "fish_model": model if use_fish else None,
                "fish_reference_id_configured": bool(ref_id),
                "rate": rate,
                "fish_speed": round(speed, 3),
                "fallback_voice": voice,
                "total_segments": len(segment_backends),
                "fish_segments": fish_count,
                "edge_fallback_segments": edge_count,
                "segment_backends": segment_backends,
                "segment_durations_sec": segment_durations,
            }
        )

    return results


def _fmt_ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    h = cs // 360000
    cs %= 360000
    m = cs // 6000
    cs %= 6000
    s = cs // 100
    cs %= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_ass_subtitles(
    cues: list[tuple[float, float, str]], out_ass: Path
) -> Path:
    """Write styled ASS subtitles for 1080x1350 portrait video."""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1350
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,42,&H00FFFFFF,&H000000FF,&H001E1B18,&HD01E1B18,1,0,0,0,100,100,1,0,3,14,0,2,50,50,62,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for start, end, text in cues:
        clean = text.replace("{", "(").replace("}", ")")
        lines.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},Default,,0,0,0,,{clean}\n"
        )
    out_ass.write_text("".join(lines), encoding="utf-8")
    return out_ass
