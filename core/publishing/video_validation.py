"""Validate local media before either channel submits an upload."""

import json
import math
import subprocess
from pathlib import Path

PROBE_TIMEOUT_SECONDS = 30


def _verify(
    path: Path,
    duration_range: tuple[float, float],
    sizes: tuple[tuple[int, int], ...] | None,
    *,
    landscape: bool,
) -> tuple[bool, str]:
    if not path.is_file():
        label = "16:9 video missing" if landscape else "Video file missing"
        return False, f"{label}: {path}"

    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height",
                "-of",
                "json",
                str(path.resolve()),
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False, f"ffprobe timed out after {PROBE_TIMEOUT_SECONDS}s"
    except OSError as exc:
        return False, f"ffprobe unavailable: {type(exc).__name__}"
    if result.returncode:
        detail = (result.stderr or "").strip()[:200] or f"exit {result.returncode}"
        return False, f"ffprobe failed: {detail}"

    try:
        info = json.loads(result.stdout)
    except (ValueError, TypeError, RecursionError):
        return False, "ffprobe returned invalid JSON"
    streams = info.get("streams") if isinstance(info, dict) else None
    if not isinstance(streams, list) or not all(isinstance(s, dict) for s in streams):
        return False, "ffprobe returned invalid stream metadata"
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video or not audio:
        return False, "Missing video or audio stream"

    try:
        width, height = int(video["width"]), int(video["height"])
        duration = float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return False, "Missing or invalid video dimensions or duration"
    if min(width, height) <= 0 or not math.isfinite(duration) or duration <= 0:
        return False, "Invalid video dimensions or duration"
    if sizes is not None and (width, height) not in sizes:
        expected = ", ".join(f"{w}x{h}" for w, h in sizes)
        label = "16:9 resolution" if landscape else "resolution"
        return False, f"Invalid {label} {width}x{height} (expected {expected})"

    vc = str(video.get("codec_name") or "unknown").lower()
    ac = str(audio.get("codec_name") or "unknown").lower()
    if vc not in {"h264", "avc1"}:
        return False, f"Invalid video codec {vc} (expected h264)"
    if ac != "aac":
        return False, f"Invalid audio codec {ac} (expected aac)"

    lo, hi = map(float, duration_range)
    if not lo <= duration <= hi:
        label = " Shorts window" if sizes == ((1080, 1920),) else ""
        return False, f"Duration {duration:.2f}s outside {lo:.1f}-{hi:.1f}s{label}"
    return True, f"Verified {path.name}: {width}x{height} {vc}+{ac}, {duration:.2f}s"


def verify_video_specs(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (10.0, 60.0),
    expected_size: tuple[int, int] | None = (1080, 1920),
) -> tuple[bool, str]:
    """Check a Short or custom render, optionally allowing any valid dimensions."""
    sizes = None if expected_size is None else (tuple(map(int, expected_size)),)
    return _verify(Path(video_path), duration_range, sizes, landscape=False)


def verify_16x9_video(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (120.0, 600.0),
    allowed_resolutions: tuple[tuple[int, int], ...] = ((1920, 1080), (1280, 720)),
) -> tuple[bool, str]:
    """Check a landscape episode or compilation against its resolution allowlist."""
    return _verify(Path(video_path), duration_range, allowed_resolutions, landscape=True)
