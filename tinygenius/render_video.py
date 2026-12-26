"""Reusable 1080x1920 Ken Burns, sparkles, watermark, and subtitle compositor for Tiny Genius."""

from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from core.shared.media_qa import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    ease_in_out,
    resolve_font_path,
)
from tinygenius.editorial_defaults import MASCOT_DIR, resolve_mascot_path

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR
WATERMARK_PATH = ROOT_DIR / "assets" / "brand" / "tiny_genius_watermark.png"

OUT_W = CANVAS_WIDTH
OUT_H = CANVAS_HEIGHT
FPS = 30
TRANSITION_SEC = 0.35
GUESS_PROMPT_SAFE_BOX = (80, 240, 900, 480)
CHEAT_SHEET_SAFE_BOX = (80, 240, 900, 1080)


def _resolve_font_path() -> Path | None:
    return resolve_font_path()


FONT_PATH = _resolve_font_path()


# Per-scene Ken Burns parameters: (zoom_start, zoom_end, pan_x_start, pan_x_end, pan_y_start, pan_y_end)
# pan values are in [-1, 1] fraction of available overscan margin.
KEN_BURNS: dict[int, tuple[float, float, float, float, float, float]] = {
    1: (1.00, 1.12, 0.0, 0.0, 0.25, -0.20),
    2: (1.03, 1.11, -0.35, 0.35, 0.0, -0.10),
    3: (1.02, 1.14, -0.25, 0.20, 0.20, -0.20),
    4: (1.12, 1.01, 0.0, 0.0, -0.20, 0.15),
    5: (1.04, 1.12, 0.0, 0.0, 0.35, -0.35),
    6: (1.01, 1.13, 0.0, 0.0, 0.30, -0.30),
    7: (1.10, 1.00, 0.0, 0.0, -0.15, 0.10),
}


def sample_ken_burns(img_bgr: np.ndarray, scene_id: int, progress: float) -> np.ndarray:
    """Crop & resample a (native-resolution) 9:16 scene image to 1080x1920 in ONE subpixel warpAffine."""
    src_h, src_w = img_bgr.shape[:2]
    z0, z1, px0, px1, py0, py1 = KEN_BURNS.get(scene_id, (1.0, 1.1, 0.0, 0.0, 0.0, 0.0))
    p = ease_in_out(progress)
    zoom = z0 + (z1 - z0) * p
    px = px0 + (px1 - px0) * p
    py = py0 + (py1 - py0) * p

    # Base crop size for 9:16 inside source
    crop_w = src_w / zoom
    crop_h = src_h / zoom
    margin_x = max(0.0, (src_w - crop_w) * 0.5)
    margin_y = max(0.0, (src_h - crop_h) * 0.5)

    cx = src_w * 0.5 + px * margin_x
    cy = src_h * 0.5 + py * margin_y

    x0 = cx - crop_w * 0.5
    y0 = cy - crop_h * 0.5

    # Affine matrix mapping output pixel (0..OUT_W, 0..OUT_H) -> source pixel
    sx = OUT_W / crop_w
    sy = OUT_H / crop_h
    mat = np.array([[sx, 0.0, -x0 * sx], [0.0, sy, -y0 * sy]], dtype=np.float32)
    # Sources are stored at native resolution (e.g. FLUX 768x1344), so this is the only resample: use bicubic
    # when upscaling for crisper edges, bilinear when downscaling.
    flags = cv2.INTER_CUBIC if sx > 1.0 else cv2.INTER_LINEAR
    return cv2.warpAffine(img_bgr, mat, (OUT_W, OUT_H), flags=flags, borderMode=cv2.BORDER_REPLICATE)


def wrap_words_to_lines(
    words: list[tuple[str, bool]],
    font: ImageFont.FreeTypeFont,
    draw: ImageDraw.ImageDraw,
    max_width: int,
) -> list[list[tuple[str, bool]]]:
    lines: list[list[tuple[str, bool]]] = []
    cur: list[tuple[str, bool]] = []
    for word, is_hl in words:
        candidate = cur + [(word, is_hl)]
        txt = " ".join(w for w, _ in candidate)
        bbox = draw.textbbox((0, 0), txt, font=font, stroke_width=6)
        if cur and (bbox[2] - bbox[0]) > max_width:
            lines.append(cur)
            cur = [(word, is_hl)]
        else:
            cur = candidate
    if cur:
        lines.append(cur)
    return lines


_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")


