"""Pure eye + mouth SVG expression builders for Zinker Stickman Storytime.

Strict style rules:
- Deep charcoal ink (#111318) and white catchlights (#FFFFFF) only.
- 8 canonical expressions: curious, joy, wonder, determined, oops, kind, think, sleepy.
- STRICTLY ZERO eyebrows, noses, ears, blush blobs, tears, or injury marks.
"""

from __future__ import annotations

import re

INK_COLOR = "#111318"
PAPER_WHITE = "#FFFFFF"

EXPRESSIONS: tuple[str, ...] = (
    "curious",
    "joy",
    "wonder",
    "determined",
    "oops",
    "kind",
    "think",
    "sleepy",
)

_EXPRESSION_ALIASES: dict[str, str] = {
    "curious": "curious",
    "tilt": "curious",
    "head_tilt": "curious",
    "joy": "joy",
    "pure_joy": "joy",
    "giggle": "joy",
    "happy": "joy",
    "celebrate": "joy",
    "wonder": "wonder",
    "whoa": "wonder",
    "whoa_wonder": "wonder",
    "amazed": "wonder",
    "surprised": "wonder",
    "determined": "determined",
    "ready": "determined",
    "confident": "determined",
    "oops": "oops",
    "silly_oops": "oops",
    "confused": "oops",
    "uh_oh": "oops",
    "kind": "kind",
    "gentle_kindness": "kind",
    "warm": "kind",
    "smile": "kind",
    "think": "think",
    "think_pause": "think",
    "thinking": "think",
    "sleepy": "sleepy",
    "cozy": "sleepy",
    "slow_blink": "sleepy",
    "calm": "sleepy",
}


def normalize_expression(expr: str | None) -> str:
    """Map any expression label or alias cleanly to one of the 8 canonical names."""
    if not expr:
        return "kind"
    cleaned = re.sub(r"[^a-z0-9]+", "_", expr.strip().lower()).strip("_")
    if cleaned in _EXPRESSION_ALIASES:
        return _EXPRESSION_ALIASES[cleaned]
    for key, canonical in _EXPRESSION_ALIASES.items():
        if key in cleaned:
            return canonical
    return "kind"


def _mouth_talk_scale(talk_open: float) -> float:
    return 1.0 + 0.35 * max(0.0, min(1.0, talk_open))


