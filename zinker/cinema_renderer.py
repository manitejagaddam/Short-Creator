"""OpenCV + Pillow + FFmpeg 9:16 AI Cinema Shorts compositor for Zinker V2.

Renders 1080x1920 @ 30fps H.264+AAC MP4 strictly from freshly generated AI
scene illustrations (zero static stickman cutouts or PNG mascot overlays),
featuring eased camera trajectories, whip-pan/zoom-dissolve/cut-flash
transitions, atmospheric bottom scrim, glass-pill title header, tilted comic
SFX pop stamps, speaker pills, and 2-3 word karaoke captions.

Performance: static overlays (bottom scrim, title header, speaker pills, karaoke cards at rest) are baked once
into uint8 multiply/add tiles and applied with `cv2.multiply` + `cv2.add` instead of per-frame float32 blends.
Loop-friendly ending: an on-screen end card (the CTA) in the last ~1.0s and a final dissolve back to frame 0.
"""

from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from core.shared.media_qa import (
    check_shorts_safe_zone as _shared_check_shorts_safe_zone,
    compute_contrast_ratio as compute_wcag_contrast,
    ease_in_out as _ease_in_out,
    ease_out_cubic as _ease_out_cubic,
    resolve_font_path,
)
from core.shared.video_effects import apply_opening_hook_burst, draw_living_motion_overlays
from zinker.config import FPS, HEIGHT, WIDTH
from zinker.name_scrub import scrub_text

TRANSITION_SEC = 0.25
END_CARD_SEC = 1.0
END_CARD_CENTER_Y = 1548
LOOP_BLEND_SEC = 0.30
SCRIM_Y0 = 1240
CAPTION_CENTER_Y = 1420
SPEAKER_CENTER_Y = 1282
HEADER_TOP_Y = 104
SAFE_LOWER_CENTER_X = 470
SAFE_LOWER_MAX_WIDTH = 820

_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\trebucbd.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path(r"C:\Windows\Fonts\comicbd.ttf"),
    Path(r"C:\Windows\Fonts\ARLRDBD.TTF"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
)

_SFX_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\comicbd.ttf"),
    Path(r"C:\Windows\Fonts\ARLRDBD.TTF"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)

_SPEAKER_COLORS: dict[str, tuple[tuple[int, int, int, int], tuple[int, int, int, int]]] = {
    "ME": ((255, 107, 53, 240), (255, 255, 255, 255)),
    "FRIEND": ((45, 156, 219, 240), (255, 255, 255, 255)),
    "BUDDY": ((39, 174, 96, 240), (255, 255, 255, 255)),
    "BESTIE": ((45, 156, 219, 240), (255, 255, 255, 255)),
    "CHILL": ((242, 201, 76, 242), (17, 19, 24, 255)),
    "GENIUS": ((139, 92, 246, 240), (255, 255, 255, 255)),
    "STORY": ((24, 30, 48, 225), (255, 226, 128, 255)),
    "POV": ((24, 30, 48, 225), (255, 226, 128, 255)),
    "NARRATOR": ((24, 30, 48, 225), (255, 226, 128, 255)),
}

_SFX_PALETTE = (
    ((255, 212, 71, 255), (17, 19, 28, 255)),   # Sunny gold + ink text
    ((255, 107, 53, 255), (255, 255, 255, 255)),  # Tangerine + white
    ((56, 189, 248, 255), (15, 23, 42, 255)),    # Electric sky + ink
    ((52, 211, 153, 255), (15, 23, 42, 255)),    # Emerald pop + ink
)


_UNICODE_PUNCT_TRANS = str.maketrans({
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2026": "...",
    "\u00a0": " ",
})


def _sanitize_display_text(text: str) -> str:
    """Replace unsupported Unicode punctuation with font-safe ASCII equivalents."""
    return str(text or "").translate(_UNICODE_PUNCT_TRANS).strip()