def _render_telugu_cards_playwright(
    items: list[tuple[str, list[str]]],
) -> list[np.ndarray]:
    """Render Telugu Unicode subtitle cards in one Chromium pass (proper HarfBuzz Indic shaping)."""
    if not items:
        return []
    from playwright.sync_api import sync_playwright

    card_divs: list[str] = []
    for idx, (text, highlights) in enumerate(items):
        hl_tokens = {tok.lower().strip(".,!?\"'—–-:;“”‘’…") for h in highlights for tok in str(h).split()}
        spans: list[str] = []
        for raw_w in str(text or "").split():
            clean = raw_w.lower().strip(".,!?\"'—–-:;“”‘’…")
            cls = "hl" if clean in hl_tokens else "base"
            spans.append(f'<span class="{cls}">{html.escape(raw_w)}</span>')
        # Optional dual-line support when `\n` separates Telugu and Tenglish
        body_html = "<br/>".join(
            " ".join(
                f'<span class="{"hl" if w.lower().strip(".,!?\"\'—–-:;“”‘’…") in hl_tokens else "base"}">{html.escape(w)}</span>'
                for w in line.split()
            )
            for line in str(text or "").splitlines()
            if line.strip()
        )
        if not body_html:
            body_html = " ".join(spans)
        card_divs.append(f'<div class="card" id="c{idx}">{body_html}</div>')

    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
