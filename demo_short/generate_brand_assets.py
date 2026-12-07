"""Generate Tiny Genius brand assets (avatar logos & transparent video watermark) via Playwright SVG."""

from __future__ import annotations

import random
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
BRAND_DIR = ROOT_DIR / "assets" / "brand"


SHARED_DEFS = """
<defs>
  <radialGradient id="cosmicBg" cx="50%" cy="44%" r="62%">
    <stop offset="0%" stop-color="#272c7a"/>
    <stop offset="58%" stop-color="#14184a"/>
    <stop offset="100%" stop-color="#080a24"/>
  </radialGradient>
  <radialGradient id="bulbAura" cx="50%" cy="50%" r="50%">
    <stop offset="0%" stop-color="#fff3b0" stop-opacity="0.88"/>
    <stop offset="48%" stop-color="#ffb703" stop-opacity="0.34"/>
    <stop offset="100%" stop-color="#ffb703" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="bulbGold" x1="0.2" y1="0.08" x2="0.85" y2="0.95">
    <stop offset="0%" stop-color="#fff9c4"/>
    <stop offset="32%" stop-color="#ffd54f"/>
    <stop offset="72%" stop-color="#ff9f1c"/>
    <stop offset="100%" stop-color="#d96b00"/>
  </linearGradient>
  <linearGradient id="brassBase" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0%" stop-color="#a86d24"/>
    <stop offset="45%" stop-color="#ffd166"/>
    <stop offset="100%" stop-color="#8c5414"/>
  </linearGradient>
  <linearGradient id="capSaffron" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0%" stop-color="#ffb703"/>
    <stop offset="100%" stop-color="#e85d04"/>
  </linearGradient>
  <linearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0%" stop-color="#48e5d8" stop-opacity="0.25"/>
    <stop offset="35%" stop-color="#48e5d8" stop-opacity="0.92"/>
    <stop offset="65%" stop-color="#ffd166" stop-opacity="0.92"/>
    <stop offset="100%" stop-color="#48e5d8" stop-opacity="0.25"/>
  </linearGradient>
  <linearGradient id="ribbonGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0%" stop-color="#ff9f1c"/>
    <stop offset="50%" stop-color="#f77f00"/>
    <stop offset="100%" stop-color="#d62828"/>
  </linearGradient>
  <filter id="softShadow" x="-25%" y="-25%" width="160%" height="160%">
    <feDropShadow dx="0" dy="12" stdDeviation="14" flood-color="#050616" flood-opacity="0.5"/>
  </filter>
  <filter id="glow" x="-40%" y="-40%" width="180%" height="180%">
    <feGaussianBlur stdDeviation="14" result="blur"/>
    <feMerge>
      <feMergeNode in="blur"/>
      <feMergeNode in="SourceGraphic"/>
    </feMerge>
  </filter>
</defs>
"""


def _stars_svg(seed: int, count: int = 34, size: int = 1024) -> str:
    rng = random.Random(seed)
    parts: list[str] = []
    cols = ("#fff5b8", "#ffd166", "#8ecae6", "#ffffff")
    for i in range(count):
        x = rng.randint(75, size - 75)
        y = rng.randint(75, size - 75)
        r = rng.uniform(5, 16)
        col = cols[i % len(cols)]
        op = rng.uniform(0.45, 0.95)
        if i % 3 == 0:
            s = r * 1.4
            parts.append(
                f'<path d="M{x},{y-s} Q{x},{y} {x+s},{y} Q{x},{y} {x},{y+s} '
                f'Q{x},{y} {x-s},{y} Q{x},{y} {x},{y-s} Z" fill="{col}" opacity="{op:.2f}"/>'
            )
        else:
            parts.append(f'<circle cx="{x}" cy="{y}" r="{r*0.48:.1f}" fill="{col}" opacity="{op*0.8:.2f}"/>')
    return "\n".join(parts)


