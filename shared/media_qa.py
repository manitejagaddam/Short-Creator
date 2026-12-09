"""Shared audio DSP, WCAG contrast, and 9:16 Shorts/Reels safe-zone QA helpers.

Zero environment reads, zero channel-specific state. Used by both
Tiny Genius (`demo_short/`) and Zinker (`zinker_v2/`).
"""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 44100
CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920

DEFAULT_SHORTS_DANGER_ZONES: dict[str, tuple[int, int, int, int]] = {
    "top_bar": (0, 0, CANVAS_WIDTH, 140),
    "right_icons": (920, 880, CANVAS_WIDTH, 1680),
    "bottom_bar": (0, 1620, CANVAS_WIDTH, CANVAS_HEIGHT),
}


def decode_to_mono_f32(
    path: Path,
    sample_rate: int = SAMPLE_RATE,
    empty_fallback_sec: float = 0.0,
) -> np.ndarray:
    """Decode any FFmpeg-supported audio file into a mono float32 numpy array."""
    res = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    if not res.stdout and empty_fallback_sec > 0.0:
        return np.zeros(int(empty_fallback_sec * sample_rate), dtype=np.float32)
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def trim_silence(
    samples: np.ndarray,
    threshold: float = 0.008,
    sample_rate: int = SAMPLE_RATE,
    pre_pad_sec: float = 0.04,
    post_pad_sec: float = 0.08,
) -> np.ndarray:
    """Trim leading and trailing silence from a mono audio buffer with gentle padding."""
    idx = np.where(np.abs(samples) > threshold)[0]
    if len(idx) == 0:
        return samples
    start = max(0, int(idx[0]) - int(pre_pad_sec * sample_rate))
    end = min(len(samples), int(idx[-1]) + int(post_pad_sec * sample_rate))
    return samples[start:end]