html, body {{
  margin: 0; padding: 0; background: transparent;
}}
.card {{
  display: inline-block;
  max-width: {OUT_W - 80}px;
  padding: 20px 36px 26px 36px;
  text-align: center;
  font-family: 'Noto Sans Telugu', 'Nirmala UI', 'Gautami', 'Noto Sans', 'Segoe UI', sans-serif;
  font-size: 72px;
  font-weight: 800;
  line-height: 1.32;
  letter-spacing: 0.2px;
}}
.base {{
  color: #FFFFFF;
  -webkit-text-stroke: 16px #0A0C18;
  paint-order: stroke fill;
  text-shadow: 4px 6px 8px rgba(0,0,0,0.85);
}}
.hl {{
  color: #FFD447;
  -webkit-text-stroke: 16px #0A0C18;
  paint-order: stroke fill;
  text-shadow: 4px 6px 8px rgba(0,0,0,0.85);
}}
</style></head><body>{"".join(card_divs)}</body></html>"""

    out_arrays: list[np.ndarray] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": OUT_W, "height": 640}, device_scale_factor=1)
            page.set_content(doc)
            for idx in range(len(items)):
                png_bytes = page.locator(f"#c{idx}").screenshot(omit_background=True)
                arr = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if arr is None:
                    raise RuntimeError(f"Failed to decode Telugu subtitle card {idx}")
                # Convert BGRA (OpenCV) -> RGBA (to match Pillow render_subtitle_rgba contract)
                if arr.ndim == 3 and arr.shape[2] == 4:
                    rgba = arr[:, :, [2, 1, 0, 3]].copy()
                else:
                    rgba = cv2.cvtColor(arr, cv2.COLOR_BGR2RGBA)
                out_arrays.append(rgba)
        finally:
            browser.close()
    return out_arrays


def render_subtitle_cards_batch(items: list[tuple[str, list[str]]]) -> list[np.ndarray]:
    """Render a list of `(text, highlights)` subtitle cards, batching Telugu Unicode cards via Chromium."""
    results: list[np.ndarray | None] = [None] * len(items)
    telugu_indices: list[int] = []
    telugu_items: list[tuple[str, list[str]]] = []
    for idx, (text, highlights) in enumerate(items):
        if _TELUGU_CHAR_RE.search(str(text or "")):
            telugu_indices.append(idx)
            telugu_items.append((text, highlights))
        else:
            results[idx] = _render_subtitle_pillow_rgba(text, highlights)
    if telugu_items:
        rendered = _render_telugu_cards_playwright(telugu_items)
        for idx, rgba in zip(telugu_indices, rendered):
            results[idx] = rgba
    return [r if r is not None else np.zeros((2, 2, 4), dtype=np.uint8) for r in results]


def render_subtitle_rgba(text: str, highlights: list[str]) -> np.ndarray:
    """Pre-render crisp viral Shorts pop-up captions (auto-switches to Chromium for Telugu Unicode)."""
    if _TELUGU_CHAR_RE.search(str(text or "")):
        return _render_telugu_cards_playwright([(text, highlights)])[0]
    return _render_subtitle_pillow_rgba(text, highlights)


def _render_subtitle_pillow_rgba(text: str, highlights: list[str]) -> np.ndarray:
    """Pre-render crisp viral Shorts pop-up captions via Pillow (Latin/Tenglish/English)."""
    font_size = 86
    stroke_w = 10
    font = ImageFont.truetype(str(FONT_PATH), font_size) if FONT_PATH else ImageFont.load_default()
    hl_tokens = {tok.lower().strip(".,!?\"") for h in highlights for tok in h.split()}

    words: list[tuple[str, bool]] = []
    for raw_w in text.split():
        clean = raw_w.lower().strip(".,!?\"")
        is_hl = clean in hl_tokens
        words.append((raw_w, is_hl))

    dummy = Image.new("RGBA", (OUT_W, 420), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    lines = wrap_words_to_lines(words, font, d, max_width=880)

    line_heights: list[int] = []
    line_widths: list[int] = []
    line_min_y0s: list[int] = []
    for line in lines:
        full_txt = " ".join(w for w, _ in line)
        bbox = d.textbbox((0, 0), full_txt, font=font, stroke_width=stroke_w)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])
        line_min_y0s.append(bbox[1])

    line_gap = 16
    pad_x = 34
    pad_y = 24
    content_w = max(line_widths) if line_widths else 100
    content_h = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    card_w = min(OUT_W - 60, content_w + pad_x * 2)
    card_h = content_h + pad_y * 2 + 14

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)

    space_w = d.textbbox((0, 0), " ", font=font, stroke_width=0)[2]
    y_cur = pad_y - 4
    for idx, line in enumerate(lines):
        word_boxes = [d.textbbox((0, 0), w, font=font, stroke_width=stroke_w) for w, _ in line]
        total_lw = sum(b[2] - b[0] for b in word_boxes) + space_w * max(0, len(line) - 1)
        x_cur = (card_w - total_lw) * 0.5
        base_y_offset = line_min_y0s[idx]
        for (w, is_hl), wb in zip(line, word_boxes):
            fill_col = (255, 212, 71, 255) if is_hl else (255, 255, 255, 255)
            # Subtle deep drop shadow for 3D legibility over bright illustrations
            cd.text(
                (x_cur - wb[0] + 4, y_cur - base_y_offset + 6),
                w,
                font=font,
                fill=(0, 0, 0, 175),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 175),
            )
            cd.text(
                (x_cur - wb[0], y_cur - base_y_offset),
                w,
                font=font,
                fill=fill_col,
                stroke_width=stroke_w,
                stroke_fill=(10, 12, 24, 255),
            )
            x_cur += (wb[2] - wb[0]) + space_w
        y_cur += line_heights[idx] + line_gap

    return np.array(card, dtype=np.uint8)


def overlay_subtitle(frame_bgr: np.ndarray, card_rgba: np.ndarray, age: float) -> None:
    """Alpha-composite center-punch pop captions around the Shorts lower-middle sweet spot."""
    if age < 0.11:
        p = age / 0.11
        scale = 0.86 + 0.24 * math.sin(p * math.pi * 0.65)
    else:
        scale = 1.0

    ch, cw = card_rgba.shape[:2]
    if scale != 1.0:
        nw = max(2, int(cw * scale))
        nh = max(2, int(ch * scale))
        card_scaled = cv2.resize(card_rgba, (nw, nh), interpolation=cv2.INTER_LINEAR)
    else:
        card_scaled = card_rgba
        nw, nh = cw, ch

    x0 = (OUT_W - nw) // 2
    y0 = 1325 - nh // 2
    x1 = min(OUT_W, x0 + nw)
    y1 = min(OUT_H, y0 + nh)
    cx0 = max(0, -x0)
    cy0 = max(0, -y0)
    x0 = max(0, x0)
    y0 = max(0, y0)

    patch = card_scaled[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
    if patch.size == 0:
        return

    alpha = (patch[:, :, 3:4].astype(np.float32)) / 255.0
    patch_bgr = patch[:, :, [2, 1, 0]].astype(np.float32)
    roi = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    blended = roi * (1.0 - alpha) + patch_bgr * alpha
    frame_bgr[y0:y1, x0:x1] = blended.astype(np.uint8)


def load_mascot(ep: dict[str, Any] | None = None, mood: str | None = None) -> np.ndarray | None:
    """Load BGRA Lady Mascot sprite for Series 4-6 explainer videos (never Series 1-3)."""
    if not ep:
        return None
    skey = str(ep.get("series_key") or "").strip().lower()
    series_low = str(ep.get("series") or "").strip().lower()
    if skey in {"devotional_stories", "indian_history_wonders", "animals_inventions"}:
        return None
    if not skey and any(k in series_low for k in ("devotional", "bhakti", "history", "legend", "wonder", "animal", "invention")):
        return None
    hint = mood or ep.get("mascot_mood") or skey or series_low
    cand = resolve_mascot_path(str(hint) if hint else None, mascot_dir=MASCOT_DIR)
    if cand is None:
        return None
    img = cv2.imread(str(cand), cv2.IMREAD_UNCHANGED)
    if img is not None and img.ndim == 3 and img.shape[2] == 4 and img.shape[0] > 0 and img.shape[1] > 0:
        return img
    return None


def resize_mascot(mascot_bgra: np.ndarray, size: int = 340) -> np.ndarray | None:
    mh, mw = mascot_bgra.shape[:2]
    if mw <= 0 or mh <= 0:
        return None
    if mw != size or mh != size:
        scale = min(size / mw, size / mh)
        tw = max(2, int(round(mw * scale)))
        th = max(2, int(round(mh * scale)))
        resized = cv2.resize(mascot_bgra, (tw, th), interpolation=cv2.INTER_AREA)
    else:
        resized = mascot_bgra

    return resized


def mascot_position(image, t, x=670, y_base=1370, size=340):
    th, tw = image.shape[:2]
    bob_y = int(round(math.sin(t * 4.2) * 8.0))
    return max(0, x + (size - tw) // 2), max(0, y_base + (size - th) + bob_y)


def overlay_mascot(
    frame_bgr: np.ndarray,
    mascot_bgra: np.ndarray | None,
    t: float,
    x: int = 670,
    y_base: int = 1370,
    size: int = 340,
) -> None:
    """Overlay animated Tiny Genius lady mascot cleanly in lower-right (explainer series ONLY)."""
    if mascot_bgra is None or mascot_bgra.ndim != 3 or mascot_bgra.shape[2] != 4:
        return
    resized = resize_mascot(mascot_bgra, size)
    if resized is None:
        return
    th, tw = resized.shape[:2]
    x0, y0 = mascot_position(resized, t, x, y_base, size)
    x1 = min(OUT_W, x0 + tw)
    y1 = min(OUT_H, y0 + th)
    if x1 <= x0 or y1 <= y0:
        return
    patch = resized[: y1 - y0, : x1 - x0]
    alpha = patch[:, :, 3:4].astype(np.float32) / 255.0
    roi = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    blended = roi * (1.0 - alpha) + patch[:, :, :3].astype(np.float32) * alpha
    frame_bgr[y0:y1, x0:x1] = blended.astype(np.uint8)


def load_watermark() -> np.ndarray | None:
    if not WATERMARK_PATH.exists():
        return None
    wm = cv2.imread(str(WATERMARK_PATH), cv2.IMREAD_UNCHANGED)
    if wm is None or wm.ndim != 3 or wm.shape[2] != 4:
        return None
    return wm


def overlay_watermark(
    frame_bgr: np.ndarray,
    wm_bgra: np.ndarray | None,
    x: int = 48,
    y: int = 72,
    opacity: float = 0.88,
) -> None:
    if wm_bgra is None:
        return
    wh, ww = wm_bgra.shape[:2]
    x1 = min(OUT_W, x + ww)
    y1 = min(OUT_H, y + wh)
    if x1 <= x or y1 <= y:
        return
    patch = wm_bgra[: y1 - y, : x1 - x]
    alpha = (patch[:, :, 3:4].astype(np.float32) / 255.0) * opacity
    roi = frame_bgr[y:y1, x:x1].astype(np.float32)
    blended = roi * (1.0 - alpha) + patch[:, :, :3].astype(np.float32) * alpha
    frame_bgr[y:y1, x:x1] = blended.astype(np.uint8)


_ASCII_PUNCT_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2022": "*",
        "\u2026": "...",
        "\u00a0": " ",
    }
)


def _normalize_ascii_punct(text: str) -> str:
    return str(text or "").translate(_ASCII_PUNCT_TRANSLATION).strip()


def _needs_playwright_text(text: str) -> bool:
    """Use Chromium HarfBuzz when Telugu Unicode or non-ASCII symbols/emojis are present."""
    if not text:
        return False
    if _TELUGU_CHAR_RE.search(text):
        return True
    norm = _normalize_ascii_punct(text)
    return any(ord(ch) > 127 or ord(ch) < 32 for ch in norm if ch not in "\n\t")


def _wrap_plain_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    draw: ImageDraw.ImageDraw,
    max_width: int,
    stroke_width: int = 0,
) -> list[str]:
    words = [(w, False) for w in str(text or "").split() if w]
    if not words:
        return []
    if stroke_width == 6:
        lines = wrap_words_to_lines(words, font, draw, max_width)
    else:
        lines = []
        cur: list[tuple[str, bool]] = []
        for word, is_hl in words:
            candidate = cur + [(word, is_hl)]
            txt = " ".join(w for w, _ in candidate)
            bbox = draw.textbbox((0, 0), txt, font=font, stroke_width=stroke_width)
            if cur and (bbox[2] - bbox[0]) > max_width:
                lines.append(cur)
                cur = [(word, is_hl)]
            else:
                cur = candidate
        if cur:
            lines.append(cur)
    return [" ".join(w for w, _ in line) for line in lines]


def _render_html_card_playwright_rgba(
    body_html: str,
    css_extra: str,
    *,
    viewport_w: int = OUT_W,
    viewport_h: int = 1200,
) -> np.ndarray:
    """Render a standalone HTML card (`#card`) to tight-cropped RGBA via headless Chromium."""
    from playwright.sync_api import sync_playwright

    doc = (
        "<!doctype html><html><head><meta charset=\"utf-8\"><style>"
        "html, body { margin: 0; padding: 0; background: transparent; }"
        "body { font-family: 'Noto Sans Telugu', 'Nirmala UI', 'Gautami', 'Noto Sans', "
        "'Segoe UI Emoji', 'Segoe UI', sans-serif; }"
        f"{css_extra}"
        "</style></head><body>"
        f"{body_html}"
        "</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": viewport_w, "height": viewport_h}, device_scale_factor=1)
            page.set_content(doc, wait_until="load")
            png_bytes = page.locator("#card").screenshot(omit_background=True)
            arr = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if arr is None:
                raise RuntimeError("Failed to decode Playwright overlay card")
            if arr.ndim == 3 and arr.shape[2] == 4:
                return arr[:, :, [2, 1, 0, 3]].copy()
            return cv2.cvtColor(arr, cv2.COLOR_BGR2RGBA)
        finally:
            browser.close()


def _draw_floppy_icon_pillow(draw: ImageDraw.ImageDraw, x: int, y: int, size: int = 26) -> None:
    """Draw a crisp vector save-diskette icon without relying on TTF emoji glyphs."""
    s = max(18, int(size))
    draw.rounded_rectangle(
        (x, y, x + s, y + s),
        radius=max(3, s // 6),
        fill=(29, 78, 216, 255),
        outline=(11, 15, 42, 255),
        width=2,
    )
    # Top metal shutter
    draw.rectangle(
        (x + int(s * 0.22), y + 2, x + int(s * 0.76), y + int(s * 0.36)),
        fill=(226, 232, 240, 255),
    )
    draw.rectangle(
        (x + int(s * 0.56), y + 4, x + int(s * 0.68), y + int(s * 0.30)),
        fill=(11, 15, 42, 255),
    )
    # Bottom white label
    draw.rectangle(
        (x + int(s * 0.16), y + int(s * 0.52), x + int(s * 0.84), y + s - 3),
        fill=(255, 255, 255, 255),
    )


def _normalize_cheat_sheet_input(cheat_sheet: Any) -> tuple[str, list[str]]:
    if isinstance(cheat_sheet, dict):
        raw_title = str(cheat_sheet.get("title") or "Quick Recap").strip()
        raw_bullets = cheat_sheet.get("bullets")
        bullets = [str(b).strip() for b in raw_bullets if str(b).strip()] if isinstance(raw_bullets, (list, tuple)) else []
    else:
        raw_title = str(cheat_sheet or "Quick Recap").strip()
        bullets = []
    if not bullets:
        bullets = ["Save this short for quick revision!"]
    return raw_title or "Quick Recap", bullets[:3]


def render_guess_prompt_rgba(text: str, width: int = 820) -> np.ndarray:
    """Render an interactive mid-story guess prompt card sized for `x=80..900, y=240..480`."""
    prompt_txt = str(text or "").strip() or "A na B na? Munduga guess cheyandi!"
    card_w = min(max(360, int(width)), 820)
    max_h = 240

    if _needs_playwright_text(prompt_txt):
        css = (
            f"#card {{ width: {card_w}px; max-height: {max_h}px; box-sizing: border-box; "
            "padding: 18px 28px 22px 28px; border-radius: 28px; "
            "background: linear-gradient(180deg, rgba(16, 22, 62, 0.94) 0%, rgba(10, 14, 42, 0.96) 100%); "
            "border: 4px solid #FFD447; box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55); "
            "display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; text-align: center; }"
            ".pill { display: inline-flex; align-items: center; gap: 8px; padding: 5px 18px; border-radius: 999px; "
            "background: #FFD447; color: #0B0F2A; font-size: 22px; font-weight: 900; letter-spacing: 1.2px; }"
            ".qtext { color: #FFFFFF; font-size: 36px; font-weight: 800; line-height: 1.28; "
            "text-shadow: 0 3px 8px rgba(0, 0, 0, 0.75); word-break: break-word; }"
        )
        body = (
            '<div id="card">'
            '<div class="pill">QUICK GUESS</div>'
            f'<div class="qtext">{html.escape(prompt_txt)}</div>'
            "</div>"
        )
        rgba = _render_html_card_playwright_rgba(body, css, viewport_w=OUT_W, viewport_h=420)
        if rgba.shape[0] > max_h:
            scale = max_h / rgba.shape[0]
            rgba = cv2.resize(rgba, (max(2, int(rgba.shape[1] * scale)), max_h), interpolation=cv2.INTER_AREA)
        return rgba

    clean_txt = _normalize_ascii_punct(prompt_txt)
    dummy = Image.new("RGBA", (card_w, max_h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    pill_font = ImageFont.truetype(str(FONT_PATH), 22) if FONT_PATH else ImageFont.load_default()
    chosen_font = ImageFont.truetype(str(FONT_PATH), 34) if FONT_PATH else ImageFont.load_default()
    chosen_lines = [clean_txt]
    pad_x = 30
    for fsize in (38, 34, 30, 26):
        f_try = ImageFont.truetype(str(FONT_PATH), fsize) if FONT_PATH else ImageFont.load_default()
        wrapped = _wrap_plain_text(clean_txt, f_try, dd, max_width=card_w - pad_x * 2, stroke_width=2)
        if len(wrapped) <= 2 or fsize == 26:
            chosen_font = f_try
            chosen_lines = wrapped[:3]
            break

    pill_txt = "QUICK GUESS"
    pb = dd.textbbox((0, 0), pill_txt, font=pill_font)
    pill_w = (pb[2] - pb[0]) + 34
    pill_h = (pb[3] - pb[1]) + 14

    line_boxes = [dd.textbbox((0, 0), ln, font=chosen_font, stroke_width=2) for ln in chosen_lines]
    line_heights = [(b[3] - b[1]) for b in line_boxes]
    line_gap = 8
    text_block_h = sum(line_heights) + line_gap * max(0, len(chosen_lines) - 1)
    card_h = min(max_h, 20 + pill_h + 14 + text_block_h + 24)

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle(
        (2, 2, card_w - 3, card_h - 3),
        radius=28,
        fill=(12, 16, 46, 234),
        outline=(255, 212, 71, 255),
        width=4,
    )
    px0 = (card_w - pill_w) // 2
    py0 = 18
    cd.rounded_rectangle((px0, py0, px0 + pill_w, py0 + pill_h), radius=pill_h // 2, fill=(255, 212, 71, 255))
    cd.text(
        (px0 + 17 - pb[0], py0 + 7 - pb[1]),
        pill_txt,
        font=pill_font,
        fill=(11, 15, 42, 255),
    )

    y_cur = py0 + pill_h + 14
    for ln, lb, lh in zip(chosen_lines, line_boxes, line_heights):
        lw = lb[2] - lb[0]
        tx = (card_w - lw) // 2 - lb[0]
        ty = y_cur - lb[1]
        cd.text((tx + 2, ty + 3), ln, font=chosen_font, fill=(0, 0, 0, 190), stroke_width=2, stroke_fill=(0, 0, 0, 190))
        cd.text((tx, ty), ln, font=chosen_font, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(10, 12, 24, 255))
        y_cur += lh + line_gap

    return np.array(card, dtype=np.uint8)


def render_cheat_sheet_card_rgba(cheat_sheet: dict[str, Any] | str, width: int = 820) -> np.ndarray:
    """Render a high-contrast `SAVE THIS` recap card inside `x=80..900, y=240..1080`."""
    title_raw, bullets_raw = _normalize_cheat_sheet_input(cheat_sheet)
    card_w = min(max(420, int(width)), 820)
    max_h = 840
    combined = " ".join([title_raw, *bullets_raw])

    if _needs_playwright_text(combined):
        svg_floppy = (
            '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">'
            '<rect x="2" y="2" width="20" height="20" rx="3" fill="#1D4ED8" stroke="#0B0F2A" stroke-width="1.8"/>'
            '<rect x="6" y="2.8" width="10" height="6.4" rx="1" fill="#E2E8F0"/>'
            '<rect x="12.5" y="3.8" width="2.4" height="4.4" fill="#0B0F2A"/>'
            '<rect x="5" y="12.5" width="14" height="8" rx="1.2" fill="#FFFFFF"/>'
            "</svg>"
        )
        bullets_html = "".join(
            f'<div class="b-row"><span class="b-num">{idx}</span><span class="b-txt">{html.escape(b)}</span></div>'
            for idx, b in enumerate(bullets_raw, start=1)
        )
        css = (
            f"#card {{ width: {card_w}px; max-height: {max_h}px; box-sizing: border-box; "
            "padding: 26px 32px 26px 32px; border-radius: 34px; "
            "background: linear-gradient(180deg, rgba(14, 19, 54, 0.96) 0%, rgba(9, 12, 36, 0.97) 100%); "
            "border: 4px solid #FFD447; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.65); "
            "display: flex; flex-direction: column; gap: 18px; }"
            ".top-row { display: flex; align-items: center; justify-content: space-between; }"
            ".save-pill { display: inline-flex; align-items: center; gap: 10px; padding: 8px 22px; border-radius: 999px; "
            "background: #FFD447; color: #0B0F2A; font-size: 24px; font-weight: 900; letter-spacing: 1.4px; }"
            ".brand-tag { color: #93C5FD; font-size: 20px; font-weight: 800; letter-spacing: 1px; }"
            ".cs-title { color: #FFFFFF; font-size: 38px; font-weight: 900; line-height: 1.24; "
            "padding-bottom: 12px; border-bottom: 2px solid rgba(255, 212, 71, 0.35); word-break: break-word; }"
            ".b-list { display: flex; flex-direction: column; gap: 14px; }"
            ".b-row { display: flex; align-items: flex-start; gap: 14px; }"
            ".b-num { flex: 0 0 38px; height: 38px; border-radius: 50%; background: #FFD447; color: #0B0F2A; "
            "font-size: 22px; font-weight: 900; display: inline-flex; align-items: center; justify-content: center; margin-top: 2px; }"
            ".b-txt { color: #EEF4FF; font-size: 30px; font-weight: 700; line-height: 1.3; word-break: break-word; }"
        )
        body = (
            '<div id="card">'
            '<div class="top-row">'
            f'<div class="save-pill">{svg_floppy}<span>SAVE THIS</span></div>'
            '<div class="brand-tag">TINY GENIUS</div>'
            "</div>"
            f'<div class="cs-title">{html.escape(title_raw)}</div>'
            f'<div class="b-list">{bullets_html}</div>'
            "</div>"
        )
        rgba = _render_html_card_playwright_rgba(body, css, viewport_w=OUT_W, viewport_h=1080)
        if rgba.shape[0] > max_h:
            scale = max_h / rgba.shape[0]
            rgba = cv2.resize(rgba, (max(2, int(rgba.shape[1] * scale)), max_h), interpolation=cv2.INTER_AREA)
        return rgba

    title_ascii = _normalize_ascii_punct(title_raw)
    bullets_ascii = [_normalize_ascii_punct(b) for b in bullets_raw]

    dummy = Image.new("RGBA", (card_w, max_h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    pill_font = ImageFont.truetype(str(FONT_PATH), 24) if FONT_PATH else ImageFont.load_default()
    brand_font = ImageFont.truetype(str(FONT_PATH), 20) if FONT_PATH else ImageFont.load_default()
    title_font = ImageFont.truetype(str(FONT_PATH), 38) if FONT_PATH else ImageFont.load_default()
    bullet_font = ImageFont.truetype(str(FONT_PATH), 30) if FONT_PATH else ImageFont.load_default()
    num_font = ImageFont.truetype(str(FONT_PATH), 22) if FONT_PATH else ImageFont.load_default()

    pad_x = 32
    content_w = card_w - pad_x * 2
    title_lines = _wrap_plain_text(title_ascii, title_font, dd, max_width=content_w, stroke_width=0)[:2]
    if not title_lines:
        title_lines = ["Quick Recap"]

    wrapped_bullets: list[list[str]] = []
    bullet_text_max_w = content_w - 54
    for b in bullets_ascii:
        blines = _wrap_plain_text(b, bullet_font, dd, max_width=bullet_text_max_w, stroke_width=0)[:2]
        if blines:
            wrapped_bullets.append(blines)

    pill_txt = "SAVE THIS"
    pb = dd.textbbox((0, 0), pill_txt, font=pill_font)
    icon_sz = 26
    pill_w = 18 + icon_sz + 10 + (pb[2] - pb[0]) + 20
    pill_h = max(44, (pb[3] - pb[1]) + 18)

    t_boxes = [dd.textbbox((0, 0), ln, font=title_font) for ln in title_lines]
    t_heights = [(b[3] - b[1]) for b in t_boxes]
    title_block_h = sum(t_heights) + 8 * max(0, len(title_lines) - 1)

    b_line_boxes: list[list[tuple[int, int, int, int]]] = []
    b_block_heights: list[int] = []
    for blines in wrapped_bullets:
        lboxes = [dd.textbbox((0, 0), ln, font=bullet_font) for ln in blines]
        b_line_boxes.append(lboxes)
        lh = sum(b[3] - b[1] for b in lboxes) + 6 * max(0, len(blines) - 1)
        b_block_heights.append(max(38, lh))

    card_h = min(
        max_h,
        26 + pill_h + 18 + title_block_h + 16 + 18 + sum(b_block_heights) + 16 * max(0, len(wrapped_bullets) - 1) + 28,
    )

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle(
        (2, 2, card_w - 3, card_h - 3),
        radius=34,
        fill=(12, 16, 48, 240),
        outline=(255, 212, 71, 255),
        width=4,
    )

    # Top header row: [floppy + SAVE THIS] and TINY GENIUS tag
    px0, py0 = pad_x, 26
    cd.rounded_rectangle((px0, py0, px0 + pill_w, py0 + pill_h), radius=pill_h // 2, fill=(255, 212, 71, 255))
    _draw_floppy_icon_pillow(cd, px0 + 18, py0 + (pill_h - icon_sz) // 2, size=icon_sz)
    cd.text(
        (px0 + 18 + icon_sz + 10 - pb[0], py0 + (pill_h - (pb[3] - pb[1])) // 2 - pb[1]),
        pill_txt,
        font=pill_font,
        fill=(11, 15, 42, 255),
    )

    brand_txt = "TINY GENIUS"
    bb = dd.textbbox((0, 0), brand_txt, font=brand_font)
    cd.text(
        (card_w - pad_x - (bb[2] - bb[0]) - bb[0], py0 + (pill_h - (bb[3] - bb[1])) // 2 - bb[1]),
        brand_txt,
        font=brand_font,
        fill=(147, 197, 253, 245),
    )

    y_cur = py0 + pill_h + 18
    for ln, tb, th in zip(title_lines, t_boxes, t_heights):
        cd.text((pad_x - tb[0], y_cur - tb[1]), ln, font=title_font, fill=(255, 255, 255, 255))
        y_cur += th + 8

    y_cur += 10
    cd.line((pad_x, y_cur, card_w - pad_x, y_cur), fill=(255, 212, 71, 100), width=2)
    y_cur += 18

    for idx, (blines, lboxes, bh) in enumerate(zip(wrapped_bullets, b_line_boxes, b_block_heights), start=1):
        cx, cy = pad_x, y_cur
        cd.ellipse((cx, cy, cx + 36, cy + 36), fill=(255, 212, 71, 255))
        num_str = str(idx)
        nb = dd.textbbox((0, 0), num_str, font=num_font)
        cd.text(
            (cx + (36 - (nb[2] - nb[0])) // 2 - nb[0], cy + (36 - (nb[3] - nb[1])) // 2 - nb[1]),
            num_str,
            font=num_font,
            fill=(11, 15, 42, 255),
        )
        by = y_cur + 2
        for ln, lb in zip(blines, lboxes):
            cd.text((pad_x + 52 - lb[0], by - lb[1]), ln, font=bullet_font, fill=(238, 244, 255, 255))
            by += (lb[3] - lb[1]) + 6
        y_cur += bh + 16

    return np.array(card, dtype=np.uint8)


def overlay_rgba_card(
    frame_bgr: np.ndarray,
    card_rgba: np.ndarray | None,
    x: int,
    y: int,
    opacity: float = 1.0,
) -> None:
    """Alpha-composite an RGBA card onto `frame_bgr` at `(x, y)` with `opacity` in `[0, 1]`."""
    if card_rgba is None or opacity <= 0.0:
        return
    op = min(1.0, float(opacity))
    ch, cw = card_rgba.shape[:2]
    x0 = max(0, int(x))
    y0 = max(0, int(y))
    x1 = min(OUT_W, int(x) + cw)
    y1 = min(OUT_H, int(y) + ch)
    if x1 <= x0 or y1 <= y0:
        return
    cx0 = x0 - int(x)
    cy0 = y0 - int(y)
    patch = card_rgba[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
    if patch.size == 0:
        return
    alpha = (patch[:, :, 3:4].astype(np.float32) / 255.0) * op
    patch_bgr = patch[:, :, [2, 1, 0]].astype(np.float32)
    roi = frame_bgr[y0:y1, x0:x1].astype(np.float32)
    blended = roi * (1.0 - alpha) + patch_bgr * alpha
    frame_bgr[y0:y1, x0:x1] = blended.astype(np.uint8)


from core.shared.video_effects import apply_opening_hook_burst, draw_living_motion_overlays  # noqa: F401, E402


class SparkleField:
    """Gentle floating golden/starlight particles for living storybook feel."""

    def __init__(self, count: int = 24, seed: int = 77) -> None:
        rng = np.random.default_rng(seed)
        self.x = rng.uniform(60, OUT_W - 60, count)
        self.y0 = rng.uniform(120, 1400, count)
        self.speed_y = rng.uniform(18, 42, count)
        self.phase = rng.uniform(0, 2 * math.pi, count)
        self.radius = rng.integers(3, 7, count)
        self.colors_bgr = [
            (176, 243, 255),  # warm cream gold
            (102, 209, 255),  # bright saffron gold
            (230, 216, 173),  # starlight blue
        ]

    def draw(self, frame_bgr: np.ndarray, t: float) -> None:
        h, w = frame_bgr.shape[:2]
        for i in range(len(self.x)):
            twinkle = 0.5 + 0.5 * math.sin(t * 3.2 + self.phase[i])
            if twinkle < 0.25:
                continue
            yy = int((self.y0[i] - self.speed_y[i] * t) % 1360 + 80)
            xx = int(self.x[i] + 16.0 * math.sin(t * 1.4 + self.phase[i]))
            r = int(self.radius[i])
            y0, y1 = max(0, yy - r - 1), min(h, yy + r + 2)
            x0, x1 = max(0, xx - r - 1), min(w, xx + r + 2)
            if y1 <= y0 or x1 <= x0:
                continue
            roi = frame_bgr[y0:y1, x0:x1]
            patch = roi.copy()
            col = self.colors_bgr[i % len(self.colors_bgr)]
            cv2.circle(patch, (xx - x0, yy - y0), r, col, -1, lineType=cv2.LINE_AA)
            alpha = 0.42 * twinkle
            cv2.addWeighted(patch, alpha, roi, 1.0 - alpha, 0, dst=roi)
