"""Fetch & generate kid-safe, topic-specific visuals per scene ($0).

Sources:
  1. Cloudflare Workers AI (`@cf/black-forest-labs/flux-2-klein-4b` -> `flux-1-schnell`) - cohesive 2D storybook scenes
  2. Google Gemini Image API (`gemini-2.5-flash-image` -> `gemini-3.1-flash-lite-image`)
  3. NASA Image & Video Library (`images-api.nasa.gov`, no key, Public Domain) - Space/Rocket episodes
  4. Wikimedia Commons (`commons.wikimedia.org/w/api.php`, no key, Public Domain / CC0 / CC BY / CC BY-SA)
  5. Optional Pexels API (`PEXELS_API_KEY`) - curated portrait video B-roll & photography
  6. Optional Pixabay API (`PIXABAY_API_KEY`) - safesearch portrait photos & illustrations
"""

from __future__ import annotations

import base64
import html
import ipaddress
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import cv2
import numpy as np
import requests
from core.shared import ai_quota

from core.config import parse_dotenv
from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, call_cloudflare_flux_image
from core.shared.cloudflare_ledger import CloudflareNeuronLedger

_KID_UNSAFE_RE = re.compile(
    r"\b(hatya|maranam|champadam|raktham|yuddham|baambu|tupaaki|nasha|madhyam|"
    r"beedi|cigarette|balatkaram|violence|murder|kill|killed|death|dead|terror|"
    r"weapon|gun|blood|sex|drug|drugs|suicide|abuse|bomb|porn|nude|alcohol|bikini|lingerie)\b",
    re.IGNORECASE,
)


def _is_kid_safe_media_text(text: str) -> bool:
    blob = str(text or "")
    if _KID_UNSAFE_RE.search(blob):
        return False
    try:
        from core.trends import _UNSAFE_OR_NOISE_RE  # type: ignore

        return not _UNSAFE_OR_NOISE_RE.search(blob)
    except Exception:
        return True


def _get_gemini_image_ledger() -> CloudflareNeuronLedger:
    raw_limit = _get_setting("GEMINI_IMAGE_DAILY_LIMIT") or "100"
    try:
        daily_limit = max(1, int(raw_limit))
    except ValueError:
        daily_limit = 100
    return CloudflareNeuronLedger(
        Path(__file__).resolve().parent / "data" / "gemini_image_ledger.json",
        daily_limit=daily_limit,
        neurons_per_image=1,
    )


def _is_safe_remote_media_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        pass
    return True

WIDTH = 1296
HEIGHT = 2304
USER_AGENT = "TinyGeniusShorts/2.0 (https://github.com/manitejagaddam/tiny-genius-shorts)"

_TG_ENV_PATH = Path(__file__).resolve().parent / ".env"
_TG_ENV_CACHE: tuple[float, dict[str, str]] | None = None


def _load_tg_env() -> dict[str, str]:
    """Load `tinygenius/.env` cleanly without mutating `os.environ` or touching `zinker/.env`."""
    global _TG_ENV_CACHE
    try:
        if not _TG_ENV_PATH.is_file():
            return {}
        mtime = _TG_ENV_PATH.stat().st_mtime
        if _TG_ENV_CACHE is not None and _TG_ENV_CACHE[0] == mtime:
            return _TG_ENV_CACHE[1]
        parsed = parse_dotenv(_TG_ENV_PATH)
        _TG_ENV_CACHE = (mtime, parsed)
        return parsed
    except Exception:
        return {}


def _get_setting(key: str, default: str = "") -> str:
    """Resolve `key` from `os.getenv` first, falling back to isolated `tinygenius/.env`."""
    norm = str(key or "").strip()
    if not norm:
        return default
    env_val = os.getenv(norm)
    if env_val is not None and env_val.strip():
        return env_val.strip()
    tg_val = _load_tg_env().get(norm)
    if tg_val is not None and str(tg_val).strip():
        return str(tg_val).strip()
    return default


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


