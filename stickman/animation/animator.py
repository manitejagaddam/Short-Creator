"""Playwright Chromium SVG->JPEG 9:16 Stickman episode renderer."""

from __future__ import annotations

import base64
import math
import subprocess
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from stickman.animation.asset_brain import normalize_object_slug, resolve_stage_object
from stickman.animation.background_engine import build_storybook_background_svg
from stickman.animation.expressions import normalize_expression
from stickman.animation.props import (
    PropColorBudget,
    build_prop_svg,
    build_speech_bubble_svg,
    build_stage_props_svg,
    normalize_prop_name,
)
from stickman.animation.rig import _normalize_pose, build_character_svg, get_character_spec

WIDTH = 1080
HEIGHT = 1920
FPS = 30
CAPTURE_FPS = 15
BATCH_SIZE = 16
GROUND_Y = 1180.0
SAFE_X_MIN = 125.0
SAFE_X_MAX = 925.0
MIN_CHAR_DX = 155.0
MIN_BOAT_DX = 145.0  # >= 95px spacing for side-by-side umbrella_boat riders without head overlap
MIN_GLIDER_DX = 145.0
CANYON_LEFT_MAX = 430.0
CANYON_RIGHT_MIN = 715.0
CANYON_CHASM_MID = 560.0

_NATIVE_CHAR_PROPS: dict[str, frozenset[str]] = {
    "zink": frozenset({"scarf"}),
    "plum": frozenset({"notebook"}),
    "boing": frozenset({"paper_hat"}),
    "pebble": frozenset({"umbrella_closed", "umbrella_open", "umbrella_boat"}),
    "spark": frozenset({"bandana"}),
}

_ZINKER_CAST_METRICS: dict[str, tuple[float, float, float]] = {
    "zink": (1.00, 58.0, 58.0),
    "plum": (1.22, 50.0, 64.0),
    "boing": (0.76, 56.0, 54.0),
    "pebble": (0.86, 62.0, 52.0),
    "spark": (0.92, 55.0, 55.0),
}

TEMPLATE_PATH = Path(__file__).resolve().parent / "scene_template.html"

_SFX_CALLOUTS: dict[str, str] = {
    "boing": "BOING!",
    "whoosh": "WHOOSH!",
    "wind": "WHOOSH!",
    "splash": "SPLASH!",
    "water": "SPLASH!",
    "ding": "IDEA!",
    "yay": "YAY!",
    "celebrat": "YAY!",
    "pop_skid": "SKID!",
    "skid": "SKID!",
}


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _cubic_bezier_y(p1x: float, p1y: float, p2x: float, p2y: float, t: float) -> float:
    u = _clamp(t, 0.0, 1.0)
    s = u
    for _ in range(6):
        inv = 1.0 - s
        x = 3.0 * inv * inv * s * p1x + 3.0 * inv * s * s * p2x + s * s * s
        dx = 3.0 * inv * inv * p1x + 6.0 * inv * s * (p2x - p1x) + 3.0 * s * s * (1.0 - p2x)
        if abs(dx) < 1e-6:
            break
        s = _clamp(s - (x - u) / dx, 0.0, 1.0)
    inv = 1.0 - s
    return 3.0 * inv * inv * s * p1y + 3.0 * inv * s * s * p2y + s * s * s


def ease_overshoot(t: float) -> float:
    return _cubic_bezier_y(0.34, 1.56, 0.64, 1.0, t)


def ease_in_out(t: float) -> float:
    return _cubic_bezier_y(0.42, 0.0, 0.58, 1.0, t)


def _resolve_x(raw_x: float | None, default_px: float = 520.0) -> float:
    if raw_x is None:
        return default_px
    val = float(raw_x)
    if -0.2 <= val <= 1.5:
        px = 160.0 + val * 720.0
    else:
        px = val
    return _clamp(px, SAFE_X_MIN, SAFE_X_MAX)


def _resolve_y_offset(raw_y: float | None) -> float:
    if raw_y is None:
        return 0.0
    val = float(raw_y)
    if abs(val) <= 2.0 and val != 0.0:
        return val * 360.0
    return _clamp(val, -520.0, 120.0)


def _separate_1d_interval(
    xs: list[float],
    lo: float,
    hi: float,
    min_dx: float,
) -> list[float]:
    """Separate horizontal coordinates inside `[lo, hi]`, shrinking step only if crowded."""
    n = len(xs)
    if n == 0:
        return []
    if n == 1:
        return [_clamp(xs[0], lo, hi)]

    span = max(0.0, hi - lo)
    step = min(min_dx, span / max(1, n - 1))
    order = sorted(range(n), key=lambda i: (xs[i], i))
    ordered = [xs[i] for i in order]
    orig_mean = sum(ordered) / n

    for k in range(1, n):
        if ordered[k] < ordered[k - 1] + step:
            ordered[k] = ordered[k - 1] + step

    shift = orig_mean - (sum(ordered) / n)
    ordered = [x + shift for x in ordered]

    if ordered[-1] > hi:
        ordered = [x - (ordered[-1] - hi) for x in ordered]
    if ordered[0] < lo:
        ordered = [x + (lo - ordered[0]) for x in ordered]
    if ordered[-1] > hi:
        ordered[-1] = hi
        for k in range(n - 2, -1, -1):
            ordered[k] = min(ordered[k], ordered[k + 1] - step)
        if ordered[0] < lo:
            ordered[0] = lo

    out = list(xs)
    for k, idx in enumerate(order):
        out[idx] = _clamp(ordered[k], lo, hi)
    return out


def _clamp_canyon_bank_x(x: float) -> float:
    """Keep grounded canyon characters off the open chasm [445, 675]."""
    if CANYON_LEFT_MAX < x < CANYON_RIGHT_MIN:
        return CANYON_LEFT_MAX if x <= CANYON_CHASM_MID else CANYON_RIGHT_MIN
    return _clamp(x, SAFE_X_MIN, SAFE_X_MAX)


