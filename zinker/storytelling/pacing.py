"""Fit scene timing hints to each Zinker story format."""

from __future__ import annotations

from typing import Any


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f))


def _rescale_scene_durations(scenes: list[dict[str, Any]], mode: str) -> None:
    """Ensure total `duration_hint` sits within mode's runtime envelope (rapid 7-10 beats or legacy 4-6)."""
    if len(scenes) >= 7:
        lo_total, hi_total = (16.0, 24.0)
        lo_scene, hi_scene = (1.8, 2.6)
        default_scaled = 2.2
    elif mode == "daily_short":
        lo_total, hi_total = (16.0, 34.0)
        lo_scene, hi_scene = (2.4, 7.0)
        default_scaled = 4.5
    elif mode == "cringe_tease":
        lo_total, hi_total = (22.0, 42.0)
        lo_scene, hi_scene = (2.6, 7.8)
        default_scaled = 4.5
    else:
        lo_total, hi_total = (26.0, 55.0)
        lo_scene, hi_scene = (2.8, 8.5)
        default_scaled = 4.5

    total = sum(float(s["duration_hint"]) for s in scenes)
    if total <= 0:
        target = (lo_total + hi_total) * 0.5
        even = round(_clamp(target / len(scenes), lo_scene, hi_scene, default_scaled), 2)
        for s in scenes:
            s["duration_hint"] = even
        return

    if lo_total <= total <= hi_total and all(
        lo_scene <= float(s["duration_hint"]) <= hi_scene for s in scenes
    ):
        return

    if len(scenes) >= 7:
        target_total = 19.5 if total < lo_total else (22.0 if total > hi_total else total)
    elif mode == "daily_short":
        target_total = 22.5 if total < lo_total else 30.0
    elif mode == "cringe_tease":
        target_total = 28.0 if total < lo_total else 37.0
    else:
        target_total = 36.0 if total < lo_total else 48.0
    factor = target_total / total
    for s in scenes:
        scaled = round(_clamp(float(s["duration_hint"]) * factor, lo_scene, hi_scene, default_scaled), 2)
        s["duration_hint"] = scaled

    # Final micro-adjustment distributed within [lo_scene, hi_scene] if clamping left total slightly outside bounds.
    new_total = sum(float(s["duration_hint"]) for s in scenes)
    if new_total < lo_total:
        deficit = (lo_total - new_total) + 0.15
        for s in reversed(scenes):
            give = min(deficit, max(0.0, hi_scene - float(s["duration_hint"])))
            s["duration_hint"] = round(float(s["duration_hint"]) + give, 2)
            deficit -= give
            if deficit <= 0:
                break
    elif new_total > hi_total:
        excess = (new_total - hi_total) + 0.15
        for s in reversed(scenes):
            take = min(excess, max(0.0, float(s["duration_hint"]) - lo_scene))
            s["duration_hint"] = round(float(s["duration_hint"]) - take, 2)
            excess -= take
            if excess <= 0:
                break