def _search_pexels_items(query: str, count: int = 4, aspect: str = "9:16") -> list[dict[str, str]]:
    key = _get_setting("PEXELS_API_KEY")
    if not key:
        return []
    try:
        resp = requests.get(
            "https://api.pexels.com/v1/search",
            params={"query": query, "per_page": count, "orientation": "landscape" if aspect == "16:9" else "portrait"},
            headers={"Authorization": key, "User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        items: list[dict[str, str]] = []
        for p in resp.json().get("photos", []) or []:
            url = str((p.get("src") or {}).get("large2x") or "").strip()
            if not url:
                continue
            meta_blob = f"{p.get('alt', '')} {p.get('url', '')}"
            if not _is_kid_safe_media_text(meta_blob):
                continue
            photographer = str(p.get("photographer") or "Pexels").strip() or "Pexels"
            items.append(
                {
                    "url": url,
                    "source": "Pexels",
                    "credit": photographer,
                    "license": "Pexels License",
                }
            )
        return items
    except Exception:
        return []


def _search_pexels(query: str, count: int = 4) -> list[str]:
    return [it["url"] for it in _search_pexels_items(query, count=count)]


def _search_pexels_video(query: str, count: int = 4, aspect: str = "9:16") -> list[dict[str, str]]:
    """Search Pexels videos, returning `{url, source, credit, license}` items."""
    key = _get_setting("PEXELS_API_KEY")
    if not key:
        return []
    try:
        resp = requests.get(
            "https://api.pexels.com/videos/search",
            params={"query": query, "per_page": count, "orientation": "landscape" if aspect == "16:9" else "portrait"},
            headers={"Authorization": key, "User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        results: list[dict[str, str]] = []
        for vid in resp.json().get("videos", []) or []:
            vid_blob = f"{vid.get('url', '')} {' '.join(str(t) for t in (vid.get('tags') or []))}"
            if not _is_kid_safe_media_text(vid_blob):
                continue
            vfiles = [
                vf
                for vf in (vid.get("video_files") or [])
                if isinstance(vf, dict)
                and vf.get("link")
                and ("mp4" in str(vf.get("file_type") or "").lower() or str(vf.get("link") or "").lower().endswith(".mp4"))
            ]
            if not vfiles:
                continue

            def _vf_rank(vf: dict[str, Any]) -> tuple[int, int, int]:
                w = int(vf.get("width") or 0)
                h = int(vf.get("height") or 0)
                matches = int(w > h if aspect == "16:9" else h >= w)
                is_hd_sweet = int(1280 <= w <= 1920 if aspect == "16:9" else 720 <= w <= 1440)
                return (matches, is_hd_sweet, w)

            best = max(vfiles, key=_vf_rank)
            credit = str((vid.get("user") or {}).get("name") or "Pexels").strip() or "Pexels"
            results.append(
                {
                    "url": str(best["link"]).strip(),
                    "source": "Pexels",
                    "credit": credit,
                    "license": "Pexels License",
                }
            )
        return results
    except Exception:
        return []


def _search_nasa_items(query: str, count: int = 5) -> list[dict[str, str]]:
    try:
        resp = requests.get(
            "https://images-api.nasa.gov/search",
            params={"q": query, "media_type": "image"},
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        items = resp.json().get("collection", {}).get("items", []) or []
        out: list[dict[str, str]] = []
        for it in items[: count * 2]:
            links = it.get("links") or []
            if links and links[0].get("href"):
                out.append(
                    {
                        "url": str(links[0]["href"]).strip(),
                        "source": "NASA Image & Video Library",
                        "credit": "NASA",
                        "license": "Public Domain",
                    }
                )
            if len(out) >= count:
                break
        return out
    except Exception:
        return []


def _search_nasa(query: str, count: int = 5) -> list[str]:
    return [it["url"] for it in _search_nasa_items(query, count=count)]


_WIKI_ALLOWED_LIC_RE = re.compile(
    r"\b(?:public\s*domain|cc0|cc[- ]?by(?:-sa)?)\b",
    re.IGNORECASE,
)
_WIKI_DISALLOWED_LIC_RE = re.compile(
    r"\b(?:nc|nd|non[- ]?commercial|no[- ]?deriv|fair\s*use|copyrighted|all\s*rights\s*reserved)\b",
    re.IGNORECASE,
)


def _clean_html_text(raw: str, max_len: int = 80) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", str(raw or "")))
    txt = re.sub(r"\s+", " ", txt).strip(" .;-")
    if len(txt) > max_len:
        txt = txt[: max_len - 1].rsplit(" ", 1)[0].strip() + "…"
    return txt


def _search_wikimedia(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Search Wikimedia Commons for Public Domain / CC0 / CC BY / CC BY-SA images >= 700px wide (no key)."""
    if not str(query or "").strip():
        return []
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"{query.strip()} filetype:bitmap",
                "gsrnamespace": "6",
                "gsrlimit": str(max(8, max_results * 2)),
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata",
                "iiurlwidth": "1200",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        pages = ((resp.json().get("query") or {}).get("pages") or {}).values()
        out: list[dict[str, str]] = []
        for page in pages:
            ii_list = page.get("imageinfo") or []
            if not ii_list:
                continue
            ii = ii_list[0]
            mime = str(ii.get("mime") or "").lower()
            if mime not in {"image/jpeg", "image/png", "image/webp"}:
                continue
            width = int(ii.get("width") or 0)
            height = int(ii.get("height") or 0)
            if width < 700 or height < 400:
                continue
            ext = ii.get("extmetadata") or {}
            desc_text = _clean_html_text((ext.get("ImageDescription") or {}).get("value") or "", max_len=200)
            obj_name = _clean_html_text((ext.get("ObjectName") or {}).get("value") or "", max_len=120)
            cats = _clean_html_text((ext.get("Categories") or {}).get("value") or "", max_len=200)
            if not _is_kid_safe_media_text(f"{page.get('title', '')} {obj_name} {desc_text} {cats}"):
                continue
            lic = _clean_html_text((ext.get("LicenseShortName") or {}).get("value") or "", max_len=40)
            if not lic or not _WIKI_ALLOWED_LIC_RE.search(lic) or _WIKI_DISALLOWED_LIC_RE.search(lic):
                continue
            artist = _clean_html_text((ext.get("Artist") or {}).get("value") or "", max_len=64) or "Wikimedia Commons"
            url = str(ii.get("thumburl") or ii.get("url") or "").strip()
            if not url:
                continue
            out.append(
                {
                    "url": url,
                    "source": "Wikimedia Commons",
                    "credit": artist,
                    "license": lic,
                }
            )
            if len(out) >= max_results:
                break
        return out
    except Exception:
        return []


def _search_pixabay(query: str, max_results: int = 6, aspect: str = "9:16") -> list[dict[str, str]]:
    """Search Pixabay photos/illustrations (`safesearch=true`) when `PIXABAY_API_KEY` is set."""
    api_key = _get_setting("PIXABAY_API_KEY")
    if not api_key or not str(query or "").strip():
        return []
    try:
        resp = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": api_key,
                "q": query.strip(),
                "safesearch": "true",
                "orientation": "horizontal" if aspect == "16:9" else "vertical",
                "image_type": "all",
                "per_page": max(3, min(20, int(max_results))),
            },
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        if not resp.ok:
            return []
        out: list[dict[str, str]] = []
        for hit in resp.json().get("hits", []) or []:
            htype = str(hit.get("type") or "photo").lower()
            if htype not in {"photo", "illustration"}:
                continue
            if not _is_kid_safe_media_text(f"{hit.get('tags', '')} {hit.get('pageURL', '')}"):
                continue
            url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
            if not url:
                continue
            credit = str(hit.get("user") or "Pixabay").strip() or "Pixabay"
            out.append(
                {
                    "url": url,
                    "source": "Pixabay",
                    "credit": credit,
                    "license": "Pixabay License",
                }
            )
            if len(out) >= max_results:
                break
        return out
    except Exception:
        return []


def compose_landscape_photo_frame(raw: bytes, dst_png: Path) -> bool:
    """Center crop at native FLUX scale and darken the lower third for captions."""
    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return False
    h, w = image.shape[:2]
    if w < h or h < 240:
        return False
    cw, ch = min(w, h * 16 // 9), min(h, w * 9 // 16)
    x, y = (w - cw) // 2, (h - ch) // 2
    frame = cv2.resize(image[y:y+ch, x:x+cw], (1344, 756), interpolation=cv2.INTER_AREA)
    frame[-252:] = frame[-252:] * np.linspace(1, .36, 252, dtype=np.float32)[:, None, None]
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    return cv2.imwrite(str(dst_png), frame)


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
    aspect: str = "9:16",
    on_quota_exhausted=None,
) -> bool:
    """Generate cohesive 2D storybook artwork via Cloudflare Workers AI (FLUX.2 Klein -> FLUX.1 fallback)."""
    acc_id = _get_setting("CLOUDFLARE_ACCOUNT_ID")
    token = _get_setting("CLOUDFLARE_API_TOKEN")
    if not acc_id or not token:
        return False
    model = _get_setting("CLOUDFLARE_IMAGE_MODEL") or DEFAULT_FLUX2_MODEL

    style = series_style_lock(ep)
    scene_visual = str(scene.get("visual_prompt") or scene.get("image_query") or ep.get("visual_idea") or ep.get("title") or "").strip()
    prompt = f"{scene_visual}. Scene focus: {scene.get('title', '')}. Style: {style}"[:950]

    raw_bytes = call_cloudflare_flux_image(
        account_id=acc_id,
        api_token=token,
        prompt=prompt,
        model=DEFAULT_FLUX2_MODEL if aspect == "16:9" else model,
        width=1344 if aspect == "16:9" else 768,
        height=768 if aspect == "16:9" else 1344,
        steps=4,
        ref_image_path=ref_image_path,
        timeout=60,
        max_retries=2,
        on_quota_exhausted=on_quota_exhausted,
    )
    if raw_bytes and aspect == "16:9":
        return compose_landscape_photo_frame(raw_bytes, dst_png)
    if raw_bytes and compose_vertical_photo_frame(raw_bytes, dst_png, str(ep.get("series", "")), full_bleed=True):
        return True
    return False


def generate_gemini_scene_image(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
) -> bool:
    """Fallback AI scene image generation via Google Gemini Image API (quota-ledger gated)."""
    api_key = _get_setting("GEMINI_API_KEY")
    if not api_key:
        return False
    ledger = _get_gemini_image_ledger()
    label = f"ep_{ep.get('episode_id', 0)}_s{scene.get('id', 0)}"
    if not ledger.reserve_image(1, label=label):
        return False

    env_model = _get_setting("GEMINI_IMAGE_MODEL")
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
                resp = ai_quota.post(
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
    ledger.refund_image(1, label=label)
    return False


def has_scene_visual_detail(path: Path) -> bool:
    """Verify rendered scene PNG contains real illustration/photo detail, not a blank gradient."""
    if not path.is_file() or path.stat().st_size < 16_000:
        return False
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return False
    h = img.shape[0]
    roi = img[int(0.08*h):int(0.85*h), 40 : max(41, img.shape[1] - 40)]
    if roi.size == 0:
        return False
    gray = roi.astype(np.int16)
    dx = np.abs(gray[:, 1:] - gray[:, :-1])
    dy = np.abs(gray[1:, :] - gray[:-1, :])
    edge_ratio = float((dx[:-1, :] >= 18).mean() + (dy[:, :-1] >= 18).mean()) * 0.5
    return edge_ratio >= 0.012


_NASA_SPACE_RE = re.compile(
    r"\b(?:space|cosmos|cosmic|planet|planets|star|stars|moon|lunar|solar|eclipse|"
    r"galaxy|galaxies|nebula|black\s+hole|orbit|astronaut|spacecraft|telescope|"
    r"chandrayaan|gaganyaan|aditya[- ]?l1|mars|jupiter|saturn|satellite\w*|isro|nasa|sriharikota|skyroot|rocket\s+launch)\b",
    re.IGNORECASE,
)


def is_nasa_space_episode(ep: dict[str, Any]) -> bool:
    """Return True for Space/Cosmos or real Rocket/Moon/ISRO episodes eligible for NASA footage."""
    series_blob = f"{ep.get('series', '')} {ep.get('series_key', '')}".lower()
    if any(k in series_blob for k in ("space", "cosmos", "planet", "star")):
        return True
    topic_blob = f"{ep.get('title', '')} {ep.get('hook', '')} {ep.get('takeaway', '')}"
    return bool(_NASA_SPACE_RE.search(topic_blob))


def _query_candidates(ep: dict[str, Any], scene: dict[str, Any]) -> list[str]:
    query = str(scene.get("image_query") or ep.get("title") or "").strip()
    short_title = " ".join(re.findall(r"[A-Za-z0-9]+", str(ep.get("title", "")))[:4])
    out: list[str] = []
    for q in (query, short_title):
        if q and q not in out:
            out.append(q)
    return out


def _try_fetch_photo_source(
    source_tag: str,
    items: list[dict[str, str]],
    dst_png: Path,
    series: str,
    seen: set[str],
    aspect: str = "9:16",
) -> dict[str, str] | None:
    for item in items:
        url = item["url"]
        if url in seen:
            continue
        raw = _download_bytes(url)
        if not raw:
            continue
        composed = (compose_landscape_photo_frame(raw, dst_png) if aspect == "16:9"
                    else compose_vertical_photo_frame(raw, dst_png, series, full_bleed=False))
        if composed and has_scene_visual_detail(dst_png):
            seen.add(url)
            return {
                "source": item["source"],
                "credit": item["credit"],
                "license": item["license"],
            }
        dst_png.unlink(missing_ok=True)
    return None


def _is_history_or_devotional(ep: dict[str, Any]) -> bool:
    blob = f"{ep.get('series', '')} {ep.get('series_key', '')} {ep.get('topic_category', '')}".lower()
    return any(k in blob for k in ("history", "wonder", "devotional", "god", "devi", "temple", "legend", "heritage"))


def _build_source_order(ep: dict[str, Any], *, include_video: bool) -> list[str]:
    if is_nasa_space_episode(ep):
        order = ["nasa_video", "nasa", "pexels_video", "pexels", "wikimedia"]
    elif _is_history_or_devotional(ep):
        order = ["wikimedia", "pexels", "pixabay", "pexels_video"]
    else:
        order = ["pexels_video", "pexels", "pixabay", "wikimedia"]
    if not include_video:
        order = [src for src in order if not src.endswith("_video")]
    return order


def fetch_third_party_visual(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
    broll_dst: Path | None,
    used_urls: set[str] | None = None,
    aspect: str = "9:16",
) -> tuple[str | None, dict[str, str] | None]:
    """Fetch a series-appropriate $0 3rd-party visual (video B-roll or still photo) + attribution metadata.

    Video B-roll writes to `broll_dst` (when provided); still photos compose into `dst_png`.
    Priority:
      - Space: NASA video/photo -> Pexels video
      - History/Devotional landmarks: Wikimedia -> Pexels/Pixabay
      - Animals/Tech/Other: Pexels video/photo -> Pixabay/Wikimedia
    """
    seen = used_urls if used_urls is not None else set()
    series = str(ep.get("series", ""))
    queries = _query_candidates(ep, scene)
    order = _build_source_order(ep, include_video=broll_dst is not None)

    for source_tag in order:
        if source_tag == "nasa_video" and broll_dst is not None:
            attr: dict[str, str] = {}
            if fetch_nasa_video_broll(ep, scene, broll_dst, seen, attribution_out=attr, aspect=aspect):
                return "nasa_video", attr
        elif source_tag == "pexels_video" and broll_dst is not None:
            attr = {}
            if fetch_pexels_video_broll(ep, scene, broll_dst, seen, attribution_out=attr, aspect=aspect):
                return "pexels_video", attr
        elif source_tag in {"nasa", "wikimedia", "pexels", "pixabay"}:
            for q in queries:
                if source_tag == "nasa":
                    items = _search_nasa_items(q, count=5)
                elif source_tag == "wikimedia":
                    items = _search_wikimedia(q, max_results=6)
                elif source_tag == "pexels":
                    items = _search_pexels_items(q, count=4, aspect=aspect)
                else:
                    items = _search_pixabay(q, max_results=6, aspect=aspect)
                attr_photo = _try_fetch_photo_source(source_tag, items, dst_png, series, seen, aspect=aspect)
                if attr_photo is not None:
                    return source_tag, attr_photo

    return None, None


def fetch_scene_media(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_png: Path,
    used_urls: set[str],
    attribution_out: dict[str, str] | None = None,
    aspect: str = "9:16",
) -> str | None:
    """Fetch a unique kid-safe photo for `scene` from NASA/Wikimedia/Pexels/Pixabay (4-arg compatible)."""
    source_tag, attr = fetch_third_party_visual(ep, scene, dst_png, None, used_urls, aspect=aspect)
    if source_tag and attr and attribution_out is not None:
        attribution_out.update(attr)
    return source_tag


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


def _transcode_verify_broll_clip(
    video_url: str,
    dst_mp4: Path,
    *,
    duration_sec: int = 5,
    start_offsets: tuple[str, ...] = ("1", "0"),
    vf_extra: str = "",
    aspect: str = "9:16",
) -> bool:
    """Download remote MP4 safely into a bounded temp file, transcode to the selected aspect, and verify visual quality."""
    https_url = video_url.replace("http://", "https://", 1) if video_url.startswith("http://") else video_url
    if not _is_safe_remote_media_url(https_url):
        return False

    dst_mp4.parent.mkdir(parents=True, exist_ok=True)
    size = "1920:1080" if aspect == "16:9" else "1080:1920"
    vf = f"scale={size}:force_original_aspect_ratio=increase,crop={size},setsar=1{vf_extra}"

    max_download_bytes = 50 * 1024 * 1024
    fd, raw_tmp_str = tempfile.mkstemp(dir=str(dst_mp4.parent), prefix=".broll_src_", suffix=".mp4")
    os.close(fd)
    raw_tmp = Path(raw_tmp_str)
    try:
        try:
            with requests.get(https_url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=30) as resp:
                if not resp.ok:
                    return False
                ctype = str(resp.headers.get("Content-Type") or "").lower().split(";")[0].strip()
                if ctype and not (ctype.startswith("video/") or ctype == "application/octet-stream"):
                    return False
                total_bytes = 0
                with open(raw_tmp, "wb") as out_fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total_bytes += len(chunk)
                        if total_bytes > max_download_bytes:
                            return False
                        out_fh.write(chunk)
                if total_bytes < 8000:
                    return False
        except Exception:
            return False

        for ss in start_offsets:
            tmp_out = dst_mp4.with_suffix(".tmp.mp4")
            try:
                cmd = [
                    "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-ss", ss, "-t", str(duration_sec), "-i", str(raw_tmp),
                    "-an",
                    "-vf", vf,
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
                        total_f >= (144 if aspect == "16:9" else 18)
                        and ok_first
                        and frame0 is not None
                        and float(cv2.cvtColor(frame0, cv2.COLOR_BGR2GRAY).mean()) > 8.0
                        and not _frame_has_baked_caption(frame0)
                        and not (ok_mid and frame_mid is not None and _frame_has_baked_caption(frame_mid))
                    )
                    if clean_visual:
                        tmp_out.replace(dst_mp4)
                        return True
                tmp_out.unlink(missing_ok=True)
            except Exception:
                tmp_out.unlink(missing_ok=True)
                continue
        return False
    finally:
        raw_tmp.unlink(missing_ok=True)


def fetch_nasa_video_broll(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_mp4: Path,
    used_urls: set[str] | None = None,
    attribution_out: dict[str, str] | None = None,
    aspect: str = "9:16",
) -> bool:
    """Fetch a muted 6s vertical or 12s landscape NASA MP4 B-roll clip for Space episodes ($0, no key)."""
    if not is_nasa_space_episode(ep):
        return False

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
    for _, mp4_url in candidates[:6]:
        if _transcode_verify_broll_clip(
            mp4_url,
            dst_mp4,
            aspect=aspect, duration_sec=12 if aspect == "16:9" else 6,
            start_offsets=("12", "4"),
            vf_extra=",eq=contrast=1.06:saturation=1.10",
        ):
            seen.add(mp4_url)
            if attribution_out is not None:
                attribution_out.update(
                    {
                        "source": "NASA Image & Video Library",
                        "credit": "NASA",
                        "license": "Public Domain",
                    }
                )
            return True
    return False


def fetch_pexels_video_broll(
    ep: dict[str, Any],
    scene: dict[str, Any],
    dst_mp4: Path,
    used_urls: set[str] | None = None,
    attribution_out: dict[str, str] | None = None,
    aspect: str = "9:16",
) -> bool:
    """Fetch a muted 5s vertical or 12s landscape Pexels MP4 B-roll clip when `PEXELS_API_KEY` is set."""
    if not _get_setting("PEXELS_API_KEY"):
        return False
    seen = used_urls if used_urls is not None else set()
    for q in _query_candidates(ep, scene):
        for item in _search_pexels_video(q, count=4, aspect=aspect):
            mp4_url = item["url"]
            if mp4_url in seen:
                continue
            if _transcode_verify_broll_clip(
                mp4_url,
                dst_mp4,
                aspect=aspect, duration_sec=12 if aspect == "16:9" else 5,
                start_offsets=("1", "0"),
            ):
                seen.add(mp4_url)
                if attribution_out is not None:
                    attribution_out.update(
                        {
                            "source": item["source"],
                            "credit": item["credit"],
                            "license": item["license"],
                        }
                    )
                return True
    return False