def _eval_motion_pos(
    x0: float,
    x1: float,
    base_y_off: float,
    curve_name: str | None,
    p: float,
    *,
    pose_l: str = "",
) -> tuple[float, float]:
    """Evaluate `(x, y_offset)` at normalized progress `p` for a named motion curve."""
    t = _clamp(p, 0.0, 1.0)
    curve = str(curve_name or "").strip().lower().replace("-", "_").replace(" ", "_")

    if curve in ("", "linear", "none"):
        if pose_l in ("jump", "high_five", "wave"):
            u = ease_overshoot(_clamp(t * 1.15, 0.0, 1.0))
        else:
            u = ease_in_out(t)
        return x0 + (x1 - x0) * u, base_y_off

    if curve == "arc":
        u = ease_in_out(t)
        apex = base_y_off if abs(base_y_off) >= 10.0 else -120.0
        return x0 + (x1 - x0) * u, 4.0 * t * (1.0 - t) * apex

    if curve == "hop_bounce":
        u = ease_in_out(t)
        apex = base_y_off if abs(base_y_off) >= 10.0 else -70.0
        return x0 + (x1 - x0) * u, abs(math.sin(2.0 * math.pi * t)) * apex

    if curve == "zigzag_boomerang":
        peak_x = x0 + 240.0 if x0 <= 680.0 else x0 - 240.0
        if t <= 0.52:
            u = ease_in_out(t / 0.52)
            x = x0 + (peak_x - x0) * u
            y_off = base_y_off - 70.0 * math.sin(t * 4.0 * math.pi)
            return x, y_off
        v = ease_in_out((t - 0.52) / 0.48)
        x = peak_x + (x1 - peak_x) * v
        y_switch = base_y_off - 70.0 * math.sin(0.52 * 4.0 * math.pi)
        y_off = y_switch * (1.0 - v) - 36.0 * math.sin(math.pi * v) * (1.0 - v)
        return x, y_off

    if curve == "loop_drop":
        apex_y = base_y_off if base_y_off <= -20.0 else -155.0
        x_loop_start = x0 + (x1 - x0) * 0.45
        x_loop_end = x_loop_start + (x1 - x_loop_start) * 0.5
        y_edge = apex_y - 45.0
        if t <= 0.20:
            k = ease_in_out(t / 0.20)
            return x0 + (x_loop_start - x0) * k, y_edge * k
        if t <= 0.72:
            u = (t - 0.20) / 0.52
            x = x_loop_start + (x_loop_end - x_loop_start) * u + 45.0 * math.sin(4.0 * math.pi * u)
            y_off = apex_y - 45.0 * math.cos(4.0 * math.pi * u)
            return x, y_off
        if t <= 0.88:
            d = (t - 0.72) / 0.16
            x = x_loop_end + (x1 - x_loop_end) * ease_in_out(d)
            y_off = y_edge * (1.0 - d * d)
            return x, y_off
        s = (t - 0.88) / 0.12
        return x1, -6.0 * math.sin(math.pi * s) * (1.0 - s)

    if curve == "glide_across":
        glide_y = base_y_off if base_y_off <= -40.0 else -155.0
        x_launch = x0 + (x1 - x0) * 0.16
        x_touch = x0 + (x1 - x0) * 0.90
        if t <= 0.22:
            k = ease_in_out(t / 0.22)
            return x0 + (x_launch - x0) * k, glide_y * math.sin(0.5 * math.pi * (t / 0.22))
        if t <= 0.78:
            u = (t - 0.22) / 0.56
            return x_launch + (x_touch - x_launch) * u, glide_y + 6.0 * math.sin(2.0 * math.pi * u)
        if t <= 0.92:
            u = ease_in_out((t - 0.78) / 0.14)
            return x_touch + (x1 - x_touch) * u, glide_y * (1.0 - u)
        return x1, 0.0

    u = ease_in_out(t)
    return x0 + (x1 - x0) * u, base_y_off


def _compute_zinker_anchors(
    char_name: str,
    *,
    x: float,
    y: float,
    pose: str,
    facing: int,
    scale_x: float,
    scale_y: float,
) -> dict[str, Any]:
    """Compute world-space head/hand anchors aligned with `zinker_cast.js` geometry."""
    key = char_name.strip().lower()
    sc, rx, ry = _ZINKER_CAST_METRICS.get(key, (1.0, 58.0, 58.0))
    pn = _normalize_pose(pose)

    if pn == "sit":
        hip_y = -42.0
    elif pn == "paddle":
        hip_y = -46.0
    elif pn == "crouch":
        hip_y = -78.0
    elif pn == "jump":
        hip_y = -150.0
    elif pn == "run":
        hip_y = -131.0
    else:
        hip_y = -137.0

    head_cy = hip_y - 62.0 + 4.0 - ry
    head_top_y = head_cy - ry

    hand_map = {
        "idle": (36.0, -118.0),
        "run": (38.0, -124.0),
        "jump": (36.0, -210.0),
        "crouch": (46.0, -84.0),
        "wave": (46.0, -255.0),
        "think": (rx * 0.5, head_cy + ry * 0.8),
        "sit": (44.0, -94.0),
        "point": (86.0, -192.0),
        "paddle": (62.0, -72.0),
        "high_five": (50.0, -268.0),
        "hold_prop": (40.0, -122.0),
    }
    hx_l, hy_l = hand_map.get(pn, (36.0, -118.0))
    return {
        "head_top": (x, y + head_top_y * sc * scale_y),
        "above_head": (x, y + (head_top_y - 26.0) * sc * scale_y),
        "head_center": (x, y + head_cy * sc * scale_y),
        "right_hand": (x + facing * hx_l * sc * scale_x, y + hy_l * sc * scale_y),
        "scale": sc,
    }


