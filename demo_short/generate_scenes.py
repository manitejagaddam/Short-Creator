"""Render 7 vibrant 9:16 storybook illustrations (1296x2304) using Playwright Chromium.

Each illustration follows the visual guide in demo_short_script.md:
- Consistent Hero Guide: Tara (8yo ancient Indian girl, braided hair + jasmine flower,
  saffron-and-turquoise tunic) and the glowing Golden Zero ("0") character.
- Clean bottom 25% safe zone for burned-in subtitles.
- 1.2x oversampled resolution (1296x2304) for silky-smooth Ken Burns motion down to 1080x1920.
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
SCENES_DIR = BASE_DIR / "assets" / "scenes"
WIDTH = 1296
HEIGHT = 2304


COMMON_DEFS = """
<defs>
  <!-- Skin & Hair -->
  <radialGradient id="skinGrad" cx="40%" cy="35%" r="65%">
    <stop offset="0%" stop-color="#f1b082"/>
    <stop offset="55%" stop-color="#d88652"/>
    <stop offset="100%" stop-color="#a8592d"/>
  </radialGradient>
  <linearGradient id="hairGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0%" stop-color="#2e2139"/>
    <stop offset="55%" stop-color="#181020"/>
    <stop offset="100%" stop-color="#0d0812"/>
  </linearGradient>

  <!-- Tara Tunic & Scarf -->
  <linearGradient id="saffronGrad" x1="0" y1="0" x2="0.4" y2="1">
    <stop offset="0%" stop-color="#ffd147"/>
    <stop offset="50%" stop-color="#ff9914"/>
    <stop offset="100%" stop-color="#d95d00"/>
  </linearGradient>
  <linearGradient id="turqGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0%" stop-color="#48e5d8"/>
    <stop offset="55%" stop-color="#17b5aa"/>
    <stop offset="100%" stop-color="#0b7570"/>
  </linearGradient>

  <!-- 3D Golden Zero -->
  <linearGradient id="gold3d" x1="0.15" y1="0.05" x2="0.85" y2="0.95">
    <stop offset="0%" stop-color="#fff5a8"/>
    <stop offset="28%" stop-color="#ffd034"/>
    <stop offset="68%" stop-color="#f49300"/>
    <stop offset="100%" stop-color="#b85800"/>
  </linearGradient>
  <radialGradient id="goldGlow" cx="50%" cy="50%" r="50%">
    <stop offset="0%" stop-color="#ffe875" stop-opacity="0.85"/>
    <stop offset="45%" stop-color="#ffb703" stop-opacity="0.35"/>
    <stop offset="100%" stop-color="#ffb703" stop-opacity="0"/>
  </radialGradient>

  <!-- 3D Turquoise One -->
  <linearGradient id="teal3d" x1="0.1" y1="0.1" x2="0.9" y2="0.9">
    <stop offset="0%" stop-color="#9bf6ff"/>
    <stop offset="45%" stop-color="#2ec4b6"/>
    <stop offset="100%" stop-color="#0a6c74"/>
  </linearGradient>

  <!-- Red Superhero Cape -->
  <linearGradient id="capeGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0%" stop-color="#ff595e"/>
    <stop offset="55%" stop-color="#e62e39"/>
    <stop offset="100%" stop-color="#8c1019"/>
  </linearGradient>

  <!-- Bottom Subtitle Safe-Zone Soft Scrim -->
  <linearGradient id="safeBottom" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="#080a1e" stop-opacity="0"/>
    <stop offset="45%" stop-color="#080a1e" stop-opacity="0.38"/>
    <stop offset="100%" stop-color="#050614" stop-opacity="0.78"/>
  </linearGradient>

  <!-- Glow filters -->
  <filter id="softGlow" x="-35%" y="-35%" width="170%" height="170%">
    <feGaussianBlur stdDeviation="16" result="blur"/>
    <feMerge>
      <feMergeNode in="blur"/>
      <feMergeNode in="SourceGraphic"/>
    </feMerge>
  </filter>
  <filter id="strongGlow" x="-50%" y="-50%" width="200%" height="200%">
    <feGaussianBlur stdDeviation="28" result="blur"/>
    <feMerge>
      <feMergeNode in="blur"/>
      <feMergeNode in="SourceGraphic"/>
    </feMerge>
  </filter>
  <filter id="dropShadow" x="-20%" y="-20%" width="150%" height="150%">
    <feDropShadow dx="0" dy="14" stdDeviation="14" flood-color="#070514" flood-opacity="0.42"/>
  </filter>