def compress_long_silences(
    samples: np.ndarray,
    *,
    sample_rate: int = 44100,
    threshold: float = 0.008,
    max_silence_sec: float = 0.22,
    keep_sec: float = 0.14,
) -> np.ndarray:
    """Tighten any contiguous silence longer than `max_silence_sec` down to `keep_sec` without clipping speech."""
    if len(samples) == 0 or max_silence_sec <= 0.0:
        return samples

    max_sil_samples = int(round(max_silence_sec * sample_rate))
    keep_samples = max(0, min(max_sil_samples, int(round(keep_sec * sample_rate))))
    if max_sil_samples <= 0 or keep_samples >= max_sil_samples:
        return samples

    amp = np.abs(samples) if samples.ndim == 1 else np.max(np.abs(samples), axis=-1)
    silent = amp <= threshold
    if not np.any(silent):
        return samples

    padded = np.concatenate(([False], silent, [False]))
    edges = np.diff(padded.astype(np.int8))
    starts = np.where(edges == 1)[0]
    ends = np.where(edges == -1)[0]

    # Fast path: no silent run exceeds max_silence_sec
    if not np.any((ends - starts) > max_sil_samples):
        return samples

    chunks: list[np.ndarray] = []
    cursor = 0
    fade_len = min(int(0.003 * sample_rate), keep_samples // 2)
    for start, end in zip(starts, ends):
        run_len = int(end - start)
        if run_len <= max_sil_samples:
            continue
        if start > cursor:
            chunks.append(samples[cursor:start])
        if keep_samples > 0:
            head_len = keep_samples // 2
            tail_len = keep_samples - head_len
            head = samples[start : start + head_len].copy() if head_len > 0 else samples[0:0]
            tail = samples[end - tail_len : end].copy() if tail_len > 0 else samples[0:0]
            if fade_len > 0 and head_len >= fade_len and tail_len >= fade_len:
                ramp_out = np.linspace(1.0, 0.0, fade_len, dtype=samples.dtype)
                ramp_in = np.linspace(0.0, 1.0, fade_len, dtype=samples.dtype)
                if samples.ndim > 1:
                    ramp_out = ramp_out[:, None]
                    ramp_in = ramp_in[:, None]
                head[-fade_len:] *= ramp_out
                tail[:fade_len] *= ramp_in
            if len(head) > 0:
                chunks.append(head)
            if len(tail) > 0:
                chunks.append(tail)
        cursor = int(end)

    if cursor < len(samples):
        chunks.append(samples[cursor:])
    if not chunks:
        return np.zeros((0,) + samples.shape[1:], dtype=samples.dtype)
    return np.concatenate(chunks, axis=0)


def write_wav_stereo(
    path: Path,
    data: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
) -> None:
    """Write a float32 mono (1D) or stereo (2D) array to a 16-bit PCM WAV file."""
    clipped = np.clip(data, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    channels = 1 if data.ndim == 1 else data.shape[1]
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def add_stereo(
    buf: np.ndarray,
    mono: np.ndarray,
    start_sec: float,
    pan: float = 0.0,
    sample_rate: int = SAMPLE_RATE,
) -> None:
    """Mix a mono float32 clip into a stereo buffer at `start_sec` with constant-power pan."""
    idx = int(round(start_sec * sample_rate))
    if idx < 0 or idx >= buf.shape[0]:
        return
    n = min(len(mono), buf.shape[0] - idx)
    if n <= 0:
        return
    left_gain = float(np.sqrt(0.5 * (1.0 - pan)))
    right_gain = float(np.sqrt(0.5 * (1.0 + pan)))
    buf[idx : idx + n, 0] += mono[:n] * left_gain
    buf[idx : idx + n, 1] += mono[:n] * right_gain


def ease_in_out(t: float) -> float:
    """Smoothstep cubic easing in `[0, 1]`."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def ease_out_cubic(t: float) -> float:
    """Decelerating cubic ease-out in `[0, 1]`."""
    t = max(0.0, min(1.0, t))
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def resolve_font_path(candidates: tuple[Path, ...] | list[Path] | None = None) -> Path | None:
    """Return the first existing font file from `candidates` or standard OS bold fonts."""
    default_candidates = (
        Path(r"C:\Windows\Fonts\comicbd.ttf"),
        Path(r"C:\Windows\Fonts\trebucbd.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    )
    for path in (candidates or default_candidates):
        if Path(path).is_file():
            return Path(path)
    return None


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Compute WCAG 2.1 relative luminance for an 8-bit `(R, G, B)` tuple."""
    def _lin(c: int) -> float:
        s = max(0.0, min(1.0, c / 255.0))
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def compute_contrast_ratio(fg_rgb: tuple[int, int, int], bg_rgb: tuple[int, int, int]) -> float:
    """Compute WCAG 2.1 contrast ratio (>= 4.5 for AA normal text, >= 3.0 for large text)."""
    l1 = relative_luminance(fg_rgb)
    l2 = relative_luminance(bg_rgb)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def rect_intersection(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    """Return intersection area in pixels^2 between two `(x0, y0, x1, y1)` rectangles."""
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0
    return int((ix1 - ix0) * (iy1 - iy0))


def check_shorts_safe_zone(
    box: tuple[int, int, int, int],
    *,
    width: int = CANVAS_WIDTH,
    height: int = CANVAS_HEIGHT,
    danger_zones: dict[str, tuple[int, int, int, int]] | None = None,
    check_top: bool = True,
    check_right_icons: bool = True,
    check_bottom_bar: bool = True,
    warn_prefix: str = "Box",
) -> dict[str, Any]:
    """Verify `(x0, y0, x1, y1)` stays inside canvas and avoids Shorts/Reels UI overlays."""
    x0, y0, x1, y1 = (int(v) for v in box)
    in_bounds = x0 >= 0 and y0 >= 0 and x1 <= width and y1 <= height and x1 > x0 and y1 > y0

    zones = danger_zones or DEFAULT_SHORTS_DANGER_ZONES
    overlaps: dict[str, int] = {}
    checks = {
        "top_bar": check_top,
        "right_icons": check_right_icons,
        "bottom_bar": check_bottom_bar,
    }
    for zone_name, enabled in checks.items():
        if not enabled or zone_name not in zones:
            continue
        area = rect_intersection((x0, y0, x1, y1), zones[zone_name])
        if area > 0:
            overlaps[zone_name] = area

    warnings: list[str] = []
    if not in_bounds:
        warnings.append(f"{warn_prefix} {box} exceeds {width}x{height} canvas")
    for zone_name, area in overlaps.items():
        warnings.append(f"{warn_prefix} overlaps '{zone_name}' danger zone by {area}px^2")

    return {
        "passed": bool(in_bounds and not overlaps),
        "box": (x0, y0, x1, y1),
        "in_bounds": in_bounds,
        "overlaps": overlaps,
        "warnings": warnings,
    }
