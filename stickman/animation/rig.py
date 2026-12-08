"""Smooth quadratic-Bezier rubber-hose stick figure rig builder.

Characters (distinct silhouettes per Series Bible):
- Zink:   1.00x scale, round head (r=58), bouncy agile posture
- Plum:   1.25x scale, taller oval head (rx=52, ry=64), calm upright posture
- Boing:  0.75x scale, 12-deg joyful forward lean, large saucer eyes
- Pebble: 0.85x scale, wide steady stance, slightly wider head (rx=60, ry=54)
- Spark:  0.92x scale, round head (r=55), clever tinkerer posture

All strokes use deep charcoal ink (#111318), 10-14px stroke width (12px base),
round caps/joins, and strictly zero fingers, shoes, eyebrows, or noses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from stickman.animation.expressions import INK_COLOR, PAPER_WHITE, build_expression_svg

SHADOW_COLOR = "#111318"
HALO_COLOR = "#FCFBF7"
SMEAR_OPACITY = "0.35"

POSES: tuple[str, ...] = (
    "idle",
    "run",
    "jump",
    "crouch",
    "wave",
    "think",
    "sit",
    "point",
    "paddle",
    "high_five",
    "hold_prop",
)


@dataclass(frozen=True)
class CharacterSpec:
    name: str
    scale: float
    head_rx: float
    head_ry: float
    base_lean_deg: float
    face_scale: float
    stance_width: float
    stroke_width: float


CHARACTER_SPECS: dict[str, CharacterSpec] = {
    "Zink": CharacterSpec(
        name="Zink",
        scale=1.00,
        head_rx=58.0,
        head_ry=58.0,
        base_lean_deg=2.0,
        face_scale=1.00,
        stance_width=32.0,
        stroke_width=12.0,
    ),
    "Plum": CharacterSpec(
        name="Plum",
        scale=1.25,
        head_rx=52.0,
        head_ry=64.0,
        base_lean_deg=0.0,
        face_scale=0.95,
        stance_width=28.0,
        stroke_width=11.0,
    ),
    "Boing": CharacterSpec(
        name="Boing",
        scale=0.75,
        head_rx=58.0,
        head_ry=56.0,
        base_lean_deg=12.0,
        face_scale=1.18,
        stance_width=30.0,
        stroke_width=13.5,
    ),
    "Pebble": CharacterSpec(
        name="Pebble",
        scale=0.85,
        head_rx=60.0,
        head_ry=54.0,
        base_lean_deg=0.0,
        face_scale=0.98,
        stance_width=44.0,
        stroke_width=13.0,
    ),
    "Spark": CharacterSpec(
        name="Spark",
        scale=0.92,
        head_rx=55.0,
        head_ry=55.0,
        base_lean_deg=2.0,
        face_scale=1.00,
        stance_width=32.0,
        stroke_width=12.0,
    ),
}


def get_character_spec(name: str) -> CharacterSpec:
    for key, spec in CHARACTER_SPECS.items():
        if key.lower() == (name or "").strip().lower():
            return spec
    return CHARACTER_SPECS["Zink"]


def _qpath(p0: tuple[float, float], ctrl: tuple[float, float], p1: tuple[float, float]) -> str:
    return f"M {p0[0]:.1f} {p0[1]:.1f} Q {ctrl[0]:.1f} {ctrl[1]:.1f} {p1[0]:.1f} {p1[1]:.1f}"


def _mid_ctrl(
    p0: tuple[float, float],
    p1: tuple[float, float],
    bend_x: float = 0.0,
    bend_y: float = 0.0,
) -> tuple[float, float]:
    return ((p0[0] + p1[0]) * 0.5 + bend_x, (p0[1] + p1[1]) * 0.5 + bend_y)


def _normalize_pose(pose: str | None) -> str:
    p = (pose or "idle").strip().lower().replace("-", "_").replace(" ", "_")
    if p in POSES:
        return p
    aliases = {
        "walk": "run",
        "dash": "run",
        "sprint": "run",
        "skid": "crouch",
        "stop": "crouch",
        "hop": "jump",
        "float": "jump",
        "cheer": "wave",
        "celebrate": "high_five",
        "ponder": "think",
        "cross_legged": "sit",
        "row": "paddle",
        "hold": "hold_prop",
        "reach": "point",
    }
    return aliases.get(p, "idle")


def build_character_svg(
    character: str,
    *,
    x: float,
    y: float,
    pose: str = "idle",
    expr: str = "kind",
    facing: int = 1,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    phase: float = 0.0,
    lean_deg: float | None = None,
    blink: bool = False,
    talk_open: float = 0.0,
    ground_y: float = 1180.0,
    include_shadow: bool = True,
) -> dict[str, Any]:
    """Build a complete quadratic-Bezier rubber-hose stickman SVG `<g>` and anchor points.

    Coordinates `(x, y)` represent the character's foot baseline position.
    Positive `facing` (+1) faces right; `-1` faces left.
    Returns dict with keys: `svg`, `shadow_svg`, `anchors` (world coordinates).
    """
    spec = get_character_spec(character)
    p_name = _normalize_pose(pose)
    dir_sign = -1 if facing < 0 else 1
    tau = 2.0 * math.pi * (phase % 1.0)
    bob = math.sin(tau)

    # Local skeleton landmarks (character facing right in local coords; mirrored via scale(dir_sign, 1))
    sw = spec.stance_width
    hip = (0.0, -112.0)
    shoulder = (4.0, -210.0)
    torso_ctrl = (-3.0, -162.0)
    head_c = (6.0, -274.0)
    head_tilt = 0.0

    # Default feet & hands
    l_foot = (-sw, 0.0)
    r_foot = (sw, 0.0)
    l_leg_bend = (-10.0, -4.0)
    r_leg_bend = (10.0, -4.0)

    l_hand = (-48.0, -138.0 + 4.0 * bob)
    r_hand = (52.0, -138.0 - 4.0 * bob)
    l_arm_bend = (-24.0, 12.0)
    r_arm_bend = (24.0, 12.0)

    extra_fx = ""

    if p_name == "idle":
        breathe = 3.0 * bob
        shoulder = (4.0, -210.0 + breathe)
        head_c = (6.0, -274.0 + breathe)
        l_hand = (-44.0, -136.0 + breathe * 0.8)
        r_hand = (48.0, -136.0 - breathe * 0.8)

    elif p_name == "run":
        stride = math.sin(tau)
        lift_l = max(0.0, -math.cos(tau)) * 28.0
        lift_r = max(0.0, math.cos(tau)) * 28.0
        bounce = abs(math.cos(tau)) * -10.0
        hip = (0.0, -110.0 + bounce)
        shoulder = (14.0, -206.0 + bounce)
        torso_ctrl = (2.0, -158.0 + bounce)
        head_c = (18.0, -270.0 + bounce)

        l_foot = (-46.0 * stride - 6.0, -lift_l)
        r_foot = (46.0 * stride + 6.0, -lift_r)
        l_leg_bend = (18.0 * abs(stride), -8.0)
        r_leg_bend = (18.0 * abs(stride), -8.0)

        l_hand = (44.0 * stride - 6.0, -152.0 + bounce - 14.0 * abs(stride))
        r_hand = (-44.0 * stride + 10.0, -152.0 + bounce - 14.0 * abs(stride))
        l_arm_bend = (-18.0, 18.0)
        r_arm_bend = (-18.0, 18.0)
        # Subtle motion smear arcs behind feet
        extra_fx = (
            f'<path d="M -68 -24 Q -92 -28 -108 -18" stroke="{INK_COLOR}" '
            f'stroke-width="4.5" stroke-opacity="{SMEAR_OPACITY}" stroke-linecap="round" fill="none"/>'
            f'<path d="M -56 -8 Q -84 -10 -102 -4" stroke="{INK_COLOR}" '
            f'stroke-width="4.0" stroke-opacity="{SMEAR_OPACITY}" stroke-linecap="round" fill="none"/>'
        )

    elif p_name == "jump":
        hip = (0.0, -116.0)
        shoulder = (6.0, -218.0)
        head_c = (8.0, -284.0)
        l_foot = (-34.0, -24.0 + 6.0 * bob)
        r_foot = (38.0, -32.0 - 6.0 * bob)
        l_leg_bend = (-24.0, 8.0)
        r_leg_bend = (26.0, 8.0)
        l_hand = (-62.0, -252.0 + 8.0 * bob)
        r_hand = (68.0, -258.0 - 8.0 * bob)
        l_arm_bend = (-20.0, 26.0)
        r_arm_bend = (20.0, 26.0)

    elif p_name == "crouch":
        hip = (-4.0, -76.0)
        shoulder = (12.0, -162.0)
        torso_ctrl = (-8.0, -120.0)
        head_c = (16.0, -224.0)
        l_foot = (-sw * 1.25, 0.0)
        r_foot = (sw * 1.25, 0.0)
        l_leg_bend = (-32.0, -18.0)
        r_leg_bend = (34.0, -18.0)
        l_hand = (-50.0, -110.0)
        r_hand = (64.0, -116.0)
        l_arm_bend = (-16.0, 14.0)
        r_arm_bend = (18.0, 14.0)

    elif p_name == "wave":
        wave_ang = math.sin(tau * 2.0) * 18.0
        shoulder = (4.0, -210.0 + 2.0 * bob)
        head_c = (6.0, -274.0 + 2.0 * bob)
        head_tilt = -5.0 * bob
        l_hand = (-42.0, -138.0)
        r_hand = (66.0 + wave_ang, -272.0 + abs(wave_ang) * 0.3)
        r_arm_bend = (28.0, 18.0)

    elif p_name == "think":
        shoulder = (2.0, -208.0)
        head_c = (6.0, -272.0)
        head_tilt = -6.0
        l_foot = (-22.0, 0.0)
        r_foot = (26.0, 0.0)
        l_hand = (-32.0, -128.0)
        l_arm_bend = (-22.0, 6.0)
        # Right hand curved gently to chin
        r_hand = (24.0, -222.0)
        r_arm_bend = (34.0, 16.0)

    elif p_name == "sit":
        hip = (0.0, -34.0)
        shoulder = (2.0, -132.0 + 2.0 * bob)
        torso_ctrl = (-6.0, -84.0)
        head_c = (4.0, -196.0 + 2.0 * bob)
        # Crossed/relaxed seated legs resting neatly on ground
        l_foot = (-34.0, -4.0)
        r_foot = (34.0, -4.0)
        l_leg_bend = (-20.0, -12.0)
        r_leg_bend = (20.0, -12.0)
        l_hand = (-40.0, -58.0)
        r_hand = (42.0, -58.0)
        l_arm_bend = (-16.0, 12.0)
        r_arm_bend = (16.0, 12.0)

    elif p_name == "point":
        shoulder = (8.0, -210.0)
        torso_ctrl = (0.0, -162.0)
        head_c = (10.0, -274.0)
        l_hand = (-36.0, -130.0)
        l_arm_bend = (-18.0, 8.0)
        r_hand = (92.0, -218.0 + 4.0 * bob)
        r_arm_bend = (6.0, -12.0)

    elif p_name == "paddle":
        row_x = math.cos(tau * 1.5) * 24.0
        row_y = math.sin(tau * 1.5) * 16.0
        hip = (0.0, -32.0)
        shoulder = (8.0 + row_x * 0.25, -124.0)
        torso_ctrl = (-2.0, -78.0)
        head_c = (10.0 + row_x * 0.3, -188.0)
        # Compact seated legs tucked inside the umbrella boat
        l_foot = (-18.0, -8.0)
        r_foot = (20.0, -8.0)
        l_leg_bend = (-8.0, -10.0)
        r_leg_bend = (10.0, -10.0)
        l_hand = (44.0 + row_x, -86.0 + row_y)
        r_hand = (62.0 + row_x, -92.0 + row_y)
        l_arm_bend = (16.0, 14.0)
        r_arm_bend = (20.0, 14.0)

    elif p_name == "high_five":
        shoulder = (6.0, -214.0)
        head_c = (8.0, -278.0)
        l_hand = (-40.0, -142.0)
        r_hand = (58.0, -288.0 + 4.0 * bob)
        r_arm_bend = (24.0, 12.0)

    elif p_name == "hold_prop":
        shoulder = (4.0, -210.0 + 2.0 * bob)
        head_c = (6.0, -274.0 + 2.0 * bob)
        l_hand = (-38.0, -138.0)
        r_hand = (78.0, -168.0 + 3.0 * bob)
        r_arm_bend = (14.0, 20.0)

    # Limb paths
    torso_path = _qpath(hip, torso_ctrl, shoulder)
    l_leg_path = _qpath(hip, _mid_ctrl(hip, l_foot, *l_leg_bend), l_foot)
    r_leg_path = _qpath(hip, _mid_ctrl(hip, r_foot, *r_leg_bend), r_foot)
    l_arm_path = _qpath(shoulder, _mid_ctrl(shoulder, l_hand, *l_arm_bend), l_hand)
    r_arm_path = _qpath(shoulder, _mid_ctrl(shoulder, r_hand, *r_arm_bend), r_hand)

    neck_pt = (
        shoulder[0] + (head_c[0] - shoulder[0]) * 0.28,
        shoulder[1] + (head_c[1] - shoulder[1]) * 0.28,
    )
    neck_path = f"M {shoulder[0]:.1f} {shoulder[1]:.1f} L {neck_pt[0]:.1f} {neck_pt[1]:.1f}"
    # Keep scarf anchor cleanly below the chin ellipse so it never covers the mouth
    scarf_pt = (
        shoulder[0] + (head_c[0] - shoulder[0]) * 0.16,
        max(head_c[1] + spec.head_ry + 8.0, shoulder[1] - 12.0),
    )

    total_lean = (spec.base_lean_deg if lean_deg is None else lean_deg) + head_tilt * 0.2
    sx_total = spec.scale * scale_x * dir_sign
    sy_total = spec.scale * scale_y

    # Expression rendered WITHOUT mirroring text/gaze horizontally twice;
    # keep face upright and facing dir_sign in unflipped head coords!
    expr_svg = build_expression_svg(
        expr,
        face_scale=spec.face_scale,
        facing=dir_sign,
        blink=blink,
        talk_open=talk_open,
    )

    sw_stroke = spec.stroke_width
    halo_stroke = sw_stroke + 10.0
    halo_body_strokes = (
        f'<g stroke="{HALO_COLOR}" stroke-width="{halo_stroke:.1f}" '
        f'stroke-linecap="round" stroke-linejoin="round" fill="none">'
        f'<path d="{l_leg_path}"/>'
        f'<path d="{r_leg_path}"/>'
        f'<path d="{torso_path}"/>'
        f'<path d="{neck_path}"/>'
        f'<path d="{l_arm_path}"/>'
        f'<path d="{r_arm_path}"/>'
        f'</g>'
    )
    halo_head_svg = (
        f'<g transform="translate({head_c[0]:.1f}, {head_c[1]:.1f}) rotate({head_tilt:.1f})">'
        f'<ellipse cx="0" cy="0" rx="{spec.head_rx:.1f}" ry="{spec.head_ry:.1f}" '
        f'fill="{HALO_COLOR}" stroke="{HALO_COLOR}" stroke-width="{halo_stroke:.1f}"/>'
        f'</g>'
    )
    body_strokes = (
        f'<g stroke="{INK_COLOR}" stroke-width="{sw_stroke:.1f}" '
        f'stroke-linecap="round" stroke-linejoin="round" fill="none">'
        f'<path d="{l_leg_path}"/>'
        f'<path d="{r_leg_path}"/>'
        f'<path d="{torso_path}"/>'
        f'<path d="{neck_path}"/>'
        f'<path d="{l_arm_path}"/>'
        f'<path d="{r_arm_path}"/>'
        f'</g>'
    )

    # Head circle/ellipse with white fill so background horizon lines never cut through the face
    head_svg = (
        f'<g transform="translate({head_c[0]:.1f}, {head_c[1]:.1f}) rotate({head_tilt:.1f})">'
        f'<ellipse cx="0" cy="0" rx="{spec.head_rx:.1f}" ry="{spec.head_ry:.1f}" '
        f'fill="{PAPER_WHITE}" stroke="{INK_COLOR}" stroke-width="{sw_stroke:.1f}"/>'
        f'<g transform="scale({dir_sign}, 1)">{expr_svg}</g>'
        f'</g>'
    )

    char_transform = (
        f"translate({x:.1f}, {y:.1f}) "
        f"scale({sx_total:.4f}, {sy_total:.4f}) "
        f"rotate({total_lean:.2f} 0 -110)"
    )
    svg = (
        f'<g class="stickman char-{spec.name.lower()}" transform="{char_transform}">'
        f'{extra_fx}{halo_body_strokes}{halo_head_svg}{body_strokes}{head_svg}</g>'
    )

    # Ground contact shadow shrinks gently as character jumps higher above ground_y
    shadow_svg = ""
    if include_shadow:
        height_above = max(0.0, ground_y - y)
        fade = max(0.28, 1.0 - height_above / 420.0)
        sh_rx = 48.0 * spec.scale * scale_x * fade
        sh_ry = 11.0 * spec.scale * fade
        shadow_svg = (
            f'<ellipse cx="{x:.1f}" cy="{ground_y + 4:.1f}" '
            f'rx="{sh_rx:.1f}" ry="{sh_ry:.1f}" fill="{SHADOW_COLOR}" opacity="{0.18 * fade:.2f}"/>'
        )

    def _to_world(pt: tuple[float, float]) -> tuple[float, float]:
        # Approximate world transform (good for clean prop attachment)
        rad = math.radians(total_lean)
        px, py = pt[0], pt[1] + 110.0
        rx = px * math.cos(rad) - py * math.sin(rad)
        ry = px * math.sin(rad) + py * math.cos(rad) - 110.0
        return (x + rx * sx_total, y + ry * sy_total)

    anchors = {
        "foot_center": (x, y),
        "hip": _to_world(hip),
        "shoulder": _to_world(shoulder),
        "neck": _to_world(scarf_pt),
        "head_center": _to_world(head_c),
        "hat_anchor": _to_world((head_c[0], head_c[1] - spec.head_ry + 4.0)),
        "above_head": _to_world((head_c[0], head_c[1] - spec.head_ry - 34.0)),
        "left_hand": _to_world(l_hand),
        "right_hand": _to_world(r_hand),
        "facing": dir_sign,
        "scale": spec.scale,
    }

    return {
        "svg": svg,
        "shadow_svg": shadow_svg,
        "anchors": anchors,
    }