def _mascot_svg(cx: float, cy: float, scale: float = 1.0, show_ring: bool = True) -> str:
    ring_back = ""
    ring_front = ""
    if show_ring:
        ring_back = """
        <g transform="rotate(-16)">
          <path d="M -275 18 A 275 72 0 0 1 275 18" fill="none" stroke="url(#ringGrad)" stroke-width="18" stroke-linecap="round"/>
        </g>
        """
        ring_front = """
        <g transform="rotate(-16)">
          <path d="M -275 18 A 275 72 0 0 0 275 18" fill="none" stroke="url(#ringGrad)" stroke-width="18" stroke-linecap="round"/>
        </g>
        """
    return f"""
    <g transform="translate({cx},{cy}) scale({scale})" filter="url(#softShadow)">
      <circle cx="0" cy="-20" r="270" fill="url(#bulbAura)"/>
      {ring_back}

      <!-- Lightbulb Glass Head -->
      <path d="M 0 -205 C 120 -205, 175 -118, 175 -20 C 175 55, 118 98, 92 150 L -92 150 C -118 98, -175 55, -175 -20 C -175 -118, -120 -205, 0 -205 Z"
            fill="url(#bulbGold)" stroke="#fff7c2" stroke-width="6"/>
      <!-- Glossy 3D Highlight -->
      <path d="M -112 -98 A 132 132 0 0 1 65 -148" fill="none" stroke="#ffffff" stroke-width="14" stroke-linecap="round" opacity="0.65"/>

      <!-- Brass Screw Base -->
      <rect x="-86" y="148" width="172" height="28" rx="14" fill="url(#brassBase)" stroke="#703e06" stroke-width="4"/>
      <rect x="-78" y="180" width="156" height="26" rx="13" fill="url(#brassBase)" stroke="#703e06" stroke-width="4"/>
      <path d="M -46 210 L 46 210 C 34 236, -34 236, -46 210 Z" fill="#8c5414"/>

      <!-- Tiny Saffron Graduation Cap -->
      <g transform="translate(18, -196) rotate(8)">
        <path d="M -92 18 L 92 18 L 78 52 Q 0 68 -78 52 Z" fill="#c94a00" stroke="#ffd166" stroke-width="4"/>
        <polygon points="0,-38 148,10 0,46 -148,10" fill="url(#capSaffron)" stroke="#fff3b0" stroke-width="5" stroke-linejoin="round"/>
        <circle cx="0" cy="4" r="10" fill="#fff3b0"/>
        <path d="M 0 4 Q 95 16 118 76" fill="none" stroke="#ffd166" stroke-width="7" stroke-linecap="round"/>
        <ellipse cx="118" cy="84" rx="11" ry="18" fill="#ffd166"/>
      </g>

      <!-- Cute Expressive Eyes -->
      <g transform="translate(0, -18)">
        <ellipse cx="-54" cy="0" rx="28" ry="32" fill="#ffffff"/>
        <ellipse cx="54" cy="0" rx="28" ry="32" fill="#ffffff"/>
        <circle cx="-50" cy="3" r="17" fill="#1d1638"/>
        <circle cx="58" cy="3" r="17" fill="#1d1638"/>
        <circle cx="-56" cy="-5" r="7" fill="#ffffff"/>
        <circle cx="52" cy="-5" r="7" fill="#ffffff"/>
        <circle cx="-44" cy="10" r="3" fill="#ffffff"/>
        <circle cx="64" cy="10" r="3" fill="#ffffff"/>

        <!-- Turquoise Round Explorer Glasses -->
        <circle cx="-54" cy="0" r="46" fill="#48e5d8" fill-opacity="0.14" stroke="#2ec4b6" stroke-width="12"/>
        <circle cx="54" cy="0" r="46" fill="#48e5d8" fill-opacity="0.14" stroke="#2ec4b6" stroke-width="12"/>
        <path d="M -8 -2 Q 0 -10 8 -2" fill="none" stroke="#2ec4b6" stroke-width="11" stroke-linecap="round"/>
        <line x1="-100" y1="-4" x2="-135" y2="-16" stroke="#2ec4b6" stroke-width="10" stroke-linecap="round"/>
        <line x1="100" y1="-4" x2="135" y2="-16" stroke="#2ec4b6" stroke-width="10" stroke-linecap="round"/>
      </g>

      <!-- Rosy Cheeks & Happy Smile -->
      <ellipse cx="-96" cy="40" rx="18" ry="10" fill="#ff758f" opacity="0.6"/>
      <ellipse cx="96" cy="40" rx="18" ry="10" fill="#ff758f" opacity="0.6"/>
      <path d="M -34 44 Q 0 80 34 44" fill="none" stroke="#6b3400" stroke-width="9" stroke-linecap="round"/>

      {ring_front}
    </g>
    """


