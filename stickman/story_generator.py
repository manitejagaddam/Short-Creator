"""Story beat generator for Zinker Stickman Storytime Shorts & Reels.

Generates structured 7-beat kid-safe stickman story scripts matching the
Zinker series bible (`1080x1920`, bold black-ink stick figures, eyes/mouth
only, max 2 colored props per frame, zero violence/injury).

LLM isolation:
  1. `ZINKER_GROQ_API_KEY` (model `ZINKER_GROQ_MODEL`, default `openai/gpt-oss-120b`)
  2. Fallback `ZINKER_GEMINI_API_KEY` (`ZINKER_GEMINI_TEXT_MODEL`, default `gemini-3.5-flash-lite`)
  3. Deterministic structured fallback (including the full canonical EP01 script)
Never reads Tiny Genius's `GROQ_API_KEY` or `GEMINI_API_KEY`.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

import requests

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

_GROQ_LOCK = threading.Lock()
_LAST_GROQ_TS = 0.0

VALID_SPEAKERS = ("Narrator", "Zink", "Plum", "Boing", "Pebble", "Spark")
VALID_EXPRESSIONS = (
    "curious",
    "joy",
    "wonder",
    "determined",
    "oops",
    "kind",
    "think",
    "sleepy",
)
VALID_POSES = (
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
COLORED_PROPS = {
    "scarf",
    "notebook",
    "notebook_blueprint",
    "paper_hat",
    "paper_pancake",
    "umbrella_closed",
    "umbrella_open",
    "umbrella_boat",
    "bandana",
    "paper_glider",
    "backpack",
    "report_card_high",
    "report_card_low",
    "pencil",
}
BLACK_INK_PROPS = {
    "puddle",
    "lily_pad",
    "idea_sparkles",
    "canyon_gap",
    "finish_ribbon",
    "cookie",
    "blocks",
    "wind_lines",
    "homework_paper",
}
ALL_VALID_PROPS = COLORED_PROPS | BLACK_INK_PROPS
VALID_CAMERA_SHOTS = (
    "wide",
    "medium_focus",
    "punch_in",
    "reaction_closeup",
    "duo_two_shot",
    "follow_pan",
)
VALID_MOTION_CURVES = (
    "linear",
    "arc",
    "zigzag_boomerang",
    "loop_drop",
    "glide_across",
    "hop_bounce",
)

_EXPR_ALIASES = {
    "whoa": "wonder",
    "whoa / wonder": "wonder",
    "amazed": "wonder",
    "pure joy": "joy",
    "giggle": "joy",
    "happy": "joy",
    "excited": "joy",
    "silly oops": "oops",
    "confused": "oops",
    "gentle kindness": "kind",
    "warm": "kind",
    "think-pause": "think",
    "thinking": "think",
    "slow blink": "think",
    "sleepy / cozy": "sleepy",
    "cozy": "sleepy",
    "ready": "determined",
}

_POSE_ALIASES = {
    "stand": "idle",
    "standing": "idle",
    "walk": "run",
    "sprint": "run",
    "leap": "jump",
    "hop": "jump",
    "bounce": "jump",
    "squat": "crouch",
    "skid": "crouch",
    "clap": "wave",
    "cheer": "wave",
    "highfive": "high_five",
    "high-five": "high_five",
    "row": "paddle",
    "hold": "hold_prop",
}

_CHARACTER_DEFAULT_PROP = {
    "Zink": "scarf",
    "Plum": "notebook",
    "Boing": "paper_hat",
    "Pebble": "umbrella_closed",
    "Spark": "bandana",
}


def _get_zinker_env(key: str, default: str = "") -> str:
    """Read Zinker-isolated env vars without touching Tiny Genius keys."""
    try:
        from stickman.config import get_zinker_setting, load_zinker_env

        load_zinker_env()
        return get_zinker_setting(key, default)
    except Exception:
        val = os.getenv(key, "").strip()
        return val if val else default


def _normalize_speaker(raw: Any) -> str:
    txt = str(raw or "Narrator").strip()
    for spk in VALID_SPEAKERS:
        if spk.lower() == txt.lower():
            return spk
    return "Narrator"


def _normalize_character(raw: Any) -> str:
    txt = str(raw or "Zink").strip().lower()
    for ch in ("Zink", "Plum", "Boing", "Pebble", "Spark"):
        if ch.lower() == txt:
            return ch
    return "Zink"


def _normalize_expr(raw: Any) -> str:
    txt = str(raw or "curious").strip().lower()
    if txt in VALID_EXPRESSIONS:
        return txt
    for k, v in _EXPR_ALIASES.items():
        if k in txt:
            return v
    return "curious"


def _normalize_pose(raw: Any) -> str:
    txt = str(raw or "idle").strip().lower()
    if txt in VALID_POSES:
        return txt
    for k, v in _POSE_ALIASES.items():
        if k in txt:
            return v
    return "idle"


def _normalize_prop(raw: Any) -> str | None:
    if raw is None:
        return None
    txt = str(raw).strip().lower().replace(" ", "_").replace("-", "_")
    if not txt or txt in {"none", "null", "n/a"}:
        return None
    if txt in ALL_VALID_PROPS:
        return txt
    if "umbrella" in txt:
        if "boat" in txt or "flip" in txt or "upside" in txt:
            return "umbrella_boat"
        if "open" in txt:
            return "umbrella_open"
        return "umbrella_closed"
    if "pancake" in txt or "flat_paper" in txt or "unfolded" in txt or "flat_sheet" in txt:
        return "paper_pancake"
    if "blueprint" in txt or "diagram" in txt:
        return "notebook_blueprint"
    if "glider" in txt or "plane" in txt or "wing" in txt:
        return "paper_glider"
    if "bandana" in txt or "headband" in txt or "spark" in txt:
        return "bandana"
    if "hat" in txt:
        return "paper_hat"
    if "scarf" in txt:
        return "scarf"
    if "notebook" in txt or "book" in txt:
        return "notebook"
    if "backpack" in txt or "school_bag" in txt or txt == "bag":
        return "backpack"
    if "homework" in txt or txt == "hw":
        return "homework_paper"
    if "report_card_high" in txt or "97" in txt or "exam_high" in txt:
        return "report_card_high"
    if "report_card" in txt or "36" in txt or "exam" in txt:
        return "report_card_low"
    if "pencil" in txt or "pen" in txt:
        return "pencil"
    return None


def _normalize_camera_shot(raw: Any, scene_id: int = 1) -> str:
    txt = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if txt in VALID_CAMERA_SHOTS:
        return txt
    if "close" in txt:
        return "reaction_closeup"
    if "punch" in txt:
        return "punch_in"
    if "duo" in txt or "two" in txt:
        return "duo_two_shot"
    if "follow" in txt or "pan" in txt:
        return "follow_pan"
    if "med" in txt or "focus" in txt:
        return "medium_focus"
    if "wide" in txt:
        return "wide"
    return "wide" if scene_id == 1 else ("punch_in" if scene_id % 2 == 0 else "medium_focus")


def _normalize_motion_curve(raw: Any) -> str:
    txt = str(raw or "linear").strip().lower().replace("-", "_").replace(" ", "_")
    if txt in VALID_MOTION_CURVES:
        return txt
    if "boomerang" in txt or "zigzag" in txt:
        return "zigzag_boomerang"
    if "loop" in txt:
        return "loop_drop"
    if "glide" in txt or "soar" in txt:
        return "glide_across"
    if "hop" in txt or "bounce" in txt:
        return "hop_bounce"
    if "arc" in txt or "jump" in txt:
        return "arc"
    return "linear"


def _normalize_bubble(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()[:42]
    if not text:
        return None
    return {
        "character": _normalize_character(raw.get("character")),
        "text": text,
    }


def _normalize_thrown_props(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:3]:
        if not isinstance(item, dict):
            continue
        prop = _normalize_prop(item.get("prop") or item.get("name"))
        if not prop:
            continue
        x_start = round(_clamp_float(item.get("x_start"), 110.0, 950.0, 380.0), 1)
        x_end = round(_clamp_float(item.get("x_end"), 110.0, 950.0, x_start), 1)
        y_offset = round(_clamp_float(item.get("y_offset"), -420.0, 80.0, -95.0), 1)
        out.append(
            {
                "prop": prop,
                "x_start": x_start,
                "x_end": x_end,
                "y_offset": y_offset,
                "motion_curve": _normalize_motion_curve(item.get("motion_curve")),
                "scale": round(_clamp_float(item.get("scale"), 0.5, 2.0, 1.0), 2),
                "facing": -1 if str(item.get("facing", 1)) == "-1" else 1,
            }
        )
    return out


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f))


def _canonical_ep01_story(ep: dict[str, Any]) -> dict[str, Any]:
    """Full canonical 4-beat Daily Life Relatable script (<20s: ~16-18s) for EP01 (Why Your Backpack Hides Your Homework!)."""
    classroom_bg = (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "cheerful sunlit school classroom hallway with green chalkboard, warm wooden floor, big sunny window, "
        "uncluttered open center stage, warm storybook style, no text, no characters"
    )
    return {
        "title": ep.get("title") or "Why Your Backpack Hides Your Homework!",
        "hook": ep.get("hook_line") or "Teacher asks for homework—Zink's bag swallows it!",
        "scenes": [
            {
                "id": 1,
                "name": "Morning Bag Panic",
                "duration_hint": 3.8,
                "visual_hold_sec": 0.42,
                "narration": "Teacher asks for homework—Zink's bag swallows it!",
                "speaker": "Narrator",
                "on_screen_text": "HUH?!",
                "sfx": "pop_skid",
                "music_mood": "bouncy",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_hallway",
                "bg_prompt": classroom_bg,
                "camera_shot": "wide",
                "camera_target": "Zink",
                "bubble": {"character": "Zink", "text": "Where's my homework?!"},
                "thrown_props": [
                    {"prop": "backpack", "x_start": 505.0, "x_end": 505.0, "y_offset": -95.0, "motion_curve": "linear", "scale": 1.15, "facing": 1}
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "curious", "pose": "idle", "x_start": 230.0, "x_end": 230.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                    {"character": "Zink", "expr": "oops", "pose": "crouch", "x_start": 430.0, "x_end": 435.0, "y_offset": 0.0, "scale_x": 1.08, "scale_y": 0.92, "facing": 1, "prop": "scarf", "effect": "skid_dust", "motion_curve": "linear"},
                    {"character": "Boing", "expr": "wonder", "pose": "idle", "x_start": 690.0, "x_end": 690.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 2,
                "name": "Everything Else Pops Out",
                "duration_hint": 4.2,
                "visual_hold_sec": 0.45,
                "narration": "Out flies a cushion and a sleepy toy duck!",
                "speaker": "Zink",
                "on_screen_text": "QUACK?!",
                "sfx": "boing",
                "music_mood": "playful",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_hallway",
                "bg_prompt": classroom_bg,
                "camera_shot": "medium_focus",
                "camera_target": "Zink",
                "bubble": {"character": "Boing", "text": "Why a duck in class?!"},
                "thrown_props": [
                    {"prop": "backpack", "x_start": 490.0, "x_end": 490.0, "y_offset": -90.0, "motion_curve": "linear", "scale": 1.15, "facing": 1},
                    {"prop": "cushion", "x_start": 495.0, "x_end": 725.0, "y_offset": -145.0, "motion_curve": "arc", "scale": 0.95, "facing": 1},
                ],
                "scene_objects": [
                    {"name": "duck", "x": 620.0, "y_offset": 0.0, "scale": 1.0, "facing": -1},
                ],
                "actions": [
                    {"character": "Zink", "expr": "oops", "pose": "wave", "x_start": 410.0, "x_end": 415.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "scarf", "effect": None, "motion_curve": "hop_bounce"},
                    {"character": "Boing", "expr": "joy", "pose": "point", "x_start": 745.0, "x_end": 755.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 3,
                "name": "Close-Up Panic Eyes",
                "duration_hint": 4.0,
                "visual_hold_sec": 0.50,
                "narration": "Upside down! Still zero homework!",
                "speaker": "Narrator",
                "on_screen_text": "EMPTY?!",
                "sfx": "whoosh",
                "music_mood": "mystery",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_hallway",
                "bg_prompt": classroom_bg,
                "camera_shot": "reaction_closeup",
                "camera_target": "Zink",
                "bubble": {"character": "Zink", "text": "NOT AGAIN!!"},
                "thrown_props": [
                    {"prop": "backpack", "x_start": 500.0, "x_end": 500.0, "y_offset": -135.0, "motion_curve": "linear", "scale": 1.1, "facing": -1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Zink", "expr": "wonder", "pose": "think", "x_start": 440.0, "x_end": 440.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "scarf", "effect": None, "motion_curve": "linear"},
                    {"character": "Plum", "expr": "kind", "pose": "idle", "x_start": 240.0, "x_end": 240.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 4,
                "name": "Front Pocket Twist",
                "duration_hint": 4.6,
                "visual_hold_sec": 0.55,
                "narration": "Plum points at the front pocket—right there all along!",
                "speaker": "Plum",
                "on_screen_text": "FOUND!",
                "sfx": "yay",
                "music_mood": "celebration",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_hallway",
                "bg_prompt": classroom_bg,
                "camera_shot": "punch_in",
                "camera_target": "Plum",
                "bubble": {"character": "Plum", "text": "Check the front pocket!"},
                "thrown_props": [
                    {"prop": "homework_paper", "x_start": 505.0, "x_end": 505.0, "y_offset": -175.0, "motion_curve": "hop_bounce", "scale": 1.25, "facing": 1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "joy", "pose": "point", "x_start": 290.0, "x_end": 300.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": "confetti_stars", "motion_curve": "hop_bounce"},
                    {"character": "Zink", "expr": "joy", "pose": "high_five", "x_start": 520.0, "x_end": 515.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": "scarf", "effect": None, "motion_curve": "hop_bounce"},
                    {"character": "Boing", "expr": "joy", "pose": "wave", "x_start": 745.0, "x_end": 750.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "hop_bounce"},
                ],
            },
        ],
        "lesson": ep.get("lesson") or "Check the simple front pocket before dumping your whole bag!",
        "next_tease": ep.get("next_tease") or "Report card time next—and Plum vs Zink could not react more differently!",
    }


def _canonical_ep02_story(ep: dict[str, Any]) -> dict[str, Any]:
    """Full canonical 6-beat Comedy Slapstick script for EP02 (97/100 Crying vs 36/100 Victory Dance!)."""
    class_bg = (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "cheerful sunlit school classroom with green chalkboard, warm wooden floor, big sunny window, "
        "uncluttered open center stage, warm storybook style, no text, no characters"
    )
    return {
        "title": ep.get("title") or "97/100 Crying vs 36/100 Victory Dance!",
        "hook": ep.get("hook_line") or "Test papers just came back in class—watch both reactions!",
        "scenes": [
            {
                "id": 1,
                "name": "Test Paper Handoff",
                "duration_hint": 5.4,
                "visual_hold_sec": 0.90,
                "narration": "Test papers just came back in class—watch both reactions!",
                "speaker": "Narrator",
                "on_screen_text": "RESULTS!",
                "sfx": "ding",
                "music_mood": "bouncy",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "wide",
                "camera_target": "Plum",
                "bubble": {"character": "Plum", "text": "Oh no... let me look!"},
                "thrown_props": [
                    {"prop": "report_card_high", "x_start": 395.0, "x_end": 395.0, "y_offset": -155.0, "motion_curve": "linear", "scale": 1.12, "facing": 1},
                    {"prop": "report_card_low", "x_start": 695.0, "x_end": 695.0, "y_offset": -145.0, "motion_curve": "linear", "scale": 1.12, "facing": 1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "oops", "pose": "hold_prop", "x_start": 300.0, "x_end": 300.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                    {"character": "Zink", "expr": "curious", "pose": "idle", "x_start": 605.0, "x_end": 605.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": "scarf", "effect": None, "motion_curve": "linear"},
                    {"character": "Boing", "expr": "wonder", "pose": "idle", "x_start": 790.0, "x_end": 790.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 2,
                "name": "Plum's 97 Out of 100 Tragedy",
                "duration_hint": 6.0,
                "visual_hold_sec": 1.05,
                "narration": "Plum got ninety-seven out of a hundred—and gasps in total tragedy!",
                "speaker": "Plum",
                "on_screen_text": "97/100?!",
                "sfx": "boing",
                "music_mood": "mystery",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "punch_in",
                "camera_target": "Plum",
                "bubble": {"character": "Plum", "text": "ONLY 97 out of 100?!"},
                "thrown_props": [
                    {"prop": "report_card_high", "x_start": 405.0, "x_end": 405.0, "y_offset": -165.0, "motion_curve": "linear", "scale": 1.25, "facing": 1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "oops", "pose": "think", "x_start": 310.0, "x_end": 310.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                    {"character": "Zink", "expr": "curious", "pose": "idle", "x_start": 620.0, "x_end": 620.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": "scarf", "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 3,
                "name": "Zink Flips His Paper Over",
                "duration_hint": 5.8,
                "visual_hold_sec": 1.05,
                "narration": "Wait... Zink slowly flips his quiz paper—thirty-six... PASS!",
                "speaker": "Narrator",
                "on_screen_text": "36/100?!",
                "sfx": "whoosh",
                "music_mood": "playful",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "reaction_closeup",
                "camera_target": "Zink",
                "bubble": {"character": "Zink", "text": "WAIT... I PASSED?!"},
                "thrown_props": [
                    {"prop": "report_card_low", "x_start": 660.0, "x_end": 660.0, "y_offset": -165.0, "motion_curve": "linear", "scale": 1.25, "facing": 1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "oops", "pose": "think", "x_start": 270.0, "x_end": 270.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                    {"character": "Zink", "expr": "wonder", "pose": "hold_prop", "x_start": 560.0, "x_end": 560.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "scarf", "effect": None, "motion_curve": "linear"},
                ],
            },
            {
                "id": 4,
                "name": "The Greatest Victory Dance",
                "duration_hint": 6.0,
                "visual_hold_sec": 0.95,
                "narration": "Best day EVER! Zink and Boing throw the biggest party over thirty-six!",
                "speaker": "Zink",
                "on_screen_text": "PARTY!!",
                "sfx": "yay",
                "music_mood": "celebration",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "duo_two_shot",
                "camera_target": "Zink",
                "bubble": {"character": "Zink", "text": "36 IS A+ TO ME!!"},
                "thrown_props": [
                    {"prop": "report_card_low", "x_start": 565.0, "x_end": 565.0, "y_offset": -215.0, "motion_curve": "hop_bounce", "scale": 1.20, "facing": 1},
                ],
                "scene_objects": [],
                "actions": [
                    {"character": "Zink", "expr": "joy", "pose": "jump", "x_start": 470.0, "x_end": 480.0, "y_offset": 0.0, "scale_x": 0.95, "scale_y": 1.08, "facing": 1, "prop": "scarf", "effect": "confetti_stars", "motion_curve": "arc"},
                    {"character": "Boing", "expr": "joy", "pose": "high_five", "x_start": 670.0, "x_end": 665.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "hop_bounce"},
                ],
            },
            {
                "id": 5,
                "name": "Plum Can't Even With Them",
                "duration_hint": 5.6,
                "visual_hold_sec": 1.0,
                "narration": "Plum can't stop laughing—even ninety-seven deserves a giant smile!",
                "speaker": "Plum",
                "on_screen_text": "HAHA!",
                "sfx": "boing",
                "music_mood": "upbeat",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "medium_focus",
                "camera_target": "Plum",
                "bubble": {"character": "Plum", "text": "Haha, okay let's celebrate!"},
                "thrown_props": [],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "joy", "pose": "wave", "x_start": 270.0, "x_end": 280.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": "idea_sparkles", "motion_curve": "hop_bounce"},
                    {"character": "Zink", "expr": "joy", "pose": "high_five", "x_start": 485.0, "x_end": 485.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "scarf", "effect": None, "motion_curve": "hop_bounce"},
                    {"character": "Boing", "expr": "joy", "pose": "jump", "x_start": 690.0, "x_end": 690.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "hop_bounce"},
                ],
            },
            {
                "id": 6,
                "name": "Fun Takeaway",
                "duration_hint": 5.0,
                "visual_hold_sec": 0.90,
                "narration": "Try your best—and never forget to celebrate every win!",
                "speaker": "Narrator",
                "on_screen_text": "WIN!",
                "sfx": "yay",
                "music_mood": "celebration",
                "stage_setup": "none",
                "bg_slug": "sunny_classroom_desks",
                "bg_prompt": class_bg,
                "camera_shot": "wide",
                "camera_target": "Zink",
                "bubble": {"character": "Boing", "text": "High-five squad!!"},
                "thrown_props": [],
                "scene_objects": [],
                "actions": [
                    {"character": "Plum", "expr": "joy", "pose": "wave", "x_start": 240.0, "x_end": 240.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "notebook", "effect": None, "motion_curve": "linear"},
                    {"character": "Zink", "expr": "joy", "pose": "high_five", "x_start": 470.0, "x_end": 470.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": 1, "prop": "scarf", "effect": "confetti_stars", "motion_curve": "linear"},
                    {"character": "Boing", "expr": "joy", "pose": "high_five", "x_start": 690.0, "x_end": 690.0, "y_offset": 0.0, "scale_x": 1.0, "scale_y": 1.0, "facing": -1, "prop": None, "effect": None, "motion_curve": "linear"},
                ],
            },
        ],
        "lesson": ep.get("lesson") or "Effort counts—and laughing with friends beats stressing over three tiny points!",
        "next_tease": ep.get("next_tease") or "Five minutes left in class next—why does the clock move backwards?!",
    }


def _call_zinker_groq(prompt: str, system_prompt: str) -> str | None:
    global _LAST_GROQ_TS
    api_key = _get_zinker_env("ZINKER_GROQ_API_KEY")
    if not api_key:
        return None
    model = _get_zinker_env("ZINKER_GROQ_MODEL", DEFAULT_GROQ_MODEL) or DEFAULT_GROQ_MODEL
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 3500,
        "temperature": 0.6,
    }
    if "gpt-oss" in model.lower():
        payload["reasoning_effort"] = "low"

    for attempt in range(2):
        with _GROQ_LOCK:
            wait = 1.8 - (time.monotonic() - _LAST_GROQ_TS)
            if wait > 0:
                time.sleep(wait)
            _LAST_GROQ_TS = time.monotonic()
        try:
            resp = requests.post(
                GROQ_API_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=60,
            )
            if resp.ok:
                choices = resp.json().get("choices") or []
                if choices:
                    content = str(choices[0].get("message", {}).get("content") or "").strip()
                    if content:
                        return content
                break
            if resp.status_code == 429 and attempt == 0:
                time.sleep(3.0)
                continue
            break
        except Exception:
            break
    return None


def _call_zinker_gemini(prompt: str) -> str | None:
    api_key = _get_zinker_env("ZINKER_GEMINI_API_KEY")
    if not api_key:
        return None
    model = _get_zinker_env("ZINKER_GEMINI_TEXT_MODEL", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=50,
        )
        if resp.ok:
            cands = resp.json().get("candidates") or []
            if cands:
                parts = cands[0].get("content", {}).get("parts") or []
                if parts and parts[0].get("text"):
                    return str(parts[0]["text"]).strip()
    except Exception:
        pass
    return None


def _extract_json_obj(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I | re.M).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", cleaned)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _enforce_max_two_colored_props(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    colored_seen = 0
    for act in actions:
        prop = act.get("prop")
        if prop in COLORED_PROPS:
            if colored_seen >= 2:
                act["prop"] = None
            else:
                colored_seen += 1
    return actions


def _infer_stage_setup(ep: dict[str, Any], raw_stage: str | None = None) -> str:
    raw_txt = (raw_stage or "").strip().lower()
    if raw_txt:
        if raw_txt == "none":
            return "none"
        if "canyon" in raw_txt or "gap" in raw_txt:
            return "canyon_gap"
        if "paper_glider" in raw_txt or "glider" in raw_txt:
            return "paper_glider"
        for tag in ("puddle", "cookie", "blocks", "finish_ribbon", "lily_pad"):
            if tag in raw_txt or tag.replace("_", " ") in raw_txt:
                return tag

    txt = f"{ep.get('title', '')} {ep.get('problem', '')}".lower()
    for tag in ("puddle", "canyon_gap", "paper_glider", "cookie", "blocks", "finish_ribbon", "lily_pad"):
        if tag in txt or tag.replace("_", " ") in txt:
            return tag
    if "gap" in txt or "fly" in txt or "glider" in txt:
        return "canyon_gap"
    if "tower" in txt or "stack" in txt or "block" in txt:
        return "blocks"
    if "race" in txt or "finish" in txt:
        return "finish_ribbon"
    if "cookie" in txt or "share" in txt:
        return "cookie"
    return "none"


def _slugify(raw: Any, default: str = "") -> str:
    txt = re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower().replace("-", "_").replace(" ", "_"))
    txt = re.sub(r"_+", "_", txt).strip("_")
    return txt[:48] if txt else default


def _infer_bg_spec(
    ep: dict[str, Any],
    stage_setup: str,
    raw_slug: Any = None,
    raw_prompt: Any = None,
) -> tuple[str, str]:
    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    title_slug = _slugify(ep.get("title"), f"ep_{ep_id:02d}_story")[:28].strip("_")

    slug = _slugify(raw_slug, "")
    if not slug:
        txt_all = f"{stage_setup} {ep.get('title', '')} {ep.get('problem', '')}".lower()
        if stage_setup == "canyon_gap":
            slug = "windy_canyon_cliffs"
        elif any(k in txt_all for k in ("classroom", "class", "homework", "exam", "report card", "teacher", "pencil")):
            slug = "sunny_classroom_hallway"
        elif any(k in txt_all for k in ("bedroom", "closet", "picture day")):
            slug = "cozy_bedroom_morning"
        elif any(k in txt_all for k in ("kitchen", "microwave", "cookie", "jar", "dinner")) and "meadow" not in txt_all:
            slug = "sunny_kitchen_counter"
        elif any(k in txt_all for k in ("night", "floorboard", "midnight")):
            slug = "moonlit_wooden_hallway"
        elif any(k in txt_all for k in ("rain", "umbrella")):
            slug = "rainy_park_walkway"
        elif stage_setup == "puddle":
            slug = "sunny_pond_meadow"
        elif stage_setup == "cookie":
            slug = "sunny_picnic_cookie_meadow"
        elif stage_setup == "blocks":
            slug = f"block_yard_{title_slug}"[:48].strip("_")
        elif stage_setup == "finish_ribbon":
            slug = f"race_meadow_{title_slug}"[:48].strip("_")
        else:
            slug = f"ep{ep_id:02d}_{title_slug}"[:48].strip("_")

    prompt = str(raw_prompt or "").strip()
    if not prompt:
        if stage_setup == "canyon_gap":
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "breezy sunlit sandstone canyon cliffs with emerald grass rims, misty gorge in center, "
                "fluffy drifting clouds, uncluttered center stage, warm storybook style, no text, no characters"
            )
        elif "classroom" in slug:
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "cheerful sunlit school classroom with green chalkboard, warm wooden floor, big sunny window, "
                "uncluttered open center stage, warm storybook style, no text, no characters"
            )
        elif "bedroom" in slug:
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "cozy morning kids bedroom with warm sunlit window, pastel closet door, wooden floor, "
                "uncluttered open center stage, warm storybook style, no text, no characters"
            )
        elif "kitchen" in slug:
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "bright cozy family kitchen interior, warm pastel cabinets, sunlit window, wooden floor, "
                "uncluttered open center stage, warm storybook style, no text, no characters"
            )
        elif "night" in slug or "moonlit" in slug:
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "cozy moonlit wooden hallway interior at night, starry window light, soft indigo shadows, "
                "uncluttered center stage, warm storybook style, no text, no characters"
            )
        elif "rain" in slug:
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "soft rainy park walkway with gentle silver drizzle, pastel clouds, cozy trees, "
                "uncluttered center stage, warm storybook style, no text, no characters"
            )
        elif stage_setup == "puddle":
            prompt = (
                "watercolor pastel children's picture book background illustration, vertical 9:16, "
                "sunny rolling green meadow hills, soft blue sky, cozy trees, gentle sunlit pond edge with reeds, "
                "uncluttered open center stage, warm storybook style, no text, no characters"
            )
        else:
            topic = str(ep.get("title") or ep.get("problem") or "sunny storybook meadow").strip()
            prompt = (
                f"watercolor pastel children's picture book background illustration, vertical 9:16, "
                f"setting inspired by {topic[:90]}, gentle rolling hills, cozy trees, soft fluffy clouds, "
                f"uncluttered open center stage, warm storybook style, no text, no characters"
            )
    return slug, prompt[:280]


def _normalize_scene_objects(raw_objs: Any, stage_setup: str) -> list[dict[str, Any]]:
    if not isinstance(raw_objs, list):
        return []
    is_canyon = "canyon" in stage_setup or "gap" in stage_setup
    out: list[dict[str, Any]] = []
    for item in raw_objs[:4]:
        if isinstance(item, str):
            obj_dict: dict[str, Any] = {"name": item}
        elif isinstance(item, dict):
            obj_dict = item
        else:
            continue
        name = _slugify(obj_dict.get("name"), "")
        if not name:
            continue
        x = round(_clamp_float(obj_dict.get("x"), 110.0, 950.0, 540.0), 1)
        y_off = round(_clamp_float(obj_dict.get("y_offset"), -420.0, 60.0, 0.0), 1)
        if is_canyon and y_off >= -40.0 and 420.0 < x < 720.0:
            x = 400.0 if x < 570.0 else 740.0
        out.append(
            {
                "name": name,
                "x": x,
                "y_offset": y_off,
                "scale": round(_clamp_float(obj_dict.get("scale"), 0.5, 1.8, 1.0), 2),
                "facing": -1 if str(obj_dict.get("facing", 1)) == "-1" else 1,
            }
        )
    return out


def _clamp_canyon_bank_x(x: float, prefer_right: bool | None = None) -> float:
    if prefer_right is True:
        return _clamp_float(x, 720.0, 880.0, 760.0)
    if prefer_right is False:
        return _clamp_float(x, 140.0, 420.0, 280.0)
    if x >= 570.0:
        return _clamp_float(x, 720.0, 880.0, 760.0)
    return _clamp_float(x, 140.0, 420.0, 280.0)


def _enforce_canyon_spatial_logic(stage_setup: str, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep grounded canyon characters on left/right cliffs and aerial gliders soaring high over the chasm."""
    if "canyon" not in stage_setup and "gap" not in stage_setup:
        return actions
    for act in actions:
        curve = str(act.get("motion_curve") or "linear")
        is_aerial = (
            act.get("prop") == "paper_glider"
            or float(act.get("y_offset", 0.0)) < -40.0
            or act.get("pose") == "jump"
            or curve in ("glide_across", "loop_drop", "arc")
        )
        if is_aerial:
            if act.get("prop") == "paper_glider" and float(act.get("y_offset", 0.0)) > -120.0:
                act["y_offset"] = -155.0
            continue
        act["y_offset"] = 0.0
        on_right = float(act.get("x_start", 0.0)) >= 570.0
        act["x_start"] = _clamp_canyon_bank_x(float(act.get("x_start", 280.0)), prefer_right=on_right)
        act["x_end"] = _clamp_canyon_bank_x(float(act.get("x_end", 300.0)), prefer_right=on_right)
    return actions


