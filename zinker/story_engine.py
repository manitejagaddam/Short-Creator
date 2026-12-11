"""Zinker V2 AI Cinema Story Engine with Immutable Character Bible & Built-In Critic.

Generates 3D stylized Pixar-style / vibrant storybook animated film scripts for
9:16 vertical Shorts (`daily_short`: 4 beats, 14.5-19.6s; `comedy_long`: 6-7
beats, 26-50s).

LLM routing (strictly isolated from Tiny Genius keys):
  1. `ZINKER_GROQ_API_KEY` (`ZINKER_GROQ_MODEL`, default `openai/gpt-oss-120b`)
  2. `ZINKER_GEMINI_API_KEY` (`ZINKER_GEMINI_TEXT_MODEL`, default `gemini-3.5-flash-lite`)
  3. Deterministic rich fallback (including bespoke V2 EP01 & EP02 scripts)
"""

from __future__ import annotations

import copy
import json
import re
from typing import TYPE_CHECKING, Any

from core.shared.llm_router import LLMClient, LLMConfig, extract_json_payload
from zinker.config import get_zinker_setting, load_zinker_env

if TYPE_CHECKING:
    from core.config import ChannelConfig

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


class ZinkerScriptPostponeError(RuntimeError):
    """Raised when LLM story generation fails so the episode is postponed instead of using static templates."""

WORLD_STYLE = (
    "2D hand-drawn stickman and doodle-man animation still inside a vibrant pastel watercolor "
    "storybook background, bold black ink outlines, minimalist white circular stick-figure heads, "
    "big expressive cartoon eyes and stretchy black stick limbs, Rico Animations and Alan Becker "
    "doodle comedy style, zero realistic humans, no human skin, no 3D human faces, "
    "vertical 9:16 portrait composition, clean uncluttered lower frame, no text, no watermarks"
)

# Visual stickman/doodle-man archetypes for cross-scene continuity (ZERO character names).
_DOODLE_ARCHETYPES: dict[str, str] = {
    "MainDoodle": (
        "round white-headed stickman doodle character drawn with bold black ink lines, "
        "stretchy stick arms and legs, huge expressive cartoon eyes, wearing a fluttering bright "
        "tangerine neck scarf (pure stickman, NOT a human)"
    ),
    "CalmFriend": (
        "tall slim white oval-headed stickman doodle character drawn with bold black ink lines, "
        "wearing tiny round glasses and carrying a small sky-blue notebook (pure stickman, NOT a human)"
    ),
    "HyperFriend": (
        "short bouncy white round-headed stickman doodle character drawn with bold black ink lines, "
        "wearing a crooked green origami paper crown and wide excited eyes (pure stickman, NOT a human)"
    ),
    "ChillFriend": (
        "chubby round white-headed stickman doodle character drawn with bold black ink lines, "
        "sleepy half-lidded deadpan cartoon eyes and holding a sunny-yellow umbrella (pure stickman, NOT a human)"
    ),
    "InventorFriend": (
        "energetic white stickman doodle character drawn with bold black ink lines, "
        "wearing a bright purple headband and round cartoon goggles (pure stickman, NOT a human)"
    ),
}

CHARACTER_BIBLE: dict[str, str] = {
    **_DOODLE_ARCHETYPES,
    "Zink": _DOODLE_ARCHETYPES["MainDoodle"],
    "Plum": _DOODLE_ARCHETYPES["CalmFriend"],
    "Boing": _DOODLE_ARCHETYPES["HyperFriend"],
    "Pebble": _DOODLE_ARCHETYPES["ChillFriend"],
    "Spark": _DOODLE_ARCHETYPES["InventorFriend"],
}

CHARACTER_BIBLE_PROMPT = " | ".join(_DOODLE_ARCHETYPES.values())

VALID_SPEAKERS = ("Narrator", "MainDoodle", "CalmFriend", "HyperFriend", "ChillFriend", "InventorFriend", "Zink", "Plum", "Boing", "Pebble", "Spark")
_SPEAKER_ALIASES = {
    "narrator": "Narrator",
    "story": "Narrator",
    "pov": "Narrator",
    "maindoodle": "MainDoodle",
    "me": "MainDoodle",
    "hero": "MainDoodle",
    "zink": "MainDoodle",
    "calmfriend": "CalmFriend",
    "friend": "CalmFriend",
    "bestie": "CalmFriend",
    "plum": "CalmFriend",
    "hyperfriend": "HyperFriend",
    "buddy": "HyperFriend",
    "boing": "HyperFriend",
    "chillfriend": "ChillFriend",
    "chill": "ChillFriend",
    "pebble": "ChillFriend",
    "inventorfriend": "InventorFriend",
    "genius": "InventorFriend",
    "spark": "InventorFriend",
}
_BADGE_BY_SPEAKER = {
    "Narrator": "STORY",
    "MainDoodle": "ME",
    "CalmFriend": "FRIEND",
    "HyperFriend": "BUDDY",
    "ChillFriend": "CHILL",
    "InventorFriend": "GENIUS",
    "Zink": "ME",
    "Plum": "FRIEND",
    "Boing": "BUDDY",
    "Pebble": "CHILL",
    "Spark": "GENIUS",
}
_NAME_BAN_RE = re.compile(r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)(?:'s|’s)?\b", re.IGNORECASE)
VALID_CAMERA_MOTIONS = (
    "zoom_punch_in",
    "ken_burns_in",
    "ken_burns_out",
    "pan_left",
    "pan_right",
    "dramatic_tilt",
)
VALID_TRANSITIONS = ("whip_pan", "zoom_dissolve", "slide_left", "cut_flash")
VALID_SFX = ("pop_skid", "boing", "whoosh", "ding", "yay", "splash")

_CAMERA_ALIASES = {
    "punch_in": "zoom_punch_in",
    "punch": "zoom_punch_in",
    "zoom_in": "ken_burns_in",
    "zoom_out": "ken_burns_out",
    "wide": "ken_burns_out",
    "reaction_closeup": "zoom_punch_in",
    "closeup": "zoom_punch_in",
    "follow_pan": "pan_right",
    "tilt": "dramatic_tilt",
}

_TRANSITION_ALIASES = {
    "whip": "whip_pan",
    "dissolve": "zoom_dissolve",
    "fade": "zoom_dissolve",
    "slide": "slide_left",
    "cut": "cut_flash",
    "flash": "cut_flash",
}

_SFX_ALIASES = {
    "skid": "pop_skid",
    "pop": "pop_skid",
    "bounce": "boing",
    "spring": "boing",
    "wind": "whoosh",
    "sparkle": "ding",
    "idea": "ding",
    "cheer": "yay",
    "celebrate": "yay",
    "water": "splash",
}

_BANNED_HOOK_OPENERS = (
    "hello",
    "hi kids",
    "hi everyone",
    "hey guys",
    "hey kids",
    "welcome back",
    "welcome to",
    "in this video",
    "today we",
    "today i",
    "once upon a time",
    "let us learn",
    "let's learn",
)

_BANNED_CLICHES = (
    "like and subscribe",
    "subscribe for more",
    "hit that subscribe",
    "thanks for watching",
    "thank you for watching",
    "in this video",
    "let's dive in",
    "moral of the story is",
    "welcome to my channel",
    "hello everyone",
    "smash that like",
    "don't forget to subscribe",
)

_WESTERN_MISMATCH_CLICHES = (
    "elevator traffic",
    "iced latte",
    "starbucks",
    "prom night",
    "quarterback",
    "snowball",
    "pumpkin spice",
    "lemonade stand",
)

_BAKED_TEXT_LEAKS = (
    "speech bubble reading",
    "speech bubble saying",
    "text overlay",
    "caption reading",
    "subtitle",
    "title card",
    "watermark",
    "words written",
    "letters floating",
)

_NEGATIVE_ART_CLAUSES = (
    "no text",
    "no letters",
    "no words",
    "no captions",
    "no subtitles",
    "no speech bubbles",
    "no watermarks",
    "no watermark",
    "without text",
    "without watermarks",
    "zero text",
)

_UNSAFE_WORDS = (
    "blood",
    "gore",
    "kill",
    "murder",
    "weapon",
    "gun",
    "knife",
    "suicide",
    "curse",
)

_HEAVY_JARGON_WORDS = frozenset({
    "extraordinary",
    "simultaneously",
    "simultaneous",
    "phenomenon",
    "phenomena",
    "electromagnetic",
    "catastrophic",
    "photosynthesis",
    "gravitational",
    "unprecedented",
    "consequently",
    "furthermore",
    "nevertheless",
    "significantly",
    "approximately",
    "quintessential",
    "thermodynamics",
    "equilibrium",
    "hypothesis",
    "perpendicular",
    "bioluminescent",
    "characteristic",
    "characteristics",
    "comprehension",
    "accomplishment",
    "infrastructure",
    "sophisticated",
    "methodology",
    "exponentially",
    "circumstance",
    "circumstances",
    "demonstrate",
    "demonstrated",
    "demonstrating",
    "fundamental",
    "substantial",
    "acceleration",
    "precipitation",
    "archaeological",
    "constellation",
    "incomprehensible",
    "misunderstanding",
    "philosophical",
    "psychological",
})


def _find_complex_words(text: str, *, min_chars: int = 12) -> list[str]:
    """Return unique formal jargon or >=12-letter multi-syllable words in `text`."""
    seen: set[str] = set()
    hits: list[str] = []
    for word in re.findall(r"[A-Za-z]+", str(text or "")):
        low = word.lower()
        if low in seen:
            continue
        is_long_multi = len(low) >= min_chars and len(re.findall(r"[aeiouy]+", low)) >= 3
        if low in _HEAVY_JARGON_WORDS or is_long_multi:
            seen.add(low)
            hits.append(word)
    return hits


def resolve_runtime_mode(ep: dict[str, Any]) -> str:
    """Resolve `daily_short` (4 scenes, <20s), `cringe_tease` (4-5 scenes, 16-26s), or `comedy_long` (6-7 scenes, 26-50s)."""
    raw_mode = str(ep.get("runtime_mode") or "").strip().lower()
    if raw_mode in {"daily_short", "daily", "short"}:
        return "daily_short"
    if raw_mode in {"cringe_tease", "cringe", "tease", "roast"}:
        return "cringe_tease"
    if raw_mode in {"comedy_long", "comedy", "long"}:
        return "comedy_long"
    genre = str(ep.get("genre") or "").lower()
    slot = str(ep.get("slot") or "").lower()
    if any(tok in genre for tok in ("cringe", "teas", "roast")) or slot == "afternoon_1430":
        return "cringe_tease"
    if "daily" in genre or slot == "morning_0900":
        return "daily_short"
    return "comedy_long"


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, f))