</defs>
"""


def sparkles_svg(seed: int, count: int = 38, y_max: int = 1750, colors: tuple[str, ...] = ("#fff3b0", "#ffd166", "#7bf1a8", "#8ecae6")) -> str:
    rng = random.Random(seed)
    parts: list[str] = []
    for i in range(count):
        x = rng.randint(60, WIDTH - 60)
        y = rng.randint(70, y_max)
        r = rng.uniform(6, 20)
        col = colors[i % len(colors)]
        op = rng.uniform(0.45, 0.95)
        if i % 3 == 0:
            # 4-point star sparkle
            s = r * 1.4
            parts.append(
                f'<path d="M{x},{y-s} Q{x},{y} {x+s},{y} Q{x},{y} {x},{y+s} '
                f'Q{x},{y} {x-s},{y} Q{x},{y} {x},{y-s} Z" fill="{col}" opacity="{op:.2f}"/>'
            )
        else:
            parts.append(f'<circle cx="{x}" cy="{y}" r="{r*0.55:.1f}" fill="{col}" opacity="{op*0.75:.2f}"/>')
    return "\n".join(parts)


def zero_char_svg(
    cx: float,
    cy: float,
    scale: float = 1.0,
    cape: bool = False,
    tilted: float = 0.0,
    glow: bool = True,
) -> str:
    cape_svg = ""
    if cape:
        cape_svg = """
        <path d="M -85 -40 C -195 10, -230 140, -175 230 C -100 205, -25 225, 45 205 C 95 155, 110 35, 75 -35 Z"
              fill="url(#capeGrad)" filter="url(#dropShadow)"/>
        <path d="M -75 -35 Q 0 -10 75 -35" stroke="#ffd166" stroke-width="10" fill="none" stroke-linecap="round"/>
        """
    aura = '<circle cx="0" cy="0" r="215" fill="url(#goldGlow)"/>' if glow else ""
    return f"""
    <g transform="translate({cx},{cy}) rotate({tilted}) scale({scale})" filter="url(#dropShadow)">
      {aura}
      {cape_svg}
      <!-- 3D Golden Ring Body -->
      <path fill-rule="evenodd" fill="url(#gold3d)" stroke="#fff4b8" stroke-width="4"
        d="M 0 -150 C 92 -150, 138 -82, 138 0 C 138 82, 92 150, 0 150
           C -92 150, -138 82, -138 0 C -138 -82, -92 -150, 0 -150 Z
           M 0 -76 C -42 -76, -64 -42, -64 0 C -64 42, -42 76, 0 76
           C 42 76, 64 42, 64 0 C 64 -42, 42 -76, 0 -76 Z"/>
      <!-- Specular 3D Highlight Arc -->
      <path d="M -90 -72 A 110 110 0 0 1 65 -98" fill="none" stroke="#ffffff" stroke-width="11" stroke-linecap="round" opacity="0.65"/>
      <!-- Cute Expressive Cartoon Eyes -->
      <g transform="translate(0, -14)">
        <ellipse cx="-38" cy="0" rx="22" ry="26" fill="#ffffff" stroke="#8a4b00" stroke-width="3"/>
        <ellipse cx="38" cy="0" rx="22" ry="26" fill="#ffffff" stroke="#8a4b00" stroke-width="3"/>
        <circle cx="-35" cy="3" r="13" fill="#231942"/>
        <circle cx="41" cy="3" r="13" fill="#231942"/>
        <circle cx="-40" cy="-3" r="5" fill="#ffffff"/>
        <circle cx="36" cy="-3" r="5" fill="#ffffff"/>
        <circle cx="-30" cy="8" r="2.5" fill="#ffffff"/>
        <circle cx="46" cy="8" r="2.5" fill="#ffffff"/>
      </g>
      <!-- Rosy Cheeks & Happy Smile -->
      <ellipse cx="-68" cy="24" rx="14" ry="8" fill="#ff758f" opacity="0.55"/>
      <ellipse cx="68" cy="24" rx="14" ry="8" fill="#ff758f" opacity="0.55"/>
      <path d="M -26 28 Q 0 54 26 28" fill="none" stroke="#6b3400" stroke-width="7" stroke-linecap="round"/>
      <!-- Little Joyful Arms -->
      <path d="M -126 15 Q -168 -18 -155 -48" fill="none" stroke="#ffd034" stroke-width="16" stroke-linecap="round"/>
      <circle cx="-155" cy="-50" r="13" fill="#ffe875"/>
      <path d="M 126 15 Q 168 -18 155 -48" fill="none" stroke="#ffd034" stroke-width="16" stroke-linecap="round"/>
      <circle cx="155" cy="-50" r="13" fill="#ffe875"/>
    </g>
    """


def tara_svg(cx: float, cy: float, scale: float = 1.0, pose: str = "amazed", flip: bool = False) -> str:
    fx = -1 if flip else 1

    # Arm positions by pose
    if pose == "amazed":
        left_arm = '<path d="M -68 112 Q -122 40 -95 -38" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="-95" cy="-42" r="16" fill="#e69e70"/>'
        right_arm = '<path d="M 68 112 Q 122 40 95 -38" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="95" cy="-42" r="16" fill="#e69e70"/>'
        mouth = '<ellipse cx="0" cy="48" rx="18" ry="15" fill="#9e2a2b"/><path d="M -10 52 Q 0 60 10 52" fill="#ff758f"/>'
        brows = '<path d="M -52 -32 Q -34 -46 -16 -36" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/><path d="M 16 -36 Q 34 -46 52 -32" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/>'
    elif pose == "puzzled":
        left_arm = '<path d="M -68 112 Q -105 170 -65 210" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="-63" cy="212" r="15" fill="#e69e70"/>'
        right_arm = '<path d="M 68 112 Q 130 45 86 -55" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="84" cy="-58" r="16" fill="#e69e70"/>'
        mouth = '<path d="M -16 48 Q 0 38 18 48" stroke="#6d2e1b" stroke-width="6" fill="none" stroke-linecap="round"/>'
        brows = '<path d="M -52 -24 Q -34 -34 -16 -24" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/><path d="M 16 -38 Q 34 -50 52 -34" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/>'
    elif pose == "cheering":
        left_arm = '<path d="M -68 112 Q -135 20 -115 -72" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="-115" cy="-76" r="16" fill="#e69e70"/>'
        right_arm = '<path d="M 68 112 Q 135 20 115 -72" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="115" cy="-76" r="16" fill="#e69e70"/>'
        mouth = '<path d="M -26 38 Q 0 68 26 38 Z" fill="#9e2a2b" stroke="#6d2e1b" stroke-width="3"/>'
        brows = '<path d="M -52 -32 Q -34 -44 -16 -34" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/><path d="M 16 -34 Q 34 -44 52 -32" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/>'
    elif pose == "waving":
        left_arm = '<path d="M -68 112 Q -105 170 -75 215" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="-73" cy="217" r="15" fill="#e69e70"/>'
        right_arm = '<path d="M 68 112 Q 142 35 126 -62" fill="none" stroke="url(#skinGrad)" stroke-width="26" stroke-linecap="round"/><circle cx="126" cy="-66" r="17" fill="#e69e70"/>'
        mouth = '<path d="M -24 38 Q 0 64 24 38 Z" fill="#9e2a2b" stroke="#6d2e1b" stroke-width="3"/>'
        brows = '<path d="M -52 -30 Q -34 -42 -16 -32" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/><path d="M 16 -32 Q 34 -42 52 -30" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/>'
    else:  # peeking
        left_arm = '<circle cx="-70" cy="86" r="18" fill="#e69e70"/>'
        right_arm = '<circle cx="70" cy="86" r="18" fill="#e69e70"/>'
        mouth = '<path d="M -22 38 Q 0 60 22 38" stroke="#6d2e1b" stroke-width="6" fill="none" stroke-linecap="round"/>'
        brows = '<path d="M -52 -30 Q -34 -42 -16 -32" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/><path d="M 16 -32 Q 34 -42 52 -30" stroke="#181020" stroke-width="6" fill="none" stroke-linecap="round"/>'

    body_svg = ""
    if pose != "peeking":
        body_svg = """
        <!-- Neck -->
        <rect x="-20" y="68" width="40" height="36" rx="14" fill="url(#skinGrad)"/>
        <!-- Saffron Tunic -->
        <path d="M -72 98 Q 0 85 72 98 L 96 270 Q 0 288 -96 270 Z" fill="url(#saffronGrad)"/>
        <!-- Turquoise Scarf / Dupatta & Gold Trim -->
        <path d="M -72 98 Q -15 160 72 98 L 62 145 Q -15 198 -82 145 Z" fill="url(#turqGrad)"/>
        <path d="M -93 255 Q 0 272 93 255" stroke="#fff3b0" stroke-width="7" fill="none" stroke-dasharray="14 8"/>
        <!-- Gold Necklace -->
        <path d="M -30 98 Q 0 122 30 98" stroke="#ffd166" stroke-width="6" fill="none"/>
        <circle cx="0" cy="112" r="7" fill="#ffd166"/>
        """

    return f"""
    <g transform="translate({cx},{cy}) scale({scale * fx}, {scale})" filter="url(#dropShadow)">
      <!-- Braided Hair Behind -->
      <path d="M -88 -25 C -115 35, -108 135, -75 180 C -60 150, -68 75, -58 20 Z" fill="url(#hairGrad)"/>
      <circle cx="-86" cy="152" r="14" fill="#2ec4b6"/>
      <path d="M 88 -25 C 115 35, 108 135, 75 180 C 60 150, 68 75, 58 20 Z" fill="url(#hairGrad)"/>
      <circle cx="86" cy="152" r="14" fill="#2ec4b6"/>

      {body_svg}
      {left_arm}
      {right_arm}

      <!-- Ears + Little Gold Earrings -->
      <ellipse cx="-82" cy="8" rx="14" ry="20" fill="#d88652"/>
      <circle cx="-84" cy="28" r="6" fill="#ffd166"/>
      <ellipse cx="82" cy="8" rx="14" ry="20" fill="#d88652"/>
      <circle cx="84" cy="28" r="6" fill="#ffd166"/>

      <!-- Round Expressive Head -->
      <ellipse cx="0" cy="0" rx="84" ry="88" fill="url(#skinGrad)"/>
      <!-- Hair Top & Bangs (full crown coverage + cute parted bangs) -->
      <path d="M -88 6 A 88 94 0 0 1 88 6 C 56 -48, 16 -58, 0 -34 C -16 -58, -56 -48, -88 6 Z" fill="url(#hairGrad)"/>
      <path d="M -52 -54 Q -10 -78 44 -56" stroke="#4a3860" stroke-width="5" fill="none" stroke-linecap="round" opacity="0.5"/>
      <!-- Tiny White Jasmine Flower in Hair -->
      <g transform="translate(56, -54)">
        <circle cx="0" cy="-10" r="8" fill="#ffffff"/>
        <circle cx="10" cy="-3" r="8" fill="#ffffff"/>
        <circle cx="6" cy="9" r="8" fill="#ffffff"/>
        <circle cx="-6" cy="9" r="8" fill="#ffffff"/>
        <circle cx="-10" cy="-3" r="8" fill="#ffffff"/>
        <circle cx="0" cy="0" r="5" fill="#ffd166"/>
      </g>
      <!-- Tiny Bindi -->
      <circle cx="0" cy="-34" r="5" fill="#e63946"/>

      <!-- Big Pixar-Style Eyes -->
      <ellipse cx="-34" cy="-2" rx="20" ry="23" fill="#ffffff"/>
      <ellipse cx="34" cy="-2" rx="20" ry="23" fill="#ffffff"/>
      <circle cx="-32" cy="1" r="13" fill="#2b1912"/>
      <circle cx="36" cy="1" r="13" fill="#2b1912"/>
      <circle cx="-37" cy="-5" r="5" fill="#ffffff"/>
      <circle cx="31" cy="-5" r="5" fill="#ffffff"/>
      <circle cx="-27" cy="6" r="2.5" fill="#ffffff"/>
      <circle cx="41" cy="6" r="2.5" fill="#ffffff"/>
      {brows}

      <!-- Cute Nose, Cheeks & Mouth -->
      <ellipse cx="-52" cy="24" rx="14" ry="8" fill="#ff758f" opacity="0.45"/>
      <ellipse cx="52" cy="24" rx="14" ry="8" fill="#ff758f" opacity="0.45"/>
      <path d="M -5 18 Q 0 24 5 18" stroke="#a8592d" stroke-width="4" fill="none" stroke-linecap="round"/>
      {mouth}
    </g>
    """


def scene_1_svg() -> str:
    # Hook: Deep starry indigo sky, Tara holding up glowing floating golden 0 bursting with sparkles
    return f"""
    <linearGradient id="bg1" x1="0" y1="0" x2="0.2" y2="1">
      <stop offset="0%" stop-color="#0b1033"/>
      <stop offset="48%" stop-color="#1e2263"/>
      <stop offset="100%" stop-color="#311a4f"/>
    </linearGradient>
    <radialGradient id="halo1" cx="50%" cy="31%" r="42%">
      <stop offset="0%" stop-color="#ffe66d" stop-opacity="0.55"/>
      <stop offset="50%" stop-color="#ff9f1c" stop-opacity="0.18"/>
      <stop offset="100%" stop-color="#1e2263" stop-opacity="0"/>
    </radialGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg1)"/>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#halo1)"/>

    <!-- Subtle Indian Mandala Ring Behind Zero -->
    <g transform="translate(648, 660)" opacity="0.22">
      <circle cx="0" cy="0" r="340" fill="none" stroke="#ffd166" stroke-width="4" stroke-dasharray="16 14"/>
      <circle cx="0" cy="0" r="280" fill="none" stroke="#48e5d8" stroke-width="3"/>
    </g>

    <!-- Distant Crescent Moon & Clouds -->
    <path d="M 1030 220 A 80 80 0 1 0 1120 330 A 64 64 0 1 1 1030 220 Z" fill="#fff3b0" opacity="0.85"/>
    {sparkles_svg(101, 52, 1650)}

    <!-- Magical Swirl Trail -->
    <path d="M 380 1050 C 260 850, 380 620, 648 640 C 910 660, 1020 820, 880 1040"
          fill="none" stroke="#ffd166" stroke-width="10" stroke-dasharray="18 22" opacity="0.65" filter="url(#softGlow)"/>

    <!-- Hero Tara Holding Up Glowing Zero -->
    {tara_svg(648, 1180, scale=2.0, pose="amazed")}
    {zero_char_svg(648, 635, scale=1.55, glow=True)}

    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scene_2_svg() -> str:
    # Problem Before Zero: Sunny ancient marketplace, terracotta arches, blocks 1,2,9 above empty clay basket + "?"
    return f"""
    <linearGradient id="bg2" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#ffd88a"/>
      <stop offset="45%" stop-color="#f79d65"/>
      <stop offset="100%" stop-color="#8c4327"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg2)"/>
    <!-- Warm Sun -->
    <circle cx="250" cy="280" r="140" fill="#fff5b8" opacity="0.85" filter="url(#strongGlow)"/>

    <!-- Terracotta Marketplace Arches -->
    <path d="M 0 380 L 1296 380 L 1296 1550 L 0 1550 Z" fill="#d97246" opacity="0.55"/>
    <path d="M 80 1550 L 80 700 A 210 210 0 0 1 500 700 L 500 1550 Z" fill="#fce4b8" opacity="0.45"/>
    <path d="M 540 1550 L 540 680 A 220 220 0 0 1 980 680 L 980 1550 Z" fill="#ffe8c2" opacity="0.55"/>
    <path d="M 1020 1550 L 1020 720 A 190 190 0 0 1 1296 720 L 1296 1550 Z" fill="#fce4b8" opacity="0.45"/>

    <!-- Warm Sandstone Floor -->
    <rect x="0" y="1420" width="{WIDTH}" height="884" fill="#c96f3b"/>

    <!-- Floating Wooden Blocks 1, 2, 9 -->
    <g filter="url(#dropShadow)">
      <g transform="translate(260, 510) rotate(-8)">
        <rect x="-95" y="-95" width="190" height="190" rx="34" fill="#ffb703" stroke="#fff3b0" stroke-width="8"/>
        <text x="0" y="42" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="135" fill="#4a2100">1</text>
      </g>
      <g transform="translate(520, 420) rotate(5)">
        <rect x="-95" y="-95" width="190" height="190" rx="34" fill="#2ec4b6" stroke="#cbf3f0" stroke-width="8"/>
        <text x="0" y="42" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="135" fill="#063936">2</text>
      </g>
      <g transform="translate(790, 485) rotate(-5)">
        <rect x="-95" y="-95" width="190" height="190" rx="34" fill="#ff6b6b" stroke="#ffd6d6" stroke-width="8"/>
        <text x="0" y="42" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="135" fill="#4f0d0d">9</text>
      </g>
    </g>

    <!-- Empty Clay Basket & Floating Question Mark -->
    <g transform="translate(950, 1260)" filter="url(#dropShadow)">
      <ellipse cx="0" cy="110" rx="190" ry="38" fill="#5e2a14" opacity="0.45"/>
      <path d="M -185 -15 Q 0 25 185 -15 L 145 105 Q 0 138 -145 105 Z" fill="#b5542b" stroke="#e0895e" stroke-width="6"/>
      <ellipse cx="0" cy="-15" rx="185" ry="36" fill="#632b14" stroke="#e0895e" stroke-width="6"/>
    </g>
    <g transform="translate(950, 930)" filter="url(#softGlow)">
      <circle cx="0" cy="0" r="105" fill="#ffffff" opacity="0.22"/>
      <text x="0" y="55" text-anchor="middle" font-family="Comic Sans MS, Trebuchet MS, sans-serif" font-weight="900" font-size="185" fill="#fff3b0" stroke="#7a3200" stroke-width="8">?</text>
    </g>

    <!-- Puzzled Tara -->
    {tara_svg(370, 1140, scale=1.95, pose="puzzled")}
    {sparkles_svg(202, 22, 1400, ("#fff5cc", "#ffd166"))}
    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scene_3_svg() -> str:
    # Shunya: Sunlit courtyard school, birch-bark scroll, reed pen drawing glowing golden dot, Tara peeking!
    return f"""
    <linearGradient id="bg3" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#ffe599"/>
      <stop offset="50%" stop-color="#f6b96b"/>
      <stop offset="100%" stop-color="#8b4f26"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg3)"/>

    <!-- Sunlit Courtyard Pillars & Sunbeams -->
    <rect x="75" y="120" width="115" height="1450" rx="18" fill="#d48c55" opacity="0.6"/>
    <rect x="1105" y="120" width="115" height="1450" rx="18" fill="#d48c55" opacity="0.6"/>
    <polygon points="150,0 560,0 1120,1650 540,1650" fill="#fff8d6" opacity="0.18"/>

    <!-- Textured Birch-Bark Scroll -->
    <g transform="translate(648, 860) rotate(-3)" filter="url(#dropShadow)">
      <rect x="-430" y="-440" width="860" height="760" rx="36" fill="#f7e4bc" stroke="#c99e63" stroke-width="10"/>
      <!-- Bark texture lines -->
      <line x1="-360" y1="-320" x2="340" y2="-320" stroke="#d4b37f" stroke-width="4" stroke-dasharray="90 35" opacity="0.65"/>
      <line x1="-340" y1="-180" x2="350" y2="-180" stroke="#d4b37f" stroke-width="4" stroke-dasharray="140 45" opacity="0.55"/>
      <line x1="-350" y1="160" x2="340" y2="160" stroke="#d4b37f" stroke-width="4" stroke-dasharray="110 30" opacity="0.6"/>
      <!-- Scroll Roll Ends -->
      <rect x="-455" y="-465" width="910" height="68" rx="34" fill="#d8a464" stroke="#8f5926" stroke-width="6"/>
      <rect x="-455" y="290" width="910" height="68" rx="34" fill="#d8a464" stroke="#8f5926" stroke-width="6"/>

      <!-- Ancient Numbers + Radiant SHUNYA Dot -->
      <text x="-210" y="-65" font-family="Georgia, serif" font-weight="bold" font-size="115" fill="#7c471b" opacity="0.7">1  2  3</text>
      <circle cx="115" cy="-45" r="145" fill="url(#goldGlow)"/>
      <circle cx="115" cy="-45" r="78" fill="none" stroke="#ffb703" stroke-width="7" stroke-dasharray="12 10" opacity="0.75"/>
      <circle cx="115" cy="-45" r="36" fill="#ffb703" stroke="#fff7c2" stroke-width="8" filter="url(#softGlow)"/>
      <text x="115" y="95" text-anchor="middle" font-family="Georgia, serif" font-weight="bold" font-size="62" fill="#8c4200">SHUNYA</text>
    </g>

    <!-- Scholar's Hand + Bamboo Reed Pen Drawing the Dot -->
    <g transform="translate(765, 742) rotate(-28)" filter="url(#dropShadow)">
      <rect x="-12" y="-260" width="26" height="320" rx="10" fill="#8f5824" stroke="#57310e" stroke-width="4"/>
      <polygon points="-12,60 14,60 1,102" fill="#422208"/>
      <ellipse cx="32" cy="-70" rx="68" ry="52" fill="#d88652"/>
      <rect x="45" y="-125" width="160" height="105" rx="35" fill="#f4a261"/>
    </g>

    <!-- Tara Peeking Joyfully Over Lower Edge of Scroll -->
    {tara_svg(440, 1285, scale=1.85, pose="peeking")}
    {sparkles_svg(303, 35, 1450, ("#fff5b8", "#ffd166", "#ffffff"))}
    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scholar_svg(cx: float, cy: float, robe_color: str, trim_color: str, turban_color: str, beard: bool = True, prop: str = "astrolabe") -> str:
    prop_svg = ""
    if prop == "astrolabe":
        prop_svg = """
        <g transform="translate(86, 55)">
          <circle cx="0" cy="0" r="64" fill="none" stroke="#ffd166" stroke-width="12"/>
          <circle cx="0" cy="0" r="42" fill="#1b2652" opacity="0.85" stroke="#ffe89c" stroke-width="4"/>
          <line x1="-54" y1="0" x2="54" y2="0" stroke="#ffd166" stroke-width="5"/>
          <line x1="0" y1="-54" x2="0" y2="54" stroke="#ffd166" stroke-width="5"/>
          <circle cx="0" cy="0" r="10" fill="#fff3b0"/>
        </g>
        """
    else:
        prop_svg = """
        <g transform="translate(-86, 55) rotate(-12)">
          <rect x="-52" y="-65" width="104" height="130" rx="16" fill="#fff2cc" stroke="#d49b42" stroke-width="6"/>
          <circle cx="0" cy="-15" r="22" fill="none" stroke="#f77f00" stroke-width="7"/>
          <line x1="-30" y1="26" x2="30" y2="26" stroke="#a66321" stroke-width="6" stroke-linecap="round"/>
          <line x1="-24" y1="44" x2="24" y2="44" stroke="#a66321" stroke-width="6" stroke-linecap="round"/>
        </g>
        """
    beard_svg = '<path d="M -42 20 Q 0 92 42 20 Q 22 45 0 42 Q -22 45 -42 20 Z" fill="#e5e5e5"/>' if beard else ""
    return f"""
    <g transform="translate({cx},{cy})" filter="url(#dropShadow)">
      <!-- Robe -->
      <path d="M -84 78 Q 0 58 84 78 L 108 310 Q 0 330 -108 310 Z" fill="{robe_color}"/>
      <path d="M -78 82 L 0 210 L 78 82" fill="none" stroke="{trim_color}" stroke-width="10"/>
      <!-- Head -->
      <ellipse cx="0" cy="0" rx="56" ry="60" fill="url(#skinGrad)"/>
      <!-- Turban -->
      <path d="M -62 -18 C -68 -86, 68 -86, 62 -18 C 30 -36, -30 -36, -62 -18 Z" fill="{turban_color}"/>
      <circle cx="0" cy="-54" r="11" fill="#ffd166"/>
      {beard_svg}
      <!-- Eyes & Warm Smile -->
      <circle cx="-22" cy="-6" r="8" fill="#1e1410"/>
      <circle cx="22" cy="-6" r="8" fill="#1e1410"/>
      <circle cx="-24" cy="-9" r="3" fill="#ffffff"/>
      <circle cx="20" cy="-9" r="3" fill="#ffffff"/>
      <path d="M -18 22 Q 0 38 18 22" stroke="#54230e" stroke-width="6" fill="none" stroke-linecap="round"/>
      {prop_svg}
    </g>
    """


