"""Tiny Genius Lady Mascot pose pack (used ONLY on Science/Math/Space explainer series)."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
MASCOT_DIR = ROOT_DIR / "assets" / "brand" / "mascot"

MASCOT_POSES = (
    "explaining",
    "shocked",
    "thinking",
    "eureka",
    "magnifying",
    "waving",
    "thumbs_up",
    "content_creator",
)

SCENE_TO_POSE = {
    1: "shocked",
    2: "explaining",
    3: "magnifying",
    4: "thinking",
    5: "eureka",
    6: "thumbs_up",
    7: "content_creator",
}


def get_pose_name(scene_id: int, episode_id: int | None = None) -> str:
    """Resolve the best lady mascot pose for scene_id, alternating waving/content_creator on Scene 7."""
    sid = int(scene_id)
    if sid == 7 and episode_id is not None and int(episode_id) % 2 == 1:
        return "waving"
    return SCENE_TO_POSE.get(sid, "explaining")


def load_mascot_bgra(path: Path) -> np.ndarray | None:
    """Load an RGBA mascot pose as BGRA, stripping opaque checkerboard only if needed."""
    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)

    # Fast path: our pre-cleaned lady mascot PNGs already carry true alpha transparency
    if int(img[:, :, 3].min()) < 250:
        return img

    # Safety fallback if an un-keyed neutral checkerboard PNG is dropped into assets/brand/mascot/
    bgr = img[:, :, :3].astype(np.int16)
    chroma = bgr.max(axis=2) - bgr.min(axis=2)
    c_min = bgr.min(axis=2)
    cand = ((chroma <= 22) & (c_min >= 178)).astype(np.uint8)
    n_lbl, labels, _, _ = cv2.connectedComponentsWithStats(cand, connectivity=4)
    h, w = img.shape[:2]
    border_labels = set(np.unique(labels[0, :]).tolist())
    border_labels.update(np.unique(labels[h - 1, :]).tolist())
    border_labels.update(np.unique(labels[:, 0]).tolist())
    border_labels.update(np.unique(labels[:, w - 1]).tolist())
    border_labels.discard(0)
    bg_mask = np.isin(labels, list(border_labels))
    img[bg_mask, 3] = 0
    img[bg_mask, :3] = 0
    return img


def _mascot_svg(pose: str) -> str:
    # Eyes & brows vary per pose while keeping character 100% consistent
    if pose == "shocked":
        brows = "<path d='M132 132 Q155 112 178 128' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M242 128 Q265 112 288 132' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<circle cx='160' cy='168' r='16' fill='#ffffff' stroke='#10152e' stroke-width='5'/><circle cx='160' cy='168' r='8' fill='#10152e'/><circle cx='260' cy='168' r='16' fill='#ffffff' stroke='#10152e' stroke-width='5'/><circle cx='260' cy='168' r='8' fill='#10152e'/>"
        mouth = "<ellipse cx='210' cy='214' rx='14' ry='18' fill='#10152e'/><ellipse cx='210' cy='220' rx='8' ry='7' fill='#ff6b6b'/>"
        arms = "<path d='M145 280 Q95 230 112 190' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='112' cy='186' r='14' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/><path d='M275 280 Q325 230 308 190' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='308' cy='186' r='14' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<text x='324' y='132' font-size='56' font-weight='900' fill='#ffd166' stroke='#10152e' stroke-width='4' font-family='Arial, sans-serif'>?!</text>"
    elif pose == "thinking":
        brows = "<path d='M135 144 Q158 138 180 146' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M240 136 Q262 124 285 136' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<circle cx='160' cy='168' r='13' fill='#10152e'/><circle cx='164' cy='164' r='4' fill='#ffffff'/><circle cx='260' cy='168' r='13' fill='#10152e'/><circle cx='264' cy='164' r='4' fill='#ffffff'/>"
        mouth = "<path d='M192 214 Q212 208 228 216' stroke='#10152e' stroke-width='7' fill='none' stroke-linecap='round'/>"
        arms = "<path d='M148 282 Q130 335 165 348' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><path d='M275 282 Q305 245 245 232' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='242' cy='232' r='13' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<circle cx='336' cy='116' r='18' fill='#ffffff' opacity='0.9' stroke='#10152e' stroke-width='5'/><circle cx='306' cy='150' r='10' fill='#ffffff' opacity='0.85' stroke='#10152e' stroke-width='4'/>"
    elif pose == "eureka":
        brows = "<path d='M135 135 Q160 120 182 135' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M238 135 Q260 120 285 135' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<circle cx='160' cy='168' r='13' fill='#10152e'/><circle cx='165' cy='163' r='4.5' fill='#ffffff'/><circle cx='260' cy='168' r='13' fill='#10152e'/><circle cx='265' cy='163' r='4.5' fill='#ffffff'/>"
        mouth = "<path d='M182 206 Q210 236 238 206 Z' fill='#ff6b6b' stroke='#10152e' stroke-width='6' stroke-linejoin='round'/>"
        arms = "<path d='M146 280 Q95 250 96 205' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='96' cy='200' r='14' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/><path d='M274 280 Q328 240 330 185' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='330' cy='180' r='14' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<circle cx='330' cy='115' r='30' fill='#ffd166' stroke='#10152e' stroke-width='6'/><path d='M318 143 L342 143 L338 158 L322 158 Z' fill='#94a3b8' stroke='#10152e' stroke-width='4'/><path d='M330 68 L330 52 M368 88 L382 76 M292 88 L278 76' stroke='#ffd166' stroke-width='7' stroke-linecap='round'/>"
    elif pose == "magnifying":
        brows = "<path d='M138 138 Q160 128 182 138' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M238 142 Q260 134 282 142' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<circle cx='160' cy='168' r='14' fill='#10152e'/><circle cx='164' cy='164' r='4.5' fill='#ffffff'/><circle cx='260' cy='168' r='12' fill='#10152e'/><circle cx='264' cy='164' r='4' fill='#ffffff'/>"
        mouth = "<path d='M188 212 Q210 226 232 212' stroke='#10152e' stroke-width='7' fill='none' stroke-linecap='round'/>"
        arms = "<path d='M146 280 Q105 320 135 352' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><path d='M275 280 Q320 265 340 225' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='340' cy='222' r='13' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<line x1='340' y1='222' x2='340' y2='182' stroke='#8d5524' stroke-width='10' stroke-linecap='round'/><circle cx='340' cy='144' r='36' fill='#a5f3fc' fill-opacity='0.55' stroke='#10152e' stroke-width='8'/>"
    elif pose == "waving":
        brows = "<path d='M138 138 Q160 126 182 138' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M238 138 Q260 126 282 138' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<path d='M144 168 Q160 152 176 168' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M244 168 Q260 152 276 168' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        mouth = "<path d='M182 204 Q210 236 238 204 Z' fill='#ff6b6b' stroke='#10152e' stroke-width='6' stroke-linejoin='round'/>"
        arms = "<path d='M146 280 Q112 332 142 355' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><path d='M275 280 Q345 240 355 162' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='356' cy='158' r='15' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<path d='M330 120 Q355 106 378 122' stroke='#ffd166' stroke-width='6' fill='none' stroke-linecap='round'/>"
    else:  # explaining
        brows = "<path d='M138 140 Q160 128 182 140' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/><path d='M238 140 Q260 128 282 140' stroke='#10152e' stroke-width='8' fill='none' stroke-linecap='round'/>"
        eyes = "<circle cx='160' cy='168' r='13' fill='#10152e'/><circle cx='164' cy='164' r='4.5' fill='#ffffff'/><circle cx='260' cy='168' r='13' fill='#10152e'/><circle cx='264' cy='164' r='4.5' fill='#ffffff'/>"
        mouth = "<path d='M185 206 Q210 228 235 206' stroke='#10152e' stroke-width='7' fill='none' stroke-linecap='round'/>"
        arms = "<path d='M146 280 Q110 326 144 352' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><path d='M275 280 Q332 260 364 238' stroke='#10152e' stroke-width='13' fill='none' stroke-linecap='round'/><circle cx='366' cy='236' r='14' fill='#ffdfc4' stroke='#10152e' stroke-width='6'/>"
        prop = "<line x1='366' y1='236' x2='402' y2='190' stroke='#ffd166' stroke-width='9' stroke-linecap='round'/>"

    return f"""<svg xmlns='http://www.w3.org/2000/svg' width='420' height='420' viewBox='0 0 420 420'>
      <defs>
        <filter id='shadow' x='-15%' y='-15%' width='130%' height='130%'>
          <feDropShadow dx='0' dy='6' stdDeviation='5' flood-color='#000000' flood-opacity='0.45'/>
        </filter>
      </defs>
      <g filter='url(#shadow)'>
        <!-- Legs -->
        <line x1='182' y1='352' x2='182' y2='398' stroke='#10152e' stroke-width='14' stroke-linecap='round'/>
        <line x1='238' y1='352' x2='238' y2='398' stroke='#10152e' stroke-width='14' stroke-linecap='round'/>
        <ellipse cx='174' cy='402' rx='22' ry='11' fill='#0f766e' stroke='#10152e' stroke-width='5'/>
        <ellipse cx='246' cy='402' rx='22' ry='11' fill='#0f766e' stroke='#10152e' stroke-width='5'/>
        <!-- Body / Explorer Vest -->
        <rect x='145' y='248' width='130' height='114' rx='46' fill='#0d9488' stroke='#10152e' stroke-width='8'/>
        <path d='M178 248 L210 340 L242 248 Z' fill='#fbbf24' stroke='#10152e' stroke-width='6' stroke-linejoin='round'/>
        <polygon points='242,276 246,287 258,287 248,294 252,305 242,298 232,305 236,294 226,287 238,287' fill='#ffffff' stroke='#10152e' stroke-width='3'/>
        <!-- Arms -->
        {arms}
        <!-- Round Iconic Character Head (2.5D style) -->
        <circle cx='210' cy='168' r='92' fill='#fff8ee' stroke='#10152e' stroke-width='9'/>
        <!-- Little tuft of hair / scholar crest -->
        <path d='M188 78 Q210 48 232 76 Q220 82 188 78 Z' fill='#0d9488' stroke='#10152e' stroke-width='6' stroke-linejoin='round'/>
        <!-- Round Glasses -->
        <circle cx='160' cy='168' r='31' fill='#ffffff' fill-opacity='0.35' stroke='#10152e' stroke-width='7'/>
        <circle cx='260' cy='168' r='31' fill='#ffffff' fill-opacity='0.35' stroke='#10152e' stroke-width='7'/>
        <line x1='191' y1='168' x2='229' y2='168' stroke='#10152e' stroke-width='7'/>
        <!-- Expression -->
        {brows}
        {eyes}
        <ellipse cx='128' cy='195' rx='12' ry='7' fill='#fda4af' opacity='0.75'/>
        <ellipse cx='292' cy='195' rx='12' ry='7' fill='#fda4af' opacity='0.75'/>
        {mouth}
        {prop}
      </g>
    </svg>"""


def ensure_mascot_pack() -> dict[str, Path]:
    """Ensure all 6 transparent RGBA mascot pose PNGs exist under `assets/brand/mascot/`."""
    MASCOT_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    missing = [pose for pose in MASCOT_POSES if not (MASCOT_DIR / f"{pose}.png").is_file()]
    if missing:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 420, "height": 420}, device_scale_factor=1)
            for pose in missing:
                html = (
                    "<!doctype html><html><body style='margin:0;padding:0;background:transparent'>"
                    f"{_mascot_svg(pose)}</body></html>"
                )
                page.set_content(html, wait_until="load")
                page.screenshot(path=str(MASCOT_DIR / f"{pose}.png"), type="png", omit_background=True)
            browser.close()
    for pose in MASCOT_POSES:
        out[pose] = MASCOT_DIR / f"{pose}.png"
    return out


def get_mascot_pose_for_scene(scene_id: int) -> Path:
    pack = ensure_mascot_pack()
    pose = SCENE_TO_POSE.get(int(scene_id), "explaining")
    return pack[pose]
