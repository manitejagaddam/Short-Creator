"""Fetch strictly kid-safe, topic-specific media per scene ($0).

Allowed safe sources ONLY (no unfiltered web/Wikimedia scraping):
  1. Optional free Pexels API (`PEXELS_API_KEY`) — curated high-res portrait stock photos
  2. NASA Image & Video Library (`images-api.nasa.gov`, no key) — strictly for Space episodes
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests

WIDTH = 1296
HEIGHT = 2304
USER_AGENT = "TinyGeniusShorts/1.0 (https://github.com/manitejagaddam/tiny-genius-shorts)"

SERIES_ACCENTS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "indian": ((42, 18, 28), (28, 175, 255)),
    "space": ((36, 12, 8), (240, 201, 76)),
    "animal": ((38, 52, 14), (102, 209, 255)),
    "invention": ((56, 36, 20), (58, 202, 255)),
    "science": ((68, 10, 34), (168, 241, 123)),
    "wonder": ((26, 26, 70), (102, 209, 255)),
}


def _series_bgr(series: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    low = series.lower()
    for key, pair in SERIES_ACCENTS.items():
        if key in low:
            return pair
    return ((45, 20, 18), (102, 209, 255))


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


def compose_vertical_photo_frame(raw_bytes: bytes, dst_png: Path, series: str) -> bool:
    """Compose a fetched safe photo into a crisp 1296x2304 frame with bottom subtitle scrim."""
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return False

    ih, iw = img.shape[:2]
    dark_bg, accent = _series_bgr(series)

    bg_scale = max(WIDTH / iw, HEIGHT / ih)
    bw, bh = int(round(iw * bg_scale)), int(round(ih * bg_scale))
    bg = cv2.resize(img, (bw, bh), interpolation=cv2.INTER_LINEAR)
    x0, y0 = (bw - WIDTH) // 2, (bh - HEIGHT) // 2
    bg = bg[y0 : y0 + HEIGHT, x0 : x0 + WIDTH].copy()
    bg = cv2.GaussianBlur(bg, (65, 65), 0)
    bg_tint = np.full_like(bg, dark_bg)
    canvas = cv2.addWeighted(bg, 0.45, bg_tint, 0.55, 0)

    aspect = iw / max(1, ih)
    if aspect <= 0.85:
        fg_scale = max(WIDTH / iw, int(HEIGHT * 0.84) / ih)
        fw, fh = int(round(iw * fg_scale)), int(round(ih * fg_scale))
        fg = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
        fx0 = max(0, (fw - WIDTH) // 2)
        crop_h = min(fh, int(HEIGHT * 0.84))
        canvas[:crop_h, :WIDTH] = fg[:crop_h, fx0 : fx0 + WIDTH]
    else:
        box_w = WIDTH - 108
        box_h = 1220
        fit = min(box_w / iw, box_h / ih)
        if aspect <= 1.5:
            fit = max(box_w / iw, box_h / ih)
            fw, fh = int(round(iw * fit)), int(round(ih * fit))
            fg = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
            cx0, cy0 = (fw - box_w) // 2, (fh - box_h) // 2
            panel = fg[cy0 : cy0 + box_h, cx0 : cx0 + box_w]
            px, py = 54, 240
            pw, ph = box_w, box_h
        else:
            fw, fh = int(round(iw * fit)), int(round(ih * fit))
            panel = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
            px = (WIDTH - fw) // 2
            py = 260 + (box_h - fh) // 2
            pw, ph = fw, fh

        cv2.rectangle(canvas, (px - 6, py - 6), (px + pw + 6, py + ph + 6), accent, 6, lineType=cv2.LINE_AA)
        canvas[py : py + ph, px : px + pw] = panel

    scrim_h = 720
    alpha = np.linspace(0.0, 0.86, scrim_h, dtype=np.float32)[:, None, None]
    canvas[-scrim_h:] = (canvas[-scrim_h:].astype(np.float32) * (1.0 - alpha)).astype(np.uint8)

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dst_png), canvas)
    return True


def fetch_scene_media(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
    used_urls: set[str],
) -> str | None:
    """Fetch a unique kid-safe photo for `scene` from Pexels or NASA (Space only)."""
    series = str(ep.get("series", ""))
    query = str(scene.get("image_query") or ep.get("title") or "").strip()
    is_space = any(k in series.lower() for k in ("space", "cosmic", "moon", "planet", "star"))
    fallback_queries = [
        query,
        " ".join(re.findall(r"[A-Za-z0-9]+", str(ep.get("title", "")))[:4]),
    ]

    for q in [x for x in fallback_queries if x]:
        candidates: list[tuple[str, str]] = []
        for u in _search_pexels(q, count=4):
            candidates.append(("pexels", u))
        if is_space:
            for u in _search_nasa(q, count=5):
                candidates.append(("nasa", u))

        for source_name, url in candidates:
            if url in used_urls:
                continue
            raw = _download_bytes(url)
            if not raw:
                continue
            if compose_vertical_photo_frame(raw, dst_png, series):
                used_urls.add(url)
                return source_name

    return None
