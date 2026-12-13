"""Fetch & generate kid-safe, topic-specific visuals per scene ($0).

Sources:
  1. Cloudflare Workers AI (`@cf/black-forest-labs/flux-1-schnell`) - cohesive 2D storybook scenes
  2. Google Gemini Image API (`gemini-2.5-flash-image` -> `gemini-3.1-flash-lite-image`)
  3. NASA Image & Video Library (`images-api.nasa.gov`, no key) - Space episodes
  4. Optional Pexels API (`PEXELS_API_KEY`) - curated portrait photography
"""

from __future__ import annotations

import base64
import os
import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests

from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, call_cloudflare_flux_image

WIDTH = 1296
HEIGHT = 2304
USER_AGENT = "TinyGeniusShorts/2.0 (https://github.com/manitejagaddam/tiny-genius-shorts)"

SERIES_ACCENTS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "devotional": ((24, 14, 52), (56, 200, 255)),
    "indian": ((42, 18, 28), (28, 175, 255)),
    "space": ((36, 12, 8), (240, 201, 76)),
    "animal": ((38, 52, 14), (102, 209, 255)),
    "invention": ((56, 36, 20), (58, 202, 255)),
    "science": ((68, 10, 34), (168, 241, 123)),
    "math": ((46, 22, 14), (72, 214, 255)),
    "wonder": ((26, 26, 70), (102, 209, 255)),
}


