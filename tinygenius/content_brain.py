"""AI Content Brain: creator intelligence store, prompt context builder, and targeted script critic.

Backed by `tinygenius/data/content_brain.json` and powered by `tinygenius.llm_router.generate_json_best`
(`openai/gpt-oss-120b` on Groq primary, Gemini fallback on empty OR invalid JSON). The LLM critic only runs
when the deterministic micro-critics fail, and only rewrites the failing scenes.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import logging
import math
import random
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tinygenius.llm_router import generate_json_best  # noqa: E402
from tinygenius.pipeline_logger import get_ist_now, log_event  # noqa: E402

_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_TELUGU_COMBINING_RE = re.compile(r"[\u0C00-\u0C04\u0C3C-\u0C56\u0C62-\u0C63\u0C4D]")
_WORD_TOKEN_RE = re.compile(r"[\u0C00-\u0C7FA-Za-z0-9']+")
_ALPHA_WORD_RE = re.compile(r"[\u0C00-\u0C7FA-Za-z]+")


def _tokenize_words(text: str, *, include_digits: bool = True) -> list[str]:
    """Tokenize Telugu Unicode (\\u0C00-\\u0C7F) and Tenglish/English words."""
    pat = _WORD_TOKEN_RE if include_digits else _ALPHA_WORD_RE
    return [tok for tok in pat.findall(str(text or "")) if tok.strip("'")]


def _has_telugu_script(text: str) -> bool:
    """Return True when `text` contains at least one Telugu Unicode character."""
    return bool(_TELUGU_CHAR_RE.search(str(text or "")))


def _word_visual_len(word: str) -> int:
    """Character length adjusted for Telugu combining marks/virama so Telugu words aren't inflated."""
    if _has_telugu_script(word):
        stripped = _TELUGU_COMBINING_RE.sub("", word)
        return max(1, len(stripped))
    return len(word)


_LOG = logging.getLogger("tinygenius.content_brain")

# --- Single source of truth for script pacing (generator prompt, critic prompt, micro-critic targets) ---
SCRIPT_SPEC: dict[str, Any] = {
    "scenes": 10,
    "min_scenes": 7,
    "max_scenes": 12,
    "target_scenes": (10, 12),
    "duration_sec": (25, 36),
    "total_words": (48, 82),
    "words_per_scene": (4, 9),
    "beat_seconds": (2.2, 3.2),
}


def script_spec_line() -> str:
    """Human-readable pacing contract shared by every prompt that mentions length."""
    lo_d, hi_d = SCRIPT_SPEC["duration_sec"]
    lo_t, hi_t = SCRIPT_SPEC["total_words"]
    lo_s, hi_s = SCRIPT_SPEC["words_per_scene"]
    lo_sc, hi_sc = SCRIPT_SPEC["target_scenes"]
    lo_b, hi_b = SCRIPT_SPEC["beat_seconds"]
    return (
        f"{lo_d}-{hi_d} second vertical Short, {lo_t}-{hi_t} spoken words total across "
        f"{lo_sc}-{hi_sc} rapid scenes (target {SCRIPT_SPEC['scenes']} scenes; {lo_s}-{hi_s} words per scene, "
        f"~{lo_b:.1f}-{hi_b:.1f}s per visual beat; mix short 3-5 word punch lines with 6-9 word story beats)"
    )


BRAIN_PATH = ROOT_DIR / "data" / "content_brain.json"
EPISODES_PATH = ROOT_DIR / "data" / "episodes_status.json"

STORYTELLING_SERIES_KEYS = (
    "devotional_stories",
    "indian_history_wonders",
    "animals_inventions",
)
EXPLAINER_SERIES_KEYS = (
    "science_mysteries",
    "space_cosmos",
    "magical_math",
)
ALL_SERIES_KEYS = STORYTELLING_SERIES_KEYS + EXPLAINER_SERIES_KEYS
REQUIRED_HOOK_FRAMEWORKS = (
    "curiosity_gap",
    "impossible_number",
    "story_reversal",
    "myth_buster",
)
REQUIRED_RETENTION_RULES = (
    "zero_sec_hook",
    "caption_pacing",
    "visual_cut_rhythm",
    "open_curiosity_loop",
)
REQUIRED_WEIGHT_KEYS = (
    "hook_strength",
    "clarity_for_ages_5_11",
    "visual_specificity",
    "retention_pacing",
)
REQUIRED_MICRO_CRITICS = (
    "zero_sec_hook_punch",
    "caption_pop_rhythm",
    "age_4_10_clarity",
    "simple_words",
    "visual_mascot_framing",
    "open_curiosity_loop",
    "seo_title_tag_hygiene",
)
VALID_CRITIC_SEVERITIES = ("critical", "high", "medium", "low")

DEFAULT_MICRO_CRITICS: dict[str, Any] = {
    "zero_sec_hook_punch": {
        "label": "0.0s Hook Punch",
        "dimension": "hook_strength",
        "enabled": True,
        "severity": "critical",
        "weight": 0.22,
        "max_words": 18,
        "rule": "Open Scene 1 at 0.0s in warm spoken Telugu (`తెలుగు` + Tenglish `subtitle_tenglish`) with a punchy curiosity question ending with '?' in <= 18 words. Zero greetings or slow intros.",
        "checks": [
            "Scene 1 opens with a direct curiosity question ending with '?'",
            "Scene 1 hook <= 18 words",
            "Zero greeting or banned Telugu/Tenglish/English slow opener",
        ],
    },
    "caption_pop_rhythm": {
        "label": "Storytelling Rhythm & Pop Captions",
        "dimension": "retention_pacing",
        "enabled": True,
        "severity": "high",
        "weight": 0.18,
        "target_scene_words": list(SCRIPT_SPEC["words_per_scene"]),
        "target_total_words": list(SCRIPT_SPEC["total_words"]),
        "target_scenes": list(SCRIPT_SPEC["target_scenes"]),
        "min_scenes": int(SCRIPT_SPEC["min_scenes"]),
        "rule": (
            "Mix short 3-5 word tension/punch lines with 6-9 word Telugu story beats "
            "(48-82 words total across 10-12 rapid visual scenes, ~2.2-3.2s per beat; min 7 scenes legacy) "
            "paired with clean Tenglish `subtitle_tenglish` — never dry textbook definitions."
        ),
        "checks": [
            "Rhythmic sentence contrast (includes >=1 short punch line <=5 words)",
            "48-82 total script words across 10-12 rapid visual scenes (min 7 legacy)",
            "Active Telugu daily-life storytelling with matching Tenglish subtitles",
        ],
    },
    "age_4_10_clarity": {
        "label": "Age 4-10 Clarity",
        "dimension": "clarity_for_ages_5_11",
        "enabled": True,
        "severity": "high",
        "weight": 0.18,
        "max_avg_word_len": 5.6,
        "rule": "Use Telugu daily-life kid scale anchors (Amma kitchen idli/dosa, school bus, gully cricket field, auto rickshaw) and natural spoken Telugu + clear Tenglish subtitles ages 4-10 understand immediately.",
        "checks": [
            "Clear age 4-10 spoken Telugu/Tenglish vocabulary",
            "Non-empty `subtitle_tenglish` provided for every Telugu script scene",
            "Kid-friendly & Telugu family-safe tone",
        ],
    },
    "simple_words": {
        "label": "Simple Everyday Words",
        "dimension": "clarity_for_ages_5_11",
        "enabled": True,
        "severity": "high",
        "weight": 0.16,
        "min_word_chars": 12,
        "rule": "Use natural everyday spoken Telugu (`తెలుగు`) and Tenglish words kids and parents hear at home in AP/Telangana. NEVER use stiff bookish Sanskritized prose or dense English textbook jargon.",
        "checks": [
            "Zero stiff textbook or heavy academic jargon words",
            "Natural spoken Telugu + easy-to-read Tenglish subtitles",
            "Everyday AP/Telangana home and school vocabulary",
        ],
    },
    "visual_mascot_framing": {
        "label": "Visual & Lady Mascot Framing",
        "dimension": "visual_specificity",
        "enabled": True,
        "severity": "critical",
        "weight": 0.18,
        "safe_zone": "x=120..1176, y=280..1140",
        "rule": "Enforce Lady Mascot OFF on storytelling tracks (Series 1-3) and Mascot ON + diagram safe zone (x=120..1176, y=280..1140) on explainers (Series 4-6) across 10-12 rapid distinct visual cuts.",
        "checks": [
            "Series mascot policy strictly enforced",
            "Explainers keep diagrams inside safe zone",
            "Zero cluttered baked-in text on storybook art",
        ],
    },
    "open_curiosity_loop": {
        "label": "Open Curiosity Loop",
        "dimension": "retention_pacing",
        "enabled": True,
        "severity": "medium",
        "weight": 0.12,
        "rule": "Close the final scene (Scene 10-12, or Scene 7 in legacy scripts) with a memorable Telugu takeaway plus an open curiosity question ('?') that sparks comments and rewatches.",
        "checks": [
            "Final scene ends with an open '?' question",
            "Memorable takeaway included before signoff",
            "No dead-end 'like and subscribe' filler",
        ],
    },
    "seo_title_tag_hygiene": {
        "label": "SEO Title & Tag Hygiene",
        "dimension": "hook_strength",
        "enabled": True,
        "severity": "high",
        "weight": 0.12,
        "max_title_chars": 75,
        "max_tags_bytes": 460,
        "min_tags_count": 4,
        "rule": "Keep youtube_title <= 75 chars ending in #shorts, and maintain >= 4 clean youtube_tags with joined length <= 460 bytes.",
        "checks": [
            "youtube_title <= 75 characters",
            "youtube_title ends with #shorts",
            "youtube_tags >= 4 items and <= 460 bytes",
        ],
    },
}

DEFAULT_CRITIC_PRESETS: dict[str, Any] = {
    "viral_hook_focus": {
        "label": "Viral Hook Focus",
        "description": "Prioritizes 0.0s scroll-stopping hooks, tight pop captions, and high-retention loops.",
        "min_score": 85,
        "weights": {
            "hook_strength": 0.40,
            "clarity_for_ages_5_11": 0.20,
            "visual_specificity": 0.20,
            "retention_pacing": 0.20,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.28,
            "caption_pop_rhythm": 0.18,
            "age_4_10_clarity": 0.08,
            "simple_words": 0.12,
            "visual_mascot_framing": 0.12,
            "open_curiosity_loop": 0.14,
            "seo_title_tag_hygiene": 0.08,
        },
    },
    "kid_safe_storyteller": {
        "label": "Kid-Safe Storyteller",
        "description": "Maximizes warm age 4-10 clarity, storybook framing, and strict Lady Mascot OFF safety on Series 1-3.",
        "min_score": 82,
        "weights": {
            "hook_strength": 0.25,
            "clarity_for_ages_5_11": 0.35,
            "visual_specificity": 0.25,
            "retention_pacing": 0.15,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.16,
            "caption_pop_rhythm": 0.10,
            "age_4_10_clarity": 0.22,
            "simple_words": 0.16,
            "visual_mascot_framing": 0.20,
            "open_curiosity_loop": 0.08,
            "seo_title_tag_hygiene": 0.08,
        },
    },
    "stem_explainer": {
        "label": "STEM Explainer",
        "description": "Focuses on Lady Mascot + SVG diagram safe zones (x=120..1176, y=280..1140) and crystal-clear kid analogies.",
        "min_score": 84,
        "weights": {
            "hook_strength": 0.25,
            "clarity_for_ages_5_11": 0.25,
            "visual_specificity": 0.35,
            "retention_pacing": 0.15,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.18,
            "caption_pop_rhythm": 0.12,
            "age_4_10_clarity": 0.18,
            "simple_words": 0.14,
            "visual_mascot_framing": 0.24,
            "open_curiosity_loop": 0.07,
            "seo_title_tag_hygiene": 0.07,
        },
    },
}

