"""Zinker Stickman 9:16 SVG + Playwright animation engine."""

from stickman.animation.animator import FPS, HEIGHT, WIDTH, render_stickman_episode
from stickman.animation.expressions import (
    EXPRESSIONS,
    build_expression_svg,
    normalize_expression,
)
from stickman.animation.props import (
    ACCENT_COLORS,
    MAX_COLORED_PROPS,
    PropColorBudget,
    build_prop_svg,
    build_stage_props_svg,
    normalize_prop_name,
)
from stickman.animation.rig import CHARACTER_SPECS, POSES, build_character_svg

__all__ = [
    "ACCENT_COLORS",
    "CHARACTER_SPECS",
    "EXPRESSIONS",
    "FPS",
    "HEIGHT",
    "MAX_COLORED_PROPS",
    "POSES",
    "PropColorBudget",
    "WIDTH",
    "build_character_svg",
    "build_expression_svg",
    "build_prop_svg",
    "build_stage_props_svg",
    "normalize_expression",
    "normalize_prop_name",
    "render_stickman_episode",
]