def _resolve_font(candidates: tuple[Path, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = resolve_font_path(candidates)
    if font_path is not None:
        try:
            return ImageFont.truetype(str(font_path), size)
        except Exception:
            pass
    return ImageFont.load_default()


def _measure_wav_duration(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or 44100
            return frames / float(rate)
    except Exception:
        return 0.0


def _load_and_prepare_scene_image(img_path: Path) -> np.ndarray:
    """Load scene art and ensure minimum 1080x1920 crisp resolution with zero letterboxing."""
    img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"Missing or unreadable scene image: {img_path}")
    h, w = img.shape[:2]
    if w < WIDTH or h < HEIGHT:
        scale = max(WIDTH / max(1, w), HEIGHT / max(1, h))
        nw = max(WIDTH, int(round(w * scale)))
        nh = max(HEIGHT, int(round(h * scale)))
        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    return img


def _sample_camera_frame(
    img_bgr: np.ndarray,
    camera_motion: str,
    progress: float,
    scene_dur: float,
) -> np.ndarray:
    """Warp scene image to 1080x1920 using eased camera trajectory or comedy shake."""
    src_h, src_w = img_bgr.shape[:2]
    target_ar = WIDTH / float(HEIGHT)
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

    zoom = 1.06
    px = 0.0
    py = 0.0
    angle_deg = 0.0
    shake_x_frac = 0.0
    shake_y_frac = 0.0

    if motion == "zoom_punch_in":
        punch = _ease_out_cubic(min(1.0, p / 0.28))
        zoom = 1.00 + 0.13 * punch + 0.03 * e
        px = 0.0
        py = 0.12 * (1.0 - punch) - 0.08 * e
    elif motion == "ken_burns_out":
        zoom = 1.15 - 0.13 * e
        px = 0.14 * (1.0 - e)
        py = -0.14 + 0.14 * e
    elif motion == "pan_left":
        zoom = 1.13 + 0.03 * e
        px = 0.72 - 1.44 * e
        py = 0.06 - 0.12 * e
    elif motion == "pan_right":
        zoom = 1.13 + 0.03 * e
        px = -0.72 + 1.44 * e
        py = -0.06 + 0.12 * e
    elif motion == "dramatic_tilt":
        t_sc = p * max(0.2, scene_dur)
        punch = _ease_out_cubic(min(1.0, p / 0.22))
        decay = math.exp(-4.8 * t_sc)
        zoom = 1.04 + 0.12 * punch + 0.02 * e
        shake_x_frac = 0.24 * decay * math.sin(t_sc * 42.0)
        shake_y_frac = 0.18 * decay * math.cos(t_sc * 36.0)
        angle_deg = 1.45 * decay * math.sin(t_sc * 30.0) + 0.65 * math.sin(p * math.pi)
    else:  # ken_burns_in / default
        zoom = 1.00 + 0.14 * e
        px = -0.16 + 0.32 * e
        py = 0.10 - 0.22 * e

    crop_w = base_w / max(1.0, zoom)
    crop_h = base_h / max(1.0, zoom)
    margin_x = max(0.0, (src_w - crop_w) * 0.5)
    margin_y = max(0.0, (src_h - crop_h) * 0.5)

    cx = src_w * 0.5 + (px + shake_x_frac) * margin_x
    cy = src_h * 0.5 + (py + shake_y_frac) * margin_y
    cx = max(crop_w * 0.5, min(src_w - crop_w * 0.5, cx))
    cy = max(crop_h * 0.5, min(src_h - crop_h * 0.5, cy))

    scale = WIDTH / crop_w
    mat = cv2.getRotationMatrix2D((cx, cy), angle_deg, scale)
    mat[0, 2] += WIDTH * 0.5 - cx
    mat[1, 2] += HEIGHT * 0.5 - cy

    return cv2.warpAffine(
        img_bgr,
        mat,
        (WIDTH, HEIGHT),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT_101,
    )


def _apply_transition(
    cur_frame: np.ndarray,
    nxt_frame: np.ndarray,
    transition: str,
    p: float,
) -> np.ndarray:
    """Blend cur_frame -> nxt_frame over ~0.25s matching transition style."""
    p = max(0.0, min(1.0, p))
    kind = str(transition or "zoom_dissolve").strip().lower()

    if kind in {"whip_pan", "slide_left"}:
        u = _ease_in_out(p)
        shift = int(round(u * WIDTH))
        if shift <= 0:
            out = cur_frame.copy()
        elif shift >= WIDTH:
            out = nxt_frame.copy()
        else:
            out = np.empty_like(cur_frame)
            out[:, : WIDTH - shift] = cur_frame[:, shift:]
            out[:, WIDTH - shift :] = nxt_frame[:, :shift]
        max_blur = 42 if kind == "whip_pan" else 12
        k = int(1 + max_blur * math.sin(math.pi * p))
        if k >= 3:
            if k % 2 == 0:
                k += 1
            out = cv2.blur(out, (k, 1))
        return out

    if kind == "cut_flash":
        base = nxt_frame.copy() if p >= 0.5 else cur_frame.copy()
        flash = 0.54 * (max(0.0, 1.0 - abs(2.0 * p - 1.0)) ** 1.6)
        if flash > 0.01:
            white = np.full_like(base, (245, 250, 255))
            base = cv2.addWeighted(white, flash, base, 1.0 - flash, 0)
        return base

    # zoom_dissolve (default)
    z_cur = 1.0 + 0.08 * p
    z_nxt = 1.07 - 0.07 * p
    cur_z = _zoom_center_bgr(cur_frame, z_cur)
    nxt_z = _zoom_center_bgr(nxt_frame, z_nxt)
    return cv2.addWeighted(nxt_z, p, cur_z, 1.0 - p, 0)


def _zoom_center_bgr(frame: np.ndarray, zoom: float) -> np.ndarray:
    if abs(zoom - 1.0) < 1e-3:
        return frame
    cw = WIDTH / zoom
    ch = HEIGHT / zoom
    x0 = (WIDTH - cw) * 0.5
    y0 = (HEIGHT - ch) * 0.5
    mat = np.array([[zoom, 0.0, -x0 * zoom], [0.0, zoom, -y0 * zoom]], dtype=np.float32)
    return cv2.warpAffine(frame, mat, (WIDTH, HEIGHT), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def _build_bottom_scrim() -> tuple[np.ndarray, np.ndarray]:
    """Bake the smooth bottom gradient scrim (y=1240..1920) into two uint8 tiles `(inv_alpha, add)`.

    Applied per frame as `roi = roi * inv_alpha / 255 + add` via `cv2.multiply` + `cv2.add` (SIMD uint8)
    instead of a float32 blend of a 680x1080x3 region every frame.
    """
    scrim_h = HEIGHT - SCRIM_Y0
    ramp = np.linspace(0.0, 1.0, scrim_h, dtype=np.float32) ** 1.45
    alpha = (ramp * 0.74)[:, None, None]
    inv_row = np.clip(np.rint((1.0 - alpha) * 255.0), 0, 255).astype(np.uint8)  # (h,1,1)
    add_row = np.clip(np.rint(np.array([22.0, 13.0, 10.0], dtype=np.float32) * alpha), 0, 255).astype(np.uint8)  # (h,1,3)
    inv_tile = np.ascontiguousarray(np.broadcast_to(inv_row, (scrim_h, WIDTH, 3)))
    add_tile = np.ascontiguousarray(np.broadcast_to(add_row, (scrim_h, WIDTH, 3)))
    return inv_tile, add_tile


def _apply_baked_scrim(frame: np.ndarray, inv_tile: np.ndarray, add_tile: np.ndarray) -> None:
    roi = frame[SCRIM_Y0:, :, :]
    cv2.multiply(roi, inv_tile, dst=roi, scale=1.0 / 255.0)
    cv2.add(roi, add_tile, dst=roi)


def _bake_overlay(card_rgba: np.ndarray, center_x: int, center_y: int) -> tuple[int, int, int, int, np.ndarray, np.ndarray] | None:
    ch, cw = card_rgba.shape[:2]
    x0 = int(round(center_x - cw * 0.5))
    y0 = int(round(center_y - ch * 0.5))
    x1 = min(WIDTH, x0 + cw)
    y1 = min(HEIGHT, y0 + ch)
    cx0 = max(0, -x0)
    cy0 = max(0, -y0)
    x0 = max(0, x0)
    y0 = max(0, y0)
    if x1 <= x0 or y1 <= y0:
        return None
    patch = card_rgba[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
    if patch.size == 0:
        return None
    alpha = patch[:, :, 3:4].astype(np.float32) / 255.0
    inv = np.ascontiguousarray(np.repeat(np.clip(np.rint((1.0 - alpha) * 255.0), 0, 255).astype(np.uint8), 3, axis=2))
    premult = np.ascontiguousarray(
        np.clip(np.rint(patch[:, :, [2, 1, 0]].astype(np.float32) * alpha), 0, 255).astype(np.uint8)
    )
    return x0, y0, x1, y1, inv, premult


def _composite_rgba(
    frame_bgr: np.ndarray,
    card_rgba: np.ndarray,
    center_x: int,
    center_y: int,
    scale: float = 1.0,
    opacity: float = 1.0,
    baked_cache: dict[tuple[int, int, int], tuple[np.ndarray, tuple[int, int, int, int, np.ndarray, np.ndarray]]] | None = None,
) -> None:
    """Fast in-place alpha-composite of an RGBA card onto frame_bgr."""
    if opacity <= 0.01:
        return
    if baked_cache is not None and abs(scale - 1.0) <= 0.01 and opacity >= 0.999:
        key = (id(card_rgba), int(center_x), int(center_y))
        hit = baked_cache.get(key)
        if hit is None:
            baked = _bake_overlay(card_rgba, center_x, center_y)
            if baked is None:
                return
            # keep a reference to the card so its id() cannot be reused while cached
            hit = baked_cache[key] = (card_rgba, baked)
        bx0, by0, bx1, by1, inv, premult = hit[1]
        roi = frame_bgr[by0:by1, bx0:bx1]
        cv2.multiply(roi, inv, dst=roi, scale=1.0 / 255.0)
        cv2.add(roi, premult, dst=roi)
        return
    ch, cw = card_rgba.shape[:2]
    if abs(scale - 1.0) > 0.01:
        nw = max(2, int(round(cw * scale)))
        nh = max(2, int(round(ch * scale)))
        scaled = cv2.resize(card_rgba, (nw, nh), interpolation=cv2.INTER_LINEAR)
    else:
        scaled = card_rgba
        nw, nh = cw, ch

    x0 = int(round(center_x - nw * 0.5))
    y0 = int(round(center_y - nh * 0.5))
    x1 = min(WIDTH, x0 + nw)
    y1 = min(HEIGHT, y0 + nh)
    cx0 = max(0, -x0)
    cy0 = max(0, -y0)
    x0 = max(0, x0)
    y0 = max(0, y0)
    if x1 <= x0 or y1 <= y0:
        return

    patch = scaled[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
    if patch.size == 0:
        return

    alpha = (patch[:, :, 3:4].astype(np.float32) / 255.0) * min(1.0, opacity)
    patch_bgr = patch[:, :, [2, 1, 0]].astype(np.float32)
    roi = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    frame_bgr[y0:y1, x0:x1] = (roi * (1.0 - alpha) + patch_bgr * alpha).astype(np.uint8)


def _render_header_pill_rgba(ep: dict[str, Any], story: dict[str, Any]) -> np.ndarray:
    """Sleek frosted-glass top title header pill with EP badge + story title."""
    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    badge_txt = _sanitize_display_text(str(ep.get("episode_code") or f"EP{ep_id:02d}")).upper()
    raw_title = _sanitize_display_text(str(story.get("title") or ep.get("title") or "Zinker Storytime"))

    badge_font = _resolve_font(_FONT_CANDIDATES, 26)
    title_font = _resolve_font(_FONT_CANDIDATES, 30)

    probe = Image.new("RGBA", (WIDTH, 140), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)
    b_box = pd.textbbox((0, 0), badge_txt, font=badge_font)
    b_w = (b_box[2] - b_box[0]) + 28
    b_h = 44

    max_title_w = 720
    title_txt = raw_title
    while len(title_txt) > 12:
        t_box = pd.textbbox((0, 0), title_txt, font=title_font)
        if (t_box[2] - t_box[0]) <= max_title_w:
            break
        title_txt = title_txt[:-4].rstrip() + "..."

    t_box = pd.textbbox((0, 0), title_txt, font=title_font)
    t_w = t_box[2] - t_box[0]

    pill_h = 66
    pill_w = min(960, 18 + b_w + 16 + t_w + 26)
    canvas = Image.new("RGBA", (pill_w + 16, pill_h + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Soft shadow + frosted glass pill
    draw.rounded_rectangle((10, 10, pill_w + 10, pill_h + 10), radius=33, fill=(0, 0, 0, 95))
    draw.rounded_rectangle(
        (6, 6, pill_w + 6, pill_h + 6),
        radius=33,
        fill=(14, 18, 32, 168),
        outline=(255, 255, 255, 72),
        width=2,
    )

    # Tangerine EP badge
    bx0, by0 = 18, 6 + (pill_h - b_h) // 2
    draw.rounded_rectangle((bx0, by0, bx0 + b_w, by0 + b_h), radius=22, fill=(255, 107, 53, 248))
    b_tw = b_box[2] - b_box[0]
    b_th = b_box[3] - b_box[1]
    draw.text(
        (bx0 + (b_w - b_tw) // 2 - b_box[0], by0 + (b_h - b_th) // 2 - b_box[1]),
        badge_txt,
        font=badge_font,
        fill=(255, 255, 255, 255),
    )

    # Title text
    tx = bx0 + b_w + 16
    t_th = t_box[3] - t_box[1]
    ty = 6 + (pill_h - t_th) // 2 - t_box[1]
    draw.text((tx, ty), title_txt, font=title_font, fill=(255, 255, 255, 248))
    return np.array(canvas, dtype=np.uint8)


def _render_sfx_stamp_rgba(text: str, scene_idx: int) -> np.ndarray:
    """Render floating tilted comic SFX pop stamp for top-right/mid-upper safe zone."""
    label = _sanitize_display_text(str(text or "")).upper()[:22]
    font = _resolve_font(_SFX_FONT_CANDIDATES, 46)
    probe = Image.new("RGBA", (700, 180), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)
    bbox = pd.textbbox((0, 0), label, font=font, stroke_width=5)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad_x, pad_y = 32, 20
    bw = min(560, tw + pad_x * 2)
    bh = th + pad_y * 2
    bg_col, txt_col = _SFX_PALETTE[scene_idx % len(_SFX_PALETTE)]

    badge = Image.new("RGBA", (bw + 24, bh + 24), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge)
    bd.rounded_rectangle((14, 15, bw + 14, bh + 15), radius=24, fill=(10, 12, 24, 185))
    bd.rounded_rectangle(
        (8, 8, bw + 8, bh + 8),
        radius=24,
        fill=bg_col,
        outline=(15, 18, 30, 255),
        width=5,
    )
    bd.text(
        (8 + (bw - tw) * 0.5 - bbox[0], 8 + (bh - th) * 0.5 - bbox[1]),
        label,
        font=font,
        fill=txt_col,
        stroke_width=3 if txt_col[0] > 200 else 0,
        stroke_fill=(15, 18, 30, 255),
    )

    tilt = -6.0 if (scene_idx % 2 == 0) else 5.5
    rotated = badge.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True)
    return np.array(rotated, dtype=np.uint8)


def _render_speaker_pill_rgba(badge_label: str) -> np.ndarray:
    """Render crisp color-coded nameless speaker badge pill (e.g., STORY, ME, FRIEND)."""
    label = _sanitize_display_text(str(badge_label or "STORY")).upper()[:24]
    key = label.split()[0] if label else "STORY"
    bg_col, txt_col = _SPEAKER_COLORS.get(key, _SPEAKER_COLORS["STORY"])

    font = _resolve_font(_FONT_CANDIDATES, 28)
    probe = Image.new("RGBA", (420, 80), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)
    bbox = pd.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pill_w = tw + 56
    pill_h = max(46, th + 20)
    card = Image.new("RGBA", (pill_w + 12, pill_h + 12), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle((8, 9, pill_w + 8, pill_h + 9), radius=23, fill=(0, 0, 0, 120))
    cd.rounded_rectangle(
        (4, 4, pill_w + 4, pill_h + 4),
        radius=23,
        fill=bg_col,
        outline=(255, 255, 255, 180),
        width=2,
    )
    dot_r = 6
    dot_cx = 22
    dot_cy = 4 + pill_h // 2
    dot_col = (255, 107, 53, 255) if key == "NARRATOR" else txt_col
    cd.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=dot_col)
    cd.text(
        (36 - bbox[0], 4 + (pill_h - th) // 2 - bbox[1]),
        label,
        font=font,
        fill=txt_col,
    )
    return np.array(card, dtype=np.uint8)


def _render_end_card_rgba(text: str) -> np.ndarray | None:
    """On-screen call-to-action pill shown in the last ~1.0s (replaces the spoken CTA)."""
    label = _sanitize_display_text(str(text or "")).upper()[:36]
    if not label:
        return None
    max_pill_w = SAFE_LOWER_MAX_WIDTH - 16
    font_size = 40
    probe = Image.new("RGBA", (WIDTH, 120), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)
    font = _resolve_font(_FONT_CANDIDATES, font_size)
    bbox = pd.textbbox((0, 0), label, font=font, stroke_width=3)
    while (bbox[2] - bbox[0] + 72) > max_pill_w and font_size > 24:
        font_size -= 2
        font = _resolve_font(_FONT_CANDIDATES, font_size)
        bbox = pd.textbbox((0, 0), label, font=font, stroke_width=3)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pill_w = min(max_pill_w, tw + 72)
    pill_h = th + 36
    card = Image.new("RGBA", (pill_w + 16, pill_h + 16), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle((10, 11, pill_w + 10, pill_h + 11), radius=pill_h // 2, fill=(0, 0, 0, 120))
    cd.rounded_rectangle(
        (6, 6, pill_w + 6, pill_h + 6),
        radius=pill_h // 2,
        fill=(255, 212, 71, 245),
        outline=(15, 18, 30, 255),
        width=4,
    )
    cd.text(
        (6 + (pill_w - tw) * 0.5 - bbox[0], 6 + (pill_h - th) * 0.5 - bbox[1]),
        label,
        font=font,
        fill=(17, 19, 28, 255),
    )
    return np.array(card, dtype=np.uint8)


def _group_karaoke_chunks(
    word_timings: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    scenes_timing: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group word_timings into energetic 2-3 word karaoke chunks inside scene bounds."""
    words = [w for w in (word_timings or []) if str(w.get("word") or "").strip()]
    if not words:
        # Clean deterministic fallback from scene narration
        words = []
        for idx, (sc, tm) in enumerate(zip(scenes, scenes_timing), start=1):
            sid = int(sc.get("id") or tm.get("id") or idx)
            toks = str(sc.get("narration") or sc.get("on_screen_text") or "").split()
            if not toks:
                continue
            s_t = float(tm.get("start", 0.0))
            e_t = float(tm.get("speech_end") or tm.get("end") or (s_t + 1.5))
            span = max(0.25, e_t - s_t)
            step = span / len(toks)
            for j, tok in enumerate(toks):
                words.append(
                    {
                        "word": tok,
                        "start": round(s_t + j * step, 3),
                        "end": round(s_t + (j + 1) * step, 3),
                        "scene_id": sid,
                    }
                )

    chunks: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    cur_sid: Any = None

    def flush() -> None:
        nonlocal buf
        if not buf:
            return
        chunks.append(
            {
                "start": float(buf[0]["start"]),
                "end": max(float(buf[0]["start"]) + 0.16, float(buf[-1]["end"])),
                "scene_id": buf[0].get("scene_id"),
                "words": list(buf),
            }
        )
        buf = []

    for w in words:
        tok = str(w["word"]).strip()
        sid = w.get("scene_id")
        if buf and cur_sid is not None and sid != cur_sid:
            flush()
        buf.append(w)
        cur_sid = sid
        ends_phrase = tok.endswith((".", "!", "?", ",", "—", ";", ":"))
        has_long_word = any(len(str(x["word"])) >= 9 for x in buf)
        max_len = 2 if has_long_word else 3
        if len(buf) >= max_len or (ends_phrase and len(buf) >= 2):
            flush()
    flush()

    # Smooth small inter-word gaps inside the same scene so captions don't flicker
    for i in range(len(chunks) - 1):
        if chunks[i]["scene_id"] == chunks[i + 1]["scene_id"]:
            gap = chunks[i + 1]["start"] - chunks[i]["end"]
            if 0.0 < gap <= 0.18:
                chunks[i]["end"] = chunks[i + 1]["start"]
    return chunks


def _render_karaoke_card_rgba(chunk_words: list[dict[str, Any]], active_idx: int) -> np.ndarray:
    """Render 2-3 word karaoke caption card with pop-highlighted active word."""
    stroke_w = 9
    tokens = [_sanitize_display_text(str(w["word"])) for w in chunk_words]

    probe = Image.new("RGBA", (WIDTH, 260), (0, 0, 0, 0))
    pd = ImageDraw.Draw(probe)
    pad_x = 32
    pad_y = 26
    line_gap = 18
    max_content_w = SAFE_LOWER_MAX_WIDTH - pad_x * 2

    font_size = 76
    font = _resolve_font(_FONT_CANDIDATES, font_size)
    full_txt = " ".join(tokens)
    full_box = pd.textbbox((0, 0), full_txt, font=font, stroke_width=stroke_w)
    if (full_box[2] - full_box[0]) > max_content_w and len(tokens) >= 2:
        mid = max(1, (len(tokens) + 1) // 2)
        lines_idx = [list(range(0, mid)), list(range(mid, len(tokens)))]
    else:
        lines_idx = [list(range(len(tokens)))]

    def _measure_lines(cur_font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> tuple[int, int, int, list[tuple[int, int, int, list[tuple[int, int, int, int]]]]]:
        sp_w = pd.textbbox((0, 0), " ", font=cur_font, stroke_width=0)[2]
        metrics: list[tuple[int, int, int, list[tuple[int, int, int, int]]]] = []
        m_lw = 100
        tot_h = 0
        for l_idxs in lines_idx:
            l_txt = " ".join(tokens[i] for i in l_idxs)
            lb = pd.textbbox((0, 0), l_txt, font=cur_font, stroke_width=stroke_w)
            wboxes = [pd.textbbox((0, 0), tokens[i], font=cur_font, stroke_width=stroke_w) for i in l_idxs]
            lw = sum(b[2] - b[0] for b in wboxes) + sp_w * max(0, len(l_idxs) - 1)
            lh = lb[3] - lb[1]
            metrics.append((lw, lh, lb[1], wboxes))
            m_lw = max(m_lw, lw)
            tot_h += lh
        tot_h += line_gap * max(0, len(lines_idx) - 1)
        return sp_w, m_lw, tot_h, metrics

    space_w, max_lw, total_h, line_metrics = _measure_lines(font)
    while max_lw > max_content_w and font_size > 40:
        font_size -= 4
        font = _resolve_font(_FONT_CANDIDATES, font_size)
        space_w, max_lw, total_h, line_metrics = _measure_lines(font)

    card_w = min(SAFE_LOWER_MAX_WIDTH, max_lw + pad_x * 2)
    card_h = total_h + pad_y * 2 + 12
    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)

    y_cur = pad_y
    for l_idxs, (lw, lh, min_y0, wboxes) in zip(lines_idx, line_metrics):
        x_cur = (card_w - lw) * 0.5
        for idx_in_chunk, wb in zip(l_idxs, wboxes):
            w_txt = tokens[idx_in_chunk]
            ww = wb[2] - wb[0]
            is_active = idx_in_chunk == active_idx

            if is_active:
                # Subtle glowing pop pill behind active spoken word
                pill_pad_x, pill_pad_y = 14, 8
                glyph_top = y_cur - min_y0 + wb[1]
                glyph_bot = y_cur - min_y0 + wb[3]
                px0 = x_cur - pill_pad_x
                py0 = glyph_top - pill_pad_y
                px1 = x_cur + ww + pill_pad_x
                py1 = glyph_bot + pill_pad_y
                cd.rounded_rectangle((px0, py0, px1, py1), radius=20, fill=(255, 107, 53, 210))

            fill_col = (255, 224, 72, 255) if is_active else (255, 255, 255, 255)
            # Soft deep shadow
            cd.text(
                (x_cur - wb[0] + 3, y_cur - min_y0 + 5),
                w_txt,
                font=font,
                fill=(0, 0, 0, 185),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 185),
            )
            # Crisp main text + outline
            cd.text(
                (x_cur - wb[0], y_cur - min_y0),
                w_txt,
                font=font,
                fill=fill_col,
                stroke_width=stroke_w,
                stroke_fill=(10, 12, 24, 255),
            )
            x_cur += ww + space_w
        y_cur += lh + line_gap

    return np.array(card, dtype=np.uint8)


def _normalize_scene_timings(
    scenes: list[dict[str, Any]],
    raw_timings: list[dict[str, Any]],
    total_dur: float,
) -> list[dict[str, Any]]:
    """Ensure every scene has clean contiguous start/speech_end/end timing."""
    if raw_timings and len(raw_timings) == len(scenes):
        out: list[dict[str, Any]] = []
        for idx, (sc, tm) in enumerate(zip(scenes, raw_timings), start=1):
            st = float(tm.get("start", 0.0))
            en = float(tm.get("end", st + 1.5))
            sp_en = float(tm.get("speech_end", en))
            out.append(
                {
                    "id": int(sc.get("id") or tm.get("id") or idx),
                    "start": st,
                    "speech_end": min(en, max(st + 0.1, sp_en)),
                    "end": max(st + 0.2, en),
                }
            )
        out[0]["start"] = 0.0
        out[-1]["end"] = max(out[-1]["end"], total_dur)
        return out

    # Proportional fallback
    weights = [max(0.8, float(sc.get("duration_hint") or 3.0)) for sc in scenes]
    w_sum = sum(weights) or 1.0
    out = []
    cursor = 0.0
    for idx, (sc, w) in enumerate(zip(scenes, weights), start=1):
        dur = total_dur * (w / w_sum)
        out.append(
            {
                "id": int(sc.get("id") or idx),
                "start": cursor,
                "speech_end": cursor + dur * 0.85,
                "end": cursor + dur,
            }
        )
        cursor += dur
    out[-1]["end"] = total_dur
    return out


def render_v2_cinema_episode(
    ep: dict[str, Any],
    story: dict[str, Any],
    scene_images: list[Path],
    audio_info: dict[str, Any],
    out_mp4: Path,
    snapshot_dir: Path | None = None,
) -> Path:
    """Composite a 1080x1920 @ 30fps Zinker V2 AI Cinema Short and return out_mp4."""
    scenes: list[dict[str, Any]] = list(story.get("scenes") or [])
    if not scenes:
        raise ValueError("Story has no scenes to render.")
    if not scene_images:
        raise ValueError("scene_images cannot be empty.")

    audio_wav = Path(audio_info.get("mixed_wav_path") or audio_info.get("wav_path") or "")
    if not audio_wav.is_file():
        raise FileNotFoundError(f"Missing mixed audio WAV: {audio_wav}")

    total_dur = float(
        audio_info.get("total_duration")
        or audio_info.get("duration_sec")
        or _measure_wav_duration(audio_wav)
    )
    if total_dur <= 0.5:
        total_dur = _measure_wav_duration(audio_wav)
    total_frames = max(1, int(round(total_dur * FPS)))

    timings = _normalize_scene_timings(
        scenes,
        list(audio_info.get("scenes_timing") or []),
        total_dur,
    )

    # Load and normalize all scene images (fail fast if fewer images than scenes)
    if len(scene_images) < len(scenes):
        raise ValueError(f"Expected {len(scenes)} scene_images, got {len(scene_images)}")
    loaded_imgs: list[np.ndarray] = [
        _load_and_prepare_scene_image(Path(scene_images[idx]))
        for idx in range(len(scenes))
    ]

    # Pre-render UI overlays (static ones are baked per-render into local uint8 tile cache)
    baked_overlays: dict[tuple[int, int, int], tuple[np.ndarray, tuple[int, int, int, int, np.ndarray, np.ndarray]]] = {}
    inv_scrim_tile, add_scrim_tile = _build_bottom_scrim()
    header_card = _render_header_pill_rgba(ep, story)
    end_card = _render_end_card_rgba(str(story.get("end_card_text") or ""))
    first_frame: np.ndarray | None = None
    loop_frames = max(3, int(round(LOOP_BLEND_SEC * FPS)))

    sfx_cards: list[np.ndarray | None] = []
    speaker_cards: list[np.ndarray] = []
    for idx, sc in enumerate(scenes):
        sfx_txt = str(sc.get("on_screen_text") or "").strip()
        sfx_cards.append(_render_sfx_stamp_rgba(sfx_txt, idx) if sfx_txt else None)
        raw_badge = str(sc.get("speaker_badge") or sc.get("speaker") or "STORY").strip()
        sp_badge = scrub_text(raw_badge, "STORY").strip() or "STORY"
        speaker_cards.append(_render_speaker_pill_rgba(sp_badge))

    word_timings = list(audio_info.get("word_timings") or audio_info.get("words") or [])
    chunks = _group_karaoke_chunks(word_timings, scenes, timings)
    chunk_cards: dict[tuple[int, int], np.ndarray] = {}
    for c_idx, ch in enumerate(chunks):
        for w_idx in range(len(ch["words"])):
            chunk_cards[(c_idx, w_idx)] = _render_karaoke_card_rgba(ch["words"], w_idx)

    # Compute keyframe timestamps (1 per scene, cleanly inside action window)
    keyframe_frames: dict[int, int] = {}
    if snapshot_dir is not None:
        snapshot_dir = Path(snapshot_dir)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        for stale in snapshot_dir.glob("keyframe_*.png"):
            try:
                stale.unlink()
            except OSError:
                pass
        for idx, tm in enumerate(timings, start=1):
            sc_span = tm["end"] - tm["start"]
            safe_max = max(tm["start"] + 0.14, tm["end"] - TRANSITION_SEC - 0.04)
            target_t = tm["start"] + max(0.28, (tm["speech_end"] - tm["start"]) * 0.52)
            mid_t = min(safe_max, max(tm["start"] + min(0.18, sc_span * 0.35), target_t))
            f_num = max(0, min(total_frames - 1, int(round(mid_t * FPS))))
            while f_num in keyframe_frames and f_num < total_frames - 1:
                f_num += 1
            keyframe_frames[f_num] = idx

    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_log = out_mp4.with_suffix(".ffmpeg.log")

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
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(FPS),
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
        "medium",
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
        "loudnorm=I=-14:TP=-1.5:LRA=7",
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

    with open(ffmpeg_log, "w", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_fh)
        assert proc.stdin is not None
        try:
            for f_idx in range(total_frames):
                t = f_idx / float(FPS)

                # Locate active scene
                cur_idx = len(timings) - 1
                for idx, tm in enumerate(timings):
                    if t < tm["end"]:
                        cur_idx = idx
                        break

                sc = scenes[cur_idx]
                tm = timings[cur_idx]
                sc_dur = max(0.2, tm["end"] - tm["start"])
                sc_prog = (t - tm["start"]) / sc_dur
                frame = _sample_camera_frame(
                    loaded_imgs[cur_idx],
                    str(sc.get("camera_motion") or "ken_burns_in"),
                    sc_prog,
                    sc_dur,
                )

                # Energetic transition into next scene over final TRANSITION_SEC
                if cur_idx < len(timings) - 1:
                    time_left = tm["end"] - t
                    if 0.0 <= time_left < TRANSITION_SEC:
                        nxt_idx = cur_idx + 1
                        nxt_sc = scenes[nxt_idx]
                        nxt_tm = timings[nxt_idx]
                        nxt_dur = max(0.2, nxt_tm["end"] - nxt_tm["start"])
                        nxt_prog = max(0.0, (t - nxt_tm["start"]) / nxt_dur)
                        nxt_frame = _sample_camera_frame(
                            loaded_imgs[nxt_idx],
                            str(nxt_sc.get("camera_motion") or "ken_burns_in"),
                            nxt_prog,
                            nxt_dur,
                        )
                        trans_p = 1.0 - (time_left / TRANSITION_SEC)
                        trans_name = str(sc.get("transition") or nxt_sc.get("transition") or "zoom_dissolve")
                        frame = _apply_transition(frame, nxt_frame, trans_name, trans_p)

                if t < 0.28:
                    frame = apply_opening_hook_burst(
                        frame,
                        t,
                        burst_sec=0.28,
                        max_zoom=0.085,
                        contrast_boost=0.11,
                    )

                frame = draw_living_motion_overlays(
                    frame,
                    t,
                    scene_id=int(sc.get("id") or (cur_idx + 1)),
                    scene_age=max(0.0, t - tm["start"]),
                    series_key=str(story.get("runtime_mode") or ""),
                    style="zinker",
                )

                # Subtle bottom atmospheric gradient scrim (y=1240..1920)
                _apply_baked_scrim(frame, inv_scrim_tile, add_scrim_tile)

                # Top glass-pill title header (opening 2.2s hook intro, then fades out so artwork breathes)
                if t <= 2.20:
                    hdr_in = min(1.0, (t + 0.04) / 0.25)
                    hdr_out = min(1.0, max(0.0, (2.20 - t) / 0.35))
                    _composite_rgba(
                        frame,
                        header_card,
                        center_x=WIDTH // 2,
                        center_y=HEADER_TOP_Y + 34,
                        opacity=min(hdr_in, hdr_out),
                        baked_cache=baked_overlays,
                    )

                # Floating tilted Comic SFX Pop stamp during scene punch window (Scene 1 visible at Frame 1 / t=0.0)
                sfx_card = sfx_cards[cur_idx]
                if sfx_card is not None:
                    sfx_start = 0.0 if cur_idx == 0 else (tm["start"] + 0.10)
                    sfx_end = min(tm["end"] - 0.06, tm["start"] + max(1.3, sc_dur * 0.85))
                    if sfx_start <= t <= sfx_end:
                        age = t - sfx_start
                        if cur_idx == 0:
                            sfx_scale = 1.12 - 0.12 * min(1.0, age / 0.16)
                        elif age < 0.18:
                            u = age / 0.18
                            sfx_scale = 0.55 + 0.58 * math.sin(u * math.pi * 0.65)
                        else:
                            sfx_scale = 1.0
                        fade_out = 1.0
                        if (sfx_end - t) < 0.14:
                            fade_out = max(0.0, (sfx_end - t) / 0.14)
                        stamp_x = 760 if (cur_idx % 2 == 0) else 730
                        stamp_y = 285 if (cur_idx % 2 == 0) else 305
                        _composite_rgba(
                            frame,
                            sfx_card,
                            center_x=stamp_x,
                            center_y=stamp_y,
                            scale=sfx_scale,
                            opacity=fade_out,
                            baked_cache=baked_overlays,
                        )

                # Crisp Speaker Pill above captions (shown for character dialogue turns, hidden on STORY narrator beats)
                sp_badge_key = (
                    scrub_text(str(sc.get("speaker_badge") or sc.get("speaker") or "STORY"), "STORY").strip()
                    or "STORY"
                ).upper()
                if sp_badge_key not in {"STORY", "POV", "NARRATOR"}:
                    sp_age = max(0.0, t - tm["start"])
                    sp_scale = 0.88 + 0.16 * math.sin(min(1.0, sp_age / 0.12) * math.pi * 0.65) if sp_age < 0.12 else 1.0
                    _composite_rgba(
                        frame,
                        speaker_cards[cur_idx],
                        center_x=SAFE_LOWER_CENTER_X,
                        center_y=SPEAKER_CENTER_Y,
                        scale=sp_scale,
                        baked_cache=baked_overlays,
                    )

                # Animated 2-3 word Pop-Highlighted Karaoke Captions
                active_caption_card: np.ndarray | None = None
                for c_idx, ch in enumerate(chunks):
                    if ch["start"] <= t <= ch["end"]:
                        active_w_idx = 0
                        for w_i, w_item in enumerate(ch["words"]):
                            if t >= float(w_item["start"]) - 0.02:
                                active_w_idx = w_i
                        card = chunk_cards[(c_idx, active_w_idx)]
                        active_caption_card = card
                        c_age = t - ch["start"]
                        if c_age < 0.10:
                            u = c_age / 0.10
                            c_scale = 0.88 + 0.18 * math.sin(u * math.pi * 0.65)
                        else:
                            c_scale = 1.0
                        _composite_rgba(
                            frame,
                            card,
                            center_x=SAFE_LOWER_CENTER_X,
                            center_y=CAPTION_CENTER_Y,
                            scale=c_scale,
                            baked_cache=baked_overlays,
                        )
                        break

                # On-screen CTA end card (the spoken last line stays the punchline)
                if end_card is not None and total_dur > END_CARD_SEC + 1.0:
                    ec_age = t - (total_dur - END_CARD_SEC)
                    if ec_age >= 0.0:
                        ec_opacity = min(1.0, ec_age / 0.18)
                        _composite_rgba(
                            frame,
                            end_card,
                            center_x=SAFE_LOWER_CENTER_X,
                            center_y=END_CARD_CENTER_Y,
                            opacity=ec_opacity,
                            baked_cache=baked_overlays,
                        )

                # Run safe-zone & contrast QA once on frame 0 (plus sample caption/end-card geometry)
                if f_idx == 0:
                    sample_cap = active_caption_card or next(iter(chunk_cards.values()), None)
                    qa_report = verify_cinema_frame_qa(
                        frame,
                        header_card=header_card,
                        speaker_card=speaker_cards[cur_idx] if speaker_cards else None,
                        caption_card=sample_cap,
                        sfx_card=sfx_card,
                        end_card=end_card,
                    )
                    if not qa_report.get("passed"):
                        raise RuntimeError(f"Cinema frame QA failed: {qa_report}")

                # Loop: dissolve the last frames back to frame 0 so the Short restarts seamlessly
                if f_idx == 0:
                    first_frame = frame.copy()
                elif first_frame is not None and f_idx >= total_frames - loop_frames:
                    p_loop = (f_idx - (total_frames - loop_frames) + 1) / float(loop_frames)
                    frame = cv2.addWeighted(first_frame, p_loop, frame, 1.0 - p_loop, 0)

                if snapshot_dir is not None and f_idx in keyframe_frames:
                    snap_idx = keyframe_frames[f_idx]
                    cv2.imwrite(str(snapshot_dir / f"keyframe_{snap_idx:02d}.png"), frame)

                proc.stdin.write(frame.tobytes())

            proc.stdin.close()
        except BrokenPipeError:
            pass
        ret = proc.wait()

    if ret != 0:
        err_tail = ffmpeg_log.read_text(encoding="utf-8", errors="replace")[-1200:]
        raise RuntimeError(f"FFmpeg failed with exit code {ret}:\n{err_tail}")
    try:
        ffmpeg_log.unlink(missing_ok=True)
    except OSError:
        pass
    return out_mp4


SHORTS_DANGER_ZONES: dict[str, tuple[int, int, int, int]] = {
    "top_bar": (0, 0, WIDTH, 100),
    "right_icons": (920, 880, WIDTH, 1680),
    "bottom_bar": (0, 1600, WIDTH, HEIGHT),
}
CAPTION_SAFE_ZONE = (40, 1220, 920, 1600)


def overlay_bounding_box(
    card_rgba: np.ndarray,
    center_x: int,
    center_y: int,
    scale: float = 1.0,
) -> tuple[int, int, int, int]:
    """Compute rendered `(x0, y0, x1, y1)` canvas bounding box for an RGBA overlay card."""
    ch, cw = card_rgba.shape[:2]
    nw = max(2, int(round(cw * scale))) if abs(scale - 1.0) > 0.01 else cw
    nh = max(2, int(round(ch * scale))) if abs(scale - 1.0) > 0.01 else ch
    x0 = max(0, int(round(center_x - nw * 0.5)))
    y0 = max(0, int(round(center_y - nh * 0.5)))
    x1 = min(WIDTH, x0 + nw)
    y1 = min(HEIGHT, y0 + nh)
    return (x0, y0, x1, y1)


def verify_shorts_safe_zone(
    box: tuple[int, int, int, int],
    *,
    allow_top_header: bool = False,
    check_right_icons: bool = True,
    check_bottom_bar: bool = True,
) -> dict[str, Any]:
    """Verify `(x0, y0, x1, y1)` stays clear of Shorts/Reels bottom bar and right-side icons."""
    return _shared_check_shorts_safe_zone(
        box,
        width=WIDTH,
        height=HEIGHT,
        danger_zones=SHORTS_DANGER_ZONES,
        check_top=not allow_top_header,
        check_right_icons=check_right_icons,
        check_bottom_bar=check_bottom_bar,
        warn_prefix="Overlay",
    )


def verify_caption_contrast(
    card_rgba: np.ndarray,
    frame_bgr: np.ndarray | None = None,
    *,
    center_x: int = SAFE_LOWER_CENTER_X,
    center_y: int = CAPTION_CENTER_Y,
    min_ratio: float = 4.5,
) -> dict[str, Any]:
    """Verify karaoke caption contrast against dark stroke/scrim and Shorts/Reels safe zone."""
    box = overlay_bounding_box(card_rgba, center_x, center_y)
    safe_zone = verify_shorts_safe_zone(box)

    stroke_rgb = (10, 12, 24)
    white_on_stroke = compute_wcag_contrast((255, 255, 255), stroke_rgb)
    gold_on_stroke = compute_wcag_contrast((255, 224, 72), stroke_rgb)

    bg_contrast: float | None = None
    bg_rgb: tuple[int, int, int] | None = None
    if frame_bgr is not None and frame_bgr.ndim == 3:
        x0, y0, x1, y1 = box
        if x1 > x0 and y1 > y0:
            roi = frame_bgr[y0:y1, x0:x1]
            med_bgr = np.median(roi.reshape(-1, 3), axis=0)
            bg_rgb = (int(round(med_bgr[2])), int(round(med_bgr[1])), int(round(med_bgr[0])))
            bg_contrast = compute_wcag_contrast((255, 255, 255), bg_rgb)

    min_measured = min(white_on_stroke, gold_on_stroke)
    contrast_ok = min_measured >= min_ratio
    return {
        "passed": bool(contrast_ok and safe_zone["passed"]),
        "contrast_ok": contrast_ok,
        "white_on_stroke": white_on_stroke,
        "gold_on_stroke": gold_on_stroke,
        "bg_rgb": bg_rgb,
        "bg_contrast": bg_contrast,
        "min_required": min_ratio,
        "safe_zone": safe_zone,
    }


def verify_cinema_frame_qa(
    frame_bgr: np.ndarray,
    *,
    header_card: np.ndarray | None = None,
    speaker_card: np.ndarray | None = None,
    caption_card: np.ndarray | None = None,
    sfx_card: np.ndarray | None = None,
    end_card: np.ndarray | None = None,
    sfx_center: tuple[int, int] = (760, 285),
) -> dict[str, Any]:
    """Run programmatic Shorts/Reels safe-zone and caption contrast QA on a composited frame."""
    h, w = frame_bgr.shape[:2]
    dims_ok = (w == WIDTH and h == HEIGHT)
    checks: dict[str, Any] = {}

    if header_card is not None:
        hbox = overlay_bounding_box(header_card, WIDTH // 2, HEADER_TOP_Y + 34)
        checks["header"] = verify_shorts_safe_zone(hbox, allow_top_header=True, check_right_icons=False)
    if speaker_card is not None:
        sbox = overlay_bounding_box(speaker_card, SAFE_LOWER_CENTER_X, SPEAKER_CENTER_Y)
        checks["speaker_pill"] = verify_shorts_safe_zone(sbox)
    if sfx_card is not None:
        fbox = overlay_bounding_box(sfx_card, sfx_center[0], sfx_center[1])
        checks["sfx_stamp"] = verify_shorts_safe_zone(fbox)
    if caption_card is not None:
        checks["caption"] = verify_caption_contrast(caption_card, frame_bgr=frame_bgr)
    if end_card is not None:
        ebox = overlay_bounding_box(end_card, SAFE_LOWER_CENTER_X, END_CARD_CENTER_Y)
        checks["end_card"] = verify_shorts_safe_zone(ebox)

    all_passed = dims_ok and all(bool(item.get("passed")) for item in checks.values())
    return {
        "passed": all_passed,
        "dimensions_ok": dims_ok,
        "checks": checks,
    }