def _clean_text(raw: Any) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip()


def _strip_character_names(raw: Any, role_fallback: str = "one buddy") -> str:
    txt = _clean_text(raw)
    if not txt:
        return ""
    txt = re.sub(r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)(?:'s|’s)\b", "my", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)\b", role_fallback, txt, flags=re.IGNORECASE)
    return _clean_text(txt)


def _normalize_speaker(raw: Any) -> str:
    txt = _clean_text(raw).lower().replace(" ", "")
    if txt in _SPEAKER_ALIASES:
        return _SPEAKER_ALIASES[txt]
    return "Narrator"


def _normalize_camera_motion(raw: Any, idx: int) -> str:
    txt = _clean_text(raw).lower().replace("-", "_").replace(" ", "_")
    if txt in VALID_CAMERA_MOTIONS:
        return txt
    for key, target in _CAMERA_ALIASES.items():
        if key in txt:
            return target
    cycle = (
        "ken_burns_out",
        "zoom_punch_in",
        "pan_right",
        "dramatic_tilt",
        "pan_left",
        "ken_burns_in",
    )
    return cycle[(idx - 1) % len(cycle)]


def _normalize_transition(raw: Any, idx: int) -> str:
    txt = _clean_text(raw).lower().replace("-", "_").replace(" ", "_")
    if txt in VALID_TRANSITIONS:
        return txt
    for key, target in _TRANSITION_ALIASES.items():
        if key in txt:
            return target
    cycle = ("whip_pan", "zoom_dissolve", "slide_left", "cut_flash")
    return cycle[(idx - 1) % len(cycle)]


def _normalize_sfx(raw: Any) -> str:
    txt = _clean_text(raw).lower().replace("-", "_").replace(" ", "_")
    if txt in VALID_SFX:
        return txt
    for key, target in _SFX_ALIASES.items():
        if key in txt:
            return target
    return "ding"


def _normalize_on_screen_text(raw: Any, idx: int) -> str:
    txt = _clean_text(raw).upper()
    if not txt:
        defaults = ("WHOA!", "BOING!", "WAIT?!", "YES!", "HAHA!", "BOOM!", "NEXT?!")
        txt = defaults[(idx - 1) % len(defaults)]
    if len(txt) > 18:
        txt = txt[:18].rsplit(" ", 1)[0].strip() or txt[:18]
    return txt


def _normalize_speaker_badge(raw: Any, speaker: str) -> str:
    txt = _strip_character_names(raw, "")
    if not txt or _NAME_BAN_RE.search(str(raw or "")) or txt.lower() in _SPEAKER_ALIASES:
        txt = _BADGE_BY_SPEAKER.get(speaker, "STORY")
    allowed = {"STORY", "POV", "ME", "FRIEND", "BESTIE", "BUDDY", "CHILL", "GENIUS", "CLASSMATE"}
    if txt.upper() not in allowed:
        txt = _BADGE_BY_SPEAKER.get(speaker, "STORY")
    return txt.upper()[:24]


def _detect_scene_characters(
    prompt_text: str,
    narration: str,
    speaker: str,
    ep_chars: list[str],
) -> list[str]:
    joined = f"{prompt_text} {narration} {speaker}".lower()
    found: list[str] = []
    checks = (
        ("MainDoodle", ("maindoodle", "zink", "orange scarf", "tangerine", "scarf")),
        ("CalmFriend", ("calmfriend", "plum", "glasses", "notebook", "blue book")),
        ("HyperFriend", ("hyperfriend", "boing", "paper crown", "origami crown", "green crown")),
        ("ChillFriend", ("chillfriend", "pebble", "umbrella", "deadpan")),
        ("InventorFriend", ("inventorfriend", "spark", "goggles", "bandana")),
    )
    for role_key, keys in checks:
        if any(k in joined for k in keys) and role_key not in found:
            found.append(role_key)
    if not found:
        for ch in ep_chars:
            mapped = _SPEAKER_ALIASES.get(str(ch).strip().lower())
            if mapped and mapped in _DOODLE_ARCHETYPES and mapped not in found:
                found.append(mapped)
    return found[:3] or ["MainDoodle", "CalmFriend"]


def _sanitize_image_prompt(
    raw_prompt: str,
    narration: str,
    speaker: str,
    scene_name: str,
    setting_hint: str,
    ep_chars: list[str],
) -> str:
    prompt = _strip_character_names(raw_prompt, "doodle stickman")
    prompt = re.sub(
        r"\b(?:with\s+)?(?:speech bubble|text overlay|caption|title card|words?\s+reading)\b[^,.;]*",
        "",
        prompt,
        flags=re.IGNORECASE,
    )
    prompt = re.sub(r"\b(?:3d\s+)?pixar[-\s]*(?:style|inspired)?\b", "2D stickman doodle", prompt, flags=re.IGNORECASE)
    prompt = _clean_text(prompt).strip(" ,;.")

    if len(prompt.split()) < 10:
        setting = setting_hint or "sunny colorful schoolroom and storybook courtyard"
        prompt = (
            f"Expressive stickman doodle animation medium shot in {setting} for '{scene_name}': "
            f"{_strip_character_names(narration, 'doodle stickman')}"
        )

    chars_in_scene = _detect_scene_characters(prompt, narration, speaker, ep_chars)
    missing_anchors: list[str] = []
    low = prompt.lower()
    anchor_markers = {
        "MainDoodle": ("tangerine", "orange neck scarf", "orange scarf"),
        "CalmFriend": ("round glasses", "sky-blue notebook", "oval-headed"),
        "HyperFriend": ("origami paper crown", "paper crown", "green origami"),
        "ChillFriend": ("yellow umbrella", "sunny-yellow umbrella"),
        "InventorFriend": ("inventor goggles", "purple headband"),
    }
    for ch in chars_in_scene:
        markers = anchor_markers.get(ch, ())
        if not any(m in low for m in markers):
            missing_anchors.append(_DOODLE_ARCHETYPES[ch])

    parts: list[str] = []
    if "stickman" not in low and "doodle" not in low and "stick figure" not in low:
        parts.append("2D hand-drawn stickman doodle animation still, bold black ink outlines on white circular stick heads")
    parts.append(prompt)
    if missing_anchors:
        parts.append("Featuring " + "; ".join(missing_anchors[:2]))
    if "not human" not in low and "no human" not in low:
        parts.append("no realistic humans, no human skin")
    if "9:16" not in low and "vertical" not in low:
        parts.append("vertical 9:16 portrait framing, clean uncluttered lower third")
    if "no text" not in low or "no watermark" not in low:
        parts.append("no text, no letters, no speech bubbles, no watermarks")

    combined = ", ".join(p.strip(" ,.") for p in parts if p.strip(" ,."))
    if len(combined) > 760:
        combined = combined[:757].rsplit(",", 1)[0].strip()
        if "no text" not in combined.lower():
            combined = f"{combined}, no text, no watermarks"
    return combined


def _rescale_scene_durations(scenes: list[dict[str, Any]], mode: str) -> None:
    """Ensure total `duration_hint` sits within mode's un-cramped runtime envelope."""
    if mode == "daily_short":
        lo_total, hi_total = (18.0, 34.0)
        lo_scene, hi_scene = (3.8, 7.0)
    elif mode == "cringe_tease":
        lo_total, hi_total = (24.0, 42.0)
        lo_scene, hi_scene = (4.2, 7.8)
    else:
        lo_total, hi_total = (30.0, 55.0)
        lo_scene, hi_scene = (4.2, 8.5)

    total = sum(float(s["duration_hint"]) for s in scenes)
    if total <= 0:
        target = (lo_total + hi_total) * 0.5
        even = round(target / len(scenes), 2)
        for s in scenes:
            s["duration_hint"] = even
        return

    if lo_total <= total <= hi_total:
        return

    if mode == "daily_short":
        target_total = 22.5 if total < lo_total else 30.0
    elif mode == "cringe_tease":
        target_total = 28.0 if total < lo_total else 37.0
    else:
        target_total = 36.0 if total < lo_total else 48.0
    factor = target_total / total
    for s in scenes:
        scaled = round(_clamp(float(s["duration_hint"]) * factor, lo_scene, hi_scene, 4.5), 2)
        s["duration_hint"] = scaled

    # Final micro-adjustment on last scene if clamping left total slightly outside bounds.
    new_total = sum(float(s["duration_hint"]) for s in scenes)
    if new_total < lo_total:
        scenes[-1]["duration_hint"] = round(float(scenes[-1]["duration_hint"]) + (lo_total - new_total) + 0.15, 2)
    elif new_total > hi_total:
        excess = new_total - hi_total + 0.15
        for s in reversed(scenes):
            take = min(excess, max(0.0, float(s["duration_hint"]) - lo_scene))
            s["duration_hint"] = round(float(s["duration_hint"]) - take, 2)
            excess -= take
            if excess <= 0:
                break


def _normalize_v2_story(raw: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
    """Normalize an LLM or override payload into the strict Zinker V2 story schema."""
    mode = resolve_runtime_mode(ep)
    raw_scenes = raw.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Story payload missing scenes list")

    if mode == "daily_short":
        if len(raw_scenes) < 4:
            raise ValueError(f"daily_short requires 4-6 scenes, got {len(raw_scenes)}")
        selected_raw = raw_scenes[:6]
        default_dur, lo_dur, hi_dur = 5.0, 3.8, 7.0
        default_pause, lo_pause, hi_pause = 0.48, 0.30, 0.68
    elif mode == "cringe_tease":
        if len(raw_scenes) < 4:
            raise ValueError(f"cringe_tease requires 4-6 scenes, got {len(raw_scenes)}")
        selected_raw = raw_scenes[:6]
        default_dur, lo_dur, hi_dur = 5.4, 4.0, 7.8
        default_pause, lo_pause, hi_pause = 0.55, 0.35, 0.78
    else:
        if len(raw_scenes) < 6:
            raise ValueError(f"comedy_long requires 6-7 scenes, got {len(raw_scenes)}")
        selected_raw = raw_scenes[:7]
        default_dur, lo_dur, hi_dur = 5.8, 4.2, 8.5
        default_pause, lo_pause, hi_pause = 0.78, 0.50, 1.15

    ep_chars = [str(c).strip() for c in (ep.get("characters") or ["Zink", "Plum", "Boing"])]
    setting_hint = _clean_text(ep.get("setting_hint") or raw.get("setting_hint") or "")

    scenes: list[dict[str, Any]] = []
    for idx, sc in enumerate(selected_raw, start=1):
        if not isinstance(sc, dict):
            raise ValueError(f"Scene {idx} is not an object")
        narration = _strip_character_names(sc.get("narration"), "my friend")
        if not narration:
            raise ValueError(f"Scene {idx} missing narration")
        speaker = _normalize_speaker(sc.get("speaker"))
        name = _strip_character_names(sc.get("name") or sc.get("title") or f"Beat {idx}", "Buddy")[:48]
        duration_hint = round(_clamp(sc.get("duration_hint"), lo_dur, hi_dur, default_dur), 2)
        pause_after = round(_clamp(sc.get("pause_after_sec"), lo_pause, hi_pause, default_pause), 2)
        raw_img = _clean_text(sc.get("image_prompt") or sc.get("visual_prompt"))
        image_prompt = _sanitize_image_prompt(
            raw_img,
            narration,
            speaker,
            name,
            setting_hint,
            ep_chars,
        )
        scenes.append(
            {
                "id": idx,
                "name": name,
                "duration_hint": duration_hint,
                "pause_after_sec": pause_after,
                "narration": narration,
                "speaker": speaker,
                "camera_motion": _normalize_camera_motion(sc.get("camera_motion"), idx),
                "transition": _normalize_transition(sc.get("transition"), idx),
                "on_screen_text": _strip_character_names(_normalize_on_screen_text(sc.get("on_screen_text"), idx), "WHOA!").upper()[:18],
                "speaker_badge": _normalize_speaker_badge(sc.get("speaker_badge"), speaker),
                "sfx": _normalize_sfx(sc.get("sfx")),
                "music_mood": _clean_text(sc.get("music_mood") or "playful").lower()[:32],
                "image_prompt": image_prompt,
            }
        )

    _rescale_scene_durations(scenes, mode)

    default_cta = _strip_character_names(
        ep.get("comment_cta")
        or (
            "Mention a friend who turns bare pass marks into a full World Cup celebration!"
            if "36" in _clean_text(raw.get("title") or ep.get("title"))
            else "Tag that friend who always misses what's right in front of them!"
        ),
        "your friend",
    )
    comment_cta = _strip_character_names(raw.get("comment_cta") or default_cta, "your friend")
    if not any(tok in comment_cta.lower() for tok in ("tag", "mention", "comment", "drop", "who")):
        comment_cta = f"Tag a friend who relates! {comment_cta}"

    # Ensure the final scene spoken line naturally closes with a snappy relatable engagement kicker
    # when not already ending in a tag/mention prompt (keeping daily_short crisp under word budget).
    last_narr = _clean_text(scenes[-1].get("narration"))
    if not any(tok in last_narr.lower() for tok in ("tag ", "mention ", "comment ", "who tries", "relates")):
        if mode == "daily_short":
            short_kicker = "Tag a friend who does this!"
        elif mode == "cringe_tease":
            short_kicker = "Tag THAT friend right now!"
        else:
            short_kicker = "Mention a friend who celebrates just like this!"
        clean_base = last_narr.rstrip(".!?'\"").rstrip(" .!?")
        punct = "?" if last_narr.rstrip("'\"").endswith("?") else "!"
        if last_narr.rstrip().endswith(("'", '"')) and len(last_narr) >= 2:
            qchar = last_narr.rstrip()[-1]
            clean_base = f"{last_narr.rstrip()[:-1].rstrip('.!?')}{punct}{qchar}"
        else:
            clean_base = f"{clean_base}{punct}"
        if mode == "daily_short":
            words_last = last_narr.split()
            if len(words_last) <= 22:
                scenes[-1]["narration"] = f"{clean_base} {short_kicker}"
        else:
            scenes[-1]["narration"] = f"{clean_base} {short_kicker}"

    story: dict[str, Any] = {
        "title": _strip_character_names(raw.get("title") or ep.get("title") or "Wait Until You See This!", "My"),
        "hook": _strip_character_names(raw.get("hook") or ep.get("hook_line") or scenes[0]["narration"], "my friend"),
        "lesson": _strip_character_names(
            raw.get("lesson") or ep.get("lesson") or "Teamwork and curiosity turn mix-ups into wins!",
            "everyone",
        ),
        "comment_cta": comment_cta,
        "next_tease": _strip_character_names(
            raw.get("next_tease") or ep.get("next_tease") or "What wild doodle idea happens next?!",
            "someone",
        ),
        "critic_score": 0,
        "world_style": WORLD_STYLE,
        "character_bible_prompt": CHARACTER_BIBLE_PROMPT,
        "runtime_mode": mode,
        "scenes": scenes,
    }
    report = score_v2_script(story, ep)
    story["critic_score"] = int(report["overall_score"])
    hook_fw = str(raw.get("hook_framework") or ep.get("hook_framework") or "").strip()
    if not hook_fw:
        try:
            from zinker.insights_engine import classify_zinker_hook

            hook_fw = classify_zinker_hook(
                {**ep, "hook": story["hook"], "story_override": story},
                title=story["title"],
            )
        except Exception:
            hook_fw = ""
    if (not hook_fw or hook_fw in {"other", "general", "direct_statement"}) and str(
        ep.get("sunday_target_hook") or ""
    ).strip():
        hook_fw = str(ep["sunday_target_hook"]).strip()
    if hook_fw:
        story["hook_framework"] = hook_fw
    return story


def score_v2_script(story: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a Zinker V2 script on 0.0s hook, clichés, Rule of Three, visual prompts & runtime."""
    mode = resolve_runtime_mode(ep)
    scenes = story.get("scenes") if isinstance(story.get("scenes"), list) else []
    findings: list[str] = []

    # 1. 0.0s Hook Strength (0-100)
    hook_score = 100.0
    hook_line = _clean_text((scenes[0].get("narration") if scenes else "") or story.get("hook"))
    hook_words = re.findall(r"[A-Za-z0-9']+", hook_line)
    max_hook_w = 13 if mode == "daily_short" else 16
    if not hook_words:
        hook_score = 0.0
        findings.append("Scene 1 narration is empty.")
    else:
        if len(hook_words) > max_hook_w:
            hook_score -= min(30.0, (len(hook_words) - max_hook_w) * 6.0)
            findings.append(f"Scene 1 hook is {len(hook_words)} words (keep <= {max_hook_w} for 0.0s punch).")
        low_hook = hook_line.lower()
        for opener in _BANNED_HOOK_OPENERS:
            if low_hook.startswith(opener):
                hook_score -= 45.0
                findings.append(f"Slow cliché opener detected: '{opener}'. Start mid-action at 0.0s.")
                break
        if not any(ch in hook_line for ch in ("?", "!", "—", "-", "...")) and not re.search(r"\d", hook_line):
            hook_score -= 12.0
            findings.append("Scene 1 needs sharper tension ('?', '!', '—', or a number).")
        if "?" not in hook_line:
            hook_score -= 45.0
            findings.append("Scene 1 MUST open by asking a direct question about the reel (e.g., 'Do you know...?', 'What if...?', 'Why do friends...?', 'Have you ever...?') ending with '?'.")
    hook_score = max(0.0, round(hook_score, 1))

    # 2. Cliché Ban & Kid-Safe Hygiene (0-100)
    hygiene_score = 100.0
    all_narr = " ".join(_clean_text(s.get("narration")) for s in scenes).lower()
    for phrase in _BANNED_CLICHES:
        if phrase in all_narr:
            hygiene_score -= 35.0
            findings.append(f"Banned filler cliché found: '{phrase}'.")
    for w_phrase in _WESTERN_MISMATCH_CLICHES:
        if w_phrase in all_narr:
            hygiene_score -= 22.0
            findings.append(f"Western cliché '{w_phrase}' feels unrelated; use clear Indian relatable everyday life instead.")
    for bad in _UNSAFE_WORDS:
        if re.search(rf"\b{re.escape(bad)}\b", all_narr):
            hygiene_score -= 45.0
            findings.append(f"Non-kid-safe term detected: '{bad}'.")
    for leak_word in ("hoodie", "cardigan", "raincoat", "bandana", "goggles"):
        if leak_word in all_narr and leak_word not in _clean_text(ep.get("problem")).lower():
            hygiene_score -= 10.0
            findings.append(f"Do not recite visual outfit details ('{leak_word}') in spoken narration.")
    name_check_blob = f"{all_narr} {_clean_text(story.get('title'))} " + " ".join(
        _clean_text(s.get("speaker_badge")) for s in scenes
    )
    if _NAME_BAN_RE.search(name_check_blob):
        hygiene_score -= 35.0
        findings.append("Never mention character names (Zink/Plum/Boing/Pebble/Spark/Zen)—tell the story namelessly!")
    complex_words = _find_complex_words(f"{all_narr} {_clean_text(story.get('title'))} {_clean_text(story.get('hook'))}")
    if complex_words:
        hygiene_score -= min(65.0, len(complex_words) * 30.0)
        findings.append(
            f"Use short, simple everyday English words (no essay/jargon words): {', '.join(complex_words[:4])}."
        )
    hygiene_score = max(0.0, round(hygiene_score, 1))

    # 3. Rule of Three / Contrast Punch & Craft (0-100)
    craft_score = 100.0
    if complex_words:
        craft_score -= min(45.0, len(complex_words) * 20.0)
    if scenes:
        speakers = {str(s.get("speaker") or "") for s in scenes}
        motions = {str(s.get("camera_motion") or "") for s in scenes}
        transitions = {str(s.get("transition") or "") for s in scenes}
        if len(speakers) < 2:
            craft_score -= 15.0
            findings.append("Use at least 2 distinct voices/speakers for dynamic contrast.")
        if len(motions) < 2:
            craft_score -= 12.0
            findings.append("Vary camera_motion across beats for cinematic energy.")
        if len(transitions) < 2:
            craft_score -= 8.0
            findings.append("Vary transitions (whip_pan, zoom_dissolve, slide_left, cut_flash).")

        closing = _clean_text(scenes[-1].get("narration"))
        if not any(ch in closing for ch in ("!", "?")):
            craft_score -= 12.0
            findings.append("Final beat should land a punchy payoff ('!' or '?').")

        bad_pop = sum(
            1
            for s in scenes
            if not _clean_text(s.get("on_screen_text")) or len(_clean_text(s.get("on_screen_text"))) > 18
        )
        if bad_pop:
            craft_score -= min(20.0, bad_pop * 7.0)
            findings.append("Keep every scene's on_screen_text non-empty and <= 18 chars.")

        bad_badge = sum(
            1
            for s in scenes
            if not _clean_text(s.get("speaker_badge")) or len(_clean_text(s.get("speaker_badge"))) > 24
        )
        if bad_badge:
            craft_score -= min(15.0, bad_badge * 5.0)
            findings.append("Keep every scene's speaker_badge non-empty and <= 24 chars.")

        # Check escalation/twist energy for comedy_long
        if mode == "comedy_long" and len(scenes) >= 6:
            mid_text = " ".join(_clean_text(s.get("narration")) for s in scenes[1:-1])
            if not any(ch in mid_text for ch in ("!", "?", "—")):
                craft_score -= 15.0
                findings.append("Middle beats need Rule-of-Three escalation and contrast reaction.")
    else:
        craft_score = 0.0
    craft_score = max(0.0, round(craft_score, 1))

    # 4. Rich Visual `image_prompt` Detail (0-100)
    visual_score = 100.0
    if not scenes:
        visual_score = 0.0
    else:
        weak_prompts = 0
        text_leaks = 0
        missing_style = 0
        for sc in scenes:
            img_p = _clean_text(sc.get("image_prompt"))
            low_p = img_p.lower()
            if len(img_p.split()) < 14 or len(img_p) < 80:
                weak_prompts += 1
            if not any(tok in low_p for tok in ("stickman", "doodle", "stick-figure", "stick figure", "black ink")):
                missing_style += 1
            cleaned_for_leak = low_p
            for neg in _NEGATIVE_ART_CLAUSES:
                cleaned_for_leak = cleaned_for_leak.replace(neg, "")
            if any(leak in cleaned_for_leak for leak in _BAKED_TEXT_LEAKS):
                text_leaks += 1
        if weak_prompts:
            visual_score -= min(40.0, weak_prompts * 14.0)
            findings.append(f"{weak_prompts} scene image_prompt(s) lack rich action/expression/framing detail.")
        if missing_style:
            visual_score -= min(25.0, missing_style * 8.0)
            findings.append(f"{missing_style} scene image_prompt(s) missing stickman/doodle-man continuity cues.")
        if text_leaks:
            visual_score -= min(40.0, text_leaks * 20.0)
            findings.append("Remove any request to draw text, speech bubbles, or watermarks inside image_prompt.")
    visual_score = max(0.0, round(visual_score, 1))

    # 5. Split Runtime & Scene Count Target (0-100)
    runtime_score = 100.0
    total_dur = round(sum(float(s.get("duration_hint") or 0.0) for s in scenes), 2)
    total_words = sum(len(re.findall(r"[A-Za-z0-9']+", _clean_text(s.get("narration")))) for s in scenes)
    if mode == "daily_short":
        if len(scenes) not in (4, 5, 6):
            runtime_score -= 45.0
            findings.append(f"daily_short requires 4-6 scenes (got {len(scenes)}).")
        if not (18.0 <= total_dur <= 34.0):
            runtime_score -= 35.0
            findings.append(f"daily_short duration_hint sum {total_dur}s outside 18.0-34.0s.")
        if total_words < 34 or total_words > 95:
            runtime_score -= 20.0
            findings.append(f"daily_short word count {total_words}w should sit around 45-85w for full natural sentences.")
    elif mode == "cringe_tease":
        if len(scenes) not in (4, 5, 6):
            runtime_score -= 45.0
            findings.append(f"cringe_tease requires 4-6 scenes (got {len(scenes)}).")
        if not (24.0 <= total_dur <= 42.0):
            runtime_score -= 35.0
            findings.append(f"cringe_tease duration_hint sum {total_dur}s outside 24.0-42.0s.")
        if total_words < 45 or total_words > 115:
            runtime_score -= 20.0
            findings.append(f"cringe_tease word count {total_words}w should sit around 55-100w for complete comedy beats.")
    else:
        if len(scenes) not in (6, 7):
            runtime_score -= 45.0
            findings.append(f"comedy_long requires 6-7 scenes (got {len(scenes)}).")
        if not (30.0 <= total_dur <= 55.0):
            runtime_score -= 35.0
            findings.append(f"comedy_long duration_hint sum {total_dur}s outside 30-55s.")
        if total_words < 55 or total_words > 135:
            runtime_score -= 20.0
            findings.append(f"comedy_long word count {total_words}w should sit around 65-120w.")
    runtime_score = max(0.0, round(runtime_score, 1))

    overall = int(
        round(
            0.25 * hook_score
            + 0.15 * hygiene_score
            + 0.20 * craft_score
            + 0.25 * visual_score
            + 0.15 * runtime_score
        )
    )
    return {
        "overall_score": overall,
        "score": overall,
        "passed": overall >= 84,
        "runtime_mode": mode,
        "scene_count": len(scenes),
        "total_duration_hint": total_dur,
        "total_words": total_words,
        "dimensions": {
            "hook_strength": hook_score,
            "cliche_hygiene": hygiene_score,
            "comedy_craft": craft_score,
            "visual_prompt_richness": visual_score,
            "runtime_pacing": runtime_score,
        },
        "complex_words": complex_words,
        "findings": findings,
    }


def _resolve_llm_client(
    channel_cfg: ChannelConfig | None = None,
    *,
    temperature: float = 0.65,
) -> LLMClient:
    """Build an isolated `LLMClient` from `ChannelConfig` or standalone `ZINKER_*` settings."""
    if channel_cfg is not None:
        base = channel_cfg.get_llm_config()
        return LLMClient(
            LLMConfig(
                groq_api_key=base.groq_api_key,
                groq_model=base.groq_model,
                gemini_api_key=base.gemini_api_key,
                gemini_model=base.gemini_model,
                groq_min_interval_sec=1.6,
                max_tokens=3800,
                temperature=temperature,
                reasoning_effort="low",
            )
        )

    load_zinker_env()
    return LLMClient(
        LLMConfig(
            groq_api_key=get_zinker_setting("ZINKER_GROQ_API_KEY"),
            groq_model=get_zinker_setting("ZINKER_GROQ_MODEL", DEFAULT_GROQ_MODEL) or DEFAULT_GROQ_MODEL,
            gemini_api_key=get_zinker_setting("ZINKER_GEMINI_API_KEY"),
            gemini_model=get_zinker_setting("ZINKER_GEMINI_TEXT_MODEL", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL,
            groq_min_interval_sec=1.6,
            max_tokens=3800,
            temperature=temperature,
            reasoning_effort="low",
        )
    )


def _call_zinker_groq(
    prompt: str,
    system_prompt: str,
    temperature: float = 0.65,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str | None:
    client = _resolve_llm_client(channel_cfg, temperature=temperature)
    return client.call_groq(
        prompt,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=3800,
        reasoning_effort="low",
    )


def _call_zinker_gemini(
    prompt: str,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str | None:
    client = _resolve_llm_client(channel_cfg)
    return client.call_gemini(prompt)


def _extract_json_obj(raw: str | None) -> dict[str, Any] | None:
    parsed = extract_json_payload(raw)
    return parsed if isinstance(parsed, dict) else None


def _call_llm_json(
    user_prompt: str,
    system_prompt: str,
    temperature: float = 0.65,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> dict[str, Any] | None:
    client = _resolve_llm_client(channel_cfg, temperature=temperature)
    parsed, _ = client.generate_json(
        user_prompt,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=3800,
        reasoning_effort="low",
        expect_type=dict,
    )
    return parsed if isinstance(parsed, dict) else None


def _deterministic_ep01_v2(ep: dict[str, Any]) -> dict[str, Any]:
    """Fluent 5-beat nameless stickman/doodle-man script for EP01 (Backpack Hides Homework)."""
    setting = (
        "bright sunlit classroom doorway with wooden floor, chalkboard, sunny windows, and watercolor wash"
    )
    lead_art = _DOODLE_ARCHETYPES["MainDoodle"]
    calm_art = _DOODLE_ARCHETYPES["CalmFriend"]
    hyper_art = _DOODLE_ARCHETYPES["HyperFriend"]
    raw = {
        "title": "Why Your Backpack Always Hides Your Homework!",
        "hook": "Your teacher asks for homework right now—so why has your backpack suddenly swallowed it?",
        "lesson": "Always check the tiny front pocket before dumping your whole bag on the floor.",
        "comment_cta": "Tag that friend who empties their entire bag before checking the small front zip!",
        "next_tease": "Quiz results next: ninety-seven out of a hundred crying versus thirty-six out of a hundred celebrating!",
        "scenes": [
            {
                "id": 1,
                "name": "Morning Bag Panic",
                "duration_hint": 4.6,
                "pause_after_sec": 0.42,
                "narration": "Your teacher asks for yesterday's homework right now—so why has your backpack suddenly swallowed it?",
                "speaker": "Narrator",
                "camera_motion": "zoom_punch_in",
                "transition": "whip_pan",
                "on_screen_text": "HUH?!",
                "speaker_badge": "STORY",
                "sfx": "pop_skid",
                "music_mood": "bouncy",
                "image_prompt": (
                    f"Wide comic shot in a {setting}, a {lead_art} kneeling in exaggerated wide-eyed panic digging wildly inside an orange backpack, "
                    f"while a {calm_art} watches beside and a {hyper_art} leans in amazed, {WORLD_STYLE}"
                ),
            },
            {
                "id": 2,
                "name": "Everything Pops Out",
                "duration_hint": 4.8,
                "pause_after_sec": 0.44,
                "narration": "You pull out a gigantic pillow, three old notebooks, and somehow even a sleepy yellow rubber duck!",
                "speaker": "MainDoodle",
                "camera_motion": "pan_right",
                "transition": "cut_flash",
                "on_screen_text": "QUACK?!",
                "speaker_badge": "ME",
                "sfx": "boing",
                "music_mood": "playful",
                "image_prompt": (
                    f"Dynamic action shot in a {setting}, the {lead_art} yanking a giant puffy pillow and a yellow rubber duck flying mid-air out of the bag, "
                    f"the {hyper_art} hopping with saucer-wide cartoon eyes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 3,
                "name": "Upside Down Panic",
                "duration_hint": 4.6,
                "pause_after_sec": 0.48,
                "narration": "You shake the entire bag completely upside down in pure panic, and still zero homework falls out!",
                "speaker": "Narrator",
                "camera_motion": "dramatic_tilt",
                "transition": "zoom_dissolve",
                "on_screen_text": "EMPTY?!",
                "speaker_badge": "STORY",
                "sfx": "whoosh",
                "music_mood": "mystery",
                "image_prompt": (
                    f"Tight comic reaction close-up in a {setting}, the {lead_art} holding the empty backpack upside down with spinning panic eyes and dropped jaw, "
                    f"as the {calm_art} smirks knowingly, {WORLD_STYLE}"
                ),
            },
            {
                "id": 4,
                "name": "Front Pocket Twist",
                "duration_hint": 4.8,
                "pause_after_sec": 0.48,
                "narration": "Your calm bench partner simply points at the tiny front zip—and there it is, tucked neatly inside all along!",
                "speaker": "CalmFriend",
                "camera_motion": "ken_burns_in",
                "transition": "whip_pan",
                "on_screen_text": "FOUND IT!",
                "speaker_badge": "FRIEND",
                "sfx": "ding",
                "music_mood": "eureka",
                "image_prompt": (
                    f"Medium comic reveal shot in a {setting}, the {calm_art} calmly pointing a stick arm at a neat folded white sheet sticking out of the backpack front zip, "
                    f"while the {lead_art} freezes with huge amazed eyes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 5,
                "name": "Front Pocket Lesson",
                "duration_hint": 4.6,
                "pause_after_sec": 0.48,
                "narration": "Always check that little front pocket first before emptying your bag! Tag a friend who does this!",
                "speaker": "Narrator",
                "camera_motion": "ken_burns_out",
                "transition": "zoom_dissolve",
                "on_screen_text": "TAG THEM!",
                "speaker_badge": "STORY",
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"Joyful two-shot in a {setting}, the {calm_art}, {lead_art}, and {hyper_art} bursting into huge cartoon laughter "
                    f"with confetti stars around the neatly rescued homework paper, {WORLD_STYLE}"
                ),
            },
        ],
    }
    return _normalize_v2_story(raw, ep)


def _deterministic_ep02_v2(ep: dict[str, Any]) -> dict[str, Any]:
    """Fluent 6-beat nameless stickman/doodle-man comedy script for EP02 (97 vs 36)."""
    setting = (
        "sunny school classroom with wooden desks, warm sunbeams from tall windows, and green chalkboard"
    )
    lead_art = _DOODLE_ARCHETYPES["MainDoodle"]
    calm_art = _DOODLE_ARCHETYPES["CalmFriend"]
    hyper_art = _DOODLE_ARCHETYPES["HyperFriend"]
    raw = {
        "title": "97/100 Crying vs 36/100 Victory Dance!",
        "hook": "Test papers just came back—why are these two friends reacting like total opposites?!",
        "lesson": "Celebrate every honest win with your friends instead of stressing over three tiny points.",
        "comment_cta": "Mention your friends who score bare pass marks and celebrate like they won the World Cup!",
        "next_tease": "Next up: why the last five minutes before the school bell seem to move backwards!",
        "scenes": [
            {
                "id": 1,
                "name": "Quiz Handoff Tension",
                "duration_hint": 5.4,
                "pause_after_sec": 0.72,
                "narration": "Test papers just came back in class—why are these two friends reacting like total opposites?!",
                "speaker": "Narrator",
                "camera_motion": "ken_burns_out",
                "transition": "whip_pan",
                "on_screen_text": "RESULTS!",
                "speaker_badge": "STORY",
                "sfx": "ding",
                "music_mood": "bouncy",
                "image_prompt": (
                    f"Wide classroom shot in a {setting}, the {calm_art} clutching a blank folded test sheet nervously at one desk "
                    f"while the {lead_art} and {hyper_art} hover eagerly over another paper at the next desk, {WORLD_STYLE}"
                ),
            },
            {
                "id": 2,
                "name": "97 Percent Tragedy",
                "duration_hint": 6.0,
                "pause_after_sec": 0.85,
                "narration": "At the front desk, the topper scores ninety-seven out of a hundred and starts crying as if the world ended!",
                "speaker": "CalmFriend",
                "camera_motion": "zoom_punch_in",
                "transition": "cut_flash",
                "on_screen_text": "97/100?!",
                "speaker_badge": "FRIEND",
                "sfx": "boing",
                "music_mood": "mystery",
                "image_prompt": (
                    f"Dramatic close-up in a {setting}, the {calm_art} sobbing waterfall cartoon doodle tears over a graded test sheet "
                    f"while the {lead_art} peeks over in blank confusion with wide eyes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 3,
                "name": "Slow Back-Row Peek",
                "duration_hint": 6.0,
                "pause_after_sec": 0.90,
                "narration": "Meanwhile in the back row, your best friend slowly lifts one corner of his sheet and whispers... thirty-six?!",
                "speaker": "Narrator",
                "camera_motion": "dramatic_tilt",
                "transition": "zoom_dissolve",
                "on_screen_text": "36/100?!",
                "speaker_badge": "STORY",
                "sfx": "whoosh",
                "music_mood": "playful",
                "image_prompt": (
                    f"Suspenseful close-up in a {setting}, the {lead_art} lifting one corner of a blank white paper with trembling stick hands "
                    f"and giant saucer-wide frozen cartoon eyes, the {calm_art} peeking in disbelief, {WORLD_STYLE}"
                ),
            },
            {
                "id": 4,
                "name": "The Victory Party",
                "duration_hint": 6.0,
                "pause_after_sec": 0.78,
                "narration": "He actually passed by a single mark, and turns the whole back row into a World Cup stadium parade!",
                "speaker": "MainDoodle",
                "camera_motion": "pan_right",
                "transition": "whip_pan",
                "on_screen_text": "PARTY!!",
                "speaker_badge": "ME",
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"High-energy low-angle two-shot in a {setting}, the {lead_art} leaping high in a superhero victory pose "
                    f"while the {hyper_art} cheers and tosses colorful confetti stars in the air, {WORLD_STYLE}"
                ),
            },
            {
                "id": 5,
                "name": "Top Scorer Cracks Up",
                "duration_hint": 5.8,
                "pause_after_sec": 0.72,
                "narration": "Even the class topper bursts out laughing, wondering why she spent an hour crying over missing three tiny points!",
                "speaker": "CalmFriend",
                "camera_motion": "ken_burns_in",
                "transition": "slide_left",
                "on_screen_text": "HAHAHA!",
                "speaker_badge": "FRIEND",
                "sfx": "pop_skid",
                "music_mood": "upbeat",
                "image_prompt": (
                    f"Medium comic reaction shot in a {setting}, the {calm_art} wiping away fake gloom and bursting into a giant cartoon laugh "
                    f"while the {lead_art} and {hyper_art} strike goofy disco poses behind, {WORLD_STYLE}"
                ),
            },
            {
                "id": 6,
                "name": "Squad Celebration",
                "duration_hint": 5.4,
                "pause_after_sec": 0.75,
                "narration": "Mention your friends who get bare pass marks and celebrate like champions!",
                "speaker": "Narrator",
                "camera_motion": "ken_burns_out",
                "transition": "zoom_dissolve",
                "on_screen_text": "TEAM WIN!",
                "speaker_badge": "STORY",
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"Wide sunny finale shot in a {setting}, the {calm_art}, {lead_art}, and {hyper_art} jumping in a joyful trio high-five "
                    f"with golden ink sparkles and confetti all around, {WORLD_STYLE}"
                ),
            },
        ],
    }
    return _normalize_v2_story(raw, ep)


def _deterministic_fallback_story(ep: dict[str, Any]) -> dict[str, Any]:
    """Build a nameless stickman/doodle-man fallback script when LLMs are unavailable."""
    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    custom_storyline = _clean_text(ep.get("custom_storyline") or ep.get("user_storyline"))
    if ep_id == 1 and not custom_storyline:
        return _deterministic_ep01_v2(ep)
    if ep_id == 2 and not custom_storyline:
        return _deterministic_ep02_v2(ep)

    mode = resolve_runtime_mode(ep)
    chars_in = [str(c).strip() for c in (ep.get("characters") or ["MainDoodle", "CalmFriend", "HyperFriend"])]
    mapped_roles = []
    for c in chars_in:
        r = _SPEAKER_ALIASES.get(c.lower())
        if r and r in _DOODLE_ARCHETYPES and r not in mapped_roles:
            mapped_roles.append(r)
    valid_chars = mapped_roles or ["MainDoodle", "CalmFriend", "HyperFriend"]
    lead = valid_chars[0]
    friend_a = valid_chars[1] if len(valid_chars) > 1 else ("CalmFriend" if lead != "CalmFriend" else "MainDoodle")
    friend_b = valid_chars[2] if len(valid_chars) > 2 else ("HyperFriend" if lead != "HyperFriend" and friend_a != "HyperFriend" else "ChillFriend")

    lead_badge = _BADGE_BY_SPEAKER.get(lead, "ME")
    a_badge = _BADGE_BY_SPEAKER.get(friend_a, "FRIEND")
    b_badge = _BADGE_BY_SPEAKER.get(friend_b, "BUDDY")

    title = _strip_character_names(ep.get("title") or "Wait Until You See This!", "My")
    setting = _clean_text(ep.get("setting_hint")) or "sunny colorful neighborhood courtyard watercolor world"
    hook = _strip_character_names(ep.get("hook_line"), "my friend") or (
        f"Whoa—{custom_storyline[:65]}!" if custom_storyline else "Wait—why is everyone panicking right now?!"
    )
    problem = _strip_character_names(ep.get("problem"), "everyone") or _strip_character_names(custom_storyline, "my friend") or "A wild everyday puzzle goes sideways!"
    escalations = ep.get("escalation") if isinstance(ep.get("escalation"), list) else []
    esc1 = _strip_character_names(escalations[0], "my buddy") if len(escalations) > 0 else "Attempt one bounces sideways—oops!"
    esc2 = _strip_character_names(escalations[1], "everyone") if len(escalations) > 1 else "Attempt two flips completely upside down!"
    twist = _strip_character_names(ep.get("twist"), "my friend") or "Someone spots the tiny obvious detail nobody noticed!"
    lesson = _strip_character_names(ep.get("lesson"), "everyone") or "Pause, laugh together, and flip every mix-up into a win!"
    next_tease = _strip_character_names(ep.get("next_tease"), "someone") or "Wait until tomorrow's doodle chaos!"

    def _cap(txt: str, max_w: int = 22) -> str:
        eff = max(max_w, 22)
        words = txt.split()
        return " ".join(words) if len(words) <= eff else " ".join(words[:eff]).rstrip(",;:-") + "!"

    if mode == "daily_short":
        scenes = [
            {
                "id": 1,
                "name": "Instant Hook",
                "duration_hint": 4.2,
                "pause_after_sec": 0.42,
                "narration": _cap(hook, 10),
                "speaker": "Narrator",
                "camera_motion": "zoom_punch_in",
                "transition": "whip_pan",
                "on_screen_text": "WHOA?!",
                "speaker_badge": "STORY",
                "sfx": "pop_skid",
                "music_mood": "bouncy",
                "image_prompt": (
                    f"Wide stickman doodle opening shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} frozen mid-dash "
                    f"with huge wide-eyed surprise as {_DOODLE_ARCHETYPES[friend_a]} leans forward curiously, {WORLD_STYLE}"
                ),
            },
            {
                "id": 2,
                "name": "Silly Escalation",
                "duration_hint": 4.3,
                "pause_after_sec": 0.44,
                "narration": _cap(f"{problem} {esc1}", 10),
                "speaker": lead,
                "camera_motion": "pan_right",
                "transition": "cut_flash",
                "on_screen_text": "BOING!",
                "speaker_badge": lead_badge,
                "sfx": "boing",
                "music_mood": "playful",
                "image_prompt": (
                    f"Dynamic stickman doodle medium shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} tumbling comedically "
                    f"while trying a wild shortcut as {_DOODLE_ARCHETYPES[friend_b]} gasps with wide cartoon eyes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 3,
                "name": "Clever Flip",
                "duration_hint": 4.3,
                "pause_after_sec": 0.48,
                "narration": _cap(f"Wait—{twist}", 10),
                "speaker": friend_a,
                "camera_motion": "dramatic_tilt",
                "transition": "zoom_dissolve",
                "on_screen_text": "AHA!!",
                "speaker_badge": a_badge,
                "sfx": "ding",
                "music_mood": "eureka",
                "image_prompt": (
                    f"Tight stickman reaction close-up in a {setting}, {_DOODLE_ARCHETYPES[friend_a]} smirking and pointing "
                    f"at a clever solution while {_DOODLE_ARCHETYPES[lead]} blinks in stunned amazement, {WORLD_STYLE}"
                ),
            },
            {
                "id": 4,
                "name": "Payoff Smile",
                "duration_hint": 4.4,
                "pause_after_sec": 0.48,
                "narration": _cap(f"Boom! {lesson}", 10),
                "speaker": "Narrator",
                "camera_motion": "ken_burns_in",
                "transition": "whip_pan",
                "on_screen_text": "NAILED IT!",
                "speaker_badge": "STORY",
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"Joyful stickman finale shot in a {setting}, {_DOODLE_ARCHETYPES[lead]}, {_DOODLE_ARCHETYPES[friend_a]}, "
                    f"and {_DOODLE_ARCHETYPES[friend_b]} celebrating with giant grins and ink confetti, {WORLD_STYLE}"
                ),
            },
        ]
    elif mode == "cringe_tease":
        scenes = [
            {
                "id": 1,
                "name": "Caught In 4K",
                "duration_hint": 4.2,
                "pause_after_sec": 0.48,
                "narration": _cap(hook, 10),
                "speaker": "Narrator",
                "camera_motion": "zoom_punch_in",
                "transition": "whip_pan",
                "on_screen_text": "BRO REALLY?!",
                "speaker_badge": "STORY",
                "sfx": "pop_skid",
                "music_mood": "bouncy",
                "image_prompt": (
                    f"Wide stickman doodle comedy shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} acting overly dramatic "
                    f"while {_DOODLE_ARCHETYPES[friend_a]} gives a hilarious side-eye stare, {WORLD_STYLE}"
                ),
            },
            {
                "id": 2,
                "name": "Zero Shame Flex",
                "duration_hint": 4.4,
                "pause_after_sec": 0.52,
                "narration": _cap(f"{problem} {esc1}", 11),
                "speaker": lead,
                "camera_motion": "pan_right",
                "transition": "cut_flash",
                "on_screen_text": "CRINGE?!",
                "speaker_badge": lead_badge,
                "sfx": "boing",
                "music_mood": "playful",
                "image_prompt": (
                    f"Dynamic stickman doodle medium shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} posing with absurd unearned confidence "
                    f"while {_DOODLE_ARCHETYPES[friend_b]} covers eyes in secondhand embarrassment, {WORLD_STYLE}"
                ),
            },
            {
                "id": 3,
                "name": "Receipt Exposed",
                "duration_hint": 4.2,
                "pause_after_sec": 0.55,
                "narration": _cap(esc2, 10),
                "speaker": friend_a,
                "camera_motion": "dramatic_tilt",
                "transition": "whip_pan",
                "on_screen_text": "EXPOSED!!",
                "speaker_badge": a_badge,
                "sfx": "record_scratch",
                "music_mood": "deadpan",
                "image_prompt": (
                    f"Tight stickman reaction close-up in a {setting}, {_DOODLE_ARCHETYPES[friend_a]} pointing a giant doodle finger "
                    f"at obvious evidence while {_DOODLE_ARCHETYPES[lead]} sweats cartoonish drops, {WORLD_STYLE}"
                ),
            },
            {
                "id": 4,
                "name": "Shameless Twist",
                "duration_hint": 4.2,
                "pause_after_sec": 0.60,
                "narration": _cap(f"Plot twist—{twist}", 10),
                "speaker": friend_b,
                "camera_motion": "zoom_punch_in",
                "transition": "zoom_dissolve",
                "on_screen_text": "NO WAY!!",
                "speaker_badge": b_badge,
                "sfx": "gasp_pop",
                "music_mood": "eureka",
                "image_prompt": (
                    f"Punchy stickman doodle two-shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} casually doubling down with zero regrets "
                    f"as {_DOODLE_ARCHETYPES[friend_b]} falls backward in disbelief, {WORLD_STYLE}"
                ),
            },
            {
                "id": 5,
                "name": "Tag That Friend",
                "duration_hint": 4.5,
                "pause_after_sec": 0.58,
                "narration": _cap(f"{lesson} Tag THAT friend right now!", 11),
                "speaker": "Narrator",
                "camera_motion": "ken_burns_in",
                "transition": "whip_pan",
                "on_screen_text": "TAG THEM!!",
                "speaker_badge": "STORY",
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"Joyful wide stickman finale shot in a {setting}, {_DOODLE_ARCHETYPES[friend_a]} and {_DOODLE_ARCHETYPES[friend_b]} "
                    f"laughing hysterically while pointing at {_DOODLE_ARCHETYPES[lead]} doing a goofy victory pose, {WORLD_STYLE}"
                ),
            },
        ]
    else:
        scenes = [
            {
                "id": 1,
                "name": "0.0s Hook",
                "duration_hint": 5.2,
                "pause_after_sec": 0.72,
                "narration": _cap(hook, 11),
                "speaker": "Narrator",
                "camera_motion": "ken_burns_out",
                "transition": "whip_pan",
                "on_screen_text": "WAIT WHAT?!",
                "speaker_badge": "STORY",
                "sfx": "pop_skid",
                "music_mood": "bouncy",
                "image_prompt": (
                    f"Wide stickman doodle establishing shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} staring wide-eyed "
                    f"at a sudden funny predicament while {_DOODLE_ARCHETYPES[friend_a]} scribbles notes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 2,
                "name": "Try Number One",
                "duration_hint": 5.5,
                "pause_after_sec": 0.78,
                "narration": _cap(f"Attempt one! {problem}", 11),
                "speaker": lead,
                "camera_motion": "zoom_punch_in",
                "transition": "cut_flash",
                "on_screen_text": "TRY #1!",
                "speaker_badge": lead_badge,
                "sfx": "boing",
                "music_mood": "playful",
                "image_prompt": (
                    f"Medium stickman doodle action shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} charging forward with an overconfident grin "
                    f"while {_DOODLE_ARCHETYPES[friend_b]} hops excitedly behind, {WORLD_STYLE}"
                ),
            },
            {
                "id": 3,
                "name": "Try Number Two",
                "duration_hint": 5.6,
                "pause_after_sec": 0.78,
                "narration": _cap(f"Uh-oh—{esc1} {esc2}", 11),
                "speaker": friend_b,
                "camera_motion": "pan_left",
                "transition": "slide_left",
                "on_screen_text": "WHOOPS!",
                "speaker_badge": b_badge,
                "sfx": "whoosh",
                "music_mood": "mystery",
                "image_prompt": (
                    f"Dramatic stickman slapstick shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} and {_DOODLE_ARCHETYPES[friend_b]} "
                    f"tangled in a goofy comedic wobble with shocked cartoon doodle eyes, {WORLD_STYLE}"
                ),
            },
            {
                "id": 4,
                "name": "Deadpan Reaction",
                "duration_hint": 5.4,
                "pause_after_sec": 0.85,
                "narration": "Wait—why did nobody check the obvious clue right there?!",
                "speaker": friend_a,
                "camera_motion": "dramatic_tilt",
                "transition": "zoom_dissolve",
                "on_screen_text": "REALLY?!",
                "speaker_badge": a_badge,
                "sfx": "ding",
                "music_mood": "eureka",
                "image_prompt": (
                    f"Tight stickman deadpan reaction close-up in a {setting}, {_DOODLE_ARCHETYPES[friend_a]} tilting head calmly "
                    f"pointing toward an overlooked detail as {_DOODLE_ARCHETYPES[lead]} freezes mid-blink, {WORLD_STYLE}"
                ),
            },
            {
                "id": 5,
                "name": "Plot Twist",
                "duration_hint": 5.6,
                "pause_after_sec": 0.78,
                "narration": _cap(f"Plot twist! {twist}", 11),
                "speaker": "Narrator",
                "camera_motion": "pan_right",
                "transition": "whip_pan",
                "on_screen_text": "GENIUS!!",
                "speaker_badge": "STORY",
                "sfx": "ding",
                "music_mood": "upbeat",
                "image_prompt": (
                    f"Low-angle heroic stickman doodle shot in a {setting}, {_DOODLE_ARCHETYPES[lead]} and {_DOODLE_ARCHETYPES[friend_a]} "
                    f"pulling off the clever solution together with golden sparkles, {WORLD_STYLE}"
                ),
            },
            {
                "id": 6,
                "name": "Squad Victory",
                "duration_hint": 5.2,
                "pause_after_sec": 0.75,
                "narration": _cap(f"{lesson} Who tries this next?!", 11),
                "speaker": lead,
                "camera_motion": "ken_burns_in",
                "transition": "zoom_dissolve",
                "on_screen_text": "WIN!!",
                "speaker_badge": lead_badge,
                "sfx": "yay",
                "music_mood": "celebration",
                "image_prompt": (
                    f"Sunny wide stickman finale shot in a {setting}, {_DOODLE_ARCHETYPES[lead]}, {_DOODLE_ARCHETYPES[friend_a]}, "
                    f"and {_DOODLE_ARCHETYPES[friend_b]} doing a high-five jump surrounded by confetti, {WORLD_STYLE}"
                ),
            },
        ]

    raw = {
        "title": title,
        "hook": hook,
        "lesson": lesson,
        "next_tease": next_tease,
        "scenes": scenes,
    }
    return _normalize_v2_story(raw, ep)


def _build_generation_prompts(
    ep: dict[str, Any],
    bible: dict[str, Any] | None,
    mode: str,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> tuple[str, str]:
    custom_storyline = _strip_character_names(ep.get("custom_storyline") or ep.get("user_storyline"), "my friend")
    setting_hint = _clean_text(ep.get("setting_hint"))

    if mode == "daily_short":
        beat_rule = (
            "4 to 6 punchy, well-paced scenes totaling 18.0 to 34.0 seconds `duration_hint` "
            "(each scene 9-16 natural spoken words, 48-85 total words across all scenes, `pause_after_sec` 0.35-0.60s). "
            "NEVER sacrifice script clarity or full grammar just to be short—let the setup and joke breathe past 20s if needed! "
            "Beat flow: 1=Relatable Hook -> 2=Clear Setup -> 3=Escalation -> 4=Funny Freeze/Contrast -> 5=Sharp Twist Payoff!"
        )
    elif mode == "cringe_tease":
        beat_rule = (
            "5 or 6 hilarious, crystal-clear secondhand-cringe & playful friend-teasing scenes totaling 24.0 to 42.0 seconds `duration_hint` "
            "(each scene 10-18 complete conversational words, 58-105 total words, `pause_after_sec` 0.40-0.70s). "
            "Beat flow: 1=Relatable Setup -> 2=Shameless Claim/Excuse -> 3=Contrast Cut Showing Reality -> 4=Caught-In-The-Act Arrival -> 5=Friend Exposes Proof & 'Tag THAT friend!' Payoff! "
            "Take the full 24-40s needed so the story flows like a mini comedy sketch with zero rushed jumps."
        )
    else:
        beat_rule = (
            "6 or 7 hilarious cinematic scenes totaling 30.0 to 55.0 seconds `duration_hint` "
            "(each scene 10-18 complete spoken words, 65-120 total words, `pause_after_sec` 0.65-1.05s). "
            "Beat flow: 1=0.0s Hook -> 2=Setup -> 3=Attempt #1 -> 4=Attempt #2 Escalation -> 5=Deadpan Reaction -> 6=Twist -> 7=Payoff & Friend-Tag!"
        )

    custom_block = ""
    if custom_storyline:
        custom_block = (
            f"USER CUSTOM STORYLINE (MUST follow every plot beat, prop, and twist faithfully WITHOUT using any character proper names):\n"
            f"{custom_storyline}\n"
        )
    setting_block = f"REQUIRED SETTING/WORLD: {setting_hint}\n" if setting_hint else ""
    insights_block = ""
    try:
        from zinker.insights_engine import BRAIN_FILE

        brain_path = channel_cfg.paths.content_brain_file if channel_cfg is not None else BRAIN_FILE
        brain_doc = json.loads(brain_path.read_text(encoding="utf-8")) if brain_path.is_file() else {}
        ins_sum = brain_doc.get("insights_summary") if isinstance(brain_doc, dict) else None
        dyn_note = _clean_text(ep.get("dynamic_insights_note"))
        if isinstance(ins_sum, dict) and (ins_sum.get("dynamic_guidance") or dyn_note):
            guidance = _clean_text(ins_sum.get("dynamic_guidance") or dyn_note)
            themes = "; ".join(str(t) for t in (ins_sum.get("comment_themes") or [])[:3])
            best_t = str(ins_sum.get("top_performing_track") or "")
            insights_block = (
                "LIVE AUDIENCE & COMMENT INSIGHTS (dynamically adapt script hook, comedy & friend-tag ending to boost reach & comments):\n"
                f"- Top Track: {best_t} | Guidance: {guidance}\n"
                + (f"- Audience Themes/Requests: {themes}\n" if themes else "")
            )
    except Exception:
        pass
    clean_esc = [_strip_character_names(x, "one friend") for x in (ep.get("escalation") or []) if _clean_text(x)]
    clean_ep = {
        "episode_id": ep.get("episode_id"),
        "genre": ep.get("genre"),
        "slot": ep.get("slot"),
        "title": _strip_character_names(ep.get("title"), "My"),
        "hook_line": _strip_character_names(ep.get("hook_line"), "my friend"),
        "problem": _strip_character_names(ep.get("problem"), "everyone"),
        "escalation": clean_esc,
        "twist": _strip_character_names(ep.get("twist"), "my friend"),
        "lesson": _strip_character_names(ep.get("lesson"), "everyone"),
    }

    req_roles: list[str] = []
    for c in (ep.get("characters") or ["MainDoodle", "CalmFriend", "HyperFriend"]):
        mapped = _SPEAKER_ALIASES.get(str(c).strip().lower())
        if mapped and mapped in _DOODLE_ARCHETYPES and mapped not in req_roles:
            req_roles.append(mapped)
    if not req_roles:
        req_roles = ["MainDoodle", "CalmFriend", "HyperFriend"]
    archetype_lines = "\n".join(f"- {r}: {_DOODLE_ARCHETYPES[r]}" for r in req_roles)

    system_prompt = (
        "You are an elite stickman & doodle-man Shorts comedy writer blending Rico Animations comedic pacing with authentic, deeply relatable INDIAN everyday & friend-group psychology. "
        "CRITICAL RULES: "
        "1) SCRIPT QUALITY & FLAWLESS ENGLISH FIRST: Never compromise script quality or grammar! Write 100% fluent, natural, grammatically complete conversational English—NEVER write broken or clipped English, NEVER drop articles ('the', 'a', 'his'), NEVER use awkward shorthand phrases like 'chappal on' or 'screams lying'. "
        "Make the comedy feel like a hilarious friend telling a real story in smooth, sharp English. Use 20 to 45 seconds whenever needed so the story flows naturally without rushing! "
        "2) ALL characters MUST be hand-drawn STICKMEN / DOODLE-MEN (white circular heads with black ink outlines, big cartoon eyes, stretchy stick limbs—NEVER realistic or 3D humans!). "
        "3) SIMPLE EVERYDAY GRADE-5/6 ENGLISH: Use short, snappy everyday spoken words kids and parents understand instantly—NEVER use formal essay vocabulary or >=12-letter jargon ('extraordinary', 'simultaneously', 'phenomenon', 'electromagnetic', 'catastrophic'). "
        "4) NEVER use ANY proper character names ('Zink', 'Plum', 'Boing', 'Pebble', 'Spark', 'Zen', or human names like 'Tim'/'Sarah') anywhere in title, narration, captions, or speaker_badge! Use clean natural POV ('you', 'your best friend', 'my friend', 'the class topper', 'everyone'). "
        "5) INDIAN RELATABLE REALISM & LOGICAL SCENES: Root situations in real Indian daily life (waiting at a tea stall, traffic signals, bedroom ceiling fans, exams, dinner bill splits, parents checking on you—NEVER irrelevant Western clichés like 'elevator traffic' or 'iced latte'). Keep locations logical per beat (never put a bed inside a park!). "
        "NEVER mention outfit accessories (scarf, glasses, umbrella, crown, goggles) in spoken `narration`. "
        "Return ONLY valid JSON matching the exact schema, zero markdown."
    )

    user_prompt = (
        f"Write a hilarious, crystal-clear, grammatically flawless Stickman/Doodle-Man Short JSON for mode `{mode}`.\n"
        f"{custom_block}{setting_block}{insights_block}"
        f"Episode Premise: {json.dumps(clean_ep, ensure_ascii=False)}\n\n"
        "ACTIVE DOODLE STICKMEN FOR THIS EPISODE (describe visually in `image_prompt` ONLY—never recite names or accessories in spoken `narration`):\n"
        f"{archetype_lines}\n\n"
        "STORY & VISUAL RULES:\n"
        f"1. {beat_rule}\n"
        "2. FLAWLESS SPOKEN ENGLISH & SIMPLE EVERYDAY WORDS: Every `narration` line MUST read like a smooth, complete, natural Grade-5/6 English sentence (never telegraphic fragments, never formal essay vocabulary or >=12-letter jargon!). Never drop 'the/a/is/are'.\n"
        "3. INDIAN PSYCHOLOGY & CLEAR STORY ARC: Capture authentic Indian friend, school, and home psychology with smooth cause-and-effect so anyone understands every joke immediately on first watch.\n"
        "4. ZERO NAMES: Zero character names in `title`, `hook`, `narration`, `on_screen_text`, or `speaker_badge`! Use 'you', 'your friend', 'my buddy', 'the topper', 'Mom'.\n"
        "5. 0.0s Frame-1 Panic/Contrast Question Hook (MANDATORY): Scene 1 MUST throw the viewer into an instant school/phone/friend crisis or outrageous contrast in 7-12 words ending in '?' (e.g., 'Wait—why did the app just call you 47 years old?!', 'Why does your best friend freeze when test papers drop?!'). NEVER use slow passive openers ('Have you ever noticed...'). Zero greetings.\n"
        "6. Speakers & Badges: Pick from `speaker`: ['Narrator', 'MainDoodle', 'CalmFriend', 'HyperFriend', 'ChillFriend', 'InventorFriend'] and `speaker_badge`: ['STORY', 'ME', 'FRIEND', 'BUDDY', 'CHILL', 'GENIUS'].\n"
        "7. Fast Escalation & Comedy Silence: Escalate chaos every 2-3 seconds across Scenes 2-4, put a `pause_after_sec` of 0.55-0.75 right before the punchline beat, and alternate camera angles.\n"
        "8. Logical Visual Continuity: Every `image_prompt` MUST describe a coherent 2D hand-drawn stickman & doodle-man scene matching THAT beat's exact room/place (no bed in a park! no realistic humans, no text/speech bubbles/watermarks).\n"
        "9. Engagement Ending & Split A-vs-B Comment CTA: End the LAST scene's spoken `narration` with a crisp A-vs-B choice or friend-tag dare (e.g., 'Are you the 97/100 crier or the 36/100 dancer—tag yours!') AND generate `comment_cta` matching this episode. ZERO character names!\n"
        f"10. Valid enums: camera_motion={list(VALID_CAMERA_MOTIONS)}, transition={list(VALID_TRANSITIONS)}, sfx={list(VALID_SFX)}. `on_screen_text` <=18 chars (e.g. 'REALLY?!', 'BUSTED!', '97/100?!').\n\n"
        "Return ONLY JSON:\n"
        "{\n"
        '  "title": "...",\n'
        '  "hook": "...",\n'
        '  "lesson": "...",\n'
        '  "comment_cta": "Tag your friend who ...",\n'
        '  "next_tease": "...",\n'
        '  "scenes": [\n'
        "    {\n"
        '      "id": 1, "name": "...", "duration_hint": 4.2, "pause_after_sec": 0.4,\n'
        '      "narration": "...", "speaker": "Narrator", "camera_motion": "zoom_punch_in",\n'
        '      "transition": "whip_pan", "on_screen_text": "HUH?!", "speaker_badge": "STORY",\n'
        '      "sfx": "pop_skid", "music_mood": "bouncy", "image_prompt": "..."\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    return system_prompt, user_prompt


def _rewrite_once_with_critic(
    story: dict[str, Any],
    report: dict[str, Any],
    ep: dict[str, Any],
    *,
    channel_cfg: ChannelConfig | None = None,
) -> dict[str, Any] | None:
    """Ask the LLM once to fix specific critic findings without breaking schema."""
    mode = resolve_runtime_mode(ep)
    if mode == "daily_short":
        target_desc = "4-6 scenes totaling 18-34s (48-85 words in complete fluent English)"
    elif mode == "cringe_tease":
        target_desc = "5-6 scenes totaling 24-42s (58-105 words in complete fluent English)"
    else:
        target_desc = "6-7 scenes totaling 30-55s (65-120 words in complete fluent English)"
    system_prompt = (
        "You are the Stickman Doodle Comedy Script Doctor. Fix every critic finding cleanly in ONE pass. "
        "Ensure 100% fluent, natural, simple Grade-5/6 conversational English (zero essay/textbook jargon or >=12-letter complex words, never broken or clipped fragments!), "
        "authentic relatable Indian everyday/friend psychology, a '?' question opener at 0.0s, logical room-by-room visuals, stickman art only, and ZERO character names. Return ONLY JSON."
    )
    user_prompt = (
        f"The draft scored {report['overall_score']}/100 (target >= 84) for mode `{mode}` ({target_desc}).\n"
        f"Critic Findings to Fix:\n- " + "\n- ".join(report.get("findings") or ["Sharpen hook, remove all names, and ensure stickman visual style."]) + "\n\n"
        f"Doodle Anchors:\n{CHARACTER_BIBLE_PROMPT}\n\n"
        f"Draft JSON:\n{json.dumps(story, ensure_ascii=False)}\n\n"
        "Return the improved full JSON object with the exact same schema (no markdown)."
    )
    parsed = _call_llm_json(user_prompt, system_prompt, temperature=0.45, channel_cfg=channel_cfg)
    if not parsed:
        return None
    try:
        return _normalize_v2_story(parsed, ep)
    except Exception:
        return None


def generate_v2_story(
    ep: dict[str, Any],
    bible: dict[str, Any] | None = None,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Generate, normalize, and critic-verify a Zinker V2 AI Cinema story script."""
    if isinstance(ep.get("story_override"), dict) and ep["story_override"].get("scenes"):
        return _normalize_v2_story(copy.deepcopy(ep["story_override"]), ep)

    mode = resolve_runtime_mode(ep)
    sys_prompt, usr_prompt = _build_generation_prompts(ep, bible, mode, channel_cfg=channel_cfg)
    parsed = _call_llm_json(usr_prompt, sys_prompt, temperature=0.72, channel_cfg=channel_cfg)

    candidate: dict[str, Any] | None = None
    if parsed:
        try:
            candidate = _normalize_v2_story(parsed, ep)
        except Exception:
            candidate = None

    if candidate is None:
        raise ZinkerScriptPostponeError("llm_script_failed: Groq and Gemini LLM endpoints unavailable or returned invalid JSON.")

    report = score_v2_script(candidate, ep)
    hook_dim = float((report.get("dimensions") or {}).get("hook_strength") or 100.0)
    if int(report["overall_score"]) < 84 or hook_dim < 80.0:
        rewritten = _rewrite_once_with_critic(candidate, report, ep, channel_cfg=channel_cfg)
        if rewritten is not None:
            rew_rep = score_v2_script(rewritten, ep)
            rew_hook = float((rew_rep.get("dimensions") or {}).get("hook_strength") or 0.0)
            if (rew_hook >= 80.0 and hook_dim < 80.0) or int(rewritten.get("critic_score", 0)) >= int(candidate.get("critic_score", 0)):
                candidate = rewritten

    return candidate


__all__ = [
    "CHARACTER_BIBLE",
    "CHARACTER_BIBLE_PROMPT",
    "VALID_CAMERA_MOTIONS",
    "VALID_SFX",
    "VALID_SPEAKERS",
    "VALID_TRANSITIONS",
    "WORLD_STYLE",
    "ZinkerScriptPostponeError",
    "generate_v2_story",
    "resolve_runtime_mode",
    "score_v2_script",
]
