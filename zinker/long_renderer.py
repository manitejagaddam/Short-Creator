"""Dual-aspect (16:9 YouTube/FB + 9:16 Instagram Reels) compositor for Zinker Long Episodes.

Reuses the exact same 1344x768 scene PNGs and `mixed_audio.wav` (zero extra AI/TTS calls) to produce:
  1. `out_16x9_mp4` (1920x1080 @ 30fps H.264+AAC): Widescreen video for YouTube Videos tab & Facebook.
  2. `out_9x16_mp4` (1080x1920 @ 30fps H.264+AAC): Native vertical Instagram Reels adaptation with
     blurred scene backdrop, centered crisp 16:9 stage, top header, speaker pills, and karaoke captions.
  3. `thumb_png` (1280x720): High-contrast YouTube Video thumbnail built via Pillow (0 extra AI neurons).
"""

from __future__ import annotations

import math
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from core.shared.media_qa import ease_in_out as _ease_in_out, ease_out_cubic as _ease_out_cubic
from core.shared.video_effects import apply_opening_hook_burst, draw_living_motion_overlays
from zinker.cinema_renderer import (
    _FONT_CANDIDATES,
    _group_karaoke_chunks,
    _measure_wav_duration,
    _normalize_scene_timings,
    _render_end_card_rgba,
    _render_header_pill_rgba,
    _render_karaoke_card_rgba,
    _render_sfx_stamp_rgba,
    _render_speaker_pill_rgba,
    _resolve_font,
    _sanitize_display_text,
)
from zinker.config import FPS
from zinker.flux_visuals import extract_scene_number, sort_scene_images_natural
from zinker.name_scrub import scrub_text

W_16X9, H_16X9 = 1920, 1080
W_9X16, H_9X16 = 1080, 1920
TRANSITION_SEC = 0.28
MAX_REELS_DURATION_SEC = 174.0


def _load_scene_bgr(img_path: Path, min_w: int, min_h: int) -> np.ndarray:
    img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"Missing or unreadable scene image: {img_path}")
    h, w = img.shape[:2]
    if w < min_w or h < min_h:
        scale = max(min_w / max(1, w), min_h / max(1, h))
        img = cv2.resize(
            img,
            (max(min_w, int(round(w * scale))), max(min_h, int(round(h * scale)))),
            interpolation=cv2.INTER_LANCZOS4,
        )
    return img


