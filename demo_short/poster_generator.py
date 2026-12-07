"""Generate consistent 1080x1920 Tiny Genius cover posters with the episode content name.

Every poster is designed so the hero Content Name sits cleanly inside the center
1080x1080 (1:1) safe area (Y: 420..1500), looking crisp both as a 9:16 Reels/Shorts
cover and when cropped to a 1:1 Instagram/Facebook profile grid tile.
"""

from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BRAND_DIR = ROOT_DIR / "assets" / "brand"
OUTPUT_DIR = ROOT_DIR / "output"

SERIES_GRADIENTS: dict[str, tuple[str, str, str]] = {
    "indian": ("#1b1448", "#431c76", "#ffb703"),
    "space": ("#060b26", "#162666", "#4cc9f0"),
    "animal": ("#0e3b28", "#1d6f4a", "#ffd166"),
    "invention": ("#18253a", "#35537a", "#ffca3a"),
    "science": ("#240046", "#5a189a", "#7bf1a8"),
    "wonder": ("#4a1a18", "#9c4221", "#ffd166"),
}


def _series_colors(series: str) -> tuple[str, str, str]:
    low = series.lower()
    for key, cols in SERIES_GRADIENTS.items():
        if key in low:
            return cols
    return ("#141b4d", "#2c2f7a", "#ffb703")


def _clean_content_title(ep: dict[str, Any]) -> str:
    raw = str(ep.get("title") or ep.get("youtube_title") or "Tiny Genius Story").strip()
    raw = raw.replace("#shorts", "").replace("#Shorts", "").strip()
    # Keep title punchy for large cover typography
    return raw


def _img_data_uri(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _poster_html(ep: dict[str, Any], bg_scene_path: Path | None) -> str:
    c1, c2, accent = _series_colors(str(ep.get("series", "")))
    title = html.escape(_clean_content_title(ep))
    series_short = html.escape(str(ep.get("series", "Tiny Genius")).split(":", 1)[-1].strip().upper())
    ep_num = int(ep.get("episode_id", 1))
    slot_label = str(ep.get("slot", "daily")).upper()

    scene_uri = _img_data_uri(bg_scene_path)
    icon_uri = _img_data_uri(BRAND_DIR / "tiny_genius_avatar_icon.png")

    title_len = len(_clean_content_title(ep))
    font_px = 86 if title_len <= 34 else (74 if title_len <= 50 else 64)

    bg_layer = (
        f'<img class="bg-img" src="{scene_uri}" />'
        if scene_uri
        else ""
    )
    hero_thumb = (
        f'<div class="thumb-ring"><img class="hero-img" src="{scene_uri}" /></div>'
        if scene_uri
        else ""
    )
    icon_tag = f'<img class="brand-icon" src="{icon_uri}" />' if icon_uri else ""

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1080px;
    height: 1920px;
    overflow: hidden;
    position: relative;
    font-family: "Segoe UI", "Trebuchet MS", Arial, sans-serif;
    background: radial-gradient(circle at 50% 35%, {c2} 0%, {c1} 72%, #070919 100%);
    color: #ffffff;
  }}
  .bg-img {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    filter: blur(18px) brightness(0.45) saturate(1.25);
    transform: scale(1.08);
  }}
  .scrim {{
    position: absolute;
    inset: 0;
    background: radial-gradient(circle at 50% 48%, rgba(10, 12, 36, 0.25) 0%, rgba(7, 9, 26, 0.88) 76%);
  }}
  /* Center 1080x1080 safe zone: Y from 420 to 1500 */
  .center-card {{
    position: absolute;
    left: 64px;
    right: 64px;
    top: 430px;
    height: 1060px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: space-between;
    padding: 44px 40px 48px 40px;
    border-radius: 56px;
    background: linear-gradient(180deg, rgba(16, 20, 56, 0.84) 0%, rgba(11, 14, 42, 0.92) 100%);
    border: 5px solid {accent};
    box-shadow: 0 28px 80px rgba(0, 0, 0, 0.65), 0 0 48px rgba(255, 195, 45, 0.25);
  }}
  .brand-row {{
    display: flex;
    align-items: center;
    gap: 18px;
    background: rgba(255, 255, 255, 0.08);
    border: 2px solid rgba(255, 215, 100, 0.55);
    border-radius: 999px;
    padding: 10px 28px 10px 14px;
  }}
  .brand-icon {{
    width: 68px;
    height: 68px;
    border-radius: 50%;
    object-fit: cover;
  }}
  .brand-text {{
    font-size: 32px;
    font-weight: 900;
    letter-spacing: 2px;
    color: {accent};
    text-transform: uppercase;
  }}
  .series-pill {{
    font-size: 24px;
    font-weight: 800;
    letter-spacing: 2px;
    color: #0b0e28;
    background: {accent};
    padding: 10px 28px;
    border-radius: 999px;
    text-transform: uppercase;
  }}
  .thumb-ring {{
    width: 390px;
    height: 390px;
    border-radius: 44px;
    overflow: hidden;
    border: 5px solid rgba(255, 255, 255, 0.85);
    box-shadow: 0 18px 45px rgba(0, 0, 0, 0.55);
  }}
  .hero-img {{
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: 50% 35%;
  }}
  .content-title {{
    font-size: {font_px}px;
    line-height: 1.12;
    font-weight: 900;
    text-align: center;
    color: #ffffff;
    text-shadow: 0 6px 20px rgba(0, 0, 0, 0.75);
    padding: 0 12px;
  }}
  .footer-pill {{
    font-size: 26px;
    font-weight: 800;
    letter-spacing: 1.5px;
    color: #dbeafe;
    opacity: 0.92;
  }}