def _separate_character_xs(
    items: list[dict[str, Any]],
    *,
    in_boat: bool = False,
    in_glider: bool = False,
    min_dx: float = MIN_CHAR_DX,
    boat_dx: float = MIN_BOAT_DX,
    glider_dx: float = MIN_GLIDER_DX,
    stage_setup: str = "",
) -> list[float]:
    """Enforce clean horizontal separation (`min_dx >= 155px`, craft seating, and canyon cliff safety)."""
    n = len(items)
    if n == 0:
        return []

    tag_l = stage_setup.lower()
    is_canyon = ("canyon" in tag_l) or ("gap" in tag_l)

    if n == 1:
        x0 = _clamp(float(items[0]["cx"]), SAFE_X_MIN, SAFE_X_MAX)
        grounded = (
            float(items[0].get("y_offset", 0.0)) >= -15.0
            and not items[0].get("is_glider_rider")
            and not items[0].get("is_airborne_curve")
        )
        if is_canyon and grounded:
            x0 = _clamp_canyon_bank_x(x0)
        return [x0]

    out = [float(it["cx"]) for it in items]

    if in_boat:
        rider_idxs = [
            i for i, it in enumerate(items)
            if str(it.get("pose") or "").lower() in ("paddle", "sit")
        ]
        if rider_idxs:
            rider_sorted = sorted(rider_idxs, key=lambda i: (out[i], i))
            step = max(95.0, float(boat_dx))
            half_span = 0.5 * step * (len(rider_sorted) - 1)
            center = sum(out[i] for i in rider_sorted) / len(rider_sorted)
            center = _clamp(center, SAFE_X_MIN + 45.0 + half_span, SAFE_X_MAX - 45.0 - half_span)
            for k, idx in enumerate(rider_sorted):
                out[idx] = center - half_span + k * step

            non_riders = [i for i in range(n) if i not in rider_idxs]
            if not non_riders:
                return out
            boat_left = center - half_span - min_dx
            boat_right = center + half_span + min_dx
            for idx in non_riders:
                if out[idx] <= center:
                    out[idx] = _clamp(min(out[idx], boat_left), SAFE_X_MIN, SAFE_X_MAX)
                else:
                    out[idx] = _clamp(max(out[idx], boat_right), SAFE_X_MIN, SAFE_X_MAX)
            return out

    if in_glider:
        rider_idxs = [i for i, it in enumerate(items) if it.get("is_glider_rider")]
        if rider_idxs:
            rider_sorted = sorted(rider_idxs, key=lambda i: (out[i], i))
            step = max(88.0, float(glider_dx))
            half_span = 0.5 * step * (len(rider_sorted) - 1)
            center = sum(out[i] for i in rider_sorted) / len(rider_sorted)
            center = _clamp(center, SAFE_X_MIN + 50.0 + half_span, SAFE_X_MAX - 50.0 - half_span)
            for k, idx in enumerate(rider_sorted):
                out[idx] = center - half_span + k * step

            non_riders = [i for i in range(n) if i not in rider_idxs]
            if non_riders:
                g_left = center - half_span - min_dx
                g_right = center + half_span + min_dx
                for idx in non_riders:
                    if is_canyon and float(items[idx].get("y_offset", 0.0)) >= -40.0:
                        out[idx] = _clamp_canyon_bank_x(out[idx])
                    elif out[idx] <= center:
                        out[idx] = _clamp(min(out[idx], g_left), SAFE_X_MIN, SAFE_X_MAX)
                    else:
                        out[idx] = _clamp(max(out[idx], g_right), SAFE_X_MIN, SAFE_X_MAX)
            return out

    if is_canyon:
        left_idxs: list[int] = []
        right_idxs: list[int] = []
        air_idxs: list[int] = []
        for idx, it in enumerate(items):
            grounded = (
                float(it.get("y_offset", 0.0)) >= -15.0
                and not it.get("is_glider_rider")
                and not it.get("is_airborne_curve")
            )
            if not grounded:
                air_idxs.append(idx)
            elif out[idx] <= CANYON_CHASM_MID:
                left_idxs.append(idx)
            else:
                right_idxs.append(idx)

        if left_idxs:
            sep_l = _separate_1d_interval([out[i] for i in left_idxs], SAFE_X_MIN, CANYON_LEFT_MAX, min_dx)
            for idx, val in zip(left_idxs, sep_l):
                if not items[idx].get("lock_x"):
                    out[idx] = val
                else:
                    out[idx] = _clamp_canyon_bank_x(out[idx])
        if right_idxs:
            sep_r = _separate_1d_interval([out[i] for i in right_idxs], CANYON_RIGHT_MIN, SAFE_X_MAX, min_dx)
            for idx, val in zip(right_idxs, sep_r):
                if not items[idx].get("lock_x"):
                    out[idx] = val
                else:
                    out[idx] = _clamp_canyon_bank_x(out[idx])
        if air_idxs:
            sep_a = _separate_1d_interval([out[i] for i in air_idxs], SAFE_X_MIN, SAFE_X_MAX, min_dx)
            for idx, val in zip(air_idxs, sep_a):
                if not items[idx].get("lock_x"):
                    out[idx] = val
        return out

    sep_all = _separate_1d_interval(out, SAFE_X_MIN, SAFE_X_MAX, min_dx)
    for idx, it in enumerate(items):
        if it.get("lock_x"):
            sep_all[idx] = _clamp(float(it["cx"]), SAFE_X_MIN, SAFE_X_MAX)
    return sep_all


def _compute_scene_timings(story: dict[str, Any], audio_info: dict[str, Any], duration_sec: float) -> list[dict[str, Any]]:
    scenes = list(story.get("scenes") or [])
    if not scenes:
        return []

    raw_timings = audio_info.get("scenes_timing") or []
    timing_by_id: dict[int, tuple[float, float, float | None]] = {}
    for item in raw_timings:
        sid = item.get("id")
        if sid is not None and "start" in item and "end" in item:
            sp_end_raw = item.get("speech_end")
            sp_end = float(sp_end_raw) if sp_end_raw is not None else None
            timing_by_id[int(sid)] = (float(item["start"]), float(item["end"]), sp_end)

    if len(timing_by_id) == len(scenes):
        resolved = []
        for idx, sc in enumerate(scenes):
            sid = int(sc.get("id", idx + 1))
            st, en, sp_end = timing_by_id[sid]
            en_clamped = max(st + 0.15, en)
            if sp_end is None:
                sp_end = max(st + 0.15, en_clamped - min(0.22, (en_clamped - st) * 0.15))
            else:
                sp_end = _clamp(sp_end, st + 0.15, en_clamped)
            resolved.append({"scene": sc, "start": st, "speech_end": sp_end, "end": en_clamped})
        resolved[-1]["end"] = max(resolved[-1]["end"], duration_sec)
        return resolved

    hints = [max(1.0, float(sc.get("duration_hint", 5.0))) for sc in scenes]
    total_hint = sum(hints) or 1.0
    cursor = 0.0
    resolved = []
    for sc, hint in zip(scenes, hints):
        seg = (hint / total_hint) * duration_sec
        sp_end = cursor + max(0.15, seg * 0.86)
        resolved.append({"scene": sc, "start": cursor, "speech_end": sp_end, "end": cursor + seg})
        cursor += seg
    if resolved:
        resolved[-1]["end"] = duration_sec
    return resolved


