"""Props & stage-set SVG builders for Zinker Stickman Storytime.

Strict style rules:
- MAX 2 colored accent props per frame (enforced via PropColorBudget).
- Allowed accent palette:
  - scarf:     #FF6B35 (Tangerine Pop)
  - notebook:  #2D9CDB (Sky Story Blue)
  - paper_hat: #27AE60 (Mint Sprout Green)
  - umbrella*: #F2C94C (Sunny Wonder Yellow)
- Black-ink props use #111318 (6-8px stroke) + #FFFFFF / #E5E7EB only.
"""

from __future__ import annotations

import html
import math
from typing import Iterable

INK_COLOR = "#111318"
PAPER_WHITE = "#FFFFFF"
INK_MIST = "#E5E7EB"
FLOOR_LINE_COLOR = "#D8DCE3"

MAX_COLORED_PROPS = 2

ACCENT_COLORS: dict[str, str] = {
    "scarf": "#FF6B35",
    "notebook": "#2D9CDB",
    "notebook_blueprint": "#2D9CDB",
    "paper_hat": "#27AE60",
    "paper_glider": "#27AE60",
    "paper_pancake": "#27AE60",
    "umbrella_closed": "#F2C94C",
    "umbrella_open": "#F2C94C",
    "umbrella_boat": "#F2C94C",
    "bandana": "#8B5CF6",
    "backpack": "#FF6B35",
    "report_card_low": "#2D9CDB",
    "report_card_high": "#F2C94C",
    "pencil": "#F2C94C",
    "homework_paper": "#FFFFFF",
}

COLORED_PROP_NAMES = frozenset(ACCENT_COLORS.keys())


class PropColorBudget:
    """Enforces the strict <= 2 colored accent props per frame rule."""

    def __init__(self, max_colors: int = MAX_COLORED_PROPS) -> None:
        self.max_colors = max_colors
        self.used_colors: list[str] = []

    def claim_fill(self, prop_name: str, allow_color: bool = True) -> str:
        key = normalize_prop_name(prop_name)
        if not allow_color or key not in ACCENT_COLORS:
            return PAPER_WHITE
        color = ACCENT_COLORS[key]
        if color in self.used_colors:
            return color
        if len(self.used_colors) < self.max_colors:
            self.used_colors.append(color)
            return color
        return PAPER_WHITE


def normalize_prop_name(prop: str | None) -> str:
    if not prop:
        return ""
    p = prop.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "umbrella": "umbrella_closed",
        "yellow_umbrella": "umbrella_closed",
        "closed_umbrella": "umbrella_closed",
        "open_umbrella": "umbrella_open",
        "umbrella_inverted": "umbrella_boat",
        "inverted_umbrella": "umbrella_boat",
        "boat": "umbrella_boat",
        "hat": "paper_hat",
        "paper_boat_hat": "paper_hat",
        "mint_hat": "paper_hat",
        "glider": "paper_glider",
        "hat_glider": "paper_glider",
        "canyon_glider": "paper_glider",
        "flat_paper": "paper_pancake",
        "unfolded_hat": "paper_pancake",
        "pancake_paper": "paper_pancake",
        "book": "notebook",
        "blue_notebook": "notebook",
        "blueprint": "notebook_blueprint",
        "wing_diagram": "notebook_blueprint",
        "glider_blueprint": "notebook_blueprint",
        "tangerine_scarf": "scarf",
        "orange_scarf": "scarf",
        "spark": "bandana",
        "headband": "bandana",
        "violet_bandana": "bandana",
        "purple_bandana": "bandana",
        "sparkles": "idea_sparkles",
        "sparkle": "idea_sparkles",
        "school_bag": "backpack",
        "bag": "backpack",
        "homework": "homework_paper",
        "exam_low": "report_card_low",
        "exam_high": "report_card_high",
        "quiz": "report_card_high",
        "idea": "idea_sparkles",
        "wind": "wind_lines",
        "breeze": "wind_lines",
        "canyon": "canyon_gap",
        "gap": "canyon_gap",
        "ribbon": "finish_ribbon",
        "tower": "blocks",
    }
    return aliases.get(p, p)