def _normalize_story_payload(raw: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
    scenes_raw = raw.get("scenes")
    if not isinstance(scenes_raw, list) or len(scenes_raw) < 3:
        raise ValueError("LLM story missing valid scenes list")

    normalized_scenes: list[dict[str, Any]] = []
    for idx, sc in enumerate(scenes_raw[:7], start=1):
        if not isinstance(sc, dict):
            continue
        actions_in = sc.get("actions") if isinstance(sc.get("actions"), list) else []
        norm_actions: list[dict[str, Any]] = []
        for a_idx, act in enumerate(actions_in[:5]):
            if not isinstance(act, dict):
                continue
            char = _normalize_character(act.get("character"))
            default_x = 160.0 + a_idx * 160.0
            norm_actions.append(
                {
                    "character": char,
                    "expr": _normalize_expr(act.get("expr")),
                    "pose": _normalize_pose(act.get("pose")),
                    "x_start": round(_clamp_float(act.get("x_start"), 120.0, 920.0, default_x), 1),
                    "x_end": round(_clamp_float(act.get("x_end"), 120.0, 920.0, default_x + 20.0), 1),
                    "y_offset": round(_clamp_float(act.get("y_offset"), -260.0, 60.0, 0.0), 1),
                    "scale_x": round(_clamp_float(act.get("scale_x"), 0.75, 1.35, 1.0), 2),
                    "scale_y": round(_clamp_float(act.get("scale_y"), 0.75, 1.35, 1.0), 2),
                    "facing": -1 if str(act.get("facing", 1)) == "-1" else 1,
                    "prop": _normalize_prop(act.get("prop")),
                    "effect": str(act["effect"]).strip() if act.get("effect") else None,
                    "motion_curve": _normalize_motion_curve(act.get("motion_curve")),
                }
            )
        if not norm_actions:
            norm_actions = [
                {
                    "character": "Zink",
                    "expr": "curious",
                    "pose": "wave",
                    "x_start": 320.0,
                    "x_end": 460.0,
                    "y_offset": 0.0,
                    "scale_x": 1.0,
                    "scale_y": 1.0,
                    "facing": 1,
                    "prop": "scarf",
                    "effect": None,
                    "motion_curve": "linear",
                }
            ]
        stage_setup = _infer_stage_setup(ep, sc.get("stage_setup"))
        _enforce_canyon_spatial_logic(stage_setup, norm_actions)
        _enforce_max_two_colored_props(norm_actions)
        bg_slug, bg_prompt = _infer_bg_spec(ep, stage_setup, sc.get("bg_slug"), sc.get("bg_prompt"))
        scene_objects = _normalize_scene_objects(sc.get("scene_objects"), stage_setup)
        normalized_scenes.append(
            {
                "id": idx,
                "name": str(sc.get("name") or f"Beat {idx}").strip()[:60],
                "duration_hint": round(_clamp_float(sc.get("duration_hint"), 4.0, 9.5, 6.0), 2),
                "visual_hold_sec": round(_clamp_float(sc.get("visual_hold_sec"), 0.4, 1.8, 0.72), 2),
                "narration": str(sc.get("narration") or "").strip() or str(ep.get("hook_line") or "Look at this!"),
                "speaker": _normalize_speaker(sc.get("speaker")),
                "on_screen_text": str(sc.get("on_screen_text") or "").strip()[:56] or f"BEAT {idx}!",
                "sfx": str(sc.get("sfx") or "ding").strip().lower(),
                "music_mood": str(sc.get("music_mood") or "playful").strip().lower(),
                "stage_setup": stage_setup,
                "bg_slug": bg_slug,
                "bg_prompt": bg_prompt,
                "camera_shot": _normalize_camera_shot(sc.get("camera_shot"), idx),
                "camera_target": str(sc.get("camera_target") or "").strip(),
                "bubble": _normalize_bubble(sc.get("bubble")),
                "thrown_props": _normalize_thrown_props(sc.get("thrown_props")),
                "scene_objects": scene_objects,
                "actions": norm_actions,
            }
        )

    if len(normalized_scenes) < 3:
        raise ValueError("Too few normalized scenes")

    return {
        "title": str(raw.get("title") or ep.get("title") or "Zink's Stickman Adventure").strip(),
        "hook": str(raw.get("hook") or ep.get("hook_line") or normalized_scenes[0]["narration"]).strip(),
        "scenes": normalized_scenes,
        "lesson": str(raw.get("lesson") or ep.get("lesson") or "Curiosity and teamwork solve every puzzle!").strip(),
        "next_tease": str(raw.get("next_tease") or ep.get("next_tease") or "See you in the next adventure!").strip(),
    }


def _deterministic_episode_story(ep: dict[str, Any]) -> dict[str, Any]:
    """Build a structured 7-beat kid-safe story from episode metadata without LLM calls."""
    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    if ep_id == 2:
        return _canonical_ep02_story(ep)

    chars_raw = ep.get("characters") or ["Zink", "Pebble", "Boing"]
    chars = [_normalize_character(c) for c in chars_raw][:4]
    if "Zink" not in chars:
        chars.insert(0, "Zink")
        chars = chars[:4]
    while len(chars) < 2:
        chars.append("Pebble" if "Pebble" not in chars else "Boing")

    lead = chars[0]
    friend_a = chars[1]
    friend_b = chars[2] if len(chars) > 2 else None

    title = str(ep.get("title") or "Zink's Big Puzzle!").strip()
    hook = str(ep.get("hook_line") or f"WAIT! {title}").strip()
    escalations = ep.get("escalation") if isinstance(ep.get("escalation"), list) else []
    fail_1 = str(escalations[0]) if len(escalations) > 0 else f"{lead} rushes in—whoops, wobble!"
    fail_2 = str(escalations[1]) if len(escalations) > 1 else "Try two goes sideways in a goofy bounce!"
    twist = str(ep.get("twist") or f"{lead} spots a clever Wonder-Flip with friends!").strip()
    lesson = str(ep.get("lesson") or "Pause, think together, and every mistake becomes a bright idea!").strip()
    next_tease = str(ep.get("next_tease") or "What surprise waits on the very next page?").strip()
    stage = _infer_stage_setup(ep)

    def _short_line(raw_txt: str, max_words: int = 13) -> str:
        words = str(raw_txt).split()
        if len(words) <= max_words:
            return " ".join(words)
        return " ".join(words[:max_words]).rstrip(",;:-") + "!"

    def _prop_for(ch: str, allow_colored: bool) -> str | None:
        return _CHARACTER_DEFAULT_PROP.get(ch) if allow_colored else None

    def _beat_actions(
        lead_expr: str,
        lead_pose: str,
        x0: float,
        x1: float,
        y0: float,
        sx: float,
        sy: float,
        friend_expr: str,
        friend_pose: str,
        effect: str | None = None,
        lead_prop_override: str | None = None,
        motion_curve: str = "linear",
    ) -> list[dict[str, Any]]:
        # Keep >=155px horizontal separation across characters to prevent head overlap
        is_canyon = "canyon" in stage or "gap" in stage
        if is_canyon and y0 >= -40.0 and lead_pose != "jump" and lead_prop_override != "paper_glider":
            on_right = x0 >= 570.0
            lead_x0 = _clamp_canyon_bank_x(x0, prefer_right=on_right)
            lead_x1 = _clamp_canyon_bank_x(x1, prefer_right=on_right)
            fa_x0 = _clamp_canyon_bank_x(lead_x0 - 155.0 if on_right else lead_x0 - 145.0, prefer_right=on_right)
            fa_x1 = _clamp_canyon_bank_x(lead_x1 - 155.0 if on_right else lead_x1 - 145.0, prefer_right=on_right)
            y0_eff = 0.0
        else:
            lead_x0 = _clamp_float(x0, 260.0, 860.0, 480.0)
            lead_x1 = _clamp_float(x1, 260.0, 860.0, 520.0)
            fa_x0 = _clamp_float(lead_x0 - 165.0, 160.0, 695.0, 315.0)
            fa_x1 = _clamp_float(lead_x1 - 165.0, 160.0, 695.0, 345.0)
            y0_eff = y0
        acts = [
            {
                "character": lead,
                "expr": lead_expr,
                "pose": lead_pose,
                "x_start": lead_x0,
                "x_end": lead_x1,
                "y_offset": y0_eff,
                "scale_x": sx,
                "scale_y": sy,
                "facing": 1,
                "prop": lead_prop_override or _prop_for(lead, True),
                "effect": effect,
                "motion_curve": motion_curve,
            },
            {
                "character": friend_a,
                "expr": friend_expr,
                "pose": friend_pose,
                "x_start": fa_x0,
                "x_end": fa_x1,
                "y_offset": y0_eff if lead_prop_override == "paper_glider" else 0.0,
                "scale_x": 1.0,
                "scale_y": 1.0,
                "facing": 1,
                "prop": _prop_for(friend_a, True),
                "effect": None,
                "motion_curve": motion_curve if lead_prop_override == "paper_glider" else "linear",
            },
        ]
        if friend_b and not (is_canyon and y0_eff == 0.0):
            fb_x0 = _clamp_float(fa_x0 - 160.0, 135.0, 535.0, 155.0)
            fb_x1 = _clamp_float(fa_x1 - 160.0, 135.0, 535.0, 175.0)
            acts.append(
                {
                    "character": friend_b,
                    "expr": "curious",
                    "pose": "idle",
                    "x_start": fb_x0,
                    "x_end": fb_x1,
                    "y_offset": 0.0,
                    "scale_x": 1.0,
                    "scale_y": 1.0,
                    "facing": 1,
                    "prop": None,
                    "effect": None,
                    "motion_curve": "linear",
                }
            )
        return acts

    is_canyon = "canyon" in stage or "gap" in stage
    main_bg_slug, main_bg_prompt = _infer_bg_spec(ep, stage)

    txt_blob = f"{title} {ep.get('problem', '')}".lower()
    if "duck" in txt_blob or "pond" in txt_blob:
        det_objects = [{"name": "duck", "x": 790.0, "y_offset": 0.0, "scale": 0.95, "facing": -1}]
    elif "rabbit" in txt_blob or "bunny" in txt_blob:
        det_objects = [{"name": "rabbit", "x": 780.0, "y_offset": 0.0, "scale": 0.95, "facing": -1}]
    elif is_canyon:
        det_objects = [
            {"name": "cushion", "x": 270.0, "y_offset": 0.0, "scale": 1.05, "facing": 1},
            {"name": "butterfly", "x": 790.0, "y_offset": -190.0, "scale": 0.95, "facing": -1},
        ]
    elif stage == "cookie":
        det_objects = [{"name": "ant", "x": 540.0, "y_offset": 0.0, "scale": 0.85, "facing": -1}]
    elif stage == "blocks":
        det_objects = [{"name": "squirrel", "x": 820.0, "y_offset": 0.0, "scale": 0.95, "facing": -1}]
    else:
        det_objects = [{"name": "butterfly", "x": 790.0, "y_offset": -185.0, "scale": 0.95, "facing": -1}]

    scenes = [
        {
            "id": 1,
            "name": "Hook",
            "duration_hint": 5.2,
            "visual_hold_sec": 0.75,
            "narration": _short_line(hook),
            "speaker": "Narrator",
            "on_screen_text": "WHOA!",
            "sfx": "pop_skid",
            "music_mood": "bouncy",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "camera_shot": "wide",
            "camera_target": lead,
            "bubble": {"character": lead, "text": _short_line(title, 5)[:36]},
            "thrown_props": [],
            "scene_objects": [],
            "actions": _beat_actions("wonder", "run", 390.0 if is_canyon else 455.0, 415.0 if is_canyon else 495.0, 0.0, 1.12, 0.88, "curious", "idle", "skid_dust"),
        },
        {
            "id": 2,
            "name": "Silly Try #1",
            "duration_hint": 5.4,
            "visual_hold_sec": 0.80,
            "narration": _short_line(f"Watch this—boing! {fail_1}"),
            "speaker": lead,
            "on_screen_text": "BOING!",
            "sfx": "boing",
            "music_mood": "playful",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "camera_shot": "medium_focus",
            "camera_target": lead,
            "bubble": {"character": lead, "text": "Whoa! Too wobbly!"},
            "thrown_props": [],
            "scene_objects": [],
            "actions": _beat_actions("oops", "jump", 400.0 if is_canyon else 495.0, 350.0 if is_canyon else 470.0, -135.0, 0.88, 1.14, "think", "crouch", "spring_arc", motion_curve="arc"),
        },
        {
            "id": 3,
            "name": "Silly Try #2",
            "duration_hint": 5.4,
            "visual_hold_sec": 0.80,
            "narration": _short_line(f"Try two! {fail_2}"),
            "speaker": friend_b or lead,
            "on_screen_text": "WHOOSH!",
            "sfx": "whoosh",
            "music_mood": "airy",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "camera_shot": "reaction_closeup",
            "camera_target": friend_a,
            "bubble": {"character": friend_a, "text": "Loopy-loop! Oops!"},
            "thrown_props": [],
            "scene_objects": det_objects,
            "actions": _beat_actions("oops", "crouch", 385.0 if is_canyon else 480.0, 340.0 if is_canyon else 455.0, 0.0 if is_canyon else -40.0, 1.10, 0.90, "kind", "wave", "wind_lines", motion_curve="loop_drop" if is_canyon else "linear"),
        },
        {
            "id": 4,
            "name": "Wonder-Flip Idea",
            "duration_hint": 5.6,
            "visual_hold_sec": 0.80,
            "narration": _short_line(f"Wait—{lead} gets an idea! {twist}"),
            "speaker": "Narrator",
            "on_screen_text": "IDEA!",
            "sfx": "ding",
            "music_mood": "eureka",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "camera_shot": "punch_in",
            "camera_target": friend_a,
            "bubble": {"character": friend_a, "text": "Let's test this plan!"},
            "thrown_props": [],
            "scene_objects": [],
            "actions": _beat_actions("wonder", "point", 390.0 if is_canyon else 480.0, 410.0 if is_canyon else 520.0, 0.0, 1.0, 1.0, "kind", "point", "idea_sparkles"),
        },
        {
            "id": 5,
            "name": "Teamwork Test",
            "duration_hint": 5.8,
            "visual_hold_sec": 0.75,
            "narration": "Together we test our clever plan—one, two, three—it works!",
            "speaker": friend_a,
            "on_screen_text": "GLIDE!" if is_canyon else "YES!",
            "sfx": "whoosh" if is_canyon else ("splash" if stage == "puddle" else "ding"),
            "music_mood": "upbeat",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "bubble": {"character": lead, "text": "Smooth teamwork glide!" if is_canyon else "Teamwork works!"},
            "thrown_props": [],
            "scene_objects": [det_objects[-1]] if det_objects else [],
            "actions": _beat_actions(
                "joy" if is_canyon else "kind",
                "sit" if is_canyon else "wave",
                340.0 if is_canyon else 520.0,
                780.0 if is_canyon else 740.0,
                -155.0 if is_canyon else -25.0,
                1.0,
                1.0,
                "joy",
                "sit" if is_canyon else "wave",
                "wind_lines" if is_canyon else "confetti_stars",
                lead_prop_override="paper_glider" if is_canyon else None,
                motion_curve="glide_across" if is_canyon else "linear",
            ),
        },
        {
            "id": 6,
            "name": "Celebration & Lesson",
            "duration_hint": 5.6,
            "visual_hold_sec": 0.85,
            "narration": _short_line(f"We did it! {lesson}"),
            "speaker": lead,
            "on_screen_text": "YAY!",
            "sfx": "yay",
            "music_mood": "celebration",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "bubble": {"character": lead, "text": "Balance & teamwork win!"},
            "thrown_props": [],
            "scene_objects": [],
            "actions": _beat_actions("joy", "high_five", 740.0 if is_canyon else 720.0, 860.0 if is_canyon else 780.0, 0.0 if is_canyon else -35.0, 0.92, 1.10, "joy", "high_five", "confetti_stars", motion_curve="hop_bounce"),
        },
        {
            "id": 7,
            "name": "Next Episode Tease",
            "duration_hint": 5.4,
            "visual_hold_sec": 0.85,
            "narration": _short_line(f"Wait—what's next?! {next_tease}"),
            "speaker": "Narrator",
            "on_screen_text": "NEXT?!",
            "sfx": "ding",
            "music_mood": "mystery",
            "stage_setup": stage,
            "bg_slug": main_bg_slug,
            "bg_prompt": main_bg_prompt,
            "bubble": {"character": friend_a, "text": "Wait... what's ahead?!"},
            "thrown_props": (
                [{"prop": "cookie", "x_start": 805.0, "x_end": 805.0, "y_offset": -34.0, "motion_curve": "linear", "scale": 1.0, "facing": 1}]
                if is_canyon else []
            ),
            "scene_objects": (
                [{"name": "ant", "x": 835.0, "y_offset": 0.0, "scale": 0.85, "facing": -1}]
                if is_canyon else []
            ),
            "actions": _beat_actions("curious", "point", 865.0 if is_canyon else 445.0, 865.0 if is_canyon else 470.0, 0.0, 1.0, 1.0, "determined", "wave"),
        },
    ]
    return {
        "title": title,
        "hook": hook,
        "scenes": scenes,
        "lesson": lesson,
        "next_tease": next_tease,
    }


def generate_story_beats(ep: dict[str, Any], bible: dict[str, Any]) -> dict[str, Any]:
    """Generate beat-by-beat story script for a Zinker stickman episode."""
    if isinstance(ep.get("story_override"), dict) and ep["story_override"].get("scenes"):
        return _normalize_story_payload(ep["story_override"], ep)

    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    custom_storyline = str(ep.get("custom_storyline") or ep.get("user_storyline") or "").strip()
    if ep_id == 1 and not ep.get("force_llm") and not custom_storyline:
        return _canonical_ep01_story(ep)
    if ep_id == 2 and not ep.get("force_llm") and not custom_storyline:
        return _canonical_ep02_story(ep)

    runtime_mode = str(ep.get("runtime_mode") or "").strip().lower()
    if runtime_mode == "daily_short":
        is_daily_short = True
    elif runtime_mode == "comedy_long":
        is_daily_short = False
    else:
        is_daily_short = ("daily" in str(ep.get("genre") or "").lower()) or (str(ep.get("slot") or "").lower() == "morning_0900")
    runtime_rule = (
        "STRICTLY 4 punchy fast-comedy scenes totaling 14-19 seconds duration_hint (0.40-0.55s visual_hold_sec, 5-9 words per scene) — MUST finish under 20 seconds!"
        if is_daily_short
        else "6-7 hilarious scenes totaling 28-46 seconds duration_hint with 0.75-1.15s visual_hold_sec comedy micro-pauses!"
    )
    scene_count_hint = "4 scenes (14-19s total, punchy under 20s)" if is_daily_short else "6-7 scenes (28-46s total)"

    bible_summary = {
        "channel": bible.get("channel_name", "Zinker"),
        "playlist": bible.get("playlist_name", "Zink's Stickman Storytime"),
        "characters": [
            "Zink (scarf)",
            "Plum (notebook)",
            "Boing (paper_hat)",
            "Pebble (umbrella_closed/open/boat)",
            "Spark (bandana — Berry Violet #8B5CF6, Clever Tinkerer)",
        ],
        "expressions": list(VALID_EXPRESSIONS),
        "poses": list(VALID_POSES),
        "props": sorted(ALL_VALID_PROPS),
        "reusable_scene_objects": [
            "duck", "rabbit", "frog", "puppy", "kitten", "bird", "butterfly",
            "ant", "squirrel", "turtle", "kite", "cushion", "balloon",
            "skateboard", "rocket", "lantern", "megaphone", "watering_can",
            "tree_stump", "rainbow",
        ],
        "rules": [
            "100% kid-safe ages 4-10, zero violence/injury/fear",
            "Alternate style per slot: morning_0900 = Daily Life Relatable (<20s quick punchy gag), evening_2000 = Comedy Slapstick (any Shorts length, bigger comedic escalation)",
            "Max 2 colored props per scene",
            runtime_rule,
            "Keep ONE continuous bg_slug world across all scenes (classroom, bedroom, kitchen, park, rainy_walkway, etc.) — NO teleporting!",
            "Use cinematic camera_shot per scene (wide | medium_focus | punch_in | reaction_closeup | duo_two_shot | follow_pan) + camera_target (character name) so exaggerated faces/eyes fill the screen on punchlines!",
            "Include a crisp mute-readable comic speech bubble per scene: bubble: {'character': '<on-stage actor>', 'text': '<=28 chars'}",
            "Keep narration super clear & conversational, matching visible props & acting",
            "on_screen_text must be a crisp 1-2 word comic SFX pop like 'HUH?!', 'BOING!', '97/100!', '36/100!', 'YES!'",
        ],
        "comedy_craft": [
            "Rule of Three: establish a funny attempt twice, pause, then twist or subvert expectations on the payoff!",
            "Anticipation -> Action -> Micro-Pause Reaction: use 'reaction_closeup' so viewers see big panic/joy eyes.",
            "Contrast Gags: pair dramatic panic (Plum/Zink) against deadpan chill (Pebble) or hyper optimism (Boing).",
            "Visual Mute Clarity: every joke uses visible acting props (backpack, homework_paper, pencil, cookie, cushion, duck) + bubbles rather than wordy explanations.",
        ],
    }

    system_prompt = (
        "You are the showrunner for 'Zink's Stickman Storytime' (ages 4-10), blending Rico-style comedic timing with clean Alan-Becker-style pose clarity. "
        "morning_0900 episodes are punchy Daily Life Relatable skits UNDER 20 SECONDS (4 crisp beats); evening_2000 episodes are richer Comedy Slapstick stories (6-7 beats). "
        "Apply the Rule of Three, contrast gags, reaction_closeup beats, comic speech bubbles, and consistent bg_slug across all scenes. "
        "Output ONLY valid JSON matching the exact requested schema. Zero markdown."
    )
    custom_block = ""
    if custom_storyline:
        setting_hint = str(ep.get("setting_hint") or "").strip()
        setting_line = f"Preferred setting/world: {setting_hint}\n" if setting_hint else ""
        custom_block = (
            "USER CUSTOM STORYLINE (MUST follow every core plot beat, prop, character, and twist faithfully!):\n"
            f"{custom_storyline}\n"
            f"{setting_line}\n"
        )

    user_prompt = (
        f"Create a vertical Shorts script JSON ({scene_count_hint}) for:\n"
        f"{custom_block}"
        f"Episode: {json.dumps(ep, ensure_ascii=False)}\n"
        f"Bible rules: {json.dumps(bible_summary, ensure_ascii=False)}\n\n"
        "Return JSON with keys: title, hook, lesson, next_tease, scenes.\n"
        "Each scene has: id, name, duration_hint, visual_hold_sec, narration (5-11 clear words), "
        "speaker (Narrator|Zink|Plum|Boing|Pebble|Spark), camera_shot (wide|medium_focus|punch_in|reaction_closeup|duo_two_shot|follow_pan), camera_target (character name), "
        "on_screen_text (1-2 word comic pop <=16 chars), sfx (pop_skid|boing|whoosh|ding|splash|yay), music_mood, stage_setup, "
        "bg_slug (consistent across all scenes), bg_prompt (watercolor pastel 9:16 storybook prompt, no text/characters), "
        "bubble ({character, text} <=28 chars), thrown_props (optional), scene_objects (optional reusable animals/objects), "
        "and actions (list of {character, expr, pose, x_start, x_end, y_offset, scale_x, scale_y, facing, prop, effect, motion_curve} with >=150px spacing)."
    )

    raw_text = _call_zinker_groq(user_prompt, system_prompt)
    if not raw_text:
        raw_text = _call_zinker_gemini(f"{system_prompt}\n\n{user_prompt}")

    parsed = _extract_json_obj(raw_text)
    if parsed:
        try:
            return _normalize_story_payload(parsed, ep)
        except Exception:
            pass

    if ep_id == 1:
        return _canonical_ep01_story(ep)
    if ep_id == 2:
        return _canonical_ep02_story(ep)
    return _deterministic_episode_story(ep)