def build_expression_svg(
    expr: str,
    *,
    face_scale: float = 1.0,
    facing: int = 1,
    blink: bool = False,
    talk_open: float = 0.0,
) -> str:
    """Return SVG `<g>` markup containing ONLY eyes and mouth centered at (0, 0).

    Args:
        expr: Expression name or alias (mapped to the 8 canonical expressions).
        face_scale: Scale multiplier for eye/mouth sizing (e.g. Boing uses larger eyes).
        facing: 1 (facing right) or -1 (facing left), shifts gaze subtly.
        blink: When True, temporarily draws peaceful closed-line blink eyes.
        talk_open: 0.0..1.0 subtle speech animation pulse on mouth.
    """
    name = normalize_expression(expr)
    dir_sign = -1 if facing < 0 else 1
    gaze_x = dir_sign * 4.0
    m_scale = _mouth_talk_scale(talk_open)

    # Eye spacing and vertical placement relative to head center (0, 0)
    lx = -18.0 + gaze_x
    rx = 18.0 + gaze_x
    ey = -6.0
    my = 19.0

    eyes_svg = ""
    mouth_svg = ""

    if blink and name != "sleepy":
        eyes_svg = (
            f'<path d="M {lx - 9:.1f} {ey:.1f} Q {lx:.1f} {ey + 3:.1f} {lx + 9:.1f} {ey:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.5" stroke-linecap="round" fill="none"/>'
            f'<path d="M {rx - 9:.1f} {ey:.1f} Q {rx:.1f} {ey + 3:.1f} {rx + 9:.1f} {ey:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.5" stroke-linecap="round" fill="none"/>'
        )
    elif name == "curious":
        # One eye 1.15x taller oval than the other + tiny tilted 'o' mouth
        left_ry = 8.0 * 1.15 if dir_sign > 0 else 8.0
        right_ry = 8.0 if dir_sign > 0 else 8.0 * 1.15
        eyes_svg = (
            f'<ellipse cx="{lx:.1f}" cy="{ey:.1f}" rx="6.5" ry="{left_ry:.2f}" fill="{INK_COLOR}"/>'
            f'<ellipse cx="{rx:.1f}" cy="{ey:.1f}" rx="6.5" ry="{right_ry:.2f}" fill="{INK_COLOR}"/>'
            f'<circle cx="{lx + 2:.1f}" cy="{ey - 2.5:.1f}" r="2.0" fill="{PAPER_WHITE}"/>'
            f'<circle cx="{rx + 2:.1f}" cy="{ey - 2.5:.1f}" r="2.0" fill="{PAPER_WHITE}"/>'
        )
    elif name == "joy":
        # Upward crescent eyes (∩ ∩)
        eyes_svg = (
            f'<path d="M {lx - 9:.1f} {ey + 3:.1f} Q {lx:.1f} {ey - 9:.1f} {lx + 9:.1f} {ey + 3:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="6.0" stroke-linecap="round" fill="none"/>'
            f'<path d="M {rx - 9:.1f} {ey + 3:.1f} Q {rx:.1f} {ey - 9:.1f} {rx + 9:.1f} {ey + 3:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="6.0" stroke-linecap="round" fill="none"/>'
        )
    elif name == "wonder":
        # Huge round eyes (1.4x) with crisp white inner dot catchlights
        r_big = 10.5
        eyes_svg = (
            f'<circle cx="{lx:.1f}" cy="{ey - 1:.1f}" r="{r_big:.1f}" fill="{INK_COLOR}"/>'
            f'<circle cx="{rx:.1f}" cy="{ey - 1:.1f}" r="{r_big:.1f}" fill="{INK_COLOR}"/>'
            f'<circle cx="{lx + 3.2:.1f}" cy="{ey - 4.2:.1f}" r="3.4" fill="{PAPER_WHITE}"/>'
            f'<circle cx="{rx + 3.2:.1f}" cy="{ey - 4.2:.1f}" r="3.4" fill="{PAPER_WHITE}"/>'
        )
    elif name == "determined":
        # Gently squished horizontal-oval eyes (0.75x height)
        eyes_svg = (
            f'<ellipse cx="{lx:.1f}" cy="{ey:.1f}" rx="8.0" ry="5.5" fill="{INK_COLOR}"/>'
            f'<ellipse cx="{rx:.1f}" cy="{ey:.1f}" rx="8.0" ry="5.5" fill="{INK_COLOR}"/>'
        )
    elif name == "oops":
        # Mismatched blink eyes (one tiny dot, one full oval)
        if dir_sign > 0:
            eyes_svg = (
                f'<circle cx="{lx:.1f}" cy="{ey + 1:.1f}" r="3.8" fill="{INK_COLOR}"/>'
                f'<ellipse cx="{rx:.1f}" cy="{ey - 1:.1f}" rx="7.2" ry="9.5" fill="{INK_COLOR}"/>'
                f'<circle cx="{rx + 2.2:.1f}" cy="{ey - 3.5:.1f}" r="2.3" fill="{PAPER_WHITE}"/>'
            )
        else:
            eyes_svg = (
                f'<ellipse cx="{lx:.1f}" cy="{ey - 1:.1f}" rx="7.2" ry="9.5" fill="{INK_COLOR}"/>'
                f'<circle cx="{lx + 2.2:.1f}" cy="{ey - 3.5:.1f}" r="2.3" fill="{PAPER_WHITE}"/>'
                f'<circle cx="{rx:.1f}" cy="{ey + 1:.1f}" r="3.8" fill="{INK_COLOR}"/>'
            )
    elif name == "kind":
        # Relaxed soft-round eyes
        eyes_svg = (
            f'<circle cx="{lx:.1f}" cy="{ey:.1f}" r="6.8" fill="{INK_COLOR}"/>'
            f'<circle cx="{rx:.1f}" cy="{ey:.1f}" r="6.8" fill="{INK_COLOR}"/>'
            f'<circle cx="{lx + 2.2:.1f}" cy="{ey - 2.2:.1f}" r="2.1" fill="{PAPER_WHITE}"/>'
            f'<circle cx="{rx + 2.2:.1f}" cy="{ey - 2.2:.1f}" r="2.1" fill="{PAPER_WHITE}"/>'
        )
    elif name == "think":
        # Eyes drifted to upper-right inside head circle
        tx_l = -12.0
        tx_r = 22.0
        ty = -14.0
        eyes_svg = (
            f'<circle cx="{tx_l:.1f}" cy="{ty:.1f}" r="6.2" fill="{INK_COLOR}"/>'
            f'<circle cx="{tx_r:.1f}" cy="{ty:.1f}" r="6.2" fill="{INK_COLOR}"/>'
            f'<circle cx="{tx_l + 2.0:.1f}" cy="{ty - 2.0:.1f}" r="1.9" fill="{PAPER_WHITE}"/>'
            f'<circle cx="{tx_r + 2.0:.1f}" cy="{ty - 2.0:.1f}" r="1.9" fill="{PAPER_WHITE}"/>'
        )
    else:  # sleepy
        # Horizontal closed-line eyes (— —)
        eyes_svg = (
            f'<line x1="{lx - 8.5:.1f}" y1="{ey + 1:.1f}" x2="{lx + 8.5:.1f}" y2="{ey + 1:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.5" stroke-linecap="round"/>'
            f'<line x1="{rx - 8.5:.1f}" y1="{ey + 1:.1f}" x2="{rx + 8.5:.1f}" y2="{ey + 1:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.5" stroke-linecap="round"/>'
        )

    # Mouth shapes (pure black ink, zero eyebrows/noses/ears)
    mx = gaze_x * 0.9
    if name == "curious":
        # Tiny tilted 'o' mouth
        mouth_svg = (
            f'<ellipse cx="{mx + dir_sign * 4:.1f}" cy="{my:.1f}" rx="4.5" ry="{5.2 * m_scale:.2f}" '
            f'transform="rotate({dir_sign * 14} {mx + dir_sign * 4:.1f} {my:.1f})" '
            f'stroke="{INK_COLOR}" stroke-width="4.5" fill="none"/>'
        )
    elif name == "joy":
        # Wide D-shaped open smile
        h_open = 13.0 * m_scale
        mouth_svg = (
            f'<path d="M {mx - 16:.1f} {my - 2:.1f} L {mx + 16:.1f} {my - 2:.1f} '
            f'Q {mx + 15:.1f} {my + h_open:.1f} {mx:.1f} {my + h_open:.1f} '
            f'Q {mx - 15:.1f} {my + h_open:.1f} {mx - 16:.1f} {my - 2:.1f} Z" '
            f'fill="{INK_COLOR}" stroke="{INK_COLOR}" stroke-width="4.0" stroke-linejoin="round"/>'
        )
    elif name == "wonder":
        # Big 'O' mouth
        mouth_svg = (
            f'<ellipse cx="{mx:.1f}" cy="{my + 2:.1f}" rx="8.5" ry="{10.5 * m_scale:.2f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.0" fill="{INK_COLOR}"/>'
        )
    elif name == "determined":
        # Confident small upward smirk
        smirk_dir = dir_sign
        mouth_svg = (
            f'<path d="M {mx - 10:.1f} {my + 1:.1f} Q {mx + smirk_dir * 3:.1f} {my + 5:.1f} '
            f'{mx + 12 * smirk_dir:.1f} {my - 4:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.0" stroke-linecap="round" fill="none"/>'
        )
        if talk_open > 0.25:
            mouth_svg = (
                f'<path d="M {mx - 10:.1f} {my:.1f} Q {mx:.1f} {my + 9 * m_scale:.1f} {mx + 11:.1f} {my - 2:.1f}" '
                f'stroke="{INK_COLOR}" stroke-width="5.0" stroke-linecap="round" fill="none"/>'
            )
    elif name == "oops":
        # Wavy '~' mouth
        mouth_svg = (
            f'<path d="M {mx - 13:.1f} {my + 1:.1f} Q {mx - 6.5:.1f} {my - 5:.1f} {mx:.1f} {my + 1:.1f} '
            f'Q {mx + 6.5:.1f} {my + 7:.1f} {mx + 13:.1f} {my + 1:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.0" stroke-linecap="round" fill="none"/>'
        )
    elif name == "kind":
        # Warm rounded U smile
        mouth_svg = (
            f'<path d="M {mx - 12:.1f} {my - 2:.1f} Q {mx:.1f} {my + 11 * m_scale:.1f} {mx + 12:.1f} {my - 2:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.2" stroke-linecap="round" fill="none"/>'
        )
    elif name == "think":
        # Tiny flat off-center dash mouth
        tx_m = mx + 6.0
        mouth_svg = (
            f'<line x1="{tx_m - 7:.1f}" y1="{my + 1:.1f}" x2="{tx_m + 7:.1f}" y2="{my:.1f}" '
            f'stroke="{INK_COLOR}" stroke-width="5.0" stroke-linecap="round"/>'
        )
    else:  # sleepy
        # Tiny peaceful yawn 'o' or soft smile
        if talk_open > 0.2:
            mouth_svg = (
                f'<ellipse cx="{mx:.1f}" cy="{my + 2:.1f}" rx="5.0" ry="6.5" '
                f'stroke="{INK_COLOR}" stroke-width="4.5" fill="none"/>'
            )
        else:
            mouth_svg = (
                f'<path d="M {mx - 7:.1f} {my:.1f} Q {mx:.1f} {my + 5:.1f} {mx + 7:.1f} {my:.1f}" '
                f'stroke="{INK_COLOR}" stroke-width="4.5" stroke-linecap="round" fill="none"/>'
            )

    if abs(face_scale - 1.0) > 1e-3:
        return f'<g class="expr expr-{name}" transform="scale({face_scale:.3f})">{eyes_svg}{mouth_svg}</g>'
    return f'<g class="expr expr-{name}">{eyes_svg}{mouth_svg}</g>'