def build_prop_svg(
    prop_name: str,
    *,
    x: float,
    y: float,
    scale: float = 1.0,
    facing: int = 1,
    phase: float = 0.0,
    colored: bool = True,
    bend: float = 0.0,
    show_arrows: bool = False,
    budget: PropColorBudget | None = None,
    scene_context: str = "",
    allow_llm: bool = True,
) -> str:
    """Build an SVG `<g>` for a character or stage prop at `(x, y)`."""
    name = normalize_prop_name(prop_name)
    if not name:
        return ""

    dir_sign = -1 if facing < 0 else 1
    tau = 2.0 * math.pi * (phase % 1.0)
    fill_color = budget.claim_fill(name, colored) if budget else (
        ACCENT_COLORS.get(name, PAPER_WHITE) if colored else PAPER_WHITE
    )

    if name == "scarf":
        # Neck loop + 2 fluttering quadratic-Bezier tails trailing opposite facing
        flutter1 = math.sin(tau * 2.0) * 8.0
        flutter2 = math.cos(tau * 2.0) * 6.0
        tail_dir = -dir_sign
        return (
            f'<g class="prop prop-scarf" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<path d="M 0 2 Q {tail_dir * 26:.1f} {16 + flutter1:.1f} {tail_dir * 52:.1f} {14 + flutter2:.1f} '
            f'Q {tail_dir * 28:.1f} {26 + flutter1:.1f} 0 12 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<path d="M 0 6 Q {tail_dir * 20:.1f} {24 - flutter2:.1f} {tail_dir * 38:.1f} {34 + flutter1:.1f} '
            f'Q {tail_dir * 18:.1f} {34 - flutter2:.1f} -4 14 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<ellipse cx="0" cy="6" rx="17" ry="8.5" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="7.0"/>'
            f'</g>'
        )

    if name == "notebook":
        return (
            f'<g class="prop prop-notebook" transform="translate({x:.1f}, {y:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate(-10)">'
            f'<rect x="-24" y="-30" width="48" height="60" rx="8" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'<line x1="-14" y1="-28" x2="-14" y2="28" stroke="{INK_COLOR}" stroke-width="5.0"/>'
            f'<line x1="-4" y1="-12" x2="14" y2="-12" stroke="{PAPER_WHITE}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<line x1="-4" y1="0" x2="14" y2="0" stroke="{PAPER_WHITE}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<line x1="-4" y1="12" x2="10" y2="12" stroke="{PAPER_WHITE}" stroke-width="4.5" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "notebook_blueprint":
        # Open sky-blue notebook spread showing crisp symmetric paper-glider wing diagram (L = R)
        tilt = -4.0 + math.sin(tau) * 1.5
        return (
            f'<g class="prop prop-notebook-blueprint" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f}) rotate({tilt:.2f})">'
            # Outer sky-blue cover with #FCFBF7 halo
            f'<rect x="-72" y="-48" width="144" height="96" rx="11" fill="{fill_color}" '
            f'stroke="#FCFBF7" stroke-width="12.0" stroke-linejoin="round"/>'
            f'<rect x="-72" y="-48" width="144" height="96" rx="11" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="6.5" stroke-linejoin="round"/>'
            # Crisp open white pages inside cover
            f'<rect x="-63" y="-39" width="60" height="78" rx="5" fill="{PAPER_WHITE}" '
            f'stroke="{INK_COLOR}" stroke-width="4.5" stroke-linejoin="round"/>'
            f'<rect x="3" y="-39" width="60" height="78" rx="5" fill="{PAPER_WHITE}" '
            f'stroke="{INK_COLOR}" stroke-width="4.5" stroke-linejoin="round"/>'
            # Center spine line
            f'<line x1="0" y1="-42" x2="0" y2="42" stroke="{INK_COLOR}" stroke-width="5.0" stroke-linecap="round"/>'
            # Symmetrical triangle glider wings spanning across the spread
            f'<polygon points="0,-29 -52,12 0,4" fill="#DDF3FF" stroke="{INK_COLOR}" stroke-width="4.8" stroke-linejoin="round"/>'
            f'<polygon points="0,-29 52,12 0,4" fill="#DDF3FF" stroke="{INK_COLOR}" stroke-width="4.8" stroke-linejoin="round"/>'
            # Center fold dashed guide
            f'<line x1="0" y1="-31" x2="0" y2="16" stroke="{INK_COLOR}" stroke-width="3.5" stroke-dasharray="6 5" stroke-linecap="round"/>'
            # Symmetry equality tick marks on left & right wings
            f'<line x1="-29" y1="-12" x2="-23" y2="-4" stroke="{INK_COLOR}" stroke-width="4.2" stroke-linecap="round"/>'
            f'<line x1="29" y1="-12" x2="23" y2="-4" stroke="{INK_COLOR}" stroke-width="4.2" stroke-linecap="round"/>'
            # Clear L = R label for instant muted readability
            f'<text x="-33" y="31" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" '
            f'font-weight="900" font-size="19" fill="{INK_COLOR}">L</text>'
            f'<text x="0" y="31" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" '
            f'font-weight="900" font-size="19" fill="{INK_COLOR}">=</text>'
            f'<text x="33" y="31" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" '
            f'font-weight="900" font-size="19" fill="{INK_COLOR}">R</text>'
            f'</g>'
        )

    if name == "paper_pancake":
        # Flat unfolded crisp mint-green origami square with center fold crease & wobble flutter
        flutter = math.sin(tau * 2.5) * 6.0
        tilt = -8.0 + math.cos(tau * 2.0) * 9.0
        return (
            f'<g class="prop prop-paper-pancake" transform="translate({x:.1f}, {y + flutter:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate({tilt:.2f})">'
            f'<polygon points="-52,-18 32,-26 52,18 -32,26" fill="{fill_color}" '
            f'stroke="#FCFBF7" stroke-width="14.0" stroke-linejoin="round"/>'
            f'<polygon points="-52,-18 32,-26 52,18 -32,26" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            # Crisp unfolded center crease & soft white highlight fold
            f'<line x1="-10" y1="-22" x2="10" y2="22" stroke="#FFFFFF" stroke-opacity="0.78" stroke-width="4.5" stroke-dasharray="8 6" stroke-linecap="round"/>'
            f'<line x1="-38" y1="2" x2="38" y2="-2" stroke="{INK_COLOR}" stroke-opacity="0.32" stroke-width="3.2" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "bandana":
        flutter1 = math.sin(tau * 2.0) * 6.0
        flutter2 = math.cos(tau * 2.0) * 5.0
        tail_dir = -dir_sign
        return (
            f'<g class="prop prop-bandana" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<path d="M {tail_dir * 34:.1f} 0 Q {tail_dir * 52:.1f} {flutter1:.1f} {tail_dir * 68:.1f} {8 + flutter2:.1f}" '
            f'fill="none" stroke="#FCFBF7" stroke-width="15" stroke-linecap="round"/>'
            f'<path d="M {tail_dir * 34:.1f} 0 Q {tail_dir * 52:.1f} {flutter1:.1f} {tail_dir * 68:.1f} {8 + flutter2:.1f}" '
            f'fill="none" stroke="{INK_COLOR}" stroke-width="9" stroke-linecap="round"/>'
            f'<path d="M {tail_dir * 34:.1f} 0 Q {tail_dir * 52:.1f} {flutter1:.1f} {tail_dir * 68:.1f} {8 + flutter2:.1f}" '
            f'fill="none" stroke="{fill_color}" stroke-width="5" stroke-linecap="round"/>'
            f'<path d="M -38 0 Q 0 10 38 0" fill="none" stroke="#FCFBF7" stroke-width="16" stroke-linecap="round"/>'
            f'<path d="M -38 0 Q 0 10 38 0" fill="none" stroke="{INK_COLOR}" stroke-width="11" stroke-linecap="round"/>'
            f'<path d="M -38 0 Q 0 10 38 0" fill="none" stroke="{fill_color}" stroke-width="6.5" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "paper_glider":
        # Wide (x: -185..185) crisp #27AE60 mint-green origami paper glider wing craft for 2-3 canyon riders
        bob = math.sin(tau * 1.3) * 4.5
        tilt = -2.5 + math.cos(tau * 1.3) * 1.6
        return (
            f'<g class="prop prop-paper-glider" transform="translate({x:.1f}, {y + bob:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate({tilt:.2f})">'
            # Back wing depth lip
            f'<path d="M -175 2 L 0 -16 L 180 10 L 0 14 Z" fill="#1E8C4C" stroke="#FCFBF7" stroke-width="14" stroke-linejoin="round"/>'
            f'<path d="M -175 2 L 0 -16 L 180 10 L 0 14 Z" fill="#1E8C4C" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linejoin="round"/>'
            # Main wide folded glider hull & swept front wing
            f'<path d="M -185 8 Q -85 18 0 12 Q 90 18 185 10 L 134 46 Q 0 64 -142 44 Z" '
            f'fill="{fill_color}" stroke="#FCFBF7" stroke-width="15" stroke-linejoin="round"/>'
            f'<path d="M -185 8 Q -85 18 0 12 Q 90 18 185 10 L 134 46 Q 0 64 -142 44 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="8.0" stroke-linejoin="round"/>'
            # Underbody origami keel & crisp paper crease lines
            f'<path d="M -102 44 L 0 68 L 106 44" fill="#1E8C4C" stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'<path d="M -142 16 L 132 32 M -120 32 L 150 18" stroke="#FFFFFF" stroke-opacity="0.72" stroke-width="3.8" stroke-linecap="round" fill="none"/>'
            f'<path d="M -185 8 L -196 -14 L -142 10" fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'</g>'
        )

    if name == "paper_hat":
        # Classic folded origami boat hat perched cleanly above the head
        bob = math.sin(tau) * 2.0
        return (
            f'<g class="prop prop-paper-hat" transform="translate({x:.1f}, {y - 12 + bob:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate(6)">'
            f'<polygon points="-46,16 46,16 32,-6 -32,-6" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'<polygon points="-24,-6 0,-38 24,-6" fill="{fill_color}" '
            f'stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'</g>'
        )

    if name == "umbrella_closed":
        # Held at the J-handle (y~10) pointing downward/forward to stay clear of heads;
        # can flex gently into a rubbery C-curve during Beat 2 noodle pole-vault
        bend_px = bend * 52.0
        grip_y = 10.0
        tip_y = 132.0
        return (
            f'<g class="prop prop-umbrella-closed" transform="translate({x:.1f}, {y:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate(-12 0 {grip_y:.1f})">'
            f'<path d="M 0 {grip_y:.1f} Q {bend_px:.1f} 72 0 {tip_y:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round" fill="none"/>'
            f'<path d="M 0 {grip_y:.1f} Q 0 {grip_y - 16:.1f} 15 {grip_y - 14:.1f} '
            f'Q 22 {grip_y - 12:.1f} 20 {grip_y - 2:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round" fill="none"/>'
            f'<path d="M -18 34 Q {bend_px * 0.35:.1f} 28 18 34 L 0 120 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linejoin="round"/>'
            f'</g>'
        )

    if name == "umbrella_open":
        # Pivot around hand grip (0, 58) tilted forward so canopy clears the head circle cleanly
        sway = math.sin(tau) * 4.0
        return (
            f'<g class="prop prop-umbrella-open" transform="translate({x:.1f}, {y:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f}) rotate({14.0 + sway:.1f} 0 58)">'
            f'<line x1="0" y1="-138" x2="0" y2="58" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round"/>'
            f'<path d="M 0 58 Q 0 74 15 72 Q 22 70 20 60" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round" fill="none"/>'
            f'<path d="M -84 -72 Q 0 -158 84 -72 Q 56 -84 28 -72 Q 0 -84 -28 -72 Q -56 -84 -84 -72 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="8.0" stroke-linejoin="round"/>'
            f'<path d="M -28 -72 Q -12 -118 0 -130 M 28 -72 Q 12 -118 0 -130" '
            f'stroke="{INK_COLOR}" stroke-width="4.5" fill="none" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "umbrella_boat":
        # Inverted wide sunny-yellow bowl boat floating on the puddle (wide enough for 3 spaced riders)
        bob = math.sin(tau * 1.5) * 4.0
        tilt = math.cos(tau * 1.5) * 1.8
        return (
            f'<g class="prop prop-umbrella-boat" transform="translate({x:.1f}, {y + bob:.1f}) scale({scale:.3f}) rotate({tilt:.2f})">'
            f'<line x1="0" y1="88" x2="0" y2="-34" stroke="#FCFBF7" stroke-width="14.5" stroke-linecap="round"/>'
            f'<path d="M 0 -34 Q 0 -50 16 -48 Q 24 -46 22 -36" stroke="#FCFBF7" stroke-width="14.5" stroke-linecap="round" fill="none"/>'
            f'<line x1="0" y1="88" x2="0" y2="-34" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round"/>'
            f'<path d="M 0 -34 Q 0 -50 16 -48 Q 24 -46 22 -36" stroke="{INK_COLOR}" stroke-width="7.5" stroke-linecap="round" fill="none"/>'
            f'<path d="M -235 0 Q 0 140 235 0 Q 156 14 78 0 Q 0 14 -78 0 Q -156 14 -235 0 Z" '
            f'fill="{fill_color}" stroke="#FCFBF7" stroke-width="15.0" stroke-linejoin="round"/>'
            f'<path d="M -235 0 Q 0 140 235 0 Q 156 14 78 0 Q 0 14 -78 0 Q -156 14 -235 0 Z" '
            f'fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="8.5" stroke-linejoin="round"/>'
            f'<path d="M -78 0 Q -34 66 0 82 M 78 0 Q 34 66 0 82" '
            f'stroke="{INK_COLOR}" stroke-width="4.5" fill="none" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "puddle":
        # Giant black-ink puddle with soft water sheen, ripples + optional upward buoyancy arrows
        r_pulse = math.sin(tau * 2.0) * 8.0
        arrows_svg = ""
        if show_arrows:
            arr_bob = math.sin(tau * 2.5) * 5.0
            for ax in (-82.0, 82.0):
                arrows_svg += (
                    f'<g transform="translate({ax:.1f}, {38 + arr_bob:.1f})">'
                    f'<line x1="0" y1="34" x2="0" y2="-8" stroke="#FCFBF7" stroke-width="13.5" stroke-linecap="round"/>'
                    f'<polyline points="-13,6 0,-10 13,6" stroke="#FCFBF7" stroke-width="13.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
                    f'<line x1="0" y1="34" x2="0" y2="-8" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linecap="round"/>'
                    f'<polyline points="-13,6 0,-10 13,6" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
                    f'</g>'
                )
        return (
            f'<g class="prop prop-puddle" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<ellipse cx="0" cy="14" rx="{290 + r_pulse * 0.4:.1f}" ry="38" '
            f'fill="#E4F4FF" fill-opacity="0.88" stroke="#FCFBF7" stroke-width="14.5"/>'
            f'<ellipse cx="0" cy="14" rx="{290 + r_pulse * 0.4:.1f}" ry="38" '
            f'fill="none" stroke="{INK_COLOR}" stroke-width="8.0"/>'
            f'<ellipse cx="0" cy="14" rx="{215 + r_pulse:.1f}" ry="24" '
            f'fill="none" stroke="{INK_COLOR}" stroke-width="4.0" stroke-dasharray="28 18" stroke-linecap="round"/>'
            f'<path d="M -110 14 Q -50 4 0 14 Q 50 24 110 14" stroke="{INK_COLOR}" stroke-width="4.5" '
            f'stroke-linecap="round" fill="none"/>'
            f'{arrows_svg}'
            f'</g>'
        )

    if name == "lily_pad":
        return (
            f'<g class="prop prop-lily-pad" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<path d="M 38 -8 A 44 18 0 1 1 20 -16 L 0 0 Z" '
            f'fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'<line x1="-18" y1="2" x2="-4" y2="0" stroke="{INK_COLOR}" stroke-width="4.0" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "idea_sparkles":
        pop = 0.85 + 0.2 * abs(math.sin(tau * 2.0))
        return (
            f'<g class="prop prop-idea-sparkles" transform="translate({x:.1f}, {y:.1f}) scale({scale * pop:.3f})">'
            f'<line x1="0" y1="-14" x2="0" y2="-44" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linecap="round"/>'
            f'<line x1="-22" y1="-8" x2="-42" y2="-30" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linecap="round"/>'
            f'<line x1="22" y1="-8" x2="42" y2="-30" stroke="{INK_COLOR}" stroke-width="6.5" stroke-linecap="round"/>'
            f'<path d="M 0 -58 L 5 -47 L 16 -42 L 5 -37 L 0 -26 L -5 -37 L -16 -42 L -5 -47 Z" fill="{INK_COLOR}"/>'
            f'</g>'
        )

    if name == "canyon_gap":
        return (
            f'<g class="prop prop-canyon-gap" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            # Soft sandstone earth edge highlights matching background_engine.py cliffs
            f'<path d="M -420 10 L -148 10 L -132 54 L -116 122 L -420 122 Z" fill="#E7BA98" opacity="0.45"/>'
            f'<path d="M 420 10 L 148 10 L 132 54 L 116 122 L 420 122 Z" fill="#E7BA98" opacity="0.45"/>'
            # Stepped grassy turf cliff rims
            f'<path d="M -590 -4 L -145 -4 Q -138 6 -144 16 L -590 16 Z" fill="#A5D98E"/>'
            f'<path d="M 145 -4 L 590 -4 L 590 16 L 144 16 Q 138 6 145 -4 Z" fill="#A5D98E"/>'
            f'<path d="M -590 12 L -150 12" stroke="#8CCB7A" stroke-width="5.0" stroke-linecap="round"/>'
            f'<path d="M 150 12 L 590 12" stroke="#8CCB7A" stroke-width="5.0" stroke-linecap="round"/>'
            # Clean halo + ink cliff outlines (no hatch ticks)
            f'<path d="M -590 0 L -145 0 L -126 52 L -108 122" stroke="#FCFBF7" stroke-width="15.0" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<path d="M 590 0 L 145 0 L 126 52 L 108 122" stroke="#FCFBF7" stroke-width="15.0" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<path d="M -590 0 L -145 0 L -126 52 L -108 122" stroke="{INK_COLOR}" stroke-width="8.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<path d="M 590 0 L 145 0 L 126 52 L 108 122" stroke="{INK_COLOR}" stroke-width="8.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'</g>'
        )

    if name == "finish_ribbon":
        wave = math.sin(tau * 2.0) * 10.0
        return (
            f'<g class="prop prop-finish-ribbon" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<line x1="-120" y1="0" x2="-120" y2="-190" stroke="{INK_COLOR}" stroke-width="8.5" stroke-linecap="round"/>'
            f'<line x1="120" y1="0" x2="120" y2="-190" stroke="{INK_COLOR}" stroke-width="8.5" stroke-linecap="round"/>'
            f'<circle cx="-120" cy="-196" r="10" fill="{INK_COLOR}"/>'
            f'<circle cx="120" cy="-196" r="10" fill="{INK_COLOR}"/>'
            f'<path d="M -120 -150 Q 0 {-135 + wave:.1f} 120 -150 L 120 -124 Q 0 {-109 + wave:.1f} -120 -124 Z" '
            f'fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.0" stroke-linejoin="round"/>'
            f'</g>'
        )

    if name == "cookie":
        return (
            f'<g class="prop prop-cookie" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<circle cx="0" cy="0" r="34" fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.5"/>'
            f'<circle cx="-12" cy="-10" r="4.5" fill="{INK_COLOR}"/>'
            f'<circle cx="11" cy="-8" r="4.0" fill="{INK_COLOR}"/>'
            f'<circle cx="-6" cy="13" r="4.5" fill="{INK_COLOR}"/>'
            f'<circle cx="14" cy="11" r="3.8" fill="{INK_COLOR}"/>'
            f'<line x1="-30" y1="0" x2="30" y2="0" stroke="{INK_COLOR}" stroke-width="3.5" stroke-dasharray="6 6"/>'
            f'<line x1="0" y1="-30" x2="0" y2="30" stroke="{INK_COLOR}" stroke-width="3.5" stroke-dasharray="6 6"/>'
            f'</g>'
        )

    if name == "blocks":
        wobble = math.sin(tau * 2.0) * 5.0
        return (
            f'<g class="prop prop-blocks" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<rect x="-32" y="-52" width="64" height="52" rx="6" fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.5"/>'
            f'<g transform="rotate({wobble * 0.6:.2f} 0 -52)">'
            f'<rect x="-28" y="-106" width="56" height="52" rx="6" fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.5"/>'
            f'<g transform="rotate({wobble:.2f} 0 -106)">'
            f'<rect x="-24" y="-158" width="48" height="50" rx="6" fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="7.5"/>'
            f'</g></g></g>'
        )

    if name == "backpack":
        return (
            f'<g class="prop prop-backpack" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
            f'<rect x="-34" y="-44" width="68" height="78" rx="22" fill="{fill_color}" stroke="#FCFBF7" stroke-width="14.0"/>'
            f'<rect x="-34" y="-44" width="68" height="78" rx="22" fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="7.5"/>'
            f'<path d="M -28 -8 Q 0 12 28 -8" fill="none" stroke="{INK_COLOR}" stroke-width="6.0" stroke-linecap="round"/>'
            f'<rect x="-22" y="2" width="44" height="24" rx="8" fill="#FFFFFF" stroke="{INK_COLOR}" stroke-width="5.5"/>'
            f'<line x1="-8" y1="-2" x2="8" y2="-2" stroke="{INK_COLOR}" stroke-width="6.0" stroke-linecap="round"/>'
            f'</g>'
        )

    if name == "homework_paper":
        return (
            f'<g class="prop prop-homework" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f}) rotate(-8)">'
            f'<rect x="-28" y="-36" width="56" height="72" rx="6" fill="#FFFFFF" stroke="#FCFBF7" stroke-width="14.0"/>'
            f'<rect x="-28" y="-36" width="56" height="72" rx="6" fill="#FFFFFF" stroke="{INK_COLOR}" stroke-width="6.5"/>'
            f'<text x="0" y="-12" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" font-weight="900" font-size="18" fill="#2D9CDB">HW</text>'
            f'<line x1="-16" y1="2" x2="16" y2="2" stroke="{INK_COLOR}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<line x1="-16" y1="16" x2="12" y2="16" stroke="{INK_COLOR}" stroke-width="4.5" stroke-linecap="round"/>'
            f'</g>'
        )

    if name in ("report_card_high", "report_card_low"):
        score_txt = "97/100" if name == "report_card_high" else "36/100"
        badge_col = "#27AE60" if name == "report_card_high" else "#FF6B35"
        grade_txt = "A+" if name == "report_card_high" else "PASS!"
        return (
            f'<g class="prop prop-{name}" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f}) rotate(-6)">'
            f'<rect x="-42" y="-52" width="84" height="104" rx="10" fill="#FFFFFF" stroke="#FCFBF7" stroke-width="15.0"/>'
            f'<rect x="-42" y="-52" width="84" height="104" rx="10" fill="#FFFFFF" stroke="{INK_COLOR}" stroke-width="7.0"/>'
            f'<text x="0" y="-14" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" font-weight="900" font-size="22" fill="{INK_COLOR}">{score_txt}</text>'
            f'<rect x="-28" y="0" width="56" height="28" rx="8" fill="{badge_col}" stroke="{INK_COLOR}" stroke-width="4.0"/>'
            f'<text x="0" y="20" text-anchor="middle" font-family="Trebuchet MS, Arial, sans-serif" font-weight="900" font-size="18" fill="#FFFFFF">{grade_txt}</text>'
            f'</g>'
        )

    if name == "pencil":
        return (
            f'<g class="prop prop-pencil" transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f}) rotate(-28)">'
            f'<rect x="-36" y="-8" width="60" height="16" rx="4" fill="{fill_color}" stroke="#FCFBF7" stroke-width="13.0"/>'
            f'<rect x="-36" y="-8" width="60" height="16" rx="4" fill="{fill_color}" stroke="{INK_COLOR}" stroke-width="6.0"/>'
            f'<polygon points="24,-8 44,0 24,8" fill="#FCE4C8" stroke="{INK_COLOR}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<circle cx="42" cy="0" r="3" fill="{INK_COLOR}"/>'
            f'</g>'
        )

    if name == "wind_lines":
        shift = (phase % 1.0) * 32.0
        return (
            f'<g class="prop prop-wind-lines" transform="translate({x + shift:.1f}, {y:.1f}) scale({scale:.3f})" '
            f'stroke="{INK_COLOR}" stroke-width="5.5" stroke-linecap="round" fill="none">'
            f'<path d="M -90 -24 Q -20 -42 50 -20 Q 82 -10 74 -28 Q 66 -42 52 -32"/>'
            f'<path d="M -70 8 Q 10 -6 86 12 Q 112 20 100 34 Q 88 42 78 30"/>'
            f'<path d="M -110 34 Q -30 28 32 40"/>'
            f'</g>'
        )

    if name not in {"none", "null", "n_a", "skid_dust", "confetti_stars"}:
        from stickman.animation.asset_brain import resolve_stage_object

        obj_svg = resolve_stage_object(name, allow_llm=allow_llm, scene_context=scene_context)
        if obj_svg:
            return (
                f'<g class="prop prop-object prop-{name}" '
                f'transform="translate({x:.1f}, {y:.1f}) scale({scale * dir_sign:.3f}, {scale:.3f})">'
                f'{obj_svg}</g>'
            )

    return ""


def build_stage_props_svg(
    stage_setup: str | None,
    *,
    phase: float = 0.0,
    ground_y: float = 1180.0,
    budget: PropColorBudget | None = None,
    include_boat: bool = True,
) -> dict[str, str]:
    """Build background and foreground stage environment props for `stage_setup` tags.

    Returns dict `{ "back_svg": str, "front_svg": str, "hide_center_floor": bool }`.
    """
    tag = (stage_setup or "").strip().lower()
    back_parts: list[str] = []
    front_parts: list[str] = []
    hide_center_floor = False

    if "puddle" in tag:
        show_arrows = "arrow" in tag or "buoyancy" in tag or "float" in tag
        back_parts.append(
            build_prop_svg(
                "puddle",
                x=540.0,
                y=ground_y - 4.0,
                scale=1.18,
                phase=phase,
                show_arrows=show_arrows,
                budget=budget,
            )
        )
        back_parts.append(
            build_prop_svg("lily_pad", x=255.0, y=ground_y + 18.0, scale=0.85, phase=phase, budget=budget)
        )

    if include_boat and ("boat" in tag or "umbrella_boat" in tag):
        front_parts.append(
            build_prop_svg(
                "umbrella_boat",
                x=540.0,
                y=ground_y - 42.0,
                scale=1.24,
                phase=phase,
                colored=True,
                budget=budget,
            )
        )

    if "canyon" in tag or "gap" in tag:
        hide_center_floor = True
        back_parts.append(
            build_prop_svg("canyon_gap", x=590.0, y=ground_y, scale=1.0, phase=phase, budget=budget)
        )

    if "wind" in tag or "breeze" in tag:
        front_parts.append(
            build_prop_svg("wind_lines", x=430.0, y=ground_y - 320.0, scale=1.2, phase=phase, budget=budget)
        )

    if "blocks" in tag or "tower" in tag:
        back_parts.append(
            build_prop_svg("blocks", x=680.0, y=ground_y, scale=1.35, phase=phase, budget=budget)
        )

    if "ribbon" in tag or "finish" in tag:
        back_parts.append(
            build_prop_svg("finish_ribbon", x=740.0, y=ground_y, scale=1.15, phase=phase, budget=budget)
        )

    if "cookie" in tag:
        front_parts.append(
            build_prop_svg("cookie", x=540.0, y=ground_y - 48.0, scale=1.25, phase=phase, budget=budget)
        )

    return {
        "back_svg": "".join(back_parts),
        "front_svg": "".join(front_parts),
        "hide_center_floor": hide_center_floor,
    }


def build_speech_bubble_svg(
    text: str,
    *,
    tip_x: float,
    tip_y: float,
    box_x: float | None = None,
    box_y: float | None = None,
) -> str:
    """Build a crisp white comic speech bubble clamped inside x:[175..905], y:[265..920]."""
    clean = " ".join(str(text or "").strip().split())
    if not clean:
        return ""

    # Wrap cleanly into 1 or 2 balanced lines for phone readability
    lines: list[str]
    if len(clean) <= 22 or " " not in clean:
        lines = [clean]
    else:
        words = clean.split(" ")
        best_split = len(words) // 2
        best_diff = 10**6
        for idx in range(1, len(words)):
            l1 = " ".join(words[:idx])
            l2 = " ".join(words[idx:])
            diff = abs(len(l1) - len(l2)) + max(0, max(len(l1), len(l2)) - 22) * 4
            if diff < best_diff:
                best_diff = diff
                best_split = idx
        lines = [" ".join(words[:best_split]), " ".join(words[best_split:])]

    max_chars = max(len(line) for line in lines)
    font_size = 30 if max_chars <= 20 else 27
    char_w = font_size * 0.56
    box_w = max(186.0, min(460.0, max_chars * char_w + 58.0))
    box_h = 70.0 if len(lines) == 1 else 104.0
    half_w = box_w * 0.5
    half_h = box_h * 0.5
    corner_r = min(28.0, half_h - 4.0)

    x_min, x_max = 175.0, 905.0
    y_min, y_max = 265.0, 920.0

    raw_cx = float(tip_x) if box_x is None else float(box_x)
    if box_y is None:
        raw_cy = min(float(tip_y) - 74.0 - half_h, y_max - 36.0 - half_h)
    else:
        raw_cy = float(box_y)

    cx = max(x_min + half_w, min(x_max - half_w, raw_cx))
    cy = max(y_min + half_h, min(y_max - half_h, raw_cy))

    rx0 = cx - half_w
    rx1 = cx + half_w
    ry0 = cy - half_h
    ry1 = cy + half_h

    # Aim tail pointer directly at (tip_x, tip_y) while staying inside safe bounds
    tail_on_bottom = float(tip_y) >= cy
    tail_cx = max(rx0 + corner_r + 24.0, min(rx1 - corner_r - 24.0, float(tip_x)))
    base_l = max(rx0 + corner_r + 8.0, tail_cx - 17.0)
    base_r = min(rx1 - corner_r - 8.0, tail_cx + 17.0)

    if tail_on_bottom:
        tx = max(x_min + 6.0, min(x_max - 6.0, float(tip_x)))
        raw_ty = min(y_max, max(ry1 + 22.0, float(tip_y) - 6.0))
        if float(tip_y) > y_max and float(tip_y) > ry1 + 1.0:
            frac = (y_max - ry1) / (float(tip_y) - ry1)
            tx = max(x_min + 6.0, min(x_max - 6.0, tail_cx + (float(tip_x) - tail_cx) * frac))
            raw_ty = y_max
        ty = raw_ty
        bubble_path = (
            f"M {rx0 + corner_r:.1f} {ry0:.1f} "
            f"H {rx1 - corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx1:.1f} {ry0 + corner_r:.1f} "
            f"V {ry1 - corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx1 - corner_r:.1f} {ry1:.1f} "
            f"H {base_r:.1f} L {tx:.1f} {ty:.1f} L {base_l:.1f} {ry1:.1f} "
            f"H {rx0 + corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx0:.1f} {ry1 - corner_r:.1f} "
            f"V {ry0 + corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx0 + corner_r:.1f} {ry0:.1f} Z"
        )
    else:
        tx = max(x_min + 6.0, min(x_max - 6.0, float(tip_x)))
        ty = max(y_min, min(ry0 - 22.0, float(tip_y) + 6.0))
        bubble_path = (
            f"M {rx0 + corner_r:.1f} {ry0:.1f} "
            f"H {base_l:.1f} L {tx:.1f} {ty:.1f} L {base_r:.1f} {ry0:.1f} "
            f"H {rx1 - corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx1:.1f} {ry0 + corner_r:.1f} "
            f"V {ry1 - corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx1 - corner_r:.1f} {ry1:.1f} "
            f"H {rx0 + corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx0:.1f} {ry1 - corner_r:.1f} "
            f"V {ry0 + corner_r:.1f} "
            f"A {corner_r:.1f} {corner_r:.1f} 0 0 1 {rx0 + corner_r:.1f} {ry0:.1f} Z"
        )

    if len(lines) == 1:
        text_svg = (
            f'<text x="{cx:.1f}" y="{cy + font_size * 0.35:.1f}" text-anchor="middle" '
            f'font-family="Trebuchet MS, Comic Sans MS, Arial, sans-serif" font-weight="900" '
            f'font-size="{font_size}" fill="{INK_COLOR}">{html.escape(lines[0])}</text>'
        )
    else:
        text_svg = (
            f'<text x="{cx:.1f}" y="{cy - 8.0:.1f}" text-anchor="middle" '
            f'font-family="Trebuchet MS, Comic Sans MS, Arial, sans-serif" font-weight="900" '
            f'font-size="{font_size}" fill="{INK_COLOR}">{html.escape(lines[0])}</text>'
            f'<text x="{cx:.1f}" y="{cy + font_size - 2.0:.1f}" text-anchor="middle" '
            f'font-family="Trebuchet MS, Comic Sans MS, Arial, sans-serif" font-weight="900" '
            f'font-size="{font_size}" fill="{INK_COLOR}">{html.escape(lines[1])}</text>'
        )

    return (
        f'<g class="speech-bubble">'
        f'<path d="{bubble_path}" transform="translate(4, 6)" fill="{INK_COLOR}" opacity="0.18"/>'
        f'<path d="{bubble_path}" fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="5.0" stroke-linejoin="round"/>'
        f'{text_svg}'
        f'</g>'
    )