def _build_caption_chunks(audio_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Build 2-4 word caption display chunks with per-word highlight timings."""
    words = audio_info.get("words") or []
    if words:
        chunks: list[dict[str, Any]] = []
        cur: list[dict[str, Any]] = []
        cur_chars = 0
        for w in words:
            txt = str(w.get("word") or w.get("text") or "").strip()
            if not txt:
                continue
            w_item = {
                "text": txt,
                "start": float(w.get("start", 0.0)),
                "end": float(w.get("end", 0.0)),
            }
            if cur and (
                len(cur) >= 4
                or cur_chars + len(txt) + 1 > 22
                or cur[-1]["text"].endswith(("!", "?", "."))
            ):
                chunks.append({
                    "start": cur[0]["start"],
                    "end": cur[-1]["end"],
                    "words": cur,
                })
                cur = [w_item]
                cur_chars = len(txt)
            else:
                cur.append(w_item)
                cur_chars += len(txt) + (1 if len(cur) > 1 else 0)
        if cur:
            chunks.append({
                "start": cur[0]["start"],
                "end": cur[-1]["end"],
                "words": cur,
            })
        return chunks

    captions = audio_info.get("captions") or []
    chunks = []
    for cap in captions:
        text = str(cap.get("text") or "").strip()
        if not text:
            continue
        st = float(cap.get("start", 0.0))
        en = max(st + 0.2, float(cap.get("end", st + 1.0)))
        parts = text.split()
        step = (en - st) / max(1, len(parts))
        w_list = [
            {"text": p, "start": st + i * step, "end": st + (i + 1) * step}
            for i, p in enumerate(parts)
        ]
        chunks.append({"start": st, "end": en, "words": w_list})
    return chunks


def _active_caption_state(
    t: float,
    chunks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float]:
    """Return active spoken caption words; hold real spoken chunks across short gaps only."""
    for ch in chunks:
        if ch["start"] - 0.04 <= t <= ch["end"] + 0.04:
            words_out = []
            for w in ch["words"]:
                is_active = w["start"] - 0.03 <= t <= w["end"] + 0.04
                words_out.append({"text": w["text"], "active": is_active})
            return words_out, max(0.0, t - ch["start"])

    # Hold the just-spoken real caption chunk gently during brief inter-scene silence (<= 0.45s)
    prev_ch: dict[str, Any] | None = None
    for ch in chunks:
        if ch["end"] + 0.04 < t:
            prev_ch = ch
        else:
            break

    if prev_ch is not None and (t - prev_ch["end"]) <= 0.45:
        words_out = [{"text": w["text"], "active": False} for w in prev_ch["words"]]
        return words_out, max(0.0, t - prev_ch["start"])

    return [], 1.0


def _pick_beat_callout(on_screen_text: str, sfx: str, speech_progress: float) -> str:
    """Return ONLY a short <=2-word comic SFX pop during peak action, or ''."""
    if speech_progress < 0.20 or speech_progress > 0.86:
        return ""

    sfx_tag = (sfx or "").strip().lower()
    for key, label in _SFX_CALLOUTS.items():
        if key in sfx_tag:
            return label

    raw = (on_screen_text or "").strip()
    if raw:
        for sep in ("→", "->", ":", "!", "."):
            if sep in raw:
                first_frag = raw.split(sep, 1)[0].strip()
                words = first_frag.split()
                if 1 <= len(words) <= 2 and len(first_frag) <= 14:
                    return first_frag.upper() + ("!" if not first_frag.endswith(("!", "?")) else "")
        words = raw.split()
        if 1 <= len(words) <= 2 and len(raw) <= 14:
            return raw.upper()

    return ""


def _build_frame_state(
    t: float,
    duration_sec: float,
    ep: dict[str, Any],
    story: dict[str, Any],
    bible: dict[str, Any],
    scene_timings: list[dict[str, Any]],
    caption_chunks: list[dict[str, Any]],
) -> dict[str, Any]:
    # Find active scene
    active_seg = scene_timings[-1] if scene_timings else None
    for seg in scene_timings:
        if seg["start"] <= t <= seg["end"]:
            active_seg = seg
            break

    if active_seg is None:
        bg_empty = build_storybook_background_svg("", t=t, ground_y=GROUND_Y, story=story, ep=ep)
        return {
            "backdrop": "#FCFBF7",
            "storybook_bg_svg": bg_empty["svg"],
            "eyebrow": "ZINK'S STICKMAN STORYTIME",
            "title": str(story.get("title") or ep.get("title") or "Stickman Storytime"),
            "hide_center_floor": True,
            "stage_back_svg": "",
            "shadows_svg": "",
            "characters_svg": "",
            "characters_spec": [],
            "stage_front_svg": "",
            "fx_svg": "",
            "speech_bubble_svg": "",
            "beat_callout": "",
            "beat_x": 540.0,
            "beat_y": 620.0,
            "beat_progress": 1.0,
            "caption_words": [],
            "caption_age": 1.0,
            "camera_x": 0.0,
            "camera_y": 0.0,
            "camera_scale": 1.0,
        }

    sc = active_seg["scene"]
    sc_dur = max(0.2, active_seg["end"] - active_seg["start"])
    scene_progress = _clamp((t - active_seg["start"]) / sc_dur, 0.0, 1.0)

    speech_end = float(active_seg.get("speech_end") or active_seg["end"])
    speech_dur = max(0.15, speech_end - active_seg["start"])
    speech_progress = _clamp((t - active_seg["start"]) / speech_dur, 0.0, 1.0)

    # Prop color budget strictly capped at 2 colored props per frame
    budget = PropColorBudget(max_colors=2)
    stage_setup = str(sc.get("stage_setup") or "")
    phase = t * 1.15

    actions = list(sc.get("actions") or [])

    # Detect whether umbrella_boat or paper_glider is actively ridden
    stage_has_boat = "boat" in stage_setup.lower()
    any_action_boat = any(normalize_prop_name(a.get("prop")) == "umbrella_boat" for a in actions)
    any_paddling = any(str(a.get("pose") or "").lower() == "paddle" for a in actions)
    in_boat = (stage_has_boat or any_action_boat) and any_paddling

    stage_has_glider = "glider" in stage_setup.lower()
    any_action_glider = any(normalize_prop_name(a.get("prop")) == "paper_glider" for a in actions)
    in_glider = stage_has_glider or any_action_glider

    any_arrows = any(
        "arrow" in str(a.get("effect") or "").lower()
        or "buoyancy" in str(a.get("effect") or "").lower()
        for a in actions
    )
    effective_stage_setup = stage_setup
    if any_arrows and "arrow" not in effective_stage_setup.lower():
        effective_stage_setup = f"{effective_stage_setup}_arrows"

    bg_res = build_storybook_background_svg(
        effective_stage_setup,
        t=t,
        ground_y=GROUND_Y,
        story=story,
        ep=ep,
        bg_slug=sc.get("bg_slug") or story.get("bg_slug"),
        bg_prompt=sc.get("bg_prompt") or story.get("bg_prompt"),
    )
    stage_props = build_stage_props_svg(
        effective_stage_setup,
        phase=phase,
        ground_y=GROUND_Y,
        budget=budget,
        include_boat=not in_boat,
    )

    # Check if a cushion is on stage (used to lock loop_drop landings right onto the cushion)
    has_cushion = any(
        normalize_object_slug(str(obj.get("name") or "")) == "cushion"
        for obj in (sc.get("scene_objects") or [])
        if isinstance(obj, dict)
    )

    # Pass 1: compute raw eased/curved character coordinates synced to speech_progress
    prepped: list[dict[str, Any]] = []
    for idx, act in enumerate(actions):
        pose = _normalize_pose(str(act.get("pose") or "idle"))
        pose_l = pose.lower()
        x0 = _resolve_x(act.get("x_start"), 320.0 + idx * 180.0)
        x1 = _resolve_x(act.get("x_end"), x0)
        base_y_off = _resolve_y_offset(act.get("y_offset"))
        prop_norm = normalize_prop_name(act.get("prop"))
        motion_curve = str(act.get("motion_curve") or "").strip().lower().replace("-", "_").replace(" ", "_")

        cx, y_off = _eval_motion_pos(x0, x1, base_y_off, motion_curve, speech_progress, pose_l=pose_l)

        is_glider_rider = in_glider and (
            prop_norm == "paper_glider"
            or motion_curve == "glide_across"
            or y_off < -35.0
            or (stage_has_glider and pose_l in ("sit", "paddle"))
        )
        is_airborne_curve = (
            motion_curve in ("glide_across", "loop_drop", "arc", "zigzag_boomerang", "hop_bounce")
            and y_off < -15.0
        )
        lock_x = (motion_curve == "loop_drop" and has_cushion)

        prepped.append({
            "act": act,
            "pose": pose,
            "pose_l": pose_l,
            "cx": cx,
            "y_offset": y_off,
            "prop_norm": prop_norm,
            "motion_curve": motion_curve,
            "is_glider_rider": is_glider_rider,
            "is_airborne_curve": is_airborne_curve,
            "lock_x": lock_x,
        })

    if in_glider and not any(it["is_glider_rider"] for it in prepped):
        for it in prepped:
            if it["pose_l"] in ("jump", "crouch", "idle"):
                it["is_glider_rider"] = True

    # Pass 2: automatic horizontal separation + canyon cliff safety
    separated_xs = _separate_character_xs(
        prepped,
        in_boat=in_boat,
        in_glider=in_glider,
        min_dx=MIN_CHAR_DX,
        boat_dx=MIN_BOAT_DX,
        glider_dx=MIN_GLIDER_DX,
        stage_setup=stage_setup,
    )

    shadows_parts: list[str] = []
    characters_spec: list[dict[str, Any]] = []
    scene_obj_back_parts: list[str] = []
    fg_props_parts: list[str] = []
    fx_parts: list[str] = []

    speaker = str(sc.get("speaker") or "Narrator").strip().lower()
    is_speech_active = t <= (speech_end + 0.03)
    placed_boat = False
    placed_glider = False
    glider_rider_xs: list[float] = []
    glider_rider_cys: list[float] = []

    # Track featured actor coordinates to anchor comic SFX pop near the action
    featured_x = 540.0
    featured_y = 660.0
    featured_found = False

    is_canyon_stage = ("canyon" in stage_setup.lower()) or ("gap" in stage_setup.lower())
    char_anchors_by_name: dict[str, dict[str, Any]] = {}

    for idx, item in enumerate(prepped):
        act = item["act"]
        pose = item["pose"]
        pose_l = item["pose_l"]
        cx = separated_xs[idx]

        char_name = str(act.get("character") or "Zink")
        char_l = char_name.strip().lower()
        expr = normalize_expression(act.get("expr"))
        facing = -1 if int(act.get("facing", 1)) < 0 else 1

        base_y_off = float(item["y_offset"])
        motion_curve = str(item.get("motion_curve") or "")
        is_boat_rider = in_boat and pose_l in ("paddle", "sit")
        is_glider_rider = bool(item["is_glider_rider"])
        is_airborne_curve = bool(item.get("is_airborne_curve"))

        if is_canyon_stage and base_y_off >= -15.0 and not is_glider_rider and not is_airborne_curve:
            cx = _clamp_canyon_bank_x(cx)

        jump_arc = 0.0
        if is_boat_rider:
            base_y_off = 0.0
            boat_bob = math.sin(2.0 * math.pi * (phase * 1.5)) * 4.0
            jump_arc = -14.0 + boat_bob
        elif is_glider_rider:
            glider_bob = math.sin(2.0 * math.pi * (phase * 1.3)) * 4.5 if base_y_off < -15.0 else 0.0
            jump_arc = glider_bob
        elif pose_l == "jump" and abs(base_y_off) < 10.0 and motion_curve in ("", "linear", "none"):
            jump_arc = -42.0 * math.sin(math.pi * speech_progress)

        cy = _clamp(GROUND_Y + base_y_off + jump_arc, 480.0, 1210.0)
        if is_glider_rider:
            glider_rider_xs.append(cx)
            glider_rider_cys.append(cy)

        # Squash & stretch locked to speech_progress so apex/landing hit on the spoken beat
        req_sx = float(act.get("scale_x", 1.0))
        req_sy = float(act.get("scale_y", 1.0))
        if motion_curve == "loop_drop" and speech_progress >= 0.88:
            sq = math.sin(math.pi * _clamp((speech_progress - 0.88) / 0.12, 0.0, 1.0))
            sx = 1.0 + 0.16 * sq
            sy = 1.0 - 0.14 * sq
        elif abs(req_sx - 1.0) > 0.01 or abs(req_sy - 1.0) > 0.01:
            blend = 1.0 - ease_in_out(_clamp(speech_progress * 1.35, 0.0, 1.0)) * 0.45
            sx = 1.0 + (req_sx - 1.0) * blend
            sy = 1.0 + (req_sy - 1.0) * blend
        elif pose_l == "crouch":
            sx, sy = 1.14, 0.86
        elif pose_l == "jump" and not is_glider_rider and motion_curve in ("", "linear", "none"):
            apex = math.sin(math.pi * speech_progress)
            sx = 1.0 - 0.14 * apex
            sy = 1.0 + 0.14 * apex
        else:
            sx, sy = 1.0, 1.0

        # Periodic natural blink (staggered per character index)
        blink_cycle = (t + idx * 1.13) % 3.4
        is_blink = blink_cycle < 0.13

        # Mouth lip-sync pulse only while this speaker is actively speaking
        is_speaker = (speaker == char_l) and is_speech_active
        talk_open = (0.35 + 0.65 * abs(math.sin(t * 14.0))) if is_speaker else 0.0

        prop_name = item["prop_norm"] or ""
        prop_variant = "open" if (char_l == "pebble" and prop_name == "umbrella_open") else "default"

        # Set show_prop=False ONLY on Pebble when riding boat/glider (others keep scarf/hat/bandana)
        show_prop = act.get("show_prop") is not False
        if char_l == "pebble" and (is_boat_rider or is_glider_rider or prop_name == "umbrella_boat"):
            show_prop = False

        if pose_l == "jump" and not is_glider_rider:
            char_phase = _clamp(speech_progress, 0.0, 0.999)
        elif is_glider_rider and pose_l == "jump":
            char_phase = 0.08
        else:
            char_phase = phase + idx * 0.19

        include_shadow = not is_boat_rider and not is_glider_rider
        characters_spec.append({
            "character": char_l,
            "x": round(cx, 1),
            "y": round(cy, 1),
            "pose": pose,
            "expr": expr,
            "facing": facing,
            "phase": round(char_phase, 4),
            "scale_x": round(sx, 4),
            "scale_y": round(sy, 4),
            "blink": bool(is_blink),
            "talk_open": round(talk_open, 3),
            "show_prop": bool(show_prop),
            "prop_variant": prop_variant,
            "include_shadow": include_shadow,
            "shadow_y": GROUND_Y + 4.0,
        })

        anchors = _compute_zinker_anchors(
            char_name,
            x=cx,
            y=cy,
            pose=pose,
            facing=facing,
            scale_x=sx,
            scale_y=sy,
        )
        char_anchors_by_name[char_l] = anchors
        if not featured_found or is_speaker or pose_l in ("jump", "high_five") or idx == 0:
            ax, ay = anchors["above_head"]
            featured_x = _clamp(ax + facing * 70.0, 190.0, 880.0)
            featured_y = _clamp(ay - 55.0, 320.0, 740.0)
            if is_speaker or pose_l in ("jump", "high_five"):
                featured_found = True

        # Only draw borrowed / shared stage props in Python; NEVER duplicate a character's native ZinkerCast prop
        native_props = _NATIVE_CHAR_PROPS.get(char_l, frozenset())
        if prop_name and prop_name not in native_props:
            if prop_name == "umbrella_boat":
                if not placed_boat:
                    rider_xs = [
                        separated_xs[r_i]
                        for r_i, it in enumerate(prepped)
                        if it["pose_l"] in ("paddle", "sit")
                    ]
                    boat_x = sum(rider_xs) / len(rider_xs) if rider_xs else cx
                    fg_props_parts.append(
                        build_prop_svg(
                            "umbrella_boat",
                            x=boat_x,
                            y=GROUND_Y - 42.0,
                            scale=1.24,
                            facing=facing,
                            phase=phase,
                            colored=True,
                            budget=budget,
                        )
                    )
                    placed_boat = True
            elif prop_name == "paper_glider":
                pass  # Placed once below centered on all glider riders
            elif prop_name == "umbrella_closed":
                px, py = anchors["right_hand"]
                bend_val = (
                    0.85 * math.sin(speech_progress * math.pi * 2.0)
                    if "bend" in stage_setup.lower() or pose_l in ("jump", "crouch")
                    else 0.0
                )
                fg_props_parts.append(
                    build_prop_svg(
                        "umbrella_closed",
                        x=px + facing * 16.0,
                        y=py - 10.0,
                        scale=anchors["scale"] * 1.15,
                        facing=facing,
                        phase=phase,
                        colored=True,
                        bend=bend_val,
                        budget=budget,
                    )
                )
            elif prop_name == "umbrella_open":
                px, py = anchors["right_hand"]
                fg_props_parts.append(
                    build_prop_svg(
                        "umbrella_open",
                        x=px,
                        y=py - 64.0,
                        scale=anchors["scale"] * 1.25,
                        facing=facing,
                        phase=phase,
                        colored=True,
                        budget=budget,
                        scene_context=str(sc.get("name") or story.get("title") or ""),
                    )
                )
            else:
                px, py = anchors["right_hand"]
                fg_props_parts.append(
                    build_prop_svg(
                        prop_name,
                        x=px,
                        y=py,
                        scale=anchors["scale"],
                        facing=facing,
                        phase=phase,
                        colored=True,
                        budget=budget,
                        scene_context=str(sc.get("name") or story.get("title") or ""),
                    )
                )

        # Character-level effects (e.g., idea_sparkles, wind_lines)
        effect = normalize_prop_name(act.get("effect"))
        if effect == "idea_sparkles":
            ax, ay = anchors["above_head"]
            fx_parts.append(
                build_prop_svg(
                    "idea_sparkles",
                    x=ax,
                    y=ay,
                    scale=1.05,
                    phase=phase,
                    budget=budget,
                )
            )
        elif effect == "wind_lines":
            # Place wind lines behind characters so they never cut across adjacent faces
            shadows_parts.append(
                build_prop_svg(
                    "wind_lines",
                    x=cx - 95.0,
                    y=cy - 220.0,
                    scale=0.95,
                    phase=phase,
                    budget=budget,
                )
            )
        elif effect == "lily_pad":
            fx_parts.append(
                build_prop_svg(
                    "lily_pad",
                    x=_clamp(cx + facing * 120.0, 180.0, 820.0),
                    y=GROUND_Y + 14.0,
                    scale=0.9,
                    phase=phase,
                    budget=budget,
                )
            )

    if in_boat and not placed_boat:
        rider_xs = [
            separated_xs[r_i]
            for r_i, it in enumerate(prepped)
            if it["pose_l"] in ("paddle", "sit")
        ]
        boat_x = sum(rider_xs) / len(rider_xs) if rider_xs else 540.0
        fg_props_parts.append(
            build_prop_svg(
                "umbrella_boat",
                x=boat_x,
                y=GROUND_Y - 42.0,
                scale=1.24,
                facing=1,
                phase=phase,
                colored=True,
                budget=budget,
            )
        )

    if in_glider and not placed_glider and glider_rider_xs:
        glider_x = sum(glider_rider_xs) / len(glider_rider_xs)
        glider_y = (sum(glider_rider_cys) / len(glider_rider_cys)) - 12.0
        glider_scale = 1.28
        fg_props_parts.append(
            build_prop_svg(
                "paper_glider",
                x=glider_x,
                y=glider_y,
                scale=glider_scale,
                facing=1,
                phase=phase,
                colored=True,
                budget=budget,
            )
        )

    # Animate thrown / moving props along motion curves (paper_pancake, notebook_blueprint, etc.)
    scene_ctx = str(sc.get("name") or story.get("title") or "")
    for tp in sc.get("thrown_props") or []:
        if not isinstance(tp, dict):
            continue
        tp_name = normalize_prop_name(tp.get("prop") or tp.get("name"))
        if not tp_name:
            continue
        tp_x0 = _resolve_x(tp.get("x_start"), 340.0)
        tp_x1 = _resolve_x(tp.get("x_end"), tp_x0)
        tp_y_off = _resolve_y_offset(tp.get("y_offset"))
        tp_curve = tp.get("motion_curve")
        tp_x, tp_y_eval = _eval_motion_pos(tp_x0, tp_x1, tp_y_off, tp_curve, speech_progress)
        tp_y = _clamp(GROUND_Y + tp_y_eval, 260.0, 1210.0)
        tp_sc = _clamp(float(tp.get("scale", 1.0)), 0.25, 3.0)
        tp_facing = -1 if int(tp.get("facing", 1)) < 0 else 1
        tp_svg = build_prop_svg(
            tp_name,
            x=tp_x,
            y=tp_y,
            scale=tp_sc,
            facing=tp_facing,
            phase=phase,
            colored=True,
            budget=budget,
            scene_context=scene_ctx,
        )
        if tp_svg:
            if str(tp.get("layer") or "").strip().lower() == "fx":
                fx_parts.append(tp_svg)
            else:
                fg_props_parts.append(tp_svg)

    # Render reusable/brain-generated scene_objects (animals, cushions, kites, etc.)
    for obj in sc.get("scene_objects") or []:
        if not isinstance(obj, dict):
            continue
        raw_name = str(obj.get("name") or "").strip()
        if not raw_name:
            continue
        obj_slug = normalize_object_slug(raw_name)
        obj_svg = resolve_stage_object(obj_slug, allow_llm=True, scene_context=scene_ctx)
        if not obj_svg:
            continue
        ox = _resolve_x(obj.get("x"), 540.0)
        oy_off = _resolve_y_offset(obj.get("y_offset"))
        if (
            is_canyon_stage
            and oy_off >= -40.0
            and obj_slug not in {"butterfly", "bird", "rainbow", "balloon", "kite", "rocket"}
        ):
            ox = _clamp_canyon_bank_x(ox)
        oy = _clamp(GROUND_Y + oy_off, 240.0, 1220.0)
        osc = _clamp(float(obj.get("scale", 1.0)), 0.25, 3.0)
        ofacing = -1 if int(obj.get("facing", 1)) < 0 else 1
        wrapped = (
            f'<g class="scene-object obj-{obj_slug}" '
            f'transform="translate({ox:.1f}, {oy:.1f}) scale({osc * ofacing:.3f}, {osc:.3f})">'
            f'{obj_svg}</g>'
        )
        if str(obj.get("layer") or "").strip().lower() == "front":
            fg_props_parts.append(wrapped)
        else:
            scene_obj_back_parts.append(wrapped)

    # Compute dynamic camera framing BEFORE placing screen-space speech bubble & beat SFX chip
    cam_shot = str(sc.get("camera_shot") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not cam_shot:
        sid_num = int(sc.get("id") or 1)
        if in_boat or in_glider:
            cam_shot = "follow_pan"
        elif sid_num == 1:
            cam_shot = "wide"
        elif sid_num % 2 == 0:
            cam_shot = "punch_in"
        else:
            cam_shot = "medium_focus"

    cam_target_name = str(sc.get("camera_target") or "").strip().lower()
    target_idx = 0
    if prepped:
        for i_c, it_c in enumerate(prepped):
            c_name = str(it_c["act"].get("character") or "").strip().lower()
            if cam_target_name and c_name == cam_target_name:
                target_idx = i_c
                break
            if not cam_target_name and speaker and c_name == speaker:
                target_idx = i_c
                break
        target_cx = separated_xs[target_idx]
        target_cy = GROUND_Y + float(prepped[target_idx]["y_offset"])
    else:
        target_cx, target_cy = 540.0, GROUND_Y

    cam_scale = 1.0
    cam_pan_x = 0.0
    cam_pan_y = 0.0
    if cam_shot == "wide":
        cam_pan_x = (ease_in_out(scene_progress) - 0.5) * 14.0
        cam_scale = 1.0 + 0.06 * ease_in_out(scene_progress)
    elif cam_shot == "follow_pan":
        fx = (sum(glider_rider_xs) / len(glider_rider_xs)) if glider_rider_xs else target_cx
        fy = ((sum(glider_rider_cys) / len(glider_rider_cys)) - 175.0) if glider_rider_cys else (target_cy - 175.0)
        cam_scale = 1.28
        max_px = 540.0 * (cam_scale - 1.0) + 70.0
        cam_pan_x = _clamp(cam_scale * (540.0 - fx), -max_px, max_px)
        cam_pan_y = _clamp(60.0 + cam_scale * (750.0 - fy), -360.0, 140.0)
    elif cam_shot == "duo_two_shot" and len(separated_xs) >= 2:
        fx = 0.5 * (min(separated_xs) + max(separated_xs))
        fy = target_cy - 185.0
        cam_scale = 1.24 + 0.14 * ease_in_out(_clamp(speech_progress * 1.2, 0.0, 1.0))
        max_px = 540.0 * (cam_scale - 1.0) + 60.0
        cam_pan_x = _clamp(cam_scale * (540.0 - fx), -max_px, max_px)
        cam_pan_y = _clamp(70.0 + cam_scale * (750.0 - fy), -360.0, 140.0)
    elif cam_shot == "medium_focus":
        u = ease_in_out(_clamp(speech_progress * 1.25, 0.0, 1.0))
        cam_scale = 1.06 + 0.42 * u
        fx = target_cx
        fy = target_cy - 195.0
        max_px = 540.0 * (cam_scale - 1.0) + 85.0
        cam_pan_x = _clamp(cam_scale * (540.0 - fx) * u, -max_px, max_px)
        cam_pan_y = _clamp((65.0 + cam_scale * (750.0 - fy)) * u, -390.0, 140.0)
    elif cam_shot == "punch_in":
        u = ease_in_out(_clamp((speech_progress - 0.10) / 0.52, 0.0, 1.0))
        cam_scale = 1.08 + 0.74 * u
        fx = target_cx
        fy = target_cy - 220.0
        max_px = 540.0 * (cam_scale - 1.0) + 95.0
        cam_pan_x = _clamp(cam_scale * (540.0 - fx) * (0.25 + 0.75 * u), -max_px, max_px)
        cam_pan_y = _clamp((75.0 + cam_scale * (750.0 - fy)) * (0.20 + 0.80 * u), -430.0, 140.0)
    elif cam_shot == "reaction_closeup":
        u = ease_in_out(_clamp(speech_progress / 0.30, 0.0, 1.0))
        cam_scale = 1.50 + 0.55 * u
        fx = target_cx
        fy = target_cy - 240.0
        max_px = 540.0 * (cam_scale - 1.0) + 100.0
        cam_pan_x = _clamp(cam_scale * (540.0 - fx), -max_px, max_px)
        cam_pan_y = _clamp(70.0 + cam_scale * (750.0 - fy), -460.0, 140.0)
    else:
        cam_pan_x = (ease_in_out(scene_progress) - 0.5) * 16.0
        cam_scale = 1.0 + 0.04 * math.sin(math.pi * scene_progress)

    def _to_screen(wx: float, wy: float) -> tuple[float, float]:
        return (
            (540.0 + cam_pan_x) + cam_scale * (wx - 540.0),
            (750.0 + cam_pan_y) + cam_scale * (wy - 750.0),
        )

    # Comic speech bubble rendered in screen-space pointing directly to zoomed speaker headTop
    speech_bubble_svg = ""
    bubble_cfg = sc.get("bubble")
    tip_x_scr, tip_y_scr = 540.0, 740.0
    if isinstance(bubble_cfg, dict):
        b_text = str(bubble_cfg.get("text") or "").strip()
        if b_text:
            b_char = str(bubble_cfg.get("character") or sc.get("speaker") or "").strip().lower()
            target_anchors = char_anchors_by_name.get(b_char)
            if target_anchors is None and char_anchors_by_name:
                target_anchors = next(iter(char_anchors_by_name.values()))
            if target_anchors is not None:
                raw_tx, raw_ty = target_anchors["head_top"]
                raw_ty -= 18.0 if b_char == "boing" else 8.0
                tip_x_scr, tip_y_scr = _to_screen(raw_tx, raw_ty)
            tip_x_scr = _clamp(tip_x_scr, 180.0, 900.0)
            tip_y_scr = _clamp(tip_y_scr, 380.0, 960.0)
            box_x_raw = bubble_cfg.get("box_x")
            box_y_raw = bubble_cfg.get("box_y")
            speech_bubble_svg = build_speech_bubble_svg(
                b_text,
                tip_x=tip_x_scr,
                tip_y=tip_y_scr,
                box_x=float(box_x_raw) if box_x_raw is not None else None,
                box_y=float(box_y_raw) if box_y_raw is not None else None,
            )

    beat_callout = _pick_beat_callout(
        str(sc.get("on_screen_text") or ""),
        str(sc.get("sfx") or ""),
        speech_progress,
    )
    feat_sx, feat_sy = _to_screen(featured_x, featured_y)
    feat_sx = _clamp(feat_sx, 190.0, 880.0)
    feat_sy = _clamp(feat_sy, 310.0, 680.0)
    if speech_bubble_svg and beat_callout:
        if abs(feat_sx - tip_x_scr) < 250.0 and abs(feat_sy - (tip_y_scr - 60.0)) < 150.0:
            feat_sy = _clamp(tip_y_scr - 210.0, 270.0, 480.0)
    caption_words, caption_age = _active_caption_state(t, caption_chunks)

    backdrop_hex = "#FCFBF7"
    if isinstance(bible, dict):
        style = bible.get("animation_style") or {}
        if style.get("backdrop"):
            backdrop_hex = str(style["backdrop"])

    title_str = str(story.get("title") or ep.get("title") or "Zink's Stickman Storytime")
    return {
        "backdrop": backdrop_hex,
        "storybook_bg_svg": bg_res["svg"],
        "eyebrow": "ZINK'S STICKMAN STORYTIME",
        "title": title_str,
        "hide_center_floor": bool(stage_props["hide_center_floor"]) or True,
        "stage_back_svg": stage_props["back_svg"] + "".join(scene_obj_back_parts),
        "shadows_svg": "".join(shadows_parts),
        "characters_svg": "",
        "characters_spec": characters_spec,
        "stage_front_svg": stage_props["front_svg"] + "".join(fg_props_parts),
        "fx_svg": "".join(fx_parts),
        "speech_bubble_svg": speech_bubble_svg,
        "beat_callout": beat_callout,
        "beat_x": round(feat_sx, 1),
        "beat_y": round(feat_sy, 1),
        "beat_progress": _clamp((speech_progress - 0.20) / 0.66, 0.0, 1.0),
        "caption_words": caption_words,
        "caption_age": caption_age,
        "camera_x": round(cam_pan_x, 2),
        "camera_y": round(cam_pan_y, 2),
        "camera_scale": round(cam_scale, 4),
    }


def render_stickman_episode(
    ep: dict[str, Any],
    story: dict[str, Any],
    audio_info: dict[str, Any],
    bible: dict[str, Any],
    out_mp4: Path,
    snapshot_dir: Path | None = None,
) -> Path:
    """Render a deterministic 1080x1920 30fps Stickman Short MP4 via Playwright + FFmpeg."""
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if snapshot_dir is not None:
        snapshot_dir = Path(snapshot_dir)
        snapshot_dir.mkdir(parents=True, exist_ok=True)

    duration_sec = float(audio_info.get("duration_sec") or 0.0)
    if duration_sec <= 0.0:
        duration_sec = sum(max(1.0, float(s.get("duration_hint", 5.0))) for s in (story.get("scenes") or [])) or 35.0

    total_capture_frames = max(1, int(round(duration_sec * CAPTURE_FPS)))
    scene_timings = _compute_scene_timings(story, audio_info, duration_sec)
    caption_chunks = _build_caption_chunks(audio_info)

    wav_path_raw = audio_info.get("wav_path")
    wav_path = Path(wav_path_raw) if wav_path_raw else None
    has_audio = bool(wav_path and wav_path.is_file())

    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-framerate",
        str(CAPTURE_FPS),
        "-i",
        "-",
    ]
    if has_audio:
        ffmpeg_cmd.extend(["-i", str(wav_path)])
    else:
        ffmpeg_cmd.extend(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"])

    ffmpeg_cmd.extend(
        [
            "-vf",
            f"fps={FPS}",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    )

    snapshot_frames = {
        max(0, min(total_capture_frames - 1, int(total_capture_frames * frac))): idx + 1
        for idx, frac in enumerate((0.10, 0.36, 0.64, 0.88))
    }

    proc = subprocess.Popen(
        ffmpeg_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.goto(TEMPLATE_PATH.as_uri(), wait_until="load")

            for batch_start in range(0, total_capture_frames, BATCH_SIZE):
                batch_indices = list(range(batch_start, min(total_capture_frames, batch_start + BATCH_SIZE)))
                batch_states = [
                    _build_frame_state(
                        t=idx / CAPTURE_FPS,
                        duration_sec=duration_sec,
                        ep=ep,
                        story=story,
                        bible=bible,
                        scene_timings=scene_timings,
                        caption_chunks=caption_chunks,
                    )
                    for idx in batch_indices
                ]
                data_urls: list[str] = page.evaluate(
                    "(arr) => window.renderAndCaptureBatch(arr, 0.88)",
                    batch_states,
                )
                for idx, data_url in zip(batch_indices, data_urls):
                    jpeg_b64 = data_url.split(",", 1)[1]
                    proc.stdin.write(base64.b64decode(jpeg_b64))

                if snapshot_dir is not None:
                    for idx, state in zip(batch_indices, batch_states):
                        if idx in snapshot_frames:
                            snap_num = snapshot_frames[idx]
                            page.evaluate("(s) => window.renderFrame(s)", state)
                            page.screenshot(path=str(snapshot_dir / f"keyframe_{snap_num}.png"), type="png")

            browser.close()
    finally:
        if proc.stdin:
            proc.stdin.close()

    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    ret = proc.wait()
    if ret != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace")
        raise RuntimeError(f"FFmpeg failed with exit code {ret}: {err_msg}")

    if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise RuntimeError(f"Expected rendered MP4 was not created: {out_mp4}")

    return out_mp4