</style>
</head>
<body>
  {bg_layer}
  <div class="scrim"></div>
  <div class="center-card">
    <div class="brand-row">
      {icon_tag}
      <span class="brand-text">Tiny Genius</span>
    </div>
    <div class="series-pill">{series_short}</div>
    {hero_thumb}
    <div class="content-title">{title}</div>
    <div class="footer-pill">EP {ep_num} • {slot_label} LEARNING STORY</div>
  </div>
</body>
</html>
"""


def find_scene1_for_episode(ep: dict[str, Any]) -> Path | None:
    ep_id = int(ep.get("episode_id", 0))
    slot = str(ep.get("slot", "morning"))
    candidates = [
        ROOT_DIR / "custom_scenes" / f"ep_{ep_id}" / "scene_1.png",
        ROOT_DIR / "demo_short" / "episodes" / f"ep_{ep_id}" / "scenes" / "scene_1.png",
        ROOT_DIR / "demo_short" / "episodes" / f"ep_{ep_id:02d}" / "scenes" / "scene_1.png",
        ROOT_DIR / "demo_short" / "episodes" / f"ep_{ep_id:02d}_{slot}" / "scenes" / "scene_1.png",
    ]
    if ep_id == 2:
        candidates.append(ROOT_DIR / "demo_short" / "assets" / "scenes" / "scene_1.png")
    for c in candidates:
        if c.exists():
            return c
    return None


def generate_poster(
    ep: dict[str, Any],
    out_poster_path: Path | None = None,
    scene1_path: Path | None = None,
) -> Path:
    """Render a 1080x1920 Tiny Genius cover poster showing the episode content name."""
    ep_id = int(ep.get("episode_id", 0))
    slot = str(ep.get("slot", "morning"))
    target = out_poster_path or (OUTPUT_DIR / f"ep_{ep_id:02d}_{slot}_poster.png")
    target.parent.mkdir(parents=True, exist_ok=True)

    bg_scene = scene1_path or find_scene1_for_episode(ep)
    html_doc = _poster_html(ep, bg_scene)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        page.set_content(html_doc, wait_until="load")
        page.screenshot(path=str(target), type="png")
        browser.close()

    return target


def ensure_episode_poster(ep: dict[str, Any], force: bool = False) -> Path:
    """Return existing episode poster or generate it cleanly."""
    ep_id = int(ep.get("episode_id", 0))
    slot = str(ep.get("slot", "morning"))
    rel = ep.get("poster_path") or f"output/ep_{ep_id:02d}_{slot}_poster.png"
    target = ROOT_DIR / rel
    if target.exists() and not force:
        return target
    return generate_poster(ep, out_poster_path=target)


def load_poster_bgr(poster_path: Path | None) -> np.ndarray | None:
    if not poster_path or not poster_path.exists():
        return None
    img = cv2.imread(str(poster_path), cv2.IMREAD_COLOR)
    if img is None:
        return None
    if img.shape[1] != 1080 or img.shape[0] != 1920:
        img = cv2.resize(img, (1080, 1920), interpolation=cv2.INTER_AREA)
    return img
