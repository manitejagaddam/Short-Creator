"""Render demo_short.mp4 (1080x1920, 30fps) with Ken Burns motion, sparkles, transitions & subtitles."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
AUDIO_DIR = BASE_DIR / "assets" / "audio"
SCENES_DIR = BASE_DIR / "assets" / "scenes"
WATERMARK_PATH = ROOT_DIR / "assets" / "brand" / "tiny_genius_watermark.png"
OUTPUT_MP4 = ROOT_DIR / "demo_short.mp4"

OUT_W = 1080
OUT_H = 1920
FPS = 30
TRANSITION_SEC = 0.35

def _resolve_font_path() -> Path | None:
    candidates = [
        Path(r"C:\Windows\Fonts\comicbd.ttf"),
        Path(r"C:\Windows\Fonts\trebucbd.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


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


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def sample_ken_burns(img_bgr: np.ndarray, scene_id: int, progress: float) -> np.ndarray:
    """Crop & resize 1296x2304 scene image smoothly to 1080x1920 via subpixel warpAffine."""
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
    return cv2.warpAffine(img_bgr, mat, (OUT_W, OUT_H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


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


def render_subtitle_rgba(text: str, highlights: list[str]) -> np.ndarray:
    """Pre-render crisp viral Shorts pop-up captions (no heavy box covering art)."""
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


def overlay_mascot(
    frame_bgr: np.ndarray,
    mascot_bgra: np.ndarray | None,
    t: float,
    x: int = 670,
    y_base: int = 1370,
    size: int = 340,
) -> None:
    """Overlay animated Tiny Genius lady mascot cleanly in lower-right (explainer series ONLY)."""
    if mascot_bgra is None:
        return
    mh, mw = mascot_bgra.shape[:2]
    if mw <= 0 or mh <= 0:
        return
    if mw != size or mh != size:
        scale = min(size / mw, size / mh)
        tw = max(2, int(round(mw * scale)))
        th = max(2, int(round(mh * scale)))
        resized = cv2.resize(mascot_bgra, (tw, th), interpolation=cv2.INTER_AREA)
    else:
        resized = mascot_bgra
        tw, th = mw, mh

    bob_y = int(round(math.sin(t * 4.2) * 8.0))
    # Align horizontally centered inside the `size` box and bottom-aligned cleanly
    x0 = max(0, x + (size - tw) // 2)
    y0 = max(0, y_base + (size - th) + bob_y)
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


def render_video() -> None:
    timeline = json.loads((AUDIO_DIR / "timeline.json").read_text(encoding="utf-8"))
    total_dur = float(timeline["total_duration"])
    total_frames = int(round(total_dur * FPS))
    scenes = timeline["scenes"]

    # Load all scene images
    scene_imgs: dict[int, np.ndarray] = {}
    for sc in scenes:
        img_path = SCENES_DIR / f"scene_{sc['id']}.png"
        img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
        if img is None:
            raise FileNotFoundError(f"Missing scene image: {img_path}")
        scene_imgs[sc["id"]] = img

    # Pre-render subtitle cards
    sub_cards: list[tuple[float, float, np.ndarray]] = []
    for sc in scenes:
        for sub in sc["subtitles"]:
            card = render_subtitle_rgba(sub["text"], sub["highlights"])
            sub_cards.append((float(sub["start"]), float(sub["end"]), card))

    sparkles = SparkleField()
    watermark = load_watermark()
    audio_wav = AUDIO_DIR / "full_audio.wav"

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
        f"{OUT_W}x{OUT_H}",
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
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-shortest",
        "-movflags",
        "+faststart",
        str(OUTPUT_MP4),
    ]

    ffmpeg_log = BASE_DIR / "assets" / "ffmpeg.log"
    with open(ffmpeg_log, "w", encoding="utf-8") as log_f:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
        assert proc.stdin is not None

        for f_idx in range(total_frames):
            t = f_idx / FPS

            # Find current scene
            cur_idx = len(scenes) - 1
            for idx, sc in enumerate(scenes):
                if t < sc["end"]:
                    cur_idx = idx
                    break
            sc = scenes[cur_idx]
            sc_prog = (t - sc["start"]) / max(0.001, sc["duration"])
            frame = sample_ken_burns(scene_imgs[sc["id"]], sc["id"], sc_prog)

            # Cross-dissolve with next scene during final TRANSITION_SEC of current scene
            if cur_idx < len(scenes) - 1:
                time_to_end = sc["end"] - t
                if 0.0 <= time_to_end < TRANSITION_SEC:
                    nxt = scenes[cur_idx + 1]
                    nxt_prog = (t - nxt["start"]) / max(0.001, nxt["duration"])
                    nxt_frame = sample_ken_burns(scene_imgs[nxt["id"]], nxt["id"], max(0.0, nxt_prog))
                    alpha = 1.0 - (time_to_end / TRANSITION_SEC)
                    frame = cv2.addWeighted(nxt_frame, alpha, frame, 1.0 - alpha, 0)

            sparkles.draw(frame, t)
            overlay_watermark(frame, watermark)

            # Overlay active subtitle
            for s_start, s_end, card in sub_cards:
                if s_start <= t <= s_end:
                    overlay_subtitle(frame, card, t - s_start)
                    break

            proc.stdin.write(frame.tobytes())

        proc.stdin.close()
        ret = proc.wait()

    if ret != 0:
        stderr_out = ffmpeg_log.read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"FFmpeg failed with exit code {ret}:\n{stderr_out}")

    print(f"Rendered {OUTPUT_MP4} ({total_frames} frames, {total_dur:.2f}s)")


if __name__ == "__main__":
    render_video()