def build_logo_svg() -> str:
    # 1024x1024 Square Profile Logo (centered inside circular avatar crop zone)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
      {SHARED_DEFS}
      <rect width="1024" height="1024" fill="url(#cosmicBg)"/>
      <!-- Subtle Circular Avatar Guide Halo -->
      <circle cx="512" cy="512" r="445" fill="none" stroke="#ffd166" stroke-width="5" opacity="0.22"/>
      {_stars_svg(901, 36, 1024)}
      {_mascot_svg(512, 435, scale=1.22, show_ring=True)}

      <!-- Crisp TINY GENIUS Ribbon Banner -->
      <g transform="translate(512, 770)" filter="url(#softShadow)">
        <path d="M -315 -42 L -275 0 L -315 42 L -230 42 L -230 -42 Z" fill="#b51d1d"/>
        <path d="M 315 -42 L 275 0 L 315 42 L 230 42 L 230 -42 Z" fill="#b51d1d"/>
        <rect x="-255" y="-52" width="510" height="104" rx="28" fill="url(#ribbonGrad)" stroke="#fff3b0" stroke-width="6"/>
        <text x="0" y="18" text-anchor="middle" font-family="Trebuchet MS, Comic Sans MS, sans-serif" font-weight="900" font-size="60" letter-spacing="3" fill="#ffffff">TINY GENIUS</text>
      </g>
    </svg>"""


def build_avatar_icon_svg() -> str:
    # 1024x1024 Pure Icon (no text, ideal for tiny profile icon crops)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
      {SHARED_DEFS}
      <rect width="1024" height="1024" fill="url(#cosmicBg)"/>
      <circle cx="512" cy="512" r="450" fill="none" stroke="#48e5d8" stroke-width="6" opacity="0.24"/>
      {_stars_svg(902, 34, 1024)}
      {_mascot_svg(512, 515, scale=1.48, show_ring=True)}
    </svg>"""


def build_watermark_svg() -> str:
    # 340x86 Transparent RGBA Watermark Pill
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="340" height="86" viewBox="0 0 340 86">
      {SHARED_DEFS}
      <rect x="3" y="3" width="334" height="80" rx="40" fill="#0b0e28" fill-opacity="0.74" stroke="#ffd166" stroke-opacity="0.82" stroke-width="3"/>
      {_mascot_svg(52, 44, scale=0.145, show_ring=False)}
      <text x="98" y="54" font-family="Trebuchet MS, Comic Sans MS, sans-serif" font-weight="900" font-size="34" fill="#ffffff">Tiny</text>
      <text x="176" y="54" font-family="Trebuchet MS, Comic Sans MS, sans-serif" font-weight="900" font-size="34" fill="#ffd166">Genius</text>
    </svg>"""


def render_brand_assets() -> None:
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        ("tiny_genius_logo.png", 1024, 1024, build_logo_svg(), False),
        ("tiny_genius_avatar_icon.png", 1024, 1024, build_avatar_icon_svg(), False),
        ("tiny_genius_watermark.png", 340, 86, build_watermark_svg(), True),
    ]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for filename, w, h, svg, transparent in specs:
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
            bg_css = "transparent" if transparent else "#000"
            html = (
                f"<!doctype html><html><body style='margin:0;padding:0;overflow:hidden;background:{bg_css};'>"
                f"{svg}</body></html>"
            )
            page.set_content(html, wait_until="load")
            out_path = BRAND_DIR / filename
            page.screenshot(path=str(out_path), type="png", omit_background=transparent)
            page.close()
            print(f"Generated {out_path} ({w}x{h}, transparent={transparent})")
        browser.close()


if __name__ == "__main__":
    render_brand_assets()