DEFAULT_BRAIN: dict[str, Any] = {
    "version": "1.0.0",
    "updated_at": "2026-12-07T22:20:00+05:30",
    "active_strategy": "groq:openai/gpt-oss-120b",
    "hook_frameworks": {
        "curiosity_gap": {
            "label": "Curiosity Gap",
            "formula": "Open an irresistible unanswered question or hidden paradox in the first 3 seconds without giving away the twist.",
            "example": "Why does a giant river from heaven land gently on Earth without flooding a single village?",
            "best_for": ["devotional_stories", "science_mysteries", "space_cosmos"],
            "enabled": True,
        },
        "impossible_number": {
            "label": "Impossible Number",
            "formula": "Lead with a jaw-dropping number, speed, or scale contrast kids can picture instantly.",
            "example": "A 10-year-old boy added every number from 1 to 100 in FIVE seconds—before his teacher even sat down!",
            "best_for": ["magical_math", "space_cosmos", "indian_history_wonders", "animals_inventions"],
            "enabled": True,
        },
        "story_reversal": {
            "label": "Story Reversal",
            "formula": "Start mid-action where the underdog or unexpected character flips everyone's assumption.",
            "example": "Kartikeya flew around the whole Earth in a flash—yet Little Ganesha won the race without leaving home!",
            "best_for": ["devotional_stories", "indian_history_wonders", "magical_math"],
            "enabled": True,
        },
        "myth_buster": {
            "label": "Myth Buster",
            "formula": "Challenge a common everyday assumption kids believe and reveal the hidden truth right away.",
            "example": "Cold things sink—so why doesn't a winter lake freeze solid from the bottom up and trap the fish?",
            "best_for": ["science_mysteries", "animals_inventions", "space_cosmos"],
            "enabled": True,
        },
    },
    "retention_rules": {
        "zero_sec_hook": {
            "label": "0.0s Question Hook Rule",
            "rule": "Start speaking immediately at 0.0s in natural Telugu with an engaging curiosity question ending with '?'. Zero greetings like 'Namaskaram' or 'Hello pillalu'.",
            "max_hook_words": 18,
            "enabled": True,
        },
        "caption_pacing": {
            "label": "1-2 Word Pop Caption Pacing",
            "rule": "Write crisp, rhythmic spoken Telugu beats (4-9 words/scene, 48-82 words total across 10-12 rapid scenes) paired with matching 1-2 word pop-ready Tenglish `subtitle_tenglish` so Shorts stay 25-36s.",
            "target_words_per_caption": "1-2",
            "target_scene_words": [4, 9],
            "target_total_words": [48, 82],
            "target_scenes": [10, 12],
            "min_scenes": 7,
            "enabled": True,
        },
        "visual_cut_rhythm": {
            "label": "Visual Cut Rhythm",
            "rule": "Build 10-12 rapid distinct visual beats (~2.2-3.2s each across 25-36s) in topic-authentic Telugu/Indian or cosmic settings with unique compositions per scene.",
            "scene_count": 10,
            "target_scenes": [10, 12],
            "min_scenes": 7,
            "beat_seconds_range": [2.2, 3.2],
            "enabled": True,
        },
        "open_curiosity_loop": {
            "label": "Open Curiosity Loop Ending",
            "rule": "Close the final scene (Scene 10-12) with a memorable Telugu takeaway plus an open curiosity question ('?') that sparks family comments and rewatches.",
            "enabled": True,
        },
        "simple_everyday_words": {
            "label": "Simple Everyday Spoken Telugu & Tenglish",
            "rule": "Write spoken `narration` in warm, conversational Telugu (`తెలుగు`) and `subtitle_tenglish` in clean everyday Tenglish that AP/Telangana kids ages 4-10 understand instantly; avoid stiff bookish jargon.",
            "enabled": True,
        },
    },
    "series_directives": {
        "devotional_stories": {
            "series": "Series 1: Sacred Devi Maa & Telugu Devotional Stories",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Warm, reverent, wondrous Ammamma-style Telugu devotional storytelling filled with courage, kindness, and AP/Telangana temple traditions.",
            "hook_preference": ["story_reversal", "curiosity_gap"],
            "visual_focus": "Full-bleed 2D Indian/Telugu storybook art with temple lamps, golden-hour lighting, sacred symbols, expressive emotion, and NO mascot or embedded text.",
            "narrative_arc": "0.0s vivid moment -> challenge or wonder -> divine wisdom/courage -> heartwarming moral -> gentle reflection question",
        },
        "indian_history_wonders": {
            "series": "Series 2: Telugu Heritage, Legends & Indian Wonders",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Cinematic, proud, awe-inspiring Telugu storytelling celebrating Tenali Ramakrishna, Sri Krishnadevaraya, Lepakshi, Charminar, Amaravati, and Indian legends.",
            "hook_preference": ["impossible_number", "story_reversal"],
            "visual_focus": "Rich 2D storybook scenes of Vijayanagara courts, Lepakshi pillars, ancient forts, and Telugu heroes with NO mascot or embedded text.",
            "narrative_arc": "0.0s astonishing feat -> historical puzzle -> ingenious craft/bravery -> enduring legacy -> wonder question",
        },
        "animals_inventions": {
            "series": "Series 3: Amazing Animals & Telugu/Indian Inventions",
            "visual_mode": "hybrid_story_explainer",
            "use_mascot": False,
            "tone": "Playful, energetic, wow-factor Telugu discovery connecting wildlife superpowers and ingenious inventions (Pingali Venkayya, Mokshagundam Visvesvaraya, everyday gadgets).",
            "hook_preference": ["myth_buster", "impossible_number"],
            "visual_focus": "Dynamic 2D wildlife or Indian inventor scenes showing clear action, close-up adaptations, or eureka moments with NO mascot or text.",
            "narrative_arc": "0.0s surprising superpower -> everyday obstacle -> clever twist or mechanism -> real-world impact -> curiosity prompt",
        },
        "science_mysteries": {
            "series": "Series 4: Science & Telugu Daily-Life Mysteries",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Curious, ultra-clear Telugu STEM storytelling rooted in Amma's kitchen, school bags, monsoon rain, pressure cookers, and gully cricket.",
            "hook_preference": ["myth_buster", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG cross-section diagrams (arrows, thermal/pressure cues, bold callouts inside x=120..1176, y=280..1140) with Mascot ON.",
            "narrative_arc": "0.0s everyday Telugu home/school paradox -> intuitive wrong guess -> zoomed-in diagram mechanism -> aha reveal -> look-around challenge",
        },
        "space_cosmos": {
            "series": "Series 5: Space, Sriharikota ISRO & Cosmic Adventures",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Awe-struck, crystal-clear Telugu cosmic exploration spotlighting Sriharikota ISRO rockets, Chandrayaan, and starry village skies.",
            "hook_preference": ["impossible_number", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG orbital diagrams, ISRO rocket cutaways, and kid-scale comparisons inside x=120..1176, y=280..1140 with Mascot ON.",
            "narrative_arc": "0.0s cosmic contrast -> zoom into space -> physical law in action -> kid-scale comparison -> stargazing question",
        },
        "magical_math": {
            "series": "Series 6: Magical Mathematics & Brain Tricks",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Clever, playful Telugu math magic using cricket scores, mango counting, kirana shop change, and instant geometry tricks.",
            "hook_preference": ["impossible_number", "story_reversal"],
            "visual_focus": "Animated HTML5/SVG chunky number blocks, geometry folds, and bold callouts inside x=120..1176, y=280..1140 with Mascot ON.",
            "narrative_arc": "0.0s seemingly impossible math puzzle -> clever pattern reveal -> step-by-step visual proof -> instant trick -> try-it challenge",
        },
    },
    "banned_cliches": [
        "Did you know guys",
        "Hey guys welcome back",
        "Hello friends today",
        "In this video we will",
        "Before we start please subscribe",
        "Once upon a time long ago",
        "Wait until the end",
        "Stay tuned to find out",
        "Namaskaram pillalu",
        "Hello pillalu",
        "Ee roju manam",
        "Ee video lo",
        "నమస్కారం పిల్లలు",
        "హలో పిల్లలు",
        "ఈ రోజు మనం",
        "ఈ వీడియోలో",
    ],
    "winning_patterns": [
        "Start 0.0s immediately inside a Telugu daily-life kid moment (Amma kitchen, Ammamma katha, school bus, gully cricket, Sriharikota rocket) in spoken Telugu + crisp Tenglish subtitles.",
        "Use Telugu kid-relatable scale anchors (idli, cricket pitch, school bus, mango basket, auto rickshaw) to make big numbers click instantly.",
        "Vary camera framing across 10-12 rapid visual scenes: 0.0s hook close-up -> daily-life action -> Scene 5-8 interactive curiosity climax -> warm family payoff.",
        "Keep devotional and Telugu history frames respectful, luminous, and strictly free of mascot overlays (Series 1-3).",
        "In Science, Space, and Math explainers (Series 4-6), pair expressive 2D characters with bold diagram callouts inside safe zones.",
    ],
    "micro_critics": copy.deepcopy(DEFAULT_MICRO_CRITICS),
    "critic_rubric": {
        "min_score": 82,
        "active_preset": "balanced_studio",
        "weights": {
            "hook_strength": 0.30,
            "clarity_for_ages_5_11": 0.25,
            "visual_specificity": 0.25,
            "retention_pacing": 0.20,
        },
        "presets": copy.deepcopy(DEFAULT_CRITIC_PRESETS),
        "micro_critics": copy.deepcopy(DEFAULT_MICRO_CRITICS),
    },
}


def _deep_merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge `override` dict onto `base` without mutating inputs."""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_dict(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _sync_micro_critics(brain: dict[str, Any]) -> dict[str, Any]:
    """Keep top-level `micro_critics` and `critic_rubric.micro_critics` synchronized."""
    rubric = brain.setdefault("critic_rubric", {})
    top_mc = brain.get("micro_critics") if isinstance(brain.get("micro_critics"), dict) else {}
    rub_mc = rubric.get("micro_critics") if isinstance(rubric.get("micro_critics"), dict) else {}
    merged_mc = _deep_merge_dict(DEFAULT_MICRO_CRITICS, top_mc)
    merged_mc = _deep_merge_dict(merged_mc, rub_mc)
    brain["micro_critics"] = copy.deepcopy(merged_mc)
    rubric["micro_critics"] = copy.deepcopy(merged_mc)
    return brain


def _merge_defaults(raw: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge `raw` onto `DEFAULT_BRAIN` without discarding extra UI metadata."""
    merged = copy.deepcopy(DEFAULT_BRAIN)
    if not isinstance(raw, dict):
        return merged
    for key, val in raw.items():
        if key in ("hook_frameworks", "retention_rules", "series_directives", "critic_rubric", "micro_critics") and isinstance(val, dict):
            base_sub = merged.get(key, {})
            if isinstance(base_sub, dict):
                merged[key] = _deep_merge_dict(base_sub, val)
            else:
                merged[key] = val
        else:
            merged[key] = val
    return _sync_micro_critics(merged)


_TUNING_SIDECAR_KEY = "brain_tuning"


def _tuning_sidecar_path(brain_path: Path) -> Path:
    return brain_path.parent / "insights_history.json"


def _hydrate_tuning_from_sidecar(brain: dict[str, Any], path: Path) -> dict[str, Any]:
    """Restore `analytics_tuning`/`insights_summary` lost when a Supabase pull overwrites the brain file.

    The `content_brain` cloud table has no column for these keys, so `pull_cloud_state` rewrites the local
    file without them. We mirror them inside `insights_history.json` (never pulled from the cloud).
    """
    if brain.get("analytics_tuning"):
        return brain
    side = _tuning_sidecar_path(path)
    try:
        if side.is_file():
            blob = (json.loads(side.read_text(encoding="utf-8")) or {}).get(_TUNING_SIDECAR_KEY) or {}
            if isinstance(blob.get("analytics_tuning"), dict):
                brain["analytics_tuning"] = blob["analytics_tuning"]
            if isinstance(blob.get("insights_summary"), dict) and not brain.get("insights_summary"):
                brain["insights_summary"] = blob["insights_summary"]
    except Exception as exc:
        _LOG.warning("Could not hydrate analytics tuning from %s: %s", side, exc)
    return brain


def _persist_tuning_sidecar(brain: dict[str, Any], path: Path) -> None:
    tuning = brain.get("analytics_tuning")
    side = _tuning_sidecar_path(path)
    if not tuning or not side.is_file():
        return
    try:
        doc = json.loads(side.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return
        doc[_TUNING_SIDECAR_KEY] = {
            "analytics_tuning": tuning,
            "insights_summary": brain.get("insights_summary") or {},
        }
        tmp = side.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(side)
    except Exception as exc:
        _LOG.warning("Could not mirror analytics tuning into %s: %s", side, exc)


def load_brain(path: Path = BRAIN_PATH) -> dict[str, Any]:
    """Load `data/content_brain.json` with safe schema defaults if absent or partial."""
    if not path.is_file():
        return copy.deepcopy(DEFAULT_BRAIN)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return copy.deepcopy(DEFAULT_BRAIN)
    return _hydrate_tuning_from_sidecar(_merge_defaults(raw), path)


def save_brain(data: dict[str, Any], path: Path = BRAIN_PATH) -> dict[str, Any]:
    """Validate/normalize and persist `content_brain.json` atomically."""
    normalized = _merge_defaults(data)
    normalized["updated_at"] = get_ist_now().isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)
    _persist_tuning_sidecar(normalized, path)
    try:
        from tinygenius.uploaders.supabase_store import can_write, upsert_content_brain

        if can_write() and not upsert_content_brain(normalized):
            _LOG.warning("Supabase content_brain upsert returned a non-OK response (local brain saved).")
    except Exception as exc:
        _LOG.warning("Supabase content_brain upsert failed (local brain saved): %s", exc)
    return normalized


def validate_brain(brain: dict[str, Any]) -> list[str]:
    """Return a list of schema or mascot-gating validation errors (empty when healthy)."""
    errors: list[str] = []
    for req_top in (
        "version",
        "updated_at",
        "active_strategy",
        "hook_frameworks",
        "retention_rules",
        "series_directives",
        "banned_cliches",
        "winning_patterns",
        "critic_rubric",
    ):
        if req_top not in brain or brain[req_top] in (None, "", []):
            errors.append(f"Missing or empty top-level field '{req_top}'")

    hooks = brain.get("hook_frameworks", {})
    for hk in REQUIRED_HOOK_FRAMEWORKS:
        if not isinstance(hooks.get(hk), dict) or not str(hooks[hk].get("formula", "")).strip():
            errors.append(f"Missing hook_framework '{hk}'")

    rules = brain.get("retention_rules", {})
    for rk in REQUIRED_RETENTION_RULES:
        if not isinstance(rules.get(rk), dict) or not str(rules[rk].get("rule", "")).strip():
            errors.append(f"Missing retention_rule '{rk}'")

    directives = brain.get("series_directives", {})
    for sk in ALL_SERIES_KEYS:
        d = directives.get(sk)
        if not isinstance(d, dict):
            errors.append(f"Missing series_directive '{sk}'")
            continue
        if sk in STORYTELLING_SERIES_KEYS and d.get("use_mascot") is not False:
            errors.append(f"Storytelling series '{sk}' must have use_mascot=false")
        if sk in EXPLAINER_SERIES_KEYS and d.get("use_mascot") is not True:
            errors.append(f"Explainer series '{sk}' must have use_mascot=true")
        if sk in EXPLAINER_SERIES_KEYS and d.get("visual_mode") != "explainer_mascot":
            errors.append(f"Explainer series '{sk}' must use visual_mode='explainer_mascot'")

    rubric = brain.get("critic_rubric", {})
    min_score = rubric.get("min_score")
    if not isinstance(min_score, (int, float)) or not (40 <= float(min_score) <= 99):
        errors.append(f"Invalid critic_rubric.min_score={min_score}")
    weights = rubric.get("weights", {})
    for wk in REQUIRED_WEIGHT_KEYS:
        val = weights.get(wk)
        if not isinstance(val, (int, float)) or float(val) <= 0:
            errors.append(f"Invalid critic_rubric.weights.{wk}={val}")
    if isinstance(weights, dict) and all(isinstance(weights.get(k), (int, float)) for k in REQUIRED_WEIGHT_KEYS):
        w_sum = sum(float(weights[k]) for k in REQUIRED_WEIGHT_KEYS)
        if not (0.98 <= w_sum <= 1.02 or 98.0 <= w_sum <= 102.0):
            errors.append(f"critic_rubric.weights sum={w_sum:.3f} (expected ~1.0)")

    micro_critics = get_micro_critics(brain)
    for mk in REQUIRED_MICRO_CRITICS:
        mc = micro_critics.get(mk)
        if not isinstance(mc, dict):
            errors.append(f"Missing micro_critic '{mk}'")
            continue
        if not isinstance(mc.get("enabled"), bool):
            errors.append(f"micro_critic '{mk}' must define boolean 'enabled'")
        if mc.get("severity") not in VALID_CRITIC_SEVERITIES:
            errors.append(f"micro_critic '{mk}' invalid severity={mc.get('severity')}")
        w_val = mc.get("weight")
        if not isinstance(w_val, (int, float)) or float(w_val) < 0:
            errors.append(f"micro_critic '{mk}' invalid weight={w_val}")
        if not str(mc.get("rule", "")).strip():
            errors.append(f"micro_critic '{mk}' missing rule text")
        if not isinstance(mc.get("checks"), list) or not mc.get("checks"):
            errors.append(f"micro_critic '{mk}' missing rule checks")

    return errors


def get_micro_critics(brain: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return merged micro-critics map from `critic_rubric.micro_critics` or top-level `micro_critics`."""
    b = brain or DEFAULT_BRAIN
    rubric_mc = (b.get("critic_rubric") or {}).get("micro_critics")
    top_mc = b.get("micro_critics")
    merged = _deep_merge_dict(DEFAULT_MICRO_CRITICS, top_mc if isinstance(top_mc, dict) else {})
    if isinstance(rubric_mc, dict):
        merged = _deep_merge_dict(merged, rubric_mc)
    return merged


def parse_strict_bool(val: Any, default: bool = False) -> bool:
    """Parse boolean flags strictly so `'false'` or `'0'` never evaluate as True."""
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in {"true", "1", "yes", "on"}:
            return True
        if norm in {"false", "0", "no", "off"}:
            return False
    return default


def resolve_series_key(ep: dict[str, Any], brain: dict[str, Any] | None = None) -> str:
    """Resolve canonical `series_key` for an episode dictionary."""
    b = brain or load_brain()
    directives = b.get("series_directives", {})
    raw_key = str(ep.get("series_key") or "").strip()
    if raw_key in directives:
        return raw_key

    low = f"{ep.get('series', '')} {ep.get('visual_mode', '')}".lower()
    if "devotional" in low or "devi" in low:
        return "devotional_stories"
    if "history" in low or "wonder" in low:
        return "indian_history_wonders"
    if "animal" in low or "invention" in low:
        return "animals_inventions"
    if "space" in low or "cosmos" in low:
        return "space_cosmos"
    if "math" in low:
        return "magical_math"
    return "science_mysteries"


def _enabled_hooks_lines(brain: dict[str, Any], preferred: list[str]) -> list[str]:
    hooks = brain.get("hook_frameworks", {})
    ordered = list(dict.fromkeys([k for k in preferred if k in hooks] + list(hooks.keys())))
    lines: list[str] = []
    for hk in ordered:
        cfg = hooks.get(hk) or {}
        if not cfg.get("enabled", True):
            continue
        star = " (PRIMARY)" if hk in preferred else ""
        lines.append(f"- {cfg.get('label', hk)}{star}: {cfg.get('formula', '')}")
    return lines[:4]


def build_script_brain_context(ep: dict[str, Any], brain: dict[str, Any] | None = None) -> str:
    """Return concise, targeted scriptwriting guidance from `content_brain.json` for `ep`."""
    b = brain or load_brain()
    skey = resolve_series_key(ep, b)
    d = b.get("series_directives", {}).get(skey, {})
    preferred_hooks = [str(x) for x in d.get("hook_preference", [])]
    mascot_label = "ON (lower corner)" if d.get("use_mascot") else "OFF (pure storybook/scene)"

    rules_lines = []
    for rk, cfg in (b.get("retention_rules") or {}).items():
        if isinstance(cfg, dict) and cfg.get("enabled", True):
            rules_lines.append(f"- {cfg.get('label', rk)}: {cfg.get('rule', '')}")

    patterns = [str(p).strip() for p in (b.get("winning_patterns") or []) if str(p).strip()][:4]
    banned = [str(c).strip() for c in (b.get("banned_cliches") or []) if str(c).strip()]

    active_micro = [
        f"- {mc.get('label', mk)} [{mc.get('severity', 'medium')}]: {mc.get('rule', '')}"
        for mk, mc in get_micro_critics(b).items()
        if mc.get("enabled", True)
    ]

    sections = [
        f"CONTENT BRAIN DIRECTIVE ({skey} | strategy={b.get('active_strategy')}):",
        f"- Tone: {d.get('tone', 'Curiosity-driven, kid-safe')}",
        f"- Narrative Arc: {d.get('narrative_arc', '0.0s hook -> conflict -> reveal -> curiosity loop')}",
        f"- Visual Policy: {d.get('visual_mode', 'storybook_ai')} | Mascot {mascot_label}",
        "Hook Frameworks:",
        *_enabled_hooks_lines(b, preferred_hooks),
        "Retention Rules:",
        *rules_lines,
    ]
    if active_micro:
        sections.append("Active Micro-Critics:")
        sections.extend(active_micro)
    if patterns:
        sections.append("Winning Patterns:")
        sections.extend(f"- {p}" for p in patterns)
    if banned:
        sections.append("Banned Cliches (NEVER use): " + " | ".join(banned))
    return "\n".join(sections)


def build_visual_brain_context(ep: dict[str, Any], brain: dict[str, Any] | None = None) -> str:
    """Return concise, targeted visual & pacing guidance from `content_brain.json` for `ep`."""
    b = brain or load_brain()
    skey = resolve_series_key(ep, b)
    d = b.get("series_directives", {}).get(skey, {})
    use_mascot = bool(d.get("use_mascot", ep.get("use_mascot", False)))
    visual_mode = str(d.get("visual_mode") or ep.get("visual_mode") or "storybook_ai")
    cut_rule = (b.get("retention_rules") or {}).get("visual_cut_rhythm", {})
    mascot_critic = get_micro_critics(b).get("visual_mascot_framing", {})

    lines = [
        f"VISUAL BRAIN DIRECTIVE ({skey} | mode={visual_mode} | mascot={'ON' if use_mascot else 'OFF'}):",
        f"- Visual Focus: {d.get('visual_focus', '')}",
        f"- Cut Rhythm: {cut_rule.get('rule', '10-12 rapid distinct visual beats (~2.2-3.2s each) with zero repeated compositions.')}",
    ]
    if mascot_critic.get("enabled", True) and mascot_critic.get("rule"):
        lines.append(f"- Visual Micro-Critic: {mascot_critic['rule']}")
    if use_mascot:
        lines.append(
            "- Explainer Diagram Layout: Keep bold diagram shapes & numeric callouts centered inside "
            "x=120..1176, y=280..1140; reserve bottom y=1220..2304 for 1-2 word pop captions & Mascot."
        )
    else:
        lines.append(
            "- Storytelling Art Policy: Mascot is strictly OFF. Use rich, full-bleed 2D artwork/scenes "
            "with clear central action, zero embedded text, and clean dark bottom gradient for captions."
        )
    return "\n".join(lines)


_SLOW_OPENERS = (
    "hey ",
    "hello ",
    "hi ",
    "welcome",
    "today we",
    "in this video",
    "did you know guys",
    "namaskaram",
    "namaste",
    "hello pillalu",
    "hi pillalu",
    "pillalu eroju",
    "ee roju manam",
    "eroju manam",
    "ee video lo",
    "e video lo",
    "ee short lo",
    "manam ee video",
    "నమస్కారం",
    "హలో పిల్లలు",
    "హాయ్ పిల్లలు",
    "ఈ రోజు మనం",
    "ఈరోజు మనం",
    "ఈ వీడియోలో",
    "ఈ షార్ట్ లో",
    "స్వాగతం",
)


def _eval_zero_sec_hook(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
    banned: list[str],
) -> tuple[float, list[str], dict[str, Any]]:
    hook_text = str((scenes[0].get("narration") if scenes else "") or ep.get("hook") or "").strip()
    sub_hook = str((scenes[0].get("subtitle_tenglish") if scenes else "") or "").strip()
    words = _tokenize_words(hook_text)
    max_words = int(cfg.get("max_words", 18))
    hook_low = hook_text.lower()
    sub_low = sub_hook.lower()
    combined_low = f"{hook_low} {sub_low}".strip()
    cliche_hits = [p for p in banned if p.lower() in combined_low] + [
        o.strip() for o in _SLOW_OPENERS if hook_low.startswith(o) or sub_low.startswith(o)
    ]
    score = 100.0
    findings: list[str] = []
    if not words:
        return 0.0, ["Missing 0.0s hook narration"], {"hook_words": 0, "max_words": max_words}
    if len(words) > max_words:
        over = len(words) - max_words
        score -= min(35.0, over * 4.5)
        findings.append(f"Hook has {len(words)} words (target <= {max_words})")
    if cliche_hits:
        score -= 40.0
        findings.append(f"Slow/cliche opener detected: {', '.join(dict.fromkeys(cliche_hits))[:60]}")
    if not any(ch in combined_low for ch in ("?", "!", "—")) and not re.search(r"\d", combined_low):
        score -= 10.0
        findings.append("Add contrast, a number, or '?' / '!' tension in Scene 1")
    has_q = ("?" in hook_text) or ("?" in sub_hook)
    narrated = bool(scenes and scenes[0].get("speaker") == "Narrator")
    if not has_q and not narrated:
        score -= 35.0
        findings.append("Scene 1 MUST open by asking a direct curiosity question ending with '?'")
    if not findings:
        findings.append(f"Punchy 0.0s hook ({len(words)}/{max_words} words, cliche-free)")
    return max(0.0, round(score, 1)), findings, {"hook_words": len(words), "max_words": max_words, "has_question": has_q}


_DRY_DEF_RE = re.compile(r"^(?:a|an|the)\s+[a-z][a-z\s-]{2,28}\s+is\s+(?:a|an|the)\b", re.IGNORECASE)
_VISUAL_FLUFF_RE = re.compile(
    r"\b(?:purple-gold|pink-blue|golden glow|warm glow|neon lights|tiny yellow lights|pastel background|bright colors)\b",
    re.IGNORECASE,
)


def _eval_caption_pop_rhythm(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    # Targets come from SCRIPT_SPEC (single source of truth) so stale stored/cloud brain values cannot drift.
    scene_range = list(SCRIPT_SPEC["words_per_scene"])
    total_range = list(SCRIPT_SPEC["total_words"])
    min_sc = int(SCRIPT_SPEC.get("min_scenes", 7))
    tgt_lo, tgt_hi = (int(x) for x in SCRIPT_SPEC.get("target_scenes", (10, 12)))
    min_s, max_s = (int(scene_range[0]), int(scene_range[1])) if len(scenes) >= tgt_lo else (3, 16)
    min_t, max_t = int(total_range[0]), int(total_range[1])

    if ep.get("format") == "long":
        min_sc, tgt_lo, tgt_hi = 20, 20, 36
        min_s, max_s, min_t, max_t = 8, 36, 350, 800

    if scenes:
        counts = [len(_tokenize_words(str(s.get("narration", "")))) for s in scenes]
        total_words = sum(counts)
        avg_scene = round(total_words / max(1, len(counts)), 1)
    else:
        sample = f"{ep.get('hook', '')} {ep.get('takeaway', '')}".strip()
        counts = [len(_tokenize_words(sample))]
        total_words = counts[0]
        avg_scene = float(total_words)

    score = 100.0
    findings: list[str] = []
    if scenes:
        if len(scenes) < min_sc or len(scenes) > tgt_hi:
            score -= 25.0
            findings.append(f"{len(scenes)} scenes (min {min_sc}, target {tgt_lo}-{tgt_hi})")
        if total_words < min_t or total_words > max_t:
            diff = (min_t - total_words) if total_words < min_t else (total_words - max_t)
            score -= min(35.0, diff * 1.4)
            findings.append(f"Total script {total_words}w (target {min_t}-{max_t}w)")
        out_of_band = sum(1 for c in counts if c < min_s or c > max_s)
        if out_of_band:
            score -= min(28.0, out_of_band * 6.0)
            findings.append(f"{out_of_band}/{len(counts)} scenes outside {min_s}-{max_s} words")
        if len(counts) >= tgt_lo:
            if min(counts) > 5 and (max(counts) - min(counts)) < 3:
                score -= 14.0
                findings.append("Every scene has almost the same word count — add a crisp 3-5 word punch/suspense beat for story rhythm")
        elif len(counts) >= 5 and min(counts) > 7 and (max(counts) - min(counts)) < 4:
            score -= 14.0
            findings.append("Every scene has almost the same word count — add a crisp 3-5 word punch/suspense beat for story rhythm")
        if len(scenes) >= 2 and _DRY_DEF_RE.match(str(scenes[1].get("narration", "")).strip()):
            score -= 14.0
            findings.append("Scene 2 opens like a textbook definition ('A ... is a ...') — start action or mystery instead")
        vis_leaks = [
            int(s.get("id", idx))
            for idx, s in enumerate(scenes, start=1)
            if _VISUAL_FLUFF_RE.search(str(s.get("narration", "")))
        ]
        if vis_leaks:
            score -= min(20.0, len(vis_leaks) * 10.0)
            findings.append(f"Scene(s) {vis_leaks} read visual color descriptions aloud instead of telling the story")
    else:
        if total_words < 12:
            score -= 20.0
            findings.append(f"Metadata sample {total_words}w is brief; expand hook/takeaway cues")
    if not findings:
        findings.append(f"Dynamic storytelling cadence ({total_words}w across {len(scenes) or 1} scenes, range {min(counts)}-{max(counts)}w/scene)")
    return max(0.0, round(score, 1)), findings, {"total_words": total_words, "avg_scene_words": avg_scene, "scene_count": len(scenes)}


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


_TELUGU_HEAVY_JARGON_WORDS = frozenset({
    "అసాధారణమైన",
    "విద్యుదయస్కాంత",
    "కిరణజన్య",
    "పర్యవసానంగా",
    "అనూహ్యమైన",
    "విశ్లేషణాత్మక",
})


def _is_telugu_context(ep: dict[str, Any], scenes: list[dict[str, Any]], text: str) -> bool:
    """True when episode/scenes are Telugu Unicode or Tenglish mode."""
    if _has_telugu_script(text):
        return True
    if any(str(s.get("subtitle_tenglish") or "").strip() for s in scenes):
        return True
    return str(ep.get("tts_lang") or "").strip().lower().startswith("te")


def _missing_subtitle_tenglish_ids(scenes: list[dict[str, Any]]) -> list[int]:
    """Return 1-based scene ids whose Telugu Unicode narration lacks non-empty `subtitle_tenglish`."""
    missing: list[int] = []
    for idx, sc in enumerate(scenes, start=1):
        narr = str(sc.get("narration", ""))
        if _has_telugu_script(narr) and not str(sc.get("subtitle_tenglish") or "").strip():
            missing.append(int(sc.get("id", idx)))
    return missing


def _find_complex_words(text: str, *, min_chars: int = 12, telugu_mode: bool = False) -> list[str]:
    """Return unique formal textbook jargon (or >=12-letter English multi-syllable words when not in Telugu/Tenglish mode)."""
    seen: set[str] = set()
    hits: list[str] = []
    for word in _tokenize_words(text, include_digits=False):
        low = word.lower()
        if low in seen:
            continue
        is_heavy = low in _HEAVY_JARGON_WORDS or word in _TELUGU_HEAVY_JARGON_WORDS
        is_long_multi = (
            not telugu_mode
            and not _has_telugu_script(word)
            and len(low) >= min_chars
            and len(re.findall(r"[aeiouy]+", low)) >= 3
        )
        if is_heavy or is_long_multi:
            seen.add(low)
            hits.append(word)
    return hits


def _eval_age_clarity(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    text = " ".join(str(s.get("narration", "")) for s in scenes) if scenes else f"{ep.get('hook', '')} {ep.get('takeaway', '')}"
    sub_text = " ".join(str(s.get("subtitle_tenglish", "")) for s in scenes if str(s.get("subtitle_tenglish") or "").strip())
    words = _tokenize_words(text, include_digits=False)
    sub_words = _tokenize_words(sub_text, include_digits=False) if sub_text else []
    max_avg = float(cfg.get("max_avg_word_len", 5.6))
    if not words:
        return 0.0, ["No narration words to evaluate age clarity"], {"avg_word_len": 0.0}

    telugu_mode = _is_telugu_context(ep, scenes, text)
    eff_lengths = [_word_visual_len(w) for w in words]
    avg_len = round(sum(eff_lengths) / len(words), 2)
    long_threshold = 15 if telugu_mode else 12
    long_words = [w for w, ln in zip(words, eff_lengths) if ln >= long_threshold]

    score = 100.0
    findings: list[str] = []
    eff_max_avg = (max_avg + 1.1) if telugu_mode else max_avg
    if avg_len > eff_max_avg:
        score -= min(35.0, (avg_len - eff_max_avg) * 28.0)
        findings.append(f"Avg word length {avg_len} chars (target <= {round(eff_max_avg, 2)})")
    if len(long_words) > 2:
        score -= min(25.0, (len(long_words) - 2) * 7.0)
        findings.append(f"{len(long_words)} overly long words (>={long_threshold} chars): {', '.join(long_words[:3])}")

    missing_sub_ids = _missing_subtitle_tenglish_ids(scenes) if scenes else []
    if missing_sub_ids:
        score -= min(45.0, 20.0 + len(missing_sub_ids) * 6.0)
        findings.append(f"Scene(s) {missing_sub_ids} have Telugu narration without non-empty subtitle_tenglish")

    sub_avg_len = round(sum(len(w) for w in sub_words) / len(sub_words), 2) if sub_words else None
    if sub_avg_len is not None and sub_avg_len > max(max_avg + 1.4, 7.0):
        score -= min(20.0, (sub_avg_len - max(max_avg + 1.4, 7.0)) * 20.0)
        findings.append(f"subtitle_tenglish avg word length {sub_avg_len} chars is dense for kids")

    if not findings:
        sub_note = f", subtitle_tenglish avg {sub_avg_len} chars" if sub_avg_len is not None else ""
        findings.append(f"Kid-clear vocabulary for ages 4-10 (avg {avg_len} chars/word{sub_note})")
    return max(0.0, round(score, 1)), findings, {
        "avg_word_len": avg_len,
        "complex_words": len(long_words),
        "subtitle_tenglish_avg_len": sub_avg_len,
        "missing_subtitle_tenglish": missing_sub_ids,
    }


def _eval_simple_words(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    text = " ".join(str(s.get("narration", "")) for s in scenes) if scenes else f"{ep.get('hook', '')} {ep.get('takeaway', '')}"
    sub_text = " ".join(str(s.get("subtitle_tenglish", "")) for s in scenes if str(s.get("subtitle_tenglish") or "").strip())
    words = _tokenize_words(text, include_digits=False)
    if not words:
        return 0.0, ["No narration words to evaluate simple everyday vocabulary"], {"complex_words": [], "complex_count": 0}
    min_chars = int(cfg.get("min_word_chars", 12))
    telugu_mode = _is_telugu_context(ep, scenes, text)
    combined = f"{text} {sub_text}".strip()
    complex_hits = _find_complex_words(combined, min_chars=min_chars, telugu_mode=telugu_mode)
    score = 100.0
    findings: list[str] = []
    if complex_hits:
        score -= min(100.0, len(complex_hits) * 18.0)
        findings.append(
            f"Replace complex/jargon words with everyday kid-friendly words: {', '.join(complex_hits[:5])}"
        )
    else:
        findings.append("Everyday kid-friendly vocabulary clean (zero heavy textbook jargon)")
    return max(0.0, round(score, 1)), findings, {
        "complex_words": complex_hits,
        "complex_count": len(complex_hits),
        "telugu_mode": telugu_mode,
    }


def _eval_visual_mascot_framing(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    brain: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    skey = resolve_series_key(ep, brain)
    directive = (brain.get("series_directives") or {}).get(skey, {})
    expected_mascot = skey in EXPLAINER_SERIES_KEYS
    ep_mascot = parse_strict_bool(
        ep.get("use_mascot"),
        default=parse_strict_bool(directive.get("use_mascot"), expected_mascot),
    )
    dir_mascot = parse_strict_bool(directive.get("use_mascot"), expected_mascot)
    if ep.get("format") == "long":
        expected_mascot = dir_mascot = int(ep["long_series"]) >= 4
    visual_blob = " ".join(str(s.get("visual_prompt", "")) for s in scenes) if scenes else str(ep.get("visual_idea", ""))

    score = 100.0
    findings: list[str] = []
    if ep_mascot != expected_mascot or dir_mascot != expected_mascot:
        score -= 45.0
        findings.append(
            f"Mascot mismatch on {skey}: expected {'ON' if expected_mascot else 'OFF'}"
        )
    if not expected_mascot and any(tok in visual_blob.lower() for tok in ("mascot", "watermark text", "subtitles baked")):
        score -= 30.0
        findings.append("Storytelling visual mentions mascot or baked text")
    if len(visual_blob.strip()) < 15:
        score -= 25.0
        findings.append("Visual prompt lacks concrete scene composition details")
    if not findings:
        mode_lbl = "Explainer + Lady Mascot ON" if expected_mascot else "Storybook + Mascot OFF"
        findings.append(f"{mode_lbl} policy & visual framing clean")
    return max(0.0, round(score, 1)), findings, {"series_key": skey, "expected_mascot": expected_mascot}


def _eval_open_curiosity_loop(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
) -> tuple[float, list[str], dict[str, Any]]:
    last_sid = int(scenes[-1].get("id", len(scenes))) if scenes else int(SCRIPT_SPEC["scenes"])
    closing = str((scenes[-1].get("narration") if scenes else "") or ep.get("takeaway") or "").strip()
    sub_closing = str((scenes[-1].get("subtitle_tenglish") if scenes else "") or "").strip()
    low = f"{closing} {sub_closing}".lower()
    has_q = ("?" in closing) or ("?" in sub_closing)
    dead_end = any(p in low for p in ("like and subscribe", "thanks for watching", "bye bye", "subscribe cheyandi"))
    score = 100.0
    findings: list[str] = []
    if not closing:
        return 0.0, [f"Missing Scene {last_sid} closing / takeaway"], {"has_question": False}
    if not has_q and not (scenes and scenes[-1].get("speaker") == "Narrator"):
        score -= 28.0
        findings.append("Closing line lacks an open '?' curiosity question")
    if dead_end:
        score -= 30.0
        findings.append("Replace dead-end signoff with a curiosity prompt")
    if not findings:
        findings.append(f"Scene {last_sid} closes without a signoff")
    return max(0.0, round(score, 1)), findings, {"has_question": has_q}


def _eval_seo_hygiene(
    ep: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    yt_title = str(ep.get("youtube_title") or ep.get("title") or "").strip()
    tags = ep.get("youtube_tags") if isinstance(ep.get("youtube_tags"), list) else []
    max_chars = int(cfg.get("max_title_chars", 75))
    max_bytes = int(cfg.get("max_tags_bytes", 460))
    min_tags = int(cfg.get("min_tags_count", 4))
    joined_bytes = len(",".join(str(t).strip() for t in tags).encode("utf-8"))

    score = 100.0
    findings: list[str] = []
    if not yt_title:
        score -= 40.0
        findings.append("Missing youtube_title")
    else:
        if len(yt_title) > max_chars + 8:
            score -= 25.0
            findings.append(f"youtube_title {len(yt_title)}/{max_chars} chars (over limit)")
    if len(tags) < min_tags:
        score -= 22.0
        findings.append(f"Only {len(tags)} youtube_tags (need >= {min_tags})")
    if joined_bytes > max_bytes:
        score -= 25.0
        findings.append(f"youtube_tags {joined_bytes}/{max_bytes}B (over limit)")
    if not findings:
        findings.append(f"SEO clean: {len(yt_title)}/{max_chars}ch title, {len(tags)} tags ({joined_bytes}/{max_bytes}B)")
    return max(0.0, round(score, 1)), findings, {
        "title_chars": len(yt_title),
        "tags_count": len(tags),
        "tags_bytes": joined_bytes,
    }


def score_micro_critics(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]] | None = None,
    brain: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate all micro-critics against `ep` and optional 7-12 scene draft."""
    b = brain or load_brain()
    critics_cfg = get_micro_critics(b)
    banned = [str(x) for x in b.get("banned_cliches", [])]
    min_score = float((b.get("critic_rubric") or {}).get("min_score", 82))
    if ep.get("format") == "long":
        min_score = max(85.0, min_score)
    scene_list = scenes or []

    evaluators = {
        "zero_sec_hook_punch": lambda c: _eval_zero_sec_hook(ep, scene_list, c, banned),
        "caption_pop_rhythm": lambda c: _eval_caption_pop_rhythm(ep, scene_list, c),
        "age_4_10_clarity": lambda c: _eval_age_clarity(ep, scene_list, c),
        "simple_words": lambda c: _eval_simple_words(ep, scene_list, c),
        "visual_mascot_framing": lambda _c: _eval_visual_mascot_framing(ep, scene_list, b),
        "open_curiosity_loop": lambda _c: _eval_open_curiosity_loop(ep, scene_list),
        "seo_title_tag_hygiene": lambda c: _eval_seo_hygiene(ep, c),
    }

    results: dict[str, Any] = {}
    total_w = 0.0
    weighted_sum = 0.0
    enabled_count = 0
    critical_fail = False

    for cid, cfg in critics_cfg.items():
        enabled = bool(cfg.get("enabled", True))
        weight = max(0.0, float(cfg.get("weight", 0.15)))
        severity = str(cfg.get("severity", "medium"))
        label = str(cfg.get("label", cid))
        if not enabled:
            results[cid] = {
                "id": cid,
                "label": label,
                "enabled": False,
                "severity": severity,
                "weight": weight,
                "score": None,
                "status": "disabled",
                "findings": ["Disabled in Content Brain"],
                "metrics": {},
            }
            continue

        enabled_count += 1
        fn = evaluators.get(cid)
        score_val, findings, metrics = fn(cfg) if fn else (100.0, ["Custom micro-critic active"], {})
        status = "pass" if score_val >= 85 else ("warn" if score_val >= 65 else "fail")
        if severity == "critical" and score_val < 65:
            critical_fail = True
        weighted_sum += score_val * weight
        total_w += weight
        results[cid] = {
            "id": cid,
            "label": label,
            "enabled": True,
            "severity": severity,
            "weight": weight,
            "score": score_val,
            "status": status,
            "findings": findings,
            "metrics": metrics,
        }

    overall = round(weighted_sum / total_w, 1) if total_w > 0 else 100.0
    return {
        "overall_score": overall,
        "min_score": min_score,
        "passed": overall >= min_score and not critical_fail,
        "critical_fail": critical_fail,
        "enabled_count": enabled_count,
        "total_count": len(critics_cfg),
        "critics": results,
    }


def _find_banned_cliches(scenes: list[dict[str, Any]], banned: list[str]) -> list[str]:
    joined = " ".join(
        f"{s.get('narration', '')} {s.get('subtitle_tenglish', '')}" for s in scenes
    ).lower()
    return [phrase for phrase in banned if phrase and phrase.lower() in joined]


_DIMENSION_OF_CRITIC = {
    "zero_sec_hook_punch": "hook_strength",
    "seo_title_tag_hygiene": "hook_strength",
    "age_4_10_clarity": "clarity_for_ages_5_11",
    "simple_words": "clarity_for_ages_5_11",
    "visual_mascot_framing": "visual_specificity",
    "caption_pop_rhythm": "retention_pacing",
    "open_curiosity_loop": "retention_pacing",
}


def _dimension_scores(micro_report: dict[str, Any]) -> dict[str, float]:
    buckets: dict[str, list[float]] = {k: [] for k in REQUIRED_WEIGHT_KEYS}
    for cid, c in (micro_report.get("critics") or {}).items():
        dim = c.get("dimension") or _DIMENSION_OF_CRITIC.get(cid)
        if c.get("enabled") and c.get("score") is not None and dim in buckets:
            buckets[dim].append(float(c["score"]))
    return {k: round(sum(v) / len(v), 1) if v else 100.0 for k, v in buckets.items()}


def _failing_scene_ids(
    micro_report: dict[str, Any],
    scenes: list[dict[str, Any]],
    cliche_hits: list[str],
    *,
    telugu_mode: bool = False,
) -> tuple[list[int], list[str]]:
    """Map failing deterministic micro-critics onto the specific scenes that need rewriting."""
    critics = micro_report.get("critics") or {}

    def _bad(cid: str) -> bool:
        c = critics.get(cid) or {}
        return bool(c.get("enabled")) and c.get("status") in ("warn", "fail")

    tgt_lo = int(SCRIPT_SPEC.get("target_scenes", (10, 12))[0])
    lo_s, hi_s = SCRIPT_SPEC["words_per_scene"] if len(scenes) >= tgt_lo else (3, 16)
    ids: set[int] = set()
    problems: list[str] = []
    for idx, sc in enumerate(scenes, start=1):
        sid = int(sc.get("id", idx))
        narr = str(sc.get("narration", ""))
        sub_ten = str(sc.get("subtitle_tenglish", "")).strip()
        n_words = len(_tokenize_words(narr))
        low = f"{narr} {sub_ten}".lower()
        sc_telugu = telugu_mode or _has_telugu_script(narr) or bool(sub_ten)
        if _has_telugu_script(narr) and not sub_ten:
            ids.add(sid)
            problems.append(f"Scene {sid}: Telugu narration requires matching non-empty subtitle_tenglish")
        if _bad("caption_pop_rhythm"):
            if n_words < lo_s or n_words > hi_s:
                ids.add(sid)
                problems.append(f"Scene {sid}: {n_words} words (target {lo_s}-{hi_s})")
            if idx == 2 and _DRY_DEF_RE.match(narr.strip()):
                ids.add(sid)
                problems.append(f"Scene {sid}: rewrite textbook definition opener into active storytelling")
            if _VISUAL_FLUFF_RE.search(narr):
                ids.add(sid)
                problems.append(f"Scene {sid}: tell the story action instead of reading visual colors aloud")
        if _bad("simple_words") or _bad("age_4_10_clarity"):
            cx = _find_complex_words(f"{narr} {sub_ten}".strip(), telugu_mode=sc_telugu)
            if cx:
                ids.add(sid)
                problems.append(f"Scene {sid}: replace complex words {', '.join(cx[:3])}")
        if any(c.lower() in low for c in cliche_hits):
            ids.add(sid)
            problems.append(f"Scene {sid}: contains banned cliche")
    if _bad("caption_pop_rhythm") and len(scenes) >= 5:
        counts_all = [len(_tokenize_words(str(s.get("narration", "")))) for s in scenes]
        flat_rhythm = (
            (min(counts_all) > 5 and (max(counts_all) - min(counts_all)) < 3)
            if len(scenes) >= tgt_lo
            else (min(counts_all) > 7 and (max(counts_all) - min(counts_all)) < 4)
        )
        if flat_rhythm:
            mid_sid = int(scenes[2].get("id", 3))
            ids.add(mid_sid)
            problems.append(f"Scene {mid_sid}: shorten to a crisp 3-5 word tension/punch line for story rhythm")
    if _bad("zero_sec_hook_punch") and scenes:
        ids.add(int(scenes[0].get("id", 1)))
        problems.append("Scene 1: " + "; ".join((critics.get("zero_sec_hook_punch") or {}).get("findings") or ["weak 0.0s hook"]))
    if _bad("open_curiosity_loop") and scenes:
        last = int(scenes[-1].get("id", len(scenes)))
        ids.add(last)
        problems.append(f"Scene {last}: " + "; ".join((critics.get("open_curiosity_loop") or {}).get("findings") or ["needs open ? loop"]))
    return sorted(ids), problems


def critique_and_upgrade_script(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    brain: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Deterministically score the 7-12 scene script; ask the LLM ONLY for targeted rewrites when it fails.

    * Micro-critics pass and no banned cliches -> zero LLM calls (the generator already received the brain).
    * Otherwise -> ONE compact call that rewrites just the failing scenes (no second brain-context dump).
    Guarantees zero regression: malformed/unavailable LLM output, or a rewrite that scores lower, returns the
    original `scenes` untouched.
    """
    b = brain or load_brain()
    rubric = b.get("critic_rubric", {})
    min_score = float(rubric.get("min_score", 82))
    banned = [str(x) for x in b.get("banned_cliches", [])]

    draft_summary = []
    for i, s in enumerate(scenes, start=1):
        entry: dict[str, Any] = {
            "id": int(s.get("id", i)),
            "title": str(s.get("title", f"Scene {i}")),
            "narration": str(s.get("narration", "")),
            "delivery": str(s.get("delivery", "")),
            "pause_after_sec": s.get("pause_after_sec"),
            "image_query": str(s.get("image_query", "")),
            "visual_prompt": str(s.get("visual_prompt", "")),
        }
        if "subtitle_tenglish" in s or _has_telugu_script(entry["narration"]) or str(ep.get("tts_lang") or "").lower().startswith("te"):
            entry["subtitle_tenglish"] = str(s.get("subtitle_tenglish") or "").strip()
        draft_summary.append(entry)

    telugu_mode = _is_telugu_context(
        ep,
        draft_summary,
        " ".join(s["narration"] for s in draft_summary),
    )
    cliche_hits = _find_banned_cliches(draft_summary, banned)
    micro_report = score_micro_critics(ep, draft_summary, b)

    def _report(source: str, final_micro: dict[str, Any], upgraded: bool, notes: list[str], scored: bool = True) -> dict[str, Any]:
        return {
            "scored": scored,
            "source": source,
            "min_score": min_score,
            "overall_score": final_micro.get("overall_score"),
            "scores": _dimension_scores(final_micro),
            "micro_critics": final_micro,
            "cliche_hits": cliche_hits,
            "upgraded": upgraded,
            "critique_notes": notes,
        }

    if micro_report["passed"] and not cliche_hits:
        report = _report("deterministic", micro_report, False, ["Deterministic micro-critics passed; LLM critic skipped."])
        log_event("content_brain.critique", status="skipped_pass", episode_id=ep.get("episode_id"), details={"overall_score": report["overall_score"]})
        return scenes, report

    fail_ids, problems = _failing_scene_ids(micro_report, draft_summary, cliche_hits, telugu_mode=telugu_mode)
    if not fail_ids:
        # Failing critics are not scene-text problems (visual/SEO); nothing a script rewrite can fix.
        notes = [f"{c['label']}: {'; '.join(c['findings'])}" for c in micro_report["critics"].values() if c["enabled"] and c["status"] != "pass"]
        return scenes, _report("deterministic", micro_report, False, notes[:4])

    skey = resolve_series_key(ep, b)
    d = (b.get("series_directives") or {}).get(skey, {})
    mascot = "ON (diagram/explainer art)" if d.get("use_mascot") else "OFF (pure storybook art)"
    to_fix = [s for s in draft_summary if s["id"] in fail_ids]
    others = " | ".join(f"{s['id']}: {s['narration'][:70]}" for s in draft_summary if s["id"] not in fail_ids)
    lang_rule = (
        "LANGUAGE & TELUGU DAILY-LIFE TONE (MANDATORY): Write `narration` in warm, conversational spoken Telugu Unicode (`తెలుగు`, everyday AP/Telangana family & kid speech — NEVER stiff bookish Sanskritized prose) "
        "AND include matching word/beat-aligned Romanized Tenglish in `subtitle_tenglish` for every scene. Keep `visual_prompt` and `image_query` in English (Telugu/Indian cultural setting, zero text in art)."
        if telugu_mode
        else "Simple Grade-5/6 spoken words, no word of 12+ letters."
    )
    scene_schema = (
        '{"scenes": [{"id": 1, "title": "...", "narration": "తెలుగు లో...", "subtitle_tenglish": "Tenglish lo...", "delivery": "curious whisper", "image_query": "...", "visual_prompt": "..."}]}'
        if telugu_mode
        else '{"scenes": [{"id": 1, "title": "...", "narration": "...", "delivery": "curious whisper", "image_query": "...", "visual_prompt": "..."}]}'
    )
    last_sid = int(draft_summary[-1]["id"]) if draft_summary else int(SCRIPT_SPEC["scenes"])
    prompt = (
        "You are the Tiny Genius script editor. Rewrite ONLY the scenes in 'scenes_to_fix' to solve the listed problems.\n"
        f"Episode: {ep.get('title')} | Series tone: {d.get('tone', 'curiosity-driven, kid-safe')} | Mascot {mascot}\n"
        f"Pacing spec: {script_spec_line()}. {lang_rule} "
        "Keep 10-12 fast visual cuts (~2.2-3.2s per beat), non-robotic warm Telugu storytelling, never read visual colors aloud or open Scene 2 with a textbook definition. "
        "Adapt setting and metaphors organically to each topic world rather than forcing repeated stock locations. "
        "For Space/Rocket episodes, keep mid-video space beats (e.g. Scenes 3, 5, 7) `image_query` as crisp 2-4 word English NASA-footage queries (e.g. 'rocket launch liftoff', 'moon craters surface'). "
        "Include at least one short 3-5 word punch/suspense beat and optional `delivery` acting cue.\n"
        f"Scene 1 must be a punchy 0.0s sensory/number curiosity question ending in '?'; Scenes 5-8 should build an interactive curiosity climax/guess beat before the reveal; Scene {last_sid} must end with an open curiosity '?'.\n"
        "NEVER use repetitive filler exclamations like 'అరెరే', 'Arere', or 'Areare'.\n"
        f"Banned cliches (never use): {' | '.join(banned) or 'none'}\n"
        f"Problems: {json.dumps(problems, ensure_ascii=False)}\n"
        f"Unchanged scenes (for continuity only): {others}\n"
        f"scenes_to_fix: {json.dumps(to_fix, ensure_ascii=False)}\n\n"
        f"Return ONLY JSON: {scene_schema} "
        "containing exactly the ids in scenes_to_fix."
    )
    parsed, source = generate_json_best(
        prompt,
        system_prompt="You edit Telugu-first kids' educational Shorts scripts. Return only valid JSON.",
        timeout=55,
        max_tokens=1800,
        temperature=0.45,
        expect_type=(dict, list),
    )
    items = parsed.get("scenes") if isinstance(parsed, dict) else parsed
    rewrites: dict[int, dict[str, Any]] = {}
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and str(it.get("id", "")).strip().lstrip("-").isdigit():
                rewrites[int(it["id"])] = it

    if not rewrites:
        notes = ["LLM critic unavailable or invalid JSON; preserved original scenes."]
        log_event("content_brain.critique", status="skipped", episode_id=ep.get("episode_id"), details={"source": source, "problems": problems[:4]})
        return scenes, _report(source, micro_report, False, notes + problems[:3], scored=True)

    merged: list[dict[str, Any]] = []
    for orig in draft_summary:
        item = rewrites.get(orig["id"])
        if item is None:
            merged.append(orig)
            continue
        narr = str(item.get("narration") or "").strip()
        vis = str(item.get("visual_prompt") or "").strip() or orig["visual_prompt"]
        if len(_tokenize_words(narr)) < 3:
            merged.append(orig)
            continue
        rewritten: dict[str, Any] = {
            "id": orig["id"],
            "title": str(item.get("title") or orig["title"]).strip(),
            "narration": narr,
            "delivery": str(item.get("delivery") or orig.get("delivery") or "").strip(),
            "pause_after_sec": item.get("pause_after_sec") if item.get("pause_after_sec") is not None else orig.get("pause_after_sec"),
            "image_query": str(item.get("image_query") or orig["image_query"]).strip(),
            "visual_prompt": vis,
        }
        sub_ten = str(item.get("subtitle_tenglish") or orig.get("subtitle_tenglish") or "").strip()
        if sub_ten or "subtitle_tenglish" in orig:
            rewritten["subtitle_tenglish"] = sub_ten
        merged.append(rewritten)
    upgraded_ok = not _find_banned_cliches(merged, banned)
    new_micro = score_micro_critics(ep, merged, b) if upgraded_ok else micro_report
    if upgraded_ok and (new_micro["overall_score"] > micro_report["overall_score"] or (new_micro["passed"] and not micro_report["passed"])):
        final_scenes, final_micro, upgraded = merged, new_micro, True
    else:
        final_scenes, final_micro, upgraded = scenes, micro_report, False
    notes = problems[:4] if upgraded else ["Targeted rewrite did not improve the micro-critic score; kept original scenes."]
    report = _report(source, final_micro, upgraded, notes)
    log_event(
        "content_brain.critique",
        status="ok",
        episode_id=ep.get("episode_id"),
        details={
            "source": source,
            "overall_score": report["overall_score"],
            "min_score": min_score,
            "upgraded": upgraded,
            "rewritten_scene_ids": sorted(rewrites),
        },
    )
    return final_scenes, report


ANALYTICS_PATTERN_PREFIX = "[Analytics]"


def classify_hook_framework(ep: dict[str, Any], brain: dict[str, Any] | None = None) -> str:
    """Infer the best matching `hook_frameworks` key for an episode."""
    b = brain or DEFAULT_BRAIN
    hooks = b.get("hook_frameworks") or {}
    explicit = str(ep.get("hook_framework") or "").strip()
    if explicit and explicit in hooks:
        return explicit

    text = f"{ep.get('hook', '')} {ep.get('title', '')}".lower()
    if any(
        tok in text
        for tok in (
            "why doesn't", "why don't", "actually", "myth", "truth", "never ", "not ", "growl", "stand on",
            "nijama", "nijanga", "nijam", "kadu", "kaadu", "enduku kaadu", "nammatara", "నిజమా", "నిజంగా", "కాదు",
        )
    ):
        if "myth_buster" in hooks:
            return "myth_buster"
    if re.search(r"\b\d+\b", text) or any(
        tok in text
        for tok in (
            "zero", "hundred", "thousand", "million", "billion", "three hearts", "seconds", "9-times",
            "vanda", "veyyi", "laksha", "koti", "kotla", "nimishallo", "sekandlo", "వంద", "వేయి", "లక్ష", "కోటి", "కోట్ల",
        )
    ):
        if "impossible_number" in hooks:
            return "impossible_number"
    if any(
        tok in text
        for tok in (
            "won ", "without ", "yet ", "instead", "flipped", "secret ", "courage", "protected", "gave the world",
            "gelichadu", "gelichindi", "kaani", "kani", "chivariki", "dhairyam", "గెలిచాడు", "గెలిచింది", "కానీ", "చివరికి", "ధైర్యం",
        )
    ):
        if "story_reversal" in hooks:
            return "story_reversal"
    if any(
        tok in text
        for tok in (
            "what if", "why ", "how ", "do you know", "ela", "enduku", "emiti", "enti", "telusa", "eppudaina",
            "ఎలా", "ఎందుకు", "ఏమిటి", "ఏంటి", "తెలుసా", "?",
        )
    ):
        if "curiosity_gap" in hooks:
            return "curiosity_gap"

    skey = resolve_series_key(ep, b)
    pref = ((b.get("series_directives") or {}).get(skey) or {}).get("hook_preference") or []
    for hk in pref:
        if hk in hooks:
            return str(hk)
    return next(iter(hooks.keys()), "curiosity_gap")


# --- Analytics tuning hardening -------------------------------------------------------------
MIN_BUCKET_SAMPLES = 5  # episodes per hook/series bucket before it may steer the brain
OWNER_SEED_COMMENTS = 1  # the channel's own starter quiz comment when comment seeding is enabled
VELOCITY_MIN_HOURS = 12.0  # age-normalise views: views / clamp(age_h, MIN, MAX) * 24
VELOCITY_MAX_HOURS = 168.0
SHRINK_EPISODES = 3.0  # pseudo-episodes of prior for Bayesian shrinkage toward the global mean
SHRINK_VIEWS = 20.0  # pseudo-views of prior for the like-rate
EXPLORATION_EPSILON = 0.15  # chance (seeded per day+series) to lead with an under-sampled hook


def _resolve_owner_seeded(brain: dict[str, Any] | None = None) -> bool:
    """Return True when channel/brain config enables automatic starter seed comments."""
    if isinstance(brain, dict):
        for key in ("owner_seeded", "seed_meta_comments"):
            if key in brain:
                return bool(brain[key])
        tuning = brain.get("analytics_tuning")
        if isinstance(tuning, dict):
            for key in ("owner_seeded", "seed_meta_comments"):
                if key in tuning:
                    return bool(tuning[key])
    try:
        from core.config import ChannelRegistry

        cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
        return bool((cfg.extra or {}).get("seed_meta_comments", False))
    except Exception:
        return False


def _parse_row_time(raw: Any) -> dt.datetime | None:
    if not raw:
        return None
    try:
        txt = str(raw).strip().replace("Z", "+00:00")
        t = dt.datetime.fromisoformat(txt)
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def _aggregate_episode_rows(
    analytics_rows: list[dict[str, Any]],
    ep_by_id: dict[int, dict[str, Any]],
    now: dt.datetime,
    *,
    owner_seeded: bool | None = None,
) -> dict[int, dict[str, Any]]:
    """Collapse per-platform rows into one age-normalised, owner-comment-adjusted record per episode."""
    seeded = _resolve_owner_seeded() if owner_seeded is None else bool(owner_seeded)
    default_owner_comments = OWNER_SEED_COMMENTS if seeded else 0
    per_ep: dict[int, dict[str, Any]] = {}
    for row in analytics_rows or []:
        if not isinstance(row, dict) or row.get("episode_id") is None:
            continue
        try:
            eid = int(row["episode_id"])
        except (TypeError, ValueError):
            continue
        rec = per_ep.setdefault(
            eid, {"row": row, "views": 0, "vel": 0.0, "likes": 0, "comments": 0, "ret": []}
        )
        views = max(0, int(row.get("views") or 0))
        likes = max(0, int(row.get("likes") or 0))
        raw_comments = max(0, int(row.get("comments") or 0))
        raw_owner = row.get("owner_comments")
        owner_base = default_owner_comments if raw_owner is None else int(raw_owner or 0)
        owner = owner_base + int(row.get("owner_replies") or 0)
        comments = max(0, raw_comments - owner)

        t = _parse_row_time(row.get("published_at") or row.get("timestamp") or row.get("created_time"))
        if t is None:
            ep = ep_by_id.get(eid) or {}
            t = _parse_row_time(ep.get("last_uploaded_at") or ep.get("youtube_scheduled_at"))
        hours = (now - t).total_seconds() / 3600.0 if t else 72.0
        hours = min(VELOCITY_MAX_HOURS, max(VELOCITY_MIN_HOURS, hours))
        rec["views"] += views
        rec["vel"] += views / hours * 24.0
        rec["likes"] += likes
        rec["comments"] += comments
        raw_ret = row.get("avg_view_percentage")
        if raw_ret is not None and raw_ret != "":
            try:
                rec["ret"].append(float(raw_ret))
            except (TypeError, ValueError):
                pass
    return per_ep


def _score_analytics_bucket(bucket: dict[str, Any], priors: dict[str, float | None] | None = None) -> tuple[float, float, float]:
    """Shrinkage-smoothed composite for a hook/series bucket (per-episode normalised, owner comments removed)."""
    pri = priors or {}
    n = len(bucket.get("episodes") or ()) or int(bucket.get("records") or 0)
    views = int(bucket.get("views") or 0)
    likes = int(bucket.get("likes") or 0)
    ret_vals = bucket.get("_ret_vals") or []
    vel_vals = bucket.get("_vel_vals") or []
    comments = int(bucket.get("comments") or 0)

    g_ret = pri.get("ret")
    g_vel = pri.get("vel") or 0.0
    g_like = pri.get("like") or 0.0
    g_com = pri.get("comments") or 0.0

    avg_ret = round(sum(ret_vals) / len(ret_vals), 2) if ret_vals else None
    like_ratio = round(likes / views, 4) if views > 0 else 0.0
    like_s = (likes + SHRINK_VIEWS * g_like) / (views + SHRINK_VIEWS)
    vel_s = (sum(vel_vals) + SHRINK_EPISODES * g_vel) / (len(vel_vals) + SHRINK_EPISODES)
    com_s = (comments + SHRINK_EPISODES * g_com) / (n + SHRINK_EPISODES)
    if ret_vals and g_ret is not None:
        ret_s: float | None = (sum(ret_vals) + SHRINK_EPISODES * g_ret) / (len(ret_vals) + SHRINK_EPISODES)
    else:
        ret_s = avg_ret

    composite = (ret_s or 0.0) * 2.0 + like_s * 100.0 * 1.5 + math.log1p(max(0.0, vel_s)) * 12.0 + com_s * 5.0
    bucket["avg_view_percentage"] = avg_ret
    bucket["like_view_ratio"] = like_ratio
    bucket["views_per_day"] = round(sum(vel_vals) / len(vel_vals), 2) if vel_vals else 0.0
    bucket["score"] = round(composite, 2)
    bucket["insufficient_data"] = n < MIN_BUCKET_SAMPLES
    return (ret_s if ret_s is not None else -1.0, composite, like_s)


def rank_hooks_and_series(
    analytics_rows: list[dict[str, Any]],
    episodes: list[dict[str, Any]] | None = None,
    brain: dict[str, Any] | None = None,
    now: dt.datetime | None = None,
    *,
    owner_seeded: bool | None = None,
) -> dict[str, Any]:
    """Aggregate `episode_analytics` rows to rank `hook_frameworks` and `series_directives`.

    Robustness: one record per episode, views age-normalised (views/day over a capped 12h-7d window), the
    owner's own comments (starter quiz + auto-replies) removed, Bayesian shrinkage toward the channel-wide
    mean, and buckets with fewer than `MIN_BUCKET_SAMPLES` episodes flagged `insufficient_data` and ranked
    behind well-sampled ones.
    """
    b = brain or load_brain()
    hooks_cfg = b.get("hook_frameworks") or {}
    series_cfg = b.get("series_directives") or {}
    now = now or dt.datetime.now(dt.timezone.utc)

    ep_list = episodes
    if ep_list is None and EPISODES_PATH.is_file():
        try:
            ep_list = json.loads(EPISODES_PATH.read_text(encoding="utf-8")).get("episodes", [])
        except Exception:
            ep_list = []
    ep_by_id = {
        int(e["episode_id"]): e
        for e in (ep_list or [])
        if isinstance(e, dict) and e.get("episode_id") is not None
    }

    def _new_bucket(key: str, label: str) -> dict[str, Any]:
        return {
            "key": key,
            "label": label,
            "records": 0,
            "episodes": set(),
            "views": 0,
            "likes": 0,
            "comments": 0,
            "_ret_vals": [],
            "_vel_vals": [],
            "avg_view_percentage": None,
            "like_view_ratio": 0.0,
            "score": 0.0,
        }

    hook_buckets = {
        hk: _new_bucket(hk, str(cfg.get("label") or hk))
        for hk, cfg in hooks_cfg.items()
        if isinstance(cfg, dict)
    }
    series_buckets = {
        sk: _new_bucket(sk, str(cfg.get("series") or sk))
        for sk, cfg in series_cfg.items()
        if isinstance(cfg, dict)
    }

    resolved_owner_seeded = _resolve_owner_seeded(b) if owner_seeded is None else bool(owner_seeded)
    per_ep = _aggregate_episode_rows(analytics_rows, ep_by_id, now, owner_seeded=resolved_owner_seeded)
    all_ret = [sum(r["ret"]) / len(r["ret"]) for r in per_ep.values() if r["ret"]]
    all_views = sum(r["views"] for r in per_ep.values())
    priors: dict[str, float | None] = {
        "ret": (sum(all_ret) / len(all_ret)) if all_ret else None,
        "vel": (sum(r["vel"] for r in per_ep.values()) / len(per_ep)) if per_ep else 0.0,
        "like": (sum(r["likes"] for r in per_ep.values()) / all_views) if all_views else 0.0,
        "comments": (sum(r["comments"] for r in per_ep.values()) / len(per_ep)) if per_ep else 0.0,
    }

    for eid, rec in per_ep.items():
        row = rec["row"]
        ep = ep_by_id.get(eid)
        skey = str(row.get("series_key") or "").strip()
        if skey not in series_buckets:
            skey = resolve_series_key(ep or row, b)
        hkey = str(row.get("hook_framework") or (ep or {}).get("hook_framework") or "").strip()
        if hkey not in hook_buckets:
            hkey = classify_hook_framework(ep or row, b)
        ep_ret = (sum(rec["ret"]) / len(rec["ret"])) if rec["ret"] else None
        for target_map, target_key in ((hook_buckets, hkey), (series_buckets, skey)):
            bucket = target_map.get(target_key)
            if bucket is None:
                continue
            bucket["records"] += 1
            bucket["episodes"].add(eid)
            bucket["views"] += rec["views"]
            bucket["likes"] += rec["likes"]
            bucket["comments"] += rec["comments"]
            bucket["_vel_vals"].append(rec["vel"])
            if ep_ret is not None:
                bucket["_ret_vals"].append(ep_ret)

    def _finalize(buckets: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        ranked_items: list[tuple[tuple[int, int, float, float], dict[str, Any]]] = []
        for bucket in buckets.values():
            ret_sort, comp_sort, like_s = _score_analytics_bucket(bucket, priors)
            has_signal = 1 if (bucket["views"] > 0 or bucket["likes"] > 0 or bucket["comments"] > 0 or ret_sort >= 0) else 0
            clean = {
                "key": bucket["key"],
                "label": bucket["label"],
                "records": bucket["records"],
                "episode_count": len(bucket["episodes"]),
                "views": bucket["views"],
                "views_per_day": bucket["views_per_day"],
                "likes": bucket["likes"],
                "comments": bucket["comments"],
                "avg_view_percentage": bucket["avg_view_percentage"],
                "like_view_ratio": bucket["like_view_ratio"],
                "score": bucket["score"],
                "insufficient_data": bucket["insufficient_data"],
            }
            sufficient = 0 if bucket["insufficient_data"] else 1
            ranked_items.append(((sufficient, has_signal, comp_sort, like_s), clean))
        ranked_items.sort(key=lambda item: item[0], reverse=True)
        out: list[dict[str, Any]] = []
        for rank_idx, (_, item) in enumerate(ranked_items, start=1):
            item["rank"] = rank_idx
            out.append(item)
        return out

    return {
        "hook_ranking": _finalize(hook_buckets),
        "series_ranking": _finalize(series_buckets),
    }


def _has_signal(item: dict[str, Any]) -> bool:
    return item["views"] > 0 or item["likes"] > 0 or item["avg_view_percentage"] is not None


def tune_brain_from_analytics(
    analytics_rows: list[dict[str, Any]],
    episodes: list[dict[str, Any]] | None = None,
    brain: dict[str, Any] | None = None,
    insights_summary: dict[str, Any] | None = None,
    save: bool = True,
    path: Path = BRAIN_PATH,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Rank hooks & series from `episode_analytics` and promote WELL-SAMPLED winners into `winning_patterns`.

    Only buckets with >= `MIN_BUCKET_SAMPLES` episodes steer hook preference / winning patterns; under-sampled
    hook frameworks get a small seeded epsilon chance to lead a series' preference so they are tried at all.
    Strictly preserves Mascot OFF on storytelling tracks (Series 1-3) and Mascot ON on explainers (Series 4-6).
    """
    b = _merge_defaults(copy.deepcopy(brain) if brain is not None else load_brain(path))
    rankings = rank_hooks_and_series(analytics_rows, episodes=episodes, brain=b, now=now)
    hook_ranking = rankings["hook_ranking"]
    series_ranking = rankings["series_ranking"]

    def _perf(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "episode_count": item["episode_count"],
            "views": item["views"],
            "views_per_day": item["views_per_day"],
            "likes": item["likes"],
            "comments": item["comments"],
            "avg_view_percentage": item["avg_view_percentage"],
            "like_view_ratio": item["like_view_ratio"],
            "score": item["score"],
            "insufficient_data": item["insufficient_data"],
        }

    hooks_cfg = b.setdefault("hook_frameworks", {})
    for item in hook_ranking:
        hk = item["key"]
        if isinstance(hooks_cfg.get(hk), dict):
            hooks_cfg[hk]["analytics_rank"] = item["rank"]
            hooks_cfg[hk]["performance"] = _perf(item)

    directives = b.setdefault("series_directives", {})
    top_hook_keys = [item["key"] for item in hook_ranking if not item["insufficient_data"] and _has_signal(item)]
    under_hooks = [
        item["key"]
        for item in hook_ranking
        if item["insufficient_data"] and isinstance(hooks_cfg.get(item["key"]), dict) and hooks_cfg[item["key"]].get("enabled", True)
    ]
    today_tag = (now or dt.datetime.now(dt.timezone.utc)).date().isoformat()
    for item in series_ranking:
        sk = item["key"]
        d = directives.get(sk)
        if not isinstance(d, dict):
            continue
        d["analytics_rank"] = item["rank"]
        d["performance"] = _perf(item)
        existing_pref = [str(x) for x in (d.get("hook_preference") or []) if x in hooks_cfg]
        if not existing_pref:
            continue
        merged_pref = list(existing_pref)
        if top_hook_keys:
            fitting = [hk for hk in top_hook_keys if sk in (hooks_cfg.get(hk, {}).get("best_for") or [])]
            merged_pref = list(dict.fromkeys(fitting + existing_pref))
        d.pop("exploration_hook", None)
        explore_pool = [hk for hk in under_hooks if hk not in merged_pref[:1]]
        if explore_pool and random.Random(f"{today_tag}:{sk}").random() < EXPLORATION_EPSILON:
            pick = explore_pool[random.Random(f"{today_tag}:{sk}:pick").randrange(len(explore_pool))]
            merged_pref = [pick] + [h for h in merged_pref if h != pick]
            d["exploration_hook"] = pick
        d["hook_preference"] = merged_pref[:3]

    # Strictly preserve Mascot gating policy: OFF for Series 1-3, ON for Series 4-6
    for sk in STORYTELLING_SERIES_KEYS:
        if isinstance(directives.get(sk), dict):
            directives[sk]["use_mascot"] = False
    for sk in EXPLAINER_SERIES_KEYS:
        if isinstance(directives.get(sk), dict):
            directives[sk]["use_mascot"] = True
            directives[sk]["visual_mode"] = "explainer_mascot"

    # Promote top-ranked, well-sampled hooks & series into winning_patterns without duplicating old auto entries
    base_patterns = [
        str(p).strip()
        for p in (b.get("winning_patterns") or [])
        if str(p).strip() and not str(p).strip().startswith(ANALYTICS_PATTERN_PREFIX)
    ]
    promoted: list[str] = []
    for item in [h for h in hook_ranking if not h["insufficient_data"] and _has_signal(h)][:2]:
        hk = item["key"]
        formula = str((hooks_cfg.get(hk) or {}).get("formula") or "").strip()
        ret_str = f"avg_view_pct={item['avg_view_percentage']}%, " if item["avg_view_percentage"] is not None else ""
        promoted.append(
            f"{ANALYTICS_PATTERN_PREFIX} Hook '{item['label']}' ({ret_str}like_ratio={item['like_view_ratio']:.1%}, "
            f"views/day={item['views_per_day']}, n={item['episode_count']}): {formula}"
        )
    leaders = [s_ for s_ in series_ranking if not s_["insufficient_data"] and _has_signal(s_)]
    if leaders:
        top_s = leaders[0]
        ret_str = f"avg_view_pct={top_s['avg_view_percentage']}%, " if top_s["avg_view_percentage"] is not None else ""
        promoted.append(
            f"{ANALYTICS_PATTERN_PREFIX} Leading series '{top_s['key']}' ({ret_str}like_ratio={top_s['like_view_ratio']:.1%}, "
            f"views/day={top_s['views_per_day']}, n={top_s['episode_count']})."
        )

    b["winning_patterns"] = (base_patterns[:6] + promoted)[:9]
    b["analytics_tuning"] = {
        "tuned_at": get_ist_now().isoformat(timespec="seconds"),
        "min_samples": MIN_BUCKET_SAMPLES,
        "top_hooks": [h["key"] for h in hook_ranking if not h["insufficient_data"]][:3],
        "top_series": [s_["key"] for s_ in series_ranking if not s_["insufficient_data"]][:3],
        "hook_ranking": hook_ranking,
        "series_ranking": series_ranking,
    }
    if isinstance(insights_summary, dict) and insights_summary:
        b["insights_summary"] = insights_summary

    errors = validate_brain(b)
    if errors:
        raise ValueError("Brain validation failed after analytics tuning: " + "; ".join(errors))

    if save:
        b = save_brain(b, path=path)
    return {
        "brain": b,
        "hook_ranking": hook_ranking,
        "series_ranking": series_ranking,
        "promoted_patterns": promoted,
    }


def _build_draft_scenes_for_test(ep: dict[str, Any]) -> list[dict[str, Any]]:
    """Create a non-mutating 10-scene draft from episode metadata for `--test-ep`."""
    title = str(ep.get("title") or "Amazing Discovery!")
    hook = str(ep.get("hook") or f"Wait! What makes {title} so surprising?")
    takeaway = str(ep.get("takeaway") or "Curiosity unlocks big discoveries every day!")
    visual = str(ep.get("visual_idea") or title)
    topic_words = [w for w in _tokenize_words(f"{title} {visual}") if len(w) > 2]
    ascii_topic_words = [w for w in topic_words if not _has_telugu_script(w)]
    base_q = " ".join((ascii_topic_words or topic_words)[:3]) or "telugu kids learning discovery"
    is_te = _has_telugu_script(f"{title} {hook} {takeaway}") or str(ep.get("tts_lang") or "").lower().startswith("te")
    if _has_telugu_script(hook):
        return [
            {"id": 1, "title": "Hook", "narration": hook, "subtitle_tenglish": title, "image_query": base_q, "visual_prompt": visual},
            {
                "id": 2,
                "title": "Daily Spark",
                "narration": "ఆ రోజు ఇంట్లో అందరూ ఒక్కసారిగా ఆగిపోయారు!",
                "subtitle_tenglish": "Aa roju intlo andaru okkasariga agipoyaru!",
                "image_query": base_q,
                "visual_prompt": f"Wide lively Telugu family scene for {visual}",
            },
            {
                "id": 3,
                "title": "Setup",
                "narration": "అమ్మమ్మ చెప్పిన ఈ చిన్న కథలో పెద్ద రహస్యం దాగి ఉంది.",
                "subtitle_tenglish": "Ammamma cheppina ee chinna katha lo pedda rahasyam undi.",
                "image_query": base_q,
                "visual_prompt": f"Warm storybook view of {visual}",
            },
            {
                "id": 4,
                "title": "Curiosity Beat",
                "narration": "అంత చిన్న వస్తువు ఇంత పెద్ద పని ఎలా చేస్తుందో ఎవరికీ అర్థం కాలేదు.",
                "subtitle_tenglish": "Antha chinna vasthuvu intha pedda pani ela chestundo ardham kaledu.",
                "image_query": base_q,
                "visual_prompt": f"Curious child zooming in on {visual}",
            },
            {
                "id": 5,
                "title": "Challenge",
                "narration": "మొదట్లో ఇది ఎవరికీ సాధ్యం కాదని అందరూ అనుకున్నారు.",
                "subtitle_tenglish": "Modatlo idi evariki sadhyam kadani andaru anukunnaru.",
                "image_query": base_q,
                "visual_prompt": f"Close-up dramatic moment of {visual}",
            },
            {
                "id": 6,
                "title": "Clue",
                "narration": "కానీ ఒక చిన్న సూచన నిజాన్ని బయటపెట్టింది!",
                "subtitle_tenglish": "Kani oka chinna soochana nijanni bayatapettindi!",
                "image_query": base_q,
                "visual_prompt": f"Glowing key detail inside {visual}",
            },
            {
                "id": 7,
                "title": "Turning Point",
                "narration": "అప్పుడే ఒక చిన్న ఆలోచన అంతా మార్చేసింది!",
                "subtitle_tenglish": "Appude oka chinna alochana anta marchesindi!",
                "image_query": base_q,
                "visual_prompt": f"Dynamic action beat transforming {visual}",
            },
            {
                "id": 8,
                "title": "Big Reveal",
                "narration": takeaway if _has_telugu_script(takeaway) else "నిజం తెలిశాక అందరూ ఆశ్చర్యపోయారు!",
                "subtitle_tenglish": takeaway if not _has_telugu_script(takeaway) else title,
                "image_query": base_q,
                "visual_prompt": f"Bright joyful climax illustrating {takeaway}",
            },
            {
                "id": 9,
                "title": "Takeaway",
                "narration": "అందుకే మన తెలుగు పిల్లలందరికీ ఈ కథ ఎంతో స్ఫూర్తి ఇస్తుంది!",
                "subtitle_tenglish": "Anduke mana Telugu pillalandariki ee katha entho spoorthi istundi!",
                "image_query": base_q,
                "visual_prompt": f"Warm celebration scene of {visual}",
            },
            {
                "id": 10,
                "title": "Curiosity Loop",
                "narration": "మీరు అయితే ముందుగా ఏం చేస్తారు? కామెంట్ లో చెప్పండి!",
                "subtitle_tenglish": "Meeru ayithe munduga em chestaru? Comment lo cheppandi!",
                "image_query": base_q,
                "visual_prompt": f"Inspiring sunset wonder scene of {visual}",
            },
        ]
    draft = [
        {"id": 1, "title": "Hook", "narration": hook, "image_query": base_q, "visual_prompt": visual},
        {
            "id": 2,
            "title": "Daily Spark",
            "narration": f"One ordinary afternoon made everyone pause around {title}.",
            "image_query": base_q,
            "visual_prompt": f"Wide lively opening moment for {visual}",
        },
        {
            "id": 3,
            "title": "Setup",
            "narration": f"Long ago, everyone wondered what made {title} so unforgettable.",
            "image_query": base_q,
            "visual_prompt": f"Wide storybook view of {visual}",
        },
        {
            "id": 4,
            "title": "Curiosity Beat",
            "narration": "Nobody could guess how something so small worked so fast.",
            "image_query": base_q,
            "visual_prompt": f"Curious child examining {visual}",
        },
        {
            "id": 5,
            "title": "Challenge",
            "narration": "At first, the challenge seemed impossible for anyone to solve.",
            "image_query": base_q,
            "visual_prompt": f"Close-up dramatic moment of {visual}",
        },
        {
            "id": 6,
            "title": "Clue",
            "narration": "Then a tiny glowing clue pointed toward the real secret.",
            "image_query": base_q,
            "visual_prompt": f"Glowing key detail inside {visual}",
        },
        {
            "id": 7,
            "title": "Turning Point",
            "narration": "In one split second, that clever idea flipped everything!",
            "image_query": base_q,
            "visual_prompt": f"Dynamic action beat transforming {visual}",
        },
        {
            "id": 8,
            "title": "Big Reveal",
            "narration": takeaway,
            "image_query": base_q,
            "visual_prompt": f"Bright joyful climax illustrating {takeaway}",
        },
        {
            "id": 9,
            "title": "Takeaway",
            "narration": f"That is why {title} still inspires curious kids today!",
            "image_query": base_q,
            "visual_prompt": f"Warm celebration scene of {visual}",
        },
        {
            "id": 10,
            "title": "Curiosity Loop",
            "narration": "What would you try first? Tell us in the comments!",
            "image_query": base_q,
            "visual_prompt": f"Inspiring sunset wonder scene of {visual}",
        },
    ]
    if is_te:
        for sc in draft:
            sc["subtitle_tenglish"] = sc["narration"]
    return draft


def _load_env_safe() -> None:
    try:
        from tinygenius.daily_runner import load_env

        load_env()
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius AI Content Brain CLI")
    parser.add_argument("--check", action="store_true", help="Validate data/content_brain.json schema & mascot rules")
    parser.add_argument("--test-ep", type=int, default=0, help="Non-mutating live score test on an episode_id (e.g. 62)")
    parser.add_argument("--score-ep", type=int, default=0, help="Run fast deterministic micro-critic audit on an episode_id")
    parser.add_argument("--tune-from-insights", action="store_true", help="Rank hooks & series from data/insights_history.json into winning_patterns")
    args = parser.parse_args()

    _load_env_safe()

    if not args.check and not args.test_ep and not args.score_ep:
        args.check = True

    brain = load_brain()

    if args.check:
        errors = validate_brain(brain)
        if errors:
            print("[FAIL] Content Brain validation failed:")
            for err in errors:
                print(f"  - {err}")
            sys.exit(1)
        directives = brain["series_directives"]
        micro = get_micro_critics(brain)
        active_micro = sum(1 for mc in micro.values() if mc.get("enabled", True))
        story_m = [k for k in STORYTELLING_SERIES_KEYS if not directives[k]["use_mascot"]]
        exp_m = [k for k in EXPLAINER_SERIES_KEYS if directives[k]["use_mascot"]]
        print(
            f"[PASS] Content Brain v{brain['version']} ({brain['active_strategy']}): "
            f"{len(directives)} series directives | Mascot OFF={len(story_m)}/3 storytelling, "
            f"ON={len(exp_m)}/3 explainers | {active_micro}/{len(micro)} micro-critics active | "
            f"rubric min_score={brain['critic_rubric']['min_score']}"
        )

    if args.tune_from_insights:
        insights_path = ROOT_DIR / "data" / "insights_history.json"
        if not insights_path.is_file():
            print(f"[FAIL] Missing {insights_path}")
            sys.exit(1)
        ins = json.loads(insights_path.read_text(encoding="utf-8"))
        rows: list[dict[str, Any]] = []
        for v in (ins.get("youtube") or {}).get("videos") or []:
            if v.get("episode_id") is not None:
                rows.append({**v, "platform": "youtube"})
        for m in (ins.get("instagram") or {}).get("media") or []:
            if m.get("episode_id") is not None:
                rows.append({
                    "episode_id": m["episode_id"],
                    "platform": "instagram",
                    "views": max(int(m.get("reach") or 0), int(m.get("plays") or 0)),
                    "likes": int(m.get("likes") or 0),
                    "comments": int(m.get("comments") or 0),
                    "avg_view_percentage": m.get("avg_view_percentage"),
                })
        for fv in (ins.get("facebook") or {}).get("videos") or []:
            if fv.get("episode_id") is not None:
                rows.append({**fv, "platform": "facebook"})
        tuned = tune_brain_from_analytics(rows, save=True)
        print(json.dumps({
            "top_hooks": [h["key"] for h in tuned["hook_ranking"][:3]],
            "top_series": [s["key"] for s in tuned["series_ranking"][:3]],
            "promoted_patterns": tuned["promoted_patterns"],
        }, indent=2, ensure_ascii=False))

    if args.score_ep:
        if not EPISODES_PATH.is_file():
            print(f"[FAIL] Missing {EPISODES_PATH}")
            sys.exit(1)
        eps = json.loads(EPISODES_PATH.read_text(encoding="utf-8")).get("episodes", [])
        ep = next((e for e in eps if int(e.get("episode_id", 0)) == args.score_ep), None)
        if not ep:
            print(f"[FAIL] Episode {args.score_ep} not found in {EPISODES_PATH}")
            sys.exit(1)
        draft = _build_draft_scenes_for_test(ep)
        micro_rep = score_micro_critics(ep, draft, brain)
        print(json.dumps(micro_rep, indent=2, ensure_ascii=False))

    if args.test_ep:
        if not EPISODES_PATH.is_file():
            print(f"[FAIL] Missing {EPISODES_PATH}")
            sys.exit(1)
        eps = json.loads(EPISODES_PATH.read_text(encoding="utf-8")).get("episodes", [])
        ep = next((e for e in eps if int(e.get("episode_id", 0)) == args.test_ep), None)
        if not ep:
            print(f"[FAIL] Episode {args.test_ep} not found in {EPISODES_PATH}")
            sys.exit(1)
        skey = resolve_series_key(ep, brain)
        draft = _build_draft_scenes_for_test(ep)
        print(f"\n=== Content Brain Live Test (Non-Mutating) | Ep {args.test_ep} [{skey}] ===")
        print(f"Title: {ep.get('title')}")
        print(f"Mascot Policy: {'ON' if brain['series_directives'][skey]['use_mascot'] else 'OFF'}")
        upgraded_scenes, report = critique_and_upgrade_script(ep, draft, brain=brain)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"Before Scene 1 Hook: {draft[0]['narration']}")
        print(f"After  Scene 1 Hook: {upgraded_scenes[0]['narration']}")
        print(f"Before Scene 1 Visual: {draft[0]['visual_prompt']}")
        print(f"After  Scene 1 Visual: {upgraded_scenes[0]['visual_prompt']}")


if __name__ == "__main__":
    main()