def scene_4_svg() -> str:
    # Aryabhata & Brahmagupta + Huge Golden Hero Zero with red superhero cape!
    return f"""
    <linearGradient id="bg4" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0b153d"/>
      <stop offset="55%" stop-color="#28286b"/>
      <stop offset="100%" stop-color="#5e3068"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg4)"/>
    {sparkles_svg(404, 48, 1200, ("#fff5b8", "#ffd166", "#9bf6ff"))}

    <!-- Distant Palace Domes & Observatory Terrace -->
    <path d="M 100 1290 L 100 1130 Q 200 1010 300 1130 L 300 1290 Z" fill="#1e1b4b" opacity="0.55"/>
    <path d="M 990 1290 L 990 1130 Q 1090 1010 1190 1130 L 1190 1290 Z" fill="#1e1b4b" opacity="0.55"/>
    <rect x="0" y="1320" width="{WIDTH}" height="984" fill="#3a2042"/>
    <rect x="0" y="1285" width="{WIDTH}" height="48" fill="#c9895b"/>
    <g fill="#5b345c" opacity="0.65">
      <rect x="90" y="1345" width="220" height="170" rx="90"/>
      <rect x="390" y="1345" width="220" height="170" rx="90"/>
      <rect x="690" y="1345" width="220" height="170" rx="90"/>
      <rect x="990" y="1345" width="220" height="170" rx="90"/>
    </g>

    <!-- Aryabhata (left) and Brahmagupta (right) -->
    <g transform="translate(300, 1025) scale(1.22)">
      {scholar_svg(0, 0, robe_color="#f77f00", trim_color="#ffd166", turban_color="#fcbf49", beard=True, prop="astrolabe")}
    </g>
    <g transform="translate(996, 1025) scale(1.22)">
      {scholar_svg(0, 0, robe_color="#118ab2", trim_color="#ffd166", turban_color="#06d6a0", beard=False, prop="scroll")}
    </g>

    <!-- Huge Hero Golden Zero in Superhero Cape (positioned cleanly above scholars) -->
    {zero_char_svg(648, 535, scale=1.55, cape=True, tilted=-4, glow=True)}
    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scene_5_svg() -> str:
    # Multiplying Superpower: 0 leaps next to 1 -> confetti burst -> 10, 100, 1,000 spiral upward!
    rng = random.Random(505)
    confetti = []
    cols = ["#ff595e", "#ffca3a", "#8ac926", "#1982c4", "#ff99c8", "#ffffff"]
    for i in range(42):
        cx = rng.randint(120, WIDTH - 120)
        cy = rng.randint(240, 1250)
        w = rng.randint(16, 32)
        h = rng.randint(10, 18)
        rot = rng.randint(0, 180)
        confetti.append(f'<rect x="{cx}" y="{cy}" width="{w}" height="{h}" rx="4" fill="{cols[i % len(cols)]}" transform="rotate({rot} {cx} {cy})" opacity="0.9"/>')

    return f"""
    <linearGradient id="bg5" x1="0" y1="0" x2="0.2" y2="1">
      <stop offset="0%" stop-color="#0f3460"/>
      <stop offset="50%" stop-color="#14748f"/>
      <stop offset="100%" stop-color="#0f4c5c"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg5)"/>
    <circle cx="648" cy="860" r="520" fill="url(#goldGlow)" opacity="0.5"/>
    {''.join(confetti)}

    <!-- Spiraling Balloon Numbers 10, 100, 1,000 -->
    <g filter="url(#dropShadow)" font-family="Trebuchet MS, sans-serif" font-weight="900" text-anchor="middle">
      <g transform="translate(300, 585) rotate(-10)">
        <rect x="-135" y="-85" width="270" height="170" rx="50" fill="#ffca3a" stroke="#ffffff" stroke-width="8"/>
        <text x="0" y="38" font-size="112" fill="#4a2100">10</text>
      </g>
      <g transform="translate(940, 480) rotate(8)">
        <rect x="-175" y="-92" width="350" height="184" rx="54" fill="#ff595e" stroke="#ffffff" stroke-width="8"/>
        <text x="0" y="38" font-size="112" fill="#ffffff">100</text>
      </g>
      <g transform="translate(720, 305) scale(0.88)">
        <rect x="-265" y="-105" width="530" height="210" rx="64" fill="#8ac926" stroke="#fff3b0" stroke-width="10"/>
        <text x="0" y="45" font-size="126" fill="#ffffff">1,000!</text>
      </g>
    </g>

    <!-- Friendly 3D "1" Character -->
    <g transform="translate(465, 920)" filter="url(#dropShadow)">
      <path d="M -55 -115 L 15 -165 L 55 -165 L 55 155 L -55 155 L -55 -75 L -90 -50 Z"
            fill="url(#teal3d)" stroke="#d8f3dc" stroke-width="6" stroke-linejoin="round"/>
      <circle cx="-10" cy="-35" r="18" fill="#ffffff"/>
      <circle cx="34" cy="-35" r="18" fill="#ffffff"/>
      <circle cx="-8" cy="-33" r="10" fill="#1d1135"/>
      <circle cx="36" cy="-33" r="10" fill="#1d1135"/>
      <path d="M -10 12 Q 12 34 34 12" stroke="#063936" stroke-width="7" fill="none" stroke-linecap="round"/>
    </g>

    <!-- Leaping Golden Zero -->
    {zero_char_svg(795, 895, scale=1.22, tilted=10, glow=True)}

    <!-- Tara Cheering Below -->
    {tara_svg(648, 1290, scale=1.45, pose="cheering")}
    {sparkles_svg(505, 36, 1450)}
    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scene_6_svg() -> str:
    # Modern World: Binary 0/1 streams launching toy rocket, floating laptop, game controller
    binary_bits = []
    rng = random.Random(606)
    for i in range(42):
        bx = rng.randint(120, WIDTH - 120)
        by = rng.randint(450, 1450)
        bit = "0" if i % 2 == 0 else "1"
        col = "#7bf1a8" if i % 2 == 0 else "#ffd166"
        sz = rng.randint(38, 66)
        binary_bits.append(f'<text x="{bx}" y="{by}" font-family="Consolas, monospace" font-weight="900" font-size="{sz}" fill="{col}" opacity="0.72">{bit}</text>')

    return f"""
    <linearGradient id="bg6" x1="0" y1="0" x2="0.1" y2="1">
      <stop offset="0%" stop-color="#070b24"/>
      <stop offset="55%" stop-color="#17194f"/>
      <stop offset="100%" stop-color="#2c1654"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg6)"/>
    {sparkles_svg(606, 46, 1500, ("#ffffff", "#9bf6ff", "#ffd166"))}
    <!-- Cute Ringed Pastel Planet -->
    <g transform="translate(215, 290) rotate(-18)" opacity="0.88">
      <circle cx="0" cy="0" r="68" fill="#ff9f1c"/>
      <ellipse cx="0" cy="4" rx="120" ry="24" fill="none" stroke="#ffd166" stroke-width="14"/>
    </g>
    {''.join(binary_bits)}

    <!-- Binary Exhaust Streams -->
    <path d="M 648 760 C 560 980, 740 1160, 648 1440" stroke="#7bf1a8" stroke-width="18" fill="none" opacity="0.45" filter="url(#softGlow)"/>
    <path d="M 648 760 C 740 980, 540 1160, 648 1440" stroke="#ffd166" stroke-width="14" fill="none" opacity="0.45" filter="url(#softGlow)"/>

    <!-- Cute Toy Space Rocket -->
    <g transform="translate(648, 490) rotate(-6)" filter="url(#dropShadow)">
      <!-- Flame -->
      <path d="M -52 175 Q 0 320 52 175 Z" fill="#ff9f1c" filter="url(#softGlow)"/>
      <path d="M -28 175 Q 0 265 28 175 Z" fill="#fff3b0"/>
      <!-- Fins -->
      <path d="M -95 90 L -165 190 L -75 170 Z" fill="#ff595e"/>
      <path d="M 95 90 L 165 190 L 75 170 Z" fill="#ff595e"/>
      <!-- Rocket Body -->
      <path d="M 0 -220 C 115 -90, 120 80, 82 180 L -82 180 C -120 80, -115 -90, 0 -220 Z" fill="#f8f9fa" stroke="#ffd166" stroke-width="8"/>
      <path d="M 0 -220 C 55 -160, 82 -105, 92 -60 L -92 -60 C -82 -105, -55 -160, 0 -220 Z" fill="#ff595e"/>
      <!-- Porthole Window -->
      <circle cx="0" cy="25" r="54" fill="#4cc9f0" stroke="#ffb703" stroke-width="12"/>
      <circle cx="-18" cy="8" r="14" fill="#ffffff" opacity="0.7"/>
    </g>

    <!-- Floating Laptop (Left) -->
    <g transform="translate(275, 1030) rotate(-10)" filter="url(#dropShadow)">
      <rect x="-145" y="-105" width="290" height="190" rx="22" fill="#2b2d42" stroke="#4cc9f0" stroke-width="8"/>
      <rect x="-125" y="-85" width="250" height="150" rx="12" fill="#0b132b"/>
      <text x="0" y="10" text-anchor="middle" font-family="Consolas, monospace" font-weight="900" font-size="68" fill="#7bf1a8">01010</text>
      <polygon points="-165,92 165,92 195,135 -195,135" fill="#8d99ae"/>
    </g>

    <!-- Colorful Game Controller (Right) -->
    <g transform="translate(1015, 1020) rotate(11)" filter="url(#dropShadow)">
      <path d="M -145 -45 C -195 -45, -210 85, -145 110 C -95 125, -75 55, 0 55 C 75 55, 95 125, 145 110 C 210 85, 195 -45, 145 -45 Z"
            fill="#7209b7" stroke="#f72585" stroke-width="8"/>
      <!-- D-pad -->
      <rect x="-112" y="-5" width="60" height="22" rx="6" fill="#ffd166"/>
      <rect x="-93" y="-24" width="22" height="60" rx="6" fill="#ffd166"/>
      <!-- Action Buttons -->
      <circle cx="88" cy="-16" r="15" fill="#4cc9f0"/>
      <circle cx="118" cy="12" r="15" fill="#8ac926"/>
      <circle cx="58" cy="12" r="15" fill="#ffca3a"/>
      <circle cx="88" cy="40" r="15" fill="#ff595e"/>
    </g>

    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


def scene_7_svg() -> str:
    # Fun Outro: Golden-hour sky, giant playful "1,000,000..." across upper sky, Tara waving beside smiling Zero
    return f"""
    <linearGradient id="bg7" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#2c1654"/>
      <stop offset="38%" stop-color="#9d4edd"/>
      <stop offset="72%" stop-color="#ff9f1c"/>
      <stop offset="100%" stop-color="#5a189a"/>
    </linearGradient>
    <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg7)"/>
    <circle cx="648" cy="640" r="460" fill="url(#goldGlow)" opacity="0.65"/>
    {sparkles_svg(707, 50, 1550, ("#fff5b8", "#ffd166", "#ffffff", "#9bf6ff"))}

    <!-- Giant Playful "1,000,000..." in Upper Sky -->
    <g transform="translate(648, 355) rotate(-4)" filter="url(#dropShadow)">
      <rect x="-520" y="-125" width="1040" height="250" rx="80" fill="#1d1145" opacity="0.65" stroke="#ffd166" stroke-width="8"/>
      <text x="0" y="45" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="140" fill="#ffd166" stroke="#ffffff" stroke-width="4">1,000,000...</text>
    </g>

    <!-- Tara Waving Happily Next to Smiling Golden Zero -->
    {tara_svg(395, 1085, scale=1.92, pose="waving")}
    {zero_char_svg(925, 1000, scale=1.35, tilted=-6, glow=True)}

    <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    """


SCENE_BUILDERS = [
    (1, scene_1_svg),
    (2, scene_2_svg),
    (3, scene_3_svg),
    (4, scene_4_svg),
    (5, scene_5_svg),
    (6, scene_6_svg),
    (7, scene_7_svg),
]


def render_all_scenes() -> None:
    SCENES_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        for scene_id, builder in SCENE_BUILDERS:
            html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8"/>
<style>
  html, body {{ margin: 0; padding: 0; width: {WIDTH}px; height: {HEIGHT}px; overflow: hidden; background: #000; }}
</style>
</head>
<body>
<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
  {COMMON_DEFS}
  {builder()}
</svg>
</body>
</html>"""
            page.set_content(html, wait_until="load")
            out_png = SCENES_DIR / f"scene_{scene_id}.png"
            page.screenshot(path=str(out_png), type="png")
            print(f"Rendered {out_png}")
        browser.close()


if __name__ == "__main__":
    render_all_scenes()