def _series_bgr(series: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    low = series.lower()
    for key, pair in SERIES_ACCENTS.items():
        if key in low:
            return pair
    return ((45, 20, 18), (102, 209, 255))


def series_style_lock(ep: dict[str, Any]) -> str:
    """Return a consistent expressive visual art-style lock so every scene in an episode pops."""
    ser = str(ep.get("series", "")).lower()
    key = str(ep.get("series_key", "")).lower()
    if "devotional" in ser or "devotional" in key or "god" in ser or "devi" in ser:
        return (
            "Reverent vibrant Indian devotional 2D storybook painting style, warm golden divine aura, "
            "expressive cinematic emotion, lotus and temple atmosphere, crisp bold ink outlines, no text, no watermark"
        )
    if "math" in ser or "math" in key:
        return (
            "Expressive viral 2D cartoon educational comic frame, bold dark ink outlines, cute personified number "
            "or geometry characters with big expressive eyes and reactions, comic speed lines, crisp colors, no garbled text"
        )
    if "space" in ser or "space" in key:
        return (
            "Expressive 2D cartoon cosmos storybook frame, deep starry indigo sky, glowing planets with charismatic faces "
            "or dynamic spacecraft action, bold comic outlines, dramatic scale lighting, no text, no watermark"
        )
    if "science" in ser or "science" in key:
        return (
            "Viral 2D animated science comic frame, bold ink outlines, expressive cartoon characters or personified objects "
            "having funny shocked reactions, dramatic action speed lines, vivid colors, zero baked-in text"
        )
    if "animal" in ser or "animal" in key:
        return (
            "Expressive 2D animated wildlife cartoon story frame, bold dark outlines, hilarious/curious animal facial "
            "expressions and big eyes in sunlit habitat, dynamic comic action, crisp focal subject, no text"
        )
    if "invention" in ser or "invention" in key:
        return (
            "Expressive 2D painted historical comic storybook frame, bold outlines, vivid character emotion and eureka spark, "
            "warm glowing workshop atmosphere, dynamic close-up framing, no text"
        )
    return (
        "Rich 2D cartoon storybook animated short film frame, bold ink outlines, expressive character faces and emotion, "
        "dramatic action framing, crisp focal subject in center, no text, no watermark"
    )


def _download_bytes(url: str, timeout: int = 20) -> bytes | None:
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        if resp.ok and len(resp.content) > 8000:
            return resp.content
    except Exception:
        return None
    return None


def _search_pexels(query: str, count: int = 4) -> list[str]:
    key = os.getenv("PEXELS_API_KEY", "").strip()
    if not key:
        return []
    try:
        resp = requests.get(
            "https://api.pexels.com/v1/search",
            params={"query": query, "per_page": count, "orientation": "portrait"},
            headers={"Authorization": key, "User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        photos = resp.json().get("photos", [])
        return [p["src"]["large2x"] for p in photos if p.get("src", {}).get("large2x")]
    except Exception:
        return []


def _search_nasa(query: str, count: int = 5) -> list[str]:
    try:
        resp = requests.get(
            "https://images-api.nasa.gov/search",
            params={"q": query, "media_type": "image"},
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        items = resp.json().get("collection", {}).get("items", [])
        urls: list[str] = []
        for it in items[: count * 2]:
            links = it.get("links") or []
            if links and links[0].get("href"):
                urls.append(links[0]["href"])
            if len(urls) >= count:
                break
        return urls
    except Exception:
        return []


def compose_vertical_photo_frame(
    raw_bytes: bytes,
    dst_png: Path,
    series: str,
    full_bleed: bool = False,
) -> bool:
    """Compose fetched/AI scene artwork cleanly to 1296x2304 with subtle readability scrim."""
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return False

    ih, iw = img.shape[:2]
    dark_bg, _accent = _series_bgr(series)
    aspect = iw / max(1, ih)

    if aspect <= 0.85:
        # Vertical art (FLUX 768x1344, Pexels portrait...): keep NATIVE resolution, only crop to 9:16 and bake the
        # caption scrim. The single resample to 1080x1920 happens later inside the Ken Burns warp, so the image is
        # no longer upscaled to 1296x2304 and then downscaled again.
        target_ratio = WIDTH / HEIGHT
        if aspect > target_ratio:
            cw = max(2, int(round(ih * target_ratio)))
            x0 = (iw - cw) // 2
            canvas = img[:, x0 : x0 + cw].copy()
        else:
            ch = max(2, int(round(iw / target_ratio)))
            y0 = (ih - ch) // 2
            canvas = img[y0 : y0 + ch, :].copy()
        scrim_h = int(round(canvas.shape[0] * 840 / HEIGHT))
        alpha = np.linspace(0.0, 0.80, scrim_h, dtype=np.float32)[:, None, None]
        canvas[-scrim_h:] = (canvas[-scrim_h:].astype(np.float32) * (1.0 - alpha)).astype(np.uint8)
        dst_png.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(dst_png), canvas)
        return True

    # Square / landscape sources: blurred ambient 1296x2304 backdrop (+ sharp feathered panel when full-bleed).
    bg_scale = max(WIDTH / iw, HEIGHT / ih)
    bw, bh = int(round(iw * bg_scale)), int(round(ih * bg_scale))
    bg = cv2.resize(img, (bw, bh), interpolation=cv2.INTER_LANCZOS4 if full_bleed else cv2.INTER_LINEAR)
    x0, y0 = (bw - WIDTH) // 2, (bh - HEIGHT) // 2
    bg = bg[y0 : y0 + HEIGHT, x0 : x0 + WIDTH].copy()

    if full_bleed:
        # Full-bleed square AI artwork with blurred vertical ambient top/bottom blend
        blur_bg = cv2.GaussianBlur(bg, (75, 75), 0)
        tint = np.full_like(blur_bg, dark_bg)
        canvas = cv2.addWeighted(blur_bg, 0.55, tint, 0.45, 0)
        # Fit sharp square/near-square artwork smoothly across middle-upper band (no harsh box border)
        target_h = int(HEIGHT * 0.62)
        fit_scale = max(WIDTH / iw, target_h / ih)
        fw, fh = int(round(iw * fit_scale)), int(round(ih * fit_scale))
        fg = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
        cx0 = max(0, (fw - WIDTH) // 2)
        cy0 = max(0, (fh - target_h) // 2)
        panel = fg[cy0 : cy0 + target_h, cx0 : cx0 + WIDTH]
        top_y = int(HEIGHT * 0.14)
        # Soft feather top & bottom edges of panel into blurred ambient backdrop (BeMyWay style)
        mask = np.ones((target_h, 1, 1), dtype=np.float32)
        feather = 95
        ramp = np.linspace(0.0, 1.0, feather, dtype=np.float32)[:, None, None]
        mask[:feather] = ramp
        mask[-feather:] = ramp[::-1]
        roi = canvas[top_y : top_y + target_h, :WIDTH].astype(np.float32)
        blended = roi * (1.0 - mask) + panel.astype(np.float32) * mask
        canvas[top_y : top_y + target_h, :WIDTH] = blended.astype(np.uint8)
    else:
        blur_bg = cv2.GaussianBlur(bg, (65, 65), 0)
        bg_tint = np.full_like(blur_bg, dark_bg)
        canvas = cv2.addWeighted(blur_bg, 0.45, bg_tint, 0.55, 0)
        box_w = WIDTH - 80
        box_h = 1280
        fit = min(box_w / iw, box_h / ih)
        fw, fh = int(round(iw * fit)), int(round(ih * fit))
        panel = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
        px = (WIDTH - fw) // 2
        py = 250 + (box_h - fh) // 2
        canvas[py : py + fh, px : px + fw] = panel

    scrim_h = 840
    alpha = np.linspace(0.0, 0.80, scrim_h, dtype=np.float32)[:, None, None]
    canvas[-scrim_h:] = (canvas[-scrim_h:].astype(np.float32) * (1.0 - alpha)).astype(np.uint8)

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dst_png), canvas)
    return True


def generate_cloudflare_scene_image(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
    ref_image_path: Path | None = None,
) -> bool:
    """Generate cohesive 9:16 2D storybook artwork via Cloudflare Workers AI (FLUX.2 Klein -> FLUX.1 fallback)."""
    acc_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc_id or not token:
        return False
    model = os.getenv("CLOUDFLARE_IMAGE_MODEL", "").strip() or DEFAULT_FLUX2_MODEL

    style = series_style_lock(ep)
    scene_visual = str(scene.get("visual_prompt") or scene.get("image_query") or ep.get("visual_idea") or ep.get("title") or "").strip()
    prompt = f"{scene_visual}. Scene focus: {scene.get('title', '')}. Style: {style}"[:950]

    raw_bytes = call_cloudflare_flux_image(
        account_id=acc_id,
        api_token=token,
        prompt=prompt,
        model=model,
        width=768,
        height=1344,
        steps=4,
        ref_image_path=ref_image_path,
        timeout=60,
        max_retries=2,
    )
    if raw_bytes and compose_vertical_photo_frame(raw_bytes, dst_png, str(ep.get("series", "")), full_bleed=True):
        return True
    return False


def generate_gemini_scene_image(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
) -> bool:
    """Fallback AI scene image generation via Google Gemini Image API."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return False
    env_model = os.getenv("GEMINI_IMAGE_MODEL", "").strip()
    candidates = [env_model] if env_model else ["gemini-2.5-flash-image", "gemini-3.1-flash-lite-image"]

    style = series_style_lock(ep)
    scene_visual = str(scene.get("visual_prompt") or scene.get("image_query") or ep.get("visual_idea") or ep.get("title") or "").strip()
    prompt = f"Generate a 9:16 vertical 2D children's storybook illustration: {scene_visual}. Scene focus: {scene.get('title', '')}. Style: {style}"[:950]

    for model in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        for attempt in range(3):
            try:
                resp = requests.post(
                    url,
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                    json=payload,
                    timeout=45,
                )
            except Exception:
                break
            if resp.status_code in (429, 500, 502, 503, 504):
                # Free-tier image quota: honour Retry-After, else exponential backoff (4s, 8s); then next model.
                if attempt == 2:
                    break
                try:
                    wait = float(resp.headers.get("Retry-After") or 0)
                except (TypeError, ValueError):
                    wait = 0.0
                time.sleep(min(30.0, wait if wait > 0 else 4.0 * (2**attempt)))
                continue
            if not resp.ok:
                break
            try:
                for cand in resp.json().get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            raw_bytes = base64.b64decode(inline["data"])
                            if compose_vertical_photo_frame(raw_bytes, dst_png, str(ep.get("series", "")), full_bleed=True):
                                return True
            except Exception:
                pass
            break
    return False


def has_scene_visual_detail(path: Path) -> bool:
    """Verify rendered scene PNG contains real illustration/photo detail, not a blank gradient."""
    if not path.is_file() or path.stat().st_size < 16_000:
        return False
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return False
    roi = img[180 : min(img.shape[0], 1600), 40 : max(41, img.shape[1] - 40)]
    if roi.size == 0:
        return False
    gray = roi.astype(np.int16)
    dx = np.abs(gray[:, 1:] - gray[:, :-1])
    dy = np.abs(gray[1:, :] - gray[:-1, :])
    edge_ratio = float((dx[:-1, :] >= 18).mean() + (dy[:, :-1] >= 18).mean()) * 0.5
    return edge_ratio >= 0.012


def fetch_scene_media(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
    used_urls: set[str],
) -> str | None:
    """Fetch a unique kid-safe photo for `scene` from NASA (Space) or optional Pexels."""
    series = str(ep.get("series", ""))
    query = str(scene.get("image_query") or ep.get("title") or "").strip()
    is_space = any(k in series.lower() for k in ("space", "cosmic", "moon", "planet", "star"))
    fallback_queries = [
        query,
        " ".join(re.findall(r"[A-Za-z0-9]+", str(ep.get("title", "")))[:4]),
    ]

    for q in [x for x in fallback_queries if x]:
        candidates: list[tuple[str, str]] = []
        if is_space:
            for u in _search_nasa(q, count=5):
                candidates.append(("nasa", u))
        for u in _search_pexels(q, count=4):
            candidates.append(("pexels", u))

        for source_name, url in candidates:
            if url in used_urls:
                continue
            raw = _download_bytes(url)
            if not raw:
                continue
            if compose_vertical_photo_frame(raw, dst_png, series, full_bleed=False):
                used_urls.add(url)
                return source_name

    return None


def _is_clean_nasa_video_item(item: dict[str, Any]) -> tuple[bool, int]:
    """Score NASA video hits cleanly, rejecting talking-head/interview/briefing clips."""
    data = (item.get("data") or [{}])[0]
    title = str(data.get("title") or "").lower()
    desc = str(data.get("description") or "").lower()
    blob = f"{title} {desc}"
    bad_terms = (
        "interview", "briefing", "press conference", "q&a", "telecon", "panel",
        "podcast", "webinar", "nasa live", "panelists", "remarks", "speech",
        "highlights reel", "nasa this week", "town hall", "captioned", "audio described",
    )
    if any(b in blob for b in bad_terms):
        return False, -100
    score = 0
    good_terms = (
        "visualization", "animation", "simulation", "artist", "model",
        "black hole", "nebula", "galaxy", "hubble", "webb", "jupiter",
        "saturn", "mars", "solar", "sun", "orbit", "supernova", "planet", "cosmos", "stars", "rocket", "launch",
    )
    for g in good_terms:
        if g in blob:
            score += 2
    return True, score


def _frame_has_baked_caption(frame_bgr: np.ndarray) -> bool:
    """Detect large high-contrast white text rows (e.g. NASA documentary lower-third/subtitles)."""
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    # Check upper/mid/lower caption bands across horizontal strips
    bright = (gray >= 225).astype(np.uint8)
    edges = np.abs(gray[:, 1:].astype(np.int16) - gray[:, :-1].astype(np.int16)) >= 45
    row_white = bright[:, int(w * 0.08) : int(w * 0.92)].mean(axis=1)
    row_edge = edges[:, int(w * 0.08) : int(w * 0.92)].mean(axis=1)
    text_rows = int(np.sum((row_white > 0.04) & (row_white < 0.45) & (row_edge > 0.03)))
    return text_rows > int(h * 0.045)


def fetch_nasa_video_broll(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_mp4: Path,
    used_urls: set[str] | None = None,
) -> bool:
    """Fetch a muted 6s 1080x1920 public-domain NASA MP4 B-roll clip for Space episodes ($0, no key)."""
    series_blob = f"{ep.get('series', '')} {ep.get('series_key', '')}".lower()
    if not any(k in series_blob for k in ("space", "cosmos", "planet", "star")):
        return False

    import subprocess

    seen = used_urls if used_urls is not None else set()
    raw_queries = [
        str(scene.get("image_query") or "").strip(),
        " ".join(re.findall(r"[A-Za-z0-9]+", str(ep.get("title", "")))[:3]),
        "deep space nebula cosmos",
    ]
    queries = [q for q in raw_queries if q]
    candidates: list[tuple[int, str]] = []

    for q in queries:
        try:
            resp = requests.get(
                "https://images-api.nasa.gov/search",
                params={"q": q, "media_type": "video"},
                headers={"User-Agent": USER_AGENT},
                timeout=15,
            )
            if not resp.ok:
                continue
            items = resp.json().get("collection", {}).get("items", []) or []
            scored: list[tuple[int, dict[str, Any]]] = []
            for it in items[:20]:
                ok, sc_val = _is_clean_nasa_video_item(it)
                if ok and it.get("href"):
                    scored.append((sc_val, it))
            scored.sort(key=lambda x: x[0], reverse=True)
            for sc_val, it in scored[:4]:
                href = str(it.get("href") or "")
                if not href or href in seen:
                    continue
                assets_resp = requests.get(href, headers={"User-Agent": USER_AGENT}, timeout=12)
                if not assets_resp.ok:
                    continue
                assets = assets_resp.json()
                if not isinstance(assets, list):
                    continue
                mp4_urls = [str(u) for u in assets if isinstance(u, str) and u.lower().endswith(".mp4")]
                picked_url = (
                    next((u for u in mp4_urls if "~medium.mp4" in u.lower()), None)
                    or next((u for u in mp4_urls if "~mobile.mp4" in u.lower()), None)
                    or next((u for u in mp4_urls if "~small.mp4" in u.lower()), None)
                    or (mp4_urls[0] if mp4_urls else None)
                )
                if picked_url and picked_url not in seen:
                    candidates.append((sc_val, picked_url))
            if candidates:
                break
        except Exception:
            continue

    candidates.sort(key=lambda x: x[0], reverse=True)
    dst_mp4.parent.mkdir(parents=True, exist_ok=True)
    for _, mp4_url in candidates[:6]:
        https_url = mp4_url.replace("http://", "https://", 1) if mp4_url.startswith("http://") else mp4_url
        for ss in ("12", "4"):
            try:
                tmp_out = dst_mp4.with_suffix(".tmp.mp4")
                cmd = [
                    "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-ss", ss, "-t", "6", "-i", https_url,
                    "-an",
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,eq=contrast=1.06:saturation=1.10",
                    "-r", "18", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                    str(tmp_out),
                ]
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if res.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 40_000:
                    cap = cv2.VideoCapture(str(tmp_out))
                    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                    ok_first, frame0 = cap.read()
                    ok_mid = False
                    frame_mid = None
                    if total_f >= 24:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, total_f // 2)
                        ok_mid, frame_mid = cap.read()
                    cap.release()
                    clean_visual = (
                        total_f >= 18
                        and ok_first
                        and frame0 is not None
                        and float(cv2.cvtColor(frame0, cv2.COLOR_BGR2GRAY).mean()) > 8.0
                        and not _frame_has_baked_caption(frame0)
                        and not (ok_mid and frame_mid is not None and _frame_has_baked_caption(frame_mid))
                    )
                    if clean_visual:
                        tmp_out.replace(dst_mp4)
                        seen.add(mp4_url)
                        return True
                tmp_out.unlink(missing_ok=True)
            except Exception:
                dst_mp4.with_suffix(".tmp.mp4").unlink(missing_ok=True)
                continue
    return False