def _sample_landscape_frame(
    img_bgr: np.ndarray,
    camera_motion: str,
    progress: float,
    scene_dur: float,
    out_w: int = W_16X9,
    out_h: int = H_16X9,
) -> np.ndarray:
    """Warp a 16:9 scene image into `(out_w, out_h)` with smooth comedy camera motion."""
    src_h, src_w = img_bgr.shape[:2]
    target_ar = out_w / float(out_h)
    src_ar = src_w / float(src_h)
    if src_ar > target_ar:
        base_h = float(src_h)
        base_w = base_h * target_ar
    else:
        base_w = float(src_w)
        base_h = base_w / target_ar

    p = max(0.0, min(1.0, progress))
    e = _ease_in_out(p)
    motion = str(camera_motion or "ken_burns_in").strip().lower()

    zoom, px, py, angle_deg = 1.05, 0.0, 0.0, 0.0
    if motion == "zoom_punch_in":
        punch = _ease_out_cubic(min(1.0, p / 0.25))
        zoom = 1.01 + 0.11 * punch + 0.02 * e
        py = 0.08 * (1.0 - punch) - 0.06 * e
    elif motion == "ken_burns_out":
        zoom = 1.13 - 0.11 * e
        px = 0.12 * (1.0 - e)
    elif motion == "pan_left":
        zoom = 1.11 + 0.02 * e
        px = 0.60 - 1.20 * e
    elif motion == "pan_right":
        zoom = 1.11 + 0.02 * e
        px = -0.60 + 1.20 * e
    elif motion == "dramatic_tilt":
        t_sc = p * max(0.2, scene_dur)
        decay = math.exp(-4.0 * t_sc)
        zoom = 1.06 + 0.08 * _ease_out_cubic(min(1.0, p / 0.20))
        angle_deg = 1.1 * decay * math.sin(t_sc * 26.0)
    else:
        zoom = 1.01 + 0.11 * e
        px = -0.14 + 0.28 * e

    crop_w = base_w / max(1.0, zoom)
    crop_h = base_h / max(1.0, zoom)
    margin_x = max(0.0, (src_w - crop_w) * 0.5)
    margin_y = max(0.0, (src_h - crop_h) * 0.5)
    cx = max(crop_w * 0.5, min(src_w - crop_w * 0.5, src_w * 0.5 + px * margin_x))
    cy = max(crop_h * 0.5, min(src_h - crop_h * 0.5, src_h * 0.5 + py * margin_y))

    scale = out_w / crop_w
    mat = cv2.getRotationMatrix2D((cx, cy), angle_deg, scale)
    mat[0, 2] += out_w * 0.5 - cx
    mat[1, 2] += out_h * 0.5 - cy
    return cv2.warpAffine(
        img_bgr,
        mat,
        (out_w, out_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT_101,
    )


def _blend_transition(cur_frame: np.ndarray, nxt_frame: np.ndarray, kind: str, p: float) -> np.ndarray:
    p = max(0.0, min(1.0, p))
    w = cur_frame.shape[1]
    k = str(kind or "zoom_dissolve").strip().lower()
    if k in {"whip_pan", "slide_left"}:
        shift = int(round(_ease_in_out(p) * w))
        if 0 < shift < w:
            out = np.empty_like(cur_frame)
            out[:, : w - shift] = cur_frame[:, shift:]
            out[:, w - shift :] = nxt_frame[:, :shift]
            blur_k = int(1 + (32 if k == "whip_pan" else 10) * math.sin(math.pi * p))
            if blur_k >= 3:
                out = cv2.blur(out, (blur_k | 1, 1))
            return out
    if k == "cut_flash":
        base = nxt_frame.copy() if p >= 0.5 else cur_frame.copy()
        flash = 0.45 * (max(0.0, 1.0 - abs(2.0 * p - 1.0)) ** 1.6)
        if flash > 0.01:
            white = np.full_like(base, (245, 250, 255))
            return cv2.addWeighted(white, flash, base, 1.0 - flash, 0)
        return base
    return cv2.addWeighted(nxt_frame, p, cur_frame, 1.0 - p, 0)


def _composite_card(
    frame_bgr: np.ndarray,
    card_rgba: np.ndarray,
    center_x: int,
    center_y: int,
    *,
    scale: float = 1.0,
    opacity: float = 1.0,
) -> None:
    if opacity <= 0.01:
        return
    h_f, w_f = frame_bgr.shape[:2]
    ch, cw = card_rgba.shape[:2]
    if abs(scale - 1.0) > 0.01:
        nw = max(2, int(round(cw * scale)))
        nh = max(2, int(round(ch * scale)))
        card = cv2.resize(card_rgba, (nw, nh), interpolation=cv2.INTER_LINEAR)
    else:
        card, nw, nh = card_rgba, cw, ch

    x0 = int(round(center_x - nw * 0.5))
    y0 = int(round(center_y - nh * 0.5))
    x1 = min(w_f, x0 + nw)
    y1 = min(h_f, y0 + nh)
    cx0, cy0 = max(0, -x0), max(0, -y0)
    x0, y0 = max(0, x0), max(0, y0)
    if x1 <= x0 or y1 <= y0:
        return
    patch = card[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
    if patch.size == 0:
        return
    alpha_u8 = patch[:, :, 3:4]
    if opacity < 0.999:
        alpha_f = (alpha_u8.astype(np.float32) / 255.0) * min(1.0, opacity)
        roi = frame_bgr[y0:y1, x0:x1].astype(np.float32)
        bgr = patch[:, :, [2, 1, 0]].astype(np.float32)
        frame_bgr[y0:y1, x0:x1] = (roi * (1.0 - alpha_f) + bgr * alpha_f).astype(np.uint8)
        return
    # Fast uint8 SIMD path for opacity == 1.0
    inv = 255 - np.repeat(alpha_u8, 3, axis=2)
    alpha_f = alpha_u8.astype(np.float32) / 255.0
    premult = np.clip(np.rint(patch[:, :, [2, 1, 0]].astype(np.float32) * alpha_f), 0, 255).astype(np.uint8)
    roi = frame_bgr[y0:y1, x0:x1]
    cv2.multiply(roi, inv, dst=roi, scale=1.0 / 255.0)
    cv2.add(roi, premult, dst=roi)


def _build_scrim_tiles(width: int, height: int, y0: int, max_alpha: float = 0.72) -> tuple[np.ndarray, np.ndarray]:
    scrim_h = height - y0
    ramp = np.linspace(0.0, 1.0, scrim_h, dtype=np.float32) ** 1.45
    alpha = (ramp * max_alpha)[:, None, None]
    inv = np.ascontiguousarray(np.broadcast_to(np.clip(np.rint((1.0 - alpha) * 255.0), 0, 255).astype(np.uint8), (scrim_h, width, 3)))
    add = np.ascontiguousarray(np.broadcast_to(np.clip(np.rint(np.array([22.0, 13.0, 10.0], dtype=np.float32) * alpha), 0, 255).astype(np.uint8), (scrim_h, width, 3)))
    return inv, add


def _apply_scrim(frame: np.ndarray, y0: int, inv: np.ndarray, add: np.ndarray) -> None:
    roi = frame[y0:, :, :]
    cv2.multiply(roi, inv, dst=roi, scale=1.0 / 255.0)
    cv2.add(roi, add, dst=roi)


def _open_ffmpeg_pipe(
    out_mp4: Path,
    width: int,
    height: int,
    audio_wav: Path,
    log_path: Path,
    *,
    fps: int = FPS,
    preset: str = "fast",
) -> subprocess.Popen[bytes]:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-i",
        str(audio_wav),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        "21",
        "-tune",
        "animation",
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-x264-params",
        "colorprim=bt709:transfer=bt709:colormatrix=bt709:range=tv",
        "-af",
        "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_fh)
    proc._log_fh = log_fh  # type: ignore[attr-defined]
    return proc


def _close_ffmpeg_pipe(proc: subprocess.Popen[bytes], log_path: Path) -> None:
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except Exception:
        pass
    ret = proc.wait()
    log_fh = getattr(proc, "_log_fh", None)
    if log_fh is not None:
        try:
            log_fh.close()
        except Exception:
            pass
    if ret != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:] if log_path.is_file() else ""
        raise RuntimeError(f"FFmpeg failed with exit code {ret}:\n{tail}")
    log_path.unlink(missing_ok=True)


def generate_long_thumbnail(
    scene_image: Path,
    title: str,
    dst_png: Path,
    *,
    badge: str = "ZINKER SPECIAL",
) -> Path:
    """Build a crisp 1280x720 YouTube Video thumbnail from an existing scene PNG (0 AI neurons)."""
    dst_png = Path(dst_png)
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(scene_image) as raw_im:
        im = raw_im.convert("RGB")
    tw, th = 1280, 720
    scale = max(tw / im.width, th / im.height)
    bg = im.resize((int(round(im.width * scale)), int(round(im.height * scale))), Image.Resampling.LANCZOS)
    x0 = max(0, (bg.width - tw) // 2)
    y0 = max(0, (bg.height - th) // 2)
    canvas = bg.crop((x0, y0, x0 + tw, y0 + th)).convert("RGBA")

    # Left/bottom readability gradient
    grad = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(th):
        a = int(175 * max(0.0, (y - th * 0.42) / (th * 0.58)) ** 1.3)
        gd.line([(0, y), (tw, y)], fill=(12, 16, 28, min(210, a)))
    canvas = Image.alpha_composite(canvas, grad)
    draw = ImageDraw.Draw(canvas)

    badge_font = _resolve_font(_FONT_CANDIDATES, 32)
    badge_txt = _sanitize_display_text(badge).upper()[:24]
    bb = draw.textbbox((0, 0), badge_txt, font=badge_font)
    bw, bh = (bb[2] - bb[0]) + 44, (bb[3] - bb[1]) + 22
    draw.rounded_rectangle((54, 48, 54 + bw, 48 + bh), radius=24, fill=(255, 107, 53, 248), outline=(15, 18, 30, 255), width=4)
    draw.text((54 + 22 - bb[0], 48 + 11 - bb[1]), badge_txt, font=badge_font, fill=(255, 255, 255, 255))

    title_font = _resolve_font(_FONT_CANDIDATES, 66)
    clean_title = _sanitize_display_text(title)
    words = clean_title.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        box = draw.textbbox((0, 0), cand, font=title_font, stroke_width=8)
        if (box[2] - box[0]) <= tw - 110 or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    y_cur = th - 64 - len(lines) * 82
    for line in lines:
        draw.text(
            (58, y_cur),
            line,
            font=title_font,
            fill=(255, 224, 72, 255),
            stroke_width=8,
            stroke_fill=(12, 14, 24, 255),
        )
        y_cur += 84

    canvas.convert("RGB").save(dst_png, format="PNG")
    return dst_png


def _build_blurred_vertical_bg(src_bgr: np.ndarray) -> np.ndarray:
    """Create a soft 1080x1920 blurred watercolor backdrop from a 1344x768 scene image."""
    sh, sw = src_bgr.shape[:2]
    scale = max(W_9X16 / sw, H_9X16 / sh)
    resized = cv2.resize(src_bgr, (int(round(sw * scale)), int(round(sh * scale))), interpolation=cv2.INTER_LINEAR)
    x0 = max(0, (resized.shape[1] - W_9X16) // 2)
    y0 = max(0, (resized.shape[0] - H_9X16) // 2)
    cropped = resized[y0 : y0 + H_9X16, x0 : x0 + W_9X16]
    pil_bg = Image.fromarray(cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)).filter(ImageFilter.GaussianBlur(radius=28))
    arr = (np.asarray(pil_bg, dtype=np.float32) * 0.58).astype(np.uint8)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def _apply_living_motion_16x9(
    frame_bgr: np.ndarray,
    t: float,
    *,
    scene_id: int,
    scene_age: float,
    series_key: str = "",
) -> np.ndarray:
    """Apply `apply_opening_hook_burst` and scaled 16:9 Living Motion overlays without obstructing captions."""
    out = frame_bgr
    if t < 0.30:
        out = apply_opening_hook_burst(out, t, burst_sec=0.30, max_zoom=0.055, contrast_boost=0.07)
    out = draw_living_motion_overlays(
        out,
        t,
        scene_id=scene_id,
        scene_age=scene_age,
        series_key=series_key,
        style="zinker",
    )

    # Scaled 16:9 corner comic speed lines during cut entry (0..0.28s)
    h, w = out.shape[:2]
    if 0.0 <= scene_age < 0.28:
        fade = (1.0 - scene_age / 0.28) ** 1.3
        alpha = 0.26 * fade
        cx, cy = w // 2, int(h * 0.45)
        r_outer = int(min(w, h) * 0.72)
        r_inner = int(min(w, h) * 0.50 + 24 * (1.0 - fade))
        y_min, y_max = int(h * 0.08), int(h * 0.76)
        for deg in (-162, -148, -32, -18, 16, 30, 150, 164):
            rad = math.radians(deg)
            x1 = int(cx + r_outer * math.cos(rad))
            y1 = int(cy + r_outer * math.sin(rad))
            x2 = int(cx + r_inner * math.cos(rad))
            y2 = int(cy + r_inner * math.sin(rad))
            if not (y_min <= y1 <= y_max and y_min <= y2 <= y_max):
                continue
            rx0, ry0 = max(0, min(x1, x2) - 4), max(0, min(y1, y2) - 4)
            rx1, ry1 = min(w, max(x1, x2) + 4), min(h, max(y1, y2) + 4)
            if rx1 <= rx0 or ry1 <= ry0:
                continue
            roi = out[ry0:ry1, rx0:rx1]
            patch = roi.copy()
            cv2.line(patch, (x1 - rx0, y1 - ry0), (x2 - rx0, y2 - ry0), (53, 107, 255), 3, lineType=cv2.LINE_AA)
            cv2.addWeighted(patch, alpha, roi, 1.0 - alpha, 0, dst=roi)

    return out


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000.0)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def write_long_srt(
    word_timings: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    timings: list[dict[str, Any]],
    srt_path: Path | str,
) -> Path:
    """Write standard UTF-8 SubRip (.srt) captions for YouTube 16:9 upload."""
    out_path = Path(srt_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    chunks = _group_karaoke_chunks(word_timings, scenes, timings)

    # Merge tiny adjacent chunks within the same scene up to ~6 words / 42 chars for clean CC reading
    cues: list[dict[str, Any]] = []
    for ch in chunks:
        txt = _sanitize_display_text(" ".join(str(w.get("word") or "").strip() for w in ch.get("words") or [])).strip()
        if not txt:
            continue
        st = max(0.0, float(ch["start"]))
        en = max(st + 0.12, float(ch["end"]))
        sid = ch.get("scene_id")
        if (
            cues
            and cues[-1]["scene_id"] == sid
            and (st - cues[-1]["end"]) <= 0.25
            and len(cues[-1]["text"]) + 1 + len(txt) <= 42
            and len((cues[-1]["text"] + " " + txt).split()) <= 7
        ):
            cues[-1]["text"] = f"{cues[-1]['text']} {txt}"
            cues[-1]["end"] = max(cues[-1]["end"], en)
        else:
            cues.append({"start": st, "end": en, "scene_id": sid, "text": txt})

    lines: list[str] = []
    prev_end = 0.0
    for idx, cue in enumerate(cues, start=1):
        st = max(prev_end, float(cue["start"]))
        en = max(st + 0.10, float(cue["end"]))
        prev_end = en
        lines.append(f"{idx}\n{_fmt_srt_ts(st)} --> {_fmt_srt_ts(en)}\n{cue['text']}\n")

    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out_path


def _ordered_scene_images(scene_images: list[Path], count: int) -> list[Path]:
    paths = [Path(p) for p in scene_images]
    nums = [extract_scene_number(p) for p in paths]
    if paths and all(n is not None for n in nums) and nums != sorted(nums):
        paths = sort_scene_images_natural(paths)
    return paths[:count]


def _resolve_cutdown_indices(
    scenes: list[dict[str, Any]],
    timings: list[dict[str, Any]],
    cutdown_scene_ids: list[int] | None = None,
    *,
    ep: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
    max_duration_sec: float = MAX_REELS_DURATION_SEC,
) -> list[int]:
    """Select ordered 0-based scene indices for a `<175s` 9:16 IG Reels cutdown."""
    n = len(scenes)
    if n == 0:
        return []
    total_dur = float(timings[-1]["end"]) if timings else 0.0
    raw_ids = cutdown_scene_ids
    if not raw_ids and story is not None:
        raw_ids = story.get("reels_cutdown_scene_ids")
    if not raw_ids and ep is not None:
        raw_ids = ep.get("reels_cutdown_scene_ids")

    id_to_idx: dict[int, int] = {}
    for idx, sc in enumerate(scenes):
        sid = int(sc.get("id") or (idx + 1))
        id_to_idx[sid] = idx

    chosen: list[int] = []
    if raw_ids:
        for raw in raw_ids:
            try:
                sid = int(raw)
            except (TypeError, ValueError):
                continue
            idx = id_to_idx.get(sid)
            if idx is None and 1 <= sid <= n:
                idx = sid - 1
            if idx is not None and idx not in chosen:
                chosen.append(idx)
        chosen.sort()
    elif total_dur <= max_duration_sec:
        return list(range(n))
    else:
        # Smart deterministic fallback: opening hook + evenly spaced peaks + climax/punchline
        must_have = [0]
        if n >= 3:
            must_have.append(n - 2)
        if n >= 2:
            must_have.append(n - 1)
        chosen = sorted(set(must_have))
        dur_sum = sum(max(0.2, timings[i]["end"] - timings[i]["start"]) for i in chosen)
        middle = [i for i in range(1, max(1, n - 2))]
        if middle:
            step = max(1, len(middle) // 8)
            candidates = middle[::step] + [i for i in middle if i not in middle[::step]]
            for i in candidates:
                d = max(0.2, timings[i]["end"] - timings[i]["start"])
                if dur_sum + d <= max_duration_sec - 0.5:
                    chosen.append(i)
                    dur_sum += d
            chosen.sort()

    if not chosen:
        chosen = [0]

    # Hard cap total cutdown duration <= max_duration_sec while preserving hook (first) & punchline (last)
    def _idx_dur(i: int) -> float:
        return max(0.2, float(timings[i]["end"]) - float(timings[i]["start"]))

    while len(chosen) > 1 and sum(_idx_dur(i) for i in chosen) > max_duration_sec:
        if len(chosen) > 2:
            # Drop the middle scene with lowest priority (closest to center-left)
            chosen.pop(len(chosen) // 2)
        else:
            chosen.pop(0)

    return chosen


def _build_cutdown_audio_and_timings(
    audio_wav: Path,
    scenes: list[dict[str, Any]],
    timings: list[dict[str, Any]],
    word_timings: list[dict[str, Any]],
    selected_indices: list[int],
    out_wav: Path,
    *,
    max_duration_sec: float = MAX_REELS_DURATION_SEC,
) -> tuple[Path, list[dict[str, Any]], list[dict[str, Any]], float]:
    """Slice `audio_wav` and remap timings/words for `selected_indices` cleanly."""
    full_dur = float(timings[-1]["end"]) if timings else _measure_wav_duration(audio_wav)
    if selected_indices == list(range(len(scenes))) and full_dur <= max_duration_sec:
        return audio_wav, timings, word_timings, full_dur

    with wave.open(str(audio_wav), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate() or 44100
        raw_frames = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width {sampwidth} in {audio_wav}")

    pcm = np.frombuffer(raw_frames, dtype=np.int16)
    total_samples = len(pcm) // max(1, n_channels)
    pcm = pcm[: total_samples * n_channels].reshape((total_samples, n_channels))

    chunks_pcm: list[np.ndarray] = []
    cut_timings: list[dict[str, Any]] = []
    cut_words: list[dict[str, Any]] = []
    cursor_sec = 0.0
    fade_samples = min(int(0.018 * sr), 1024)

    for pos, orig_idx in enumerate(selected_indices):
        tm = timings[orig_idx]
        sc = scenes[orig_idx]
        sid = int(sc.get("id") or tm.get("id") or (orig_idx + 1))
        orig_st = float(tm["start"])
        orig_en = float(tm["end"])
        orig_sp_en = float(tm.get("speech_end", orig_en))

        i0 = max(0, min(total_samples, int(round(orig_st * sr))))
        i1 = max(i0, min(total_samples, int(round(orig_en * sr))))
        seg = pcm[i0:i1].astype(np.float32)

        # Apply tiny de-click fade at non-contiguous scene jumps
        if len(seg) > fade_samples * 2 and fade_samples > 1:
            if pos > 0 and selected_indices[pos - 1] + 1 != orig_idx:
                ramp_in = np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)[:, None]
                seg[:fade_samples] *= ramp_in
            if pos < len(selected_indices) - 1 and selected_indices[pos + 1] != orig_idx + 1:
                ramp_out = np.linspace(1.0, 0.0, fade_samples, dtype=np.float32)[:, None]
                seg[-fade_samples:] *= ramp_out

        # Hard clamp final slice if float rounding nudges over max_duration_sec
        rem_samples = max(1, int(round((max_duration_sec - cursor_sec) * sr)))
        if len(seg) > rem_samples:
            seg = seg[:rem_samples]
            if len(seg) > fade_samples > 1:
                seg[-fade_samples:] *= np.linspace(1.0, 0.0, fade_samples, dtype=np.float32)[:, None]

        seg_dur = len(seg) / float(sr)
        new_st = round(cursor_sec, 3)
        new_en = round(cursor_sec + seg_dur, 3)
        sp_offset = max(0.05, min(seg_dur, orig_sp_en - orig_st))
        new_sp_en = round(cursor_sec + sp_offset, 3)
        shift = cursor_sec - orig_st

        cut_timings.append(
            {
                "id": sid,
                "start": new_st,
                "speech_end": new_sp_en,
                "end": new_en,
                "duration": round(seg_dur, 3),
            }
        )
        for w in word_timings:
            w_sid = w.get("scene_id")
            ws = float(w.get("start", 0.0))
            we = float(w.get("end", ws))
            mid = 0.5 * (ws + we)
            matched = (w_sid is not None and int(w_sid) == sid) or (
                w_sid is None and (orig_st - 0.05) <= mid <= (orig_en + 0.05)
            )
            if matched and (ws + shift) < new_en:
                cut_words.append(
                    {
                        **w,
                        "scene_id": sid,
                        "start": round(max(new_st, ws + shift), 3),
                        "end": round(min(new_en, max(new_st + 0.06, we + shift)), 3),
                    }
                )

        chunks_pcm.append(np.clip(np.rint(seg), -32767, 32767).astype(np.int16))
        cursor_sec += seg_dur

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    merged = np.concatenate(chunks_pcm, axis=0) if chunks_pcm else np.zeros((sr, n_channels), dtype=np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(n_channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sr)
        wf.writeframes(merged.tobytes())

    return out_wav, cut_timings, cut_words, round(cursor_sec, 3)


def render_long_16x9(
    *,
    ep: dict[str, Any],
    story: dict[str, Any],
    scene_images: list[Path],
    audio_info: dict[str, Any],
    out_16x9_mp4: Path,
    thumb_png: Path | None = None,
    srt_path: Path | None = None,
    snapshot_dir: Path | None = None,
    preset: str = "fast",
) -> dict[str, Any]:
    """Render the full 1920x1080 @ 30fps H.264+AAC YouTube/FB master, .srt captions, and 1280x720 thumbnail."""
    scenes: list[dict[str, Any]] = list(story.get("scenes") or [])
    if not scenes or not scene_images or len(scene_images) < len(scenes):
        raise ValueError(
            f"Expected at least {len(scenes)} scene_images for long episode rendering, "
            f"got {len(scene_images) if scene_images else 0}."
        )

    audio_wav = Path(audio_info.get("mixed_wav_path") or audio_info.get("wav_path") or "")
    if not audio_wav.is_file():
        raise FileNotFoundError(f"Missing mixed audio WAV: {audio_wav}")

    total_dur = float(audio_info.get("total_duration") or audio_info.get("duration_sec") or _measure_wav_duration(audio_wav))
    total_frames = max(1, int(round(total_dur * FPS)))
    timings = _normalize_scene_timings(scenes, list(audio_info.get("scenes_timing") or []), total_dur)

    ordered_imgs = _ordered_scene_images([Path(p) for p in scene_images], len(scenes))
    loaded_imgs = [_load_scene_bgr(p, 1280, 720) for p in ordered_imgs]
    inv_16, add_16 = _build_scrim_tiles(W_16X9, H_16X9, 720, max_alpha=0.72)

    header_card = _render_header_pill_rgba(ep, story)
    end_card = _render_end_card_rgba(str(story.get("end_card_text") or "FOLLOW FOR MORE!"))
    sfx_cards = [
        _render_sfx_stamp_rgba(str(sc.get("on_screen_text") or "").strip(), idx)
        if str(sc.get("on_screen_text") or "").strip()
        else None
        for idx, sc in enumerate(scenes)
    ]
    speaker_cards = [
        _render_speaker_pill_rgba(
            scrub_text(str(sc.get("speaker_badge") or sc.get("speaker") or "STORY").strip(), "STORY") or "STORY"
        )
        for sc in scenes
    ]

    word_timings = list(audio_info.get("word_timings") or audio_info.get("words") or [])
    chunks = _group_karaoke_chunks(word_timings, scenes, timings)
    chunk_cards: dict[tuple[int, int], np.ndarray] = {
        (c_idx, w_idx): _render_karaoke_card_rgba(ch["words"], w_idx)
        for c_idx, ch in enumerate(chunks)
        for w_idx in range(len(ch["words"]))
    }

    out_16x9_mp4 = Path(out_16x9_mp4)
    out_16x9_mp4.parent.mkdir(parents=True, exist_ok=True)
    resolved_srt = Path(srt_path) if srt_path is not None else out_16x9_mp4.with_suffix(".srt")
    srt_out = write_long_srt(word_timings, scenes, timings, resolved_srt)

    keyframe_frames: dict[int, int] = {}
    if snapshot_dir is not None:
        snapshot_dir = Path(snapshot_dir)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        for stale in snapshot_dir.glob("keyframe_*.png"):
            stale.unlink(missing_ok=True)
        for idx, tm in enumerate(timings, start=1):
            sc_span = tm["end"] - tm["start"]
            mid_t = min(tm["end"] - 0.08, tm["start"] + max(0.22, min(sc_span * 0.5, (tm["speech_end"] - tm["start"]) * 0.5)))
            f_num = max(0, min(total_frames - 1, int(round(mid_t * FPS))))
            while f_num in keyframe_frames and f_num < total_frames - 1:
                f_num += 1
            keyframe_frames[f_num] = idx

    series_key = f"{ep.get('genre') or ''} {ep.get('title') or ''} {story.get('world_style') or ''}"
    log_16 = out_16x9_mp4.with_suffix(".ffmpeg.log")
    proc_16 = _open_ffmpeg_pipe(out_16x9_mp4, W_16X9, H_16X9, audio_wav, log_16, preset=preset)
    chunk_ptr = 0
    scene_ptr = 0
    try:
        for f_idx in range(total_frames):
            t = f_idx / float(FPS)
            while scene_ptr < len(timings) - 1 and t >= timings[scene_ptr]["end"]:
                scene_ptr += 1
            cur_idx = scene_ptr
            sc = scenes[cur_idx]
            tm = timings[cur_idx]
            sc_dur = max(0.2, tm["end"] - tm["start"])
            sc_prog = (t - tm["start"]) / sc_dur
            scene_age = max(0.0, t - tm["start"])

            frame_16 = _sample_landscape_frame(
                loaded_imgs[cur_idx],
                str(sc.get("camera_motion") or "ken_burns_in"),
                sc_prog,
                sc_dur,
                out_w=W_16X9,
                out_h=H_16X9,
            )
            if cur_idx < len(timings) - 1:
                time_left = tm["end"] - t
                if 0.0 <= time_left < TRANSITION_SEC:
                    nxt_idx = cur_idx + 1
                    nxt_sc, nxt_tm = scenes[nxt_idx], timings[nxt_idx]
                    nxt_dur = max(0.2, nxt_tm["end"] - nxt_tm["start"])
                    nxt_16 = _sample_landscape_frame(
                        loaded_imgs[nxt_idx],
                        str(nxt_sc.get("camera_motion") or "ken_burns_in"),
                        max(0.0, (t - nxt_tm["start"]) / nxt_dur),
                        nxt_dur,
                        out_w=W_16X9,
                        out_h=H_16X9,
                    )
                    frame_16 = _blend_transition(
                        frame_16,
                        nxt_16,
                        str(sc.get("transition") or nxt_sc.get("transition") or "zoom_dissolve"),
                        1.0 - (time_left / TRANSITION_SEC),
                    )

            frame_16 = _apply_living_motion_16x9(
                frame_16,
                t,
                scene_id=int(sc.get("id") or (cur_idx + 1)),
                scene_age=scene_age,
                series_key=series_key,
            )
            _apply_scrim(frame_16, 720, inv_16, add_16)

            if t <= 3.0:
                op = min(1.0, (t + 0.05) / 0.25, max(0.0, (3.0 - t) / 0.35))
                _composite_card(frame_16, header_card, W_16X9 // 2, 72, opacity=op)

            sfx_card = sfx_cards[cur_idx]
            if sfx_card is not None:
                sfx_start = tm["start"] + 0.12
                sfx_end = min(tm["end"] - 0.10, tm["start"] + max(1.8, sc_dur * 0.45))
                if sfx_start <= t <= sfx_end:
                    _composite_card(frame_16, sfx_card, W_16X9 - 290, 175, scale=0.92)

            sp_badge_key = str(sc.get("speaker_badge") or sc.get("speaker") or "STORY").strip().upper()
            if sp_badge_key not in {"STORY", "POV", "NARRATOR"}:
                _composite_card(frame_16, speaker_cards[cur_idx], W_16X9 // 2, 770)

            while chunk_ptr < len(chunks) and t > chunks[chunk_ptr]["end"]:
                chunk_ptr += 1
            if chunk_ptr < len(chunks):
                ch = chunks[chunk_ptr]
                if ch["start"] <= t <= ch["end"]:
                    active_w_idx = 0
                    for w_i, w_item in enumerate(ch["words"]):
                        if t >= float(w_item["start"]) - 0.02:
                            active_w_idx = w_i
                    card = chunk_cards[(chunk_ptr, active_w_idx)]
                    _composite_card(frame_16, card, W_16X9 // 2, 915, scale=0.88)

            if end_card is not None and total_dur > 2.5 and t >= total_dur - 1.6:
                ec_op = min(1.0, (t - (total_dur - 1.6)) / 0.2)
                _composite_card(frame_16, end_card, W_16X9 // 2, 1005, scale=0.9, opacity=ec_op)

            if snapshot_dir is not None and f_idx in keyframe_frames:
                cv2.imwrite(str(snapshot_dir / f"keyframe_{keyframe_frames[f_idx]:02d}.png"), frame_16)

            assert proc_16.stdin is not None
            proc_16.stdin.write(frame_16.tobytes())
    finally:
        _close_ffmpeg_pipe(proc_16, log_16)

    thumb_out: Path | None = None
    if thumb_png is not None:
        thumb_out = generate_long_thumbnail(
            ordered_imgs[0],
            str(story.get("title") or ep.get("title") or "Zinker Comedy Special"),
            Path(thumb_png),
        )

    return {
        "video_16x9": out_16x9_mp4,
        "thumbnail": thumb_out,
        "srt_path": srt_out,
        "duration_sec": round(total_dur, 2),
        "scenes_timing": timings,
    }


def render_long_9x16_cutdown(
    *,
    ep: dict[str, Any],
    story: dict[str, Any],
    scene_images: list[Path],
    audio_info: dict[str, Any],
    out_9x16_mp4: Path,
    cutdown_scene_ids: list[int] | None = None,
    max_duration_sec: float = MAX_REELS_DURATION_SEC,
    preset: str = "fast",
) -> dict[str, Any]:
    """Render a `< 175s` 1080x1920 IG Reels cutdown from `reels_cutdown_scene_ids` (0 extra AI calls)."""
    scenes: list[dict[str, Any]] = list(story.get("scenes") or [])
    if not scenes or not scene_images or len(scene_images) < len(scenes):
        raise ValueError(
            f"Expected at least {len(scenes)} scene_images for 9:16 cutdown rendering, "
            f"got {len(scene_images) if scene_images else 0}."
        )

    audio_wav = Path(audio_info.get("mixed_wav_path") or audio_info.get("wav_path") or "")
    if not audio_wav.is_file():
        raise FileNotFoundError(f"Missing mixed audio WAV: {audio_wav}")

    full_dur = float(audio_info.get("total_duration") or audio_info.get("duration_sec") or _measure_wav_duration(audio_wav))
    full_timings = _normalize_scene_timings(scenes, list(audio_info.get("scenes_timing") or []), full_dur)
    full_words = list(audio_info.get("word_timings") or audio_info.get("words") or [])
    ordered_imgs = _ordered_scene_images([Path(p) for p in scene_images], len(scenes))

    sel_indices = _resolve_cutdown_indices(
        scenes,
        full_timings,
        cutdown_scene_ids=cutdown_scene_ids,
        ep=ep,
        story=story,
        max_duration_sec=min(174.5, float(max_duration_sec)),
    )
    sel_scenes = [scenes[i] for i in sel_indices]
    sel_imgs = [_load_scene_bgr(ordered_imgs[i], 1280, 720) for i in sel_indices]
    selected_ids = [int(sc.get("id") or (i + 1)) for sc, i in zip(sel_scenes, sel_indices)]

    out_9x16_mp4 = Path(out_9x16_mp4)
    out_9x16_mp4.parent.mkdir(parents=True, exist_ok=True)
    log_9 = out_9x16_mp4.with_suffix(".ffmpeg.log")

    with tempfile.TemporaryDirectory(prefix="zinker_reels_cut_") as tmp_dir:
        cut_wav_path, timings, word_timings, total_dur = _build_cutdown_audio_and_timings(
            audio_wav,
            scenes,
            full_timings,
            full_words,
            sel_indices,
            Path(tmp_dir) / "cutdown.wav",
            max_duration_sec=min(174.5, float(max_duration_sec)),
        )
        total_frames = max(1, int(round(total_dur * FPS)))

        inv_9, add_9 = _build_scrim_tiles(W_9X16, H_9X16, 1220, max_alpha=0.74)
        header_card = _render_header_pill_rgba(ep, story)
        end_card = _render_end_card_rgba(str(story.get("end_card_text") or "FOLLOW FOR MORE!"))
        sfx_cards = [
            _render_sfx_stamp_rgba(str(sc.get("on_screen_text") or "").strip(), idx)
            if str(sc.get("on_screen_text") or "").strip()
            else None
            for idx, sc in enumerate(sel_scenes)
        ]
        speaker_cards = [
            _render_speaker_pill_rgba(
                scrub_text(str(sc.get("speaker_badge") or sc.get("speaker") or "STORY").strip(), "STORY") or "STORY"
            )
            for sc in sel_scenes
        ]
        chunks = _group_karaoke_chunks(word_timings, sel_scenes, timings)
        chunk_cards: dict[tuple[int, int], np.ndarray] = {
            (c_idx, w_idx): _render_karaoke_card_rgba(ch["words"], w_idx)
            for c_idx, ch in enumerate(chunks)
            for w_idx in range(len(ch["words"]))
        }

        blurred_cache: dict[int, np.ndarray] = {}
        panel_w, panel_h = 1040, 585
        panel_x0 = (W_9X16 - panel_w) // 2
        panel_y0 = 460
        series_key = f"{ep.get('genre') or ''} {ep.get('title') or ''} {story.get('world_style') or ''}"

        proc_9 = _open_ffmpeg_pipe(out_9x16_mp4, W_9X16, H_9X16, cut_wav_path, log_9, preset=preset)
        chunk_ptr = 0
        scene_ptr = 0
        try:
            for f_idx in range(total_frames):
                t = f_idx / float(FPS)
                while scene_ptr < len(timings) - 1 and t >= timings[scene_ptr]["end"]:
                    scene_ptr += 1
                cur_idx = scene_ptr
                sc = sel_scenes[cur_idx]
                tm = timings[cur_idx]
                sc_dur = max(0.2, tm["end"] - tm["start"])
                sc_prog = (t - tm["start"]) / sc_dur
                scene_age = max(0.0, t - tm["start"])

                stage_16 = _sample_landscape_frame(
                    sel_imgs[cur_idx],
                    str(sc.get("camera_motion") or "ken_burns_in"),
                    sc_prog,
                    sc_dur,
                    out_w=panel_w,
                    out_h=panel_h,
                )
                if cur_idx < len(timings) - 1:
                    time_left = tm["end"] - t
                    if 0.0 <= time_left < TRANSITION_SEC:
                        nxt_idx = cur_idx + 1
                        nxt_sc, nxt_tm = sel_scenes[nxt_idx], timings[nxt_idx]
                        nxt_dur = max(0.2, nxt_tm["end"] - nxt_tm["start"])
                        nxt_16 = _sample_landscape_frame(
                            sel_imgs[nxt_idx],
                            str(nxt_sc.get("camera_motion") or "ken_burns_in"),
                            max(0.0, (t - nxt_tm["start"]) / nxt_dur),
                            nxt_dur,
                            out_w=panel_w,
                            out_h=panel_h,
                        )
                        stage_16 = _blend_transition(
                            stage_16,
                            nxt_16,
                            str(sc.get("transition") or nxt_sc.get("transition") or "zoom_dissolve"),
                            1.0 - (time_left / TRANSITION_SEC),
                        )

                if cur_idx not in blurred_cache:
                    blurred_cache[cur_idx] = _build_blurred_vertical_bg(sel_imgs[cur_idx])
                frame_9 = blurred_cache[cur_idx].copy()
                cv2.rectangle(
                    frame_9,
                    (panel_x0 - 4, panel_y0 - 4),
                    (panel_x0 + panel_w + 4, panel_y0 + panel_h + 4),
                    (255, 255, 255),
                    thickness=3,
                )
                frame_9[panel_y0 : panel_y0 + panel_h, panel_x0 : panel_x0 + panel_w] = stage_16

                if t < 0.30:
                    frame_9 = apply_opening_hook_burst(frame_9, t, burst_sec=0.30, max_zoom=0.055, contrast_boost=0.07)
                frame_9 = draw_living_motion_overlays(
                    frame_9,
                    t,
                    scene_id=int(sc.get("id") or (cur_idx + 1)),
                    scene_age=scene_age,
                    series_key=series_key,
                    style="zinker",
                )

                _apply_scrim(frame_9, 1220, inv_9, add_9)
                _composite_card(frame_9, header_card, W_9X16 // 2, 230, opacity=0.96)

                sfx_card = sfx_cards[cur_idx]
                if sfx_card is not None:
                    sfx_start = tm["start"] + 0.12
                    sfx_end = min(tm["end"] - 0.10, tm["start"] + max(1.8, sc_dur * 0.45))
                    if sfx_start <= t <= sfx_end:
                        _composite_card(frame_9, sfx_card, 760, 390, scale=0.88)

                sp_badge_key = str(sc.get("speaker_badge") or sc.get("speaker") or "STORY").strip().upper()
                if sp_badge_key not in {"STORY", "POV", "NARRATOR"}:
                    _composite_card(frame_9, speaker_cards[cur_idx], W_9X16 // 2, 1245)

                while chunk_ptr < len(chunks) and t > chunks[chunk_ptr]["end"]:
                    chunk_ptr += 1
                if chunk_ptr < len(chunks):
                    ch = chunks[chunk_ptr]
                    if ch["start"] <= t <= ch["end"]:
                        active_w_idx = 0
                        for w_i, w_item in enumerate(ch["words"]):
                            if t >= float(w_item["start"]) - 0.02:
                                active_w_idx = w_i
                        card = chunk_cards[(chunk_ptr, active_w_idx)]
                        _composite_card(frame_9, card, W_9X16 // 2, 1410, scale=0.98)

                if end_card is not None and total_dur > 2.5 and t >= total_dur - 1.6:
                    ec_op = min(1.0, (t - (total_dur - 1.6)) / 0.2)
                    _composite_card(frame_9, end_card, W_9X16 // 2, 1565, opacity=ec_op)

                assert proc_9.stdin is not None
                proc_9.stdin.write(frame_9.tobytes())
        finally:
            _close_ffmpeg_pipe(proc_9, log_9)

    return {
        "video_9x16": out_9x16_mp4,
        "duration_sec": round(total_dur, 2),
        "reels_cutdown_scene_ids": selected_ids,
        "scenes_timing": timings,
    }


def render_long_episode_bundle(
    *,
    ep: dict[str, Any],
    story: dict[str, Any],
    scene_images: list[Path],
    audio_info: dict[str, Any],
    out_16x9_mp4: Path,
    out_9x16_mp4: Path | None = None,
    thumb_png: Path | None = None,
    srt_path: Path | None = None,
    snapshot_dir: Path | None = None,
    cutdown_scene_ids: list[int] | None = None,
    max_reels_duration_sec: float = MAX_REELS_DURATION_SEC,
    preset: str = "fast",
) -> dict[str, Any]:
    """Render full 16:9 YouTube master (+ .srt + 1280x720 thumbnail) and optional `<175s` 9:16 Reels cutdown."""
    res_16 = render_long_16x9(
        ep=ep,
        story=story,
        scene_images=scene_images,
        audio_info=audio_info,
        out_16x9_mp4=out_16x9_mp4,
        thumb_png=thumb_png,
        srt_path=srt_path,
        snapshot_dir=snapshot_dir,
        preset=preset,
    )
    res_9: dict[str, Any] = {}
    if out_9x16_mp4 is not None:
        res_9 = render_long_9x16_cutdown(
            ep=ep,
            story=story,
            scene_images=scene_images,
            audio_info=audio_info,
            out_9x16_mp4=out_9x16_mp4,
            cutdown_scene_ids=cutdown_scene_ids,
            max_duration_sec=max_reels_duration_sec,
            preset=preset,
        )
    return {
        "video_16x9": res_16["video_16x9"],
        "video_9x16": res_9.get("video_9x16"),
        "thumbnail": res_16.get("thumbnail"),
        "srt_path": res_16.get("srt_path"),
        "duration_sec": res_16["duration_sec"],
        "reels_duration_sec": res_9.get("duration_sec"),
        "reels_cutdown_scene_ids": res_9.get("reels_cutdown_scene_ids"),
        "scenes_timing": res_16["scenes_timing"],
    }


def render_long_dual_aspect(
    *,
    ep: dict[str, Any],
    story: dict[str, Any],
    scene_images: list[Path],
    audio_info: dict[str, Any],
    out_16x9_mp4: Path,
    out_9x16_mp4: Path,
    thumb_png: Path | None = None,
    snapshot_dir: Path | None = None,
    srt_path: Path | None = None,
    cutdown_scene_ids: list[int] | None = None,
    max_reels_duration_sec: float = MAX_REELS_DURATION_SEC,
) -> dict[str, Any]:
    """Backward-compatible entry point rendering 16:9 master, `<175s` 9:16 cutdown, `.srt`, and thumbnail."""
    return render_long_episode_bundle(
        ep=ep,
        story=story,
        scene_images=scene_images,
        audio_info=audio_info,
        out_16x9_mp4=out_16x9_mp4,
        out_9x16_mp4=out_9x16_mp4,
        thumb_png=thumb_png,
        srt_path=srt_path,
        snapshot_dir=snapshot_dir,
        cutdown_scene_ids=cutdown_scene_ids,
        max_reels_duration_sec=max_reels_duration_sec,
    )


__all__ = [
    "generate_long_thumbnail",
    "render_long_16x9",
    "render_long_9x16_cutdown",
    "render_long_dual_aspect",
    "render_long_episode_bundle",
    "write_long_srt",
]
