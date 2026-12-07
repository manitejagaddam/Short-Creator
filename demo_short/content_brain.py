"""AI Content Brain: creator intelligence store, prompt context builder, and single-pass critic.

Backed by `data/content_brain.json` and powered by `demo_short.llm_router.generate_text_best`
(`openai/gpt-oss-120b` on Groq primary with Gemini fallback).
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from demo_short.llm_router import extract_json_payload, generate_text_best  # noqa: E402
from demo_short.pipeline_logger import get_ist_now, log_event  # noqa: E402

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
            "label": "0.0s Hook Rule",
            "rule": "Start speaking immediately at 0.0s with action, tension, or surprise. Zero greetings, zero channel intros, zero throat-clearing.",
            "max_hook_words": 18,
            "enabled": True,
        },
        "caption_pacing": {
            "label": "1-2 Word Pop Caption Pacing",
            "rule": "Write crisp, rhythmic spoken sentences (10-15 words per scene, 80-100 words total) so Whisper aligns clean 1-2 word pop captions.",
            "target_words_per_caption": "1-2",
            "target_scene_words": [10, 15],
            "target_total_words": [80, 100],
            "enabled": True,
        },
        "visual_cut_rhythm": {
            "label": "Visual Cut Rhythm",
            "rule": "Build 7 distinct visual beats (~4.5-6.5s each) that escalate scale and detail across scenes with zero repeated compositions.",
            "scene_count": 7,
            "beat_seconds_range": [4.5, 6.5],
            "enabled": True,
        },
        "open_curiosity_loop": {
            "label": "Open Curiosity Loop Ending",
            "rule": "Close Scene 7 with a memorable takeaway plus an open curiosity question that sparks discussion and rewatches.",
            "enabled": True,
        },
    },
    "series_directives": {
        "devotional_stories": {
            "series": "Series 1: Sacred Devi Maa & Indian God Stories",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Warm, reverent, wondrous, family-safe Indian devotional storytelling filled with courage and kindness.",
            "hook_preference": ["story_reversal", "curiosity_gap"],
            "visual_focus": "Full-bleed 2D Indian storybook art with warm golden-hour lighting, sacred symbols, expressive emotion, and NO mascot or embedded text.",
            "narrative_arc": "0.0s vivid moment -> challenge or wonder -> divine wisdom/courage -> heartwarming moral -> gentle reflection question",
        },
        "indian_history_wonders": {
            "series": "Series 2: Indian History, Legends & World Wonders",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Cinematic, proud, awe-inspiring historical storytelling tailored for curious ages 5-11.",
            "hook_preference": ["impossible_number", "story_reversal"],
            "visual_focus": "Rich 2D storybook scenes of ancient architecture, carved stone details, explorers, and dramatic scale with NO mascot or embedded text.",
            "narrative_arc": "0.0s astonishing feat -> historical puzzle -> ingenious craft/bravery -> enduring legacy -> wonder question",
        },
        "animals_inventions": {
            "series": "Series 3: Amazing Animals & Cool Inventions",
            "visual_mode": "hybrid_story_explainer",
            "use_mascot": False,
            "tone": "Playful, energetic, wow-factor discovery connecting wildlife superpowers and ingenious inventions.",
            "hook_preference": ["myth_buster", "impossible_number"],
            "visual_focus": "Dynamic 2D wildlife or inventor scenes showing clear action, close-up adaptations, or accidental eureka moments with NO mascot or text.",
            "narrative_arc": "0.0s surprising superpower -> everyday obstacle -> clever twist or mechanism -> real-world impact -> curiosity prompt",
        },
        "science_mysteries": {
            "series": "Series 4: Science & Everyday Mysteries",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Curious, ultra-clear, hands-on STEM storytelling making invisible physics & biology effortless for kids.",
            "hook_preference": ["myth_buster", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG cross-section diagrams (arrows, thermal/pressure cues, bold callouts inside x=120..1176, y=280..1140) with Mascot ON.",
            "narrative_arc": "0.0s everyday paradox -> intuitive wrong guess -> zoomed-in diagram mechanism -> aha reveal -> look-around challenge",
        },
        "space_cosmos": {
            "series": "Series 5: Space & Cosmic Adventures",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Awe-struck, crystal-clear cosmic exploration turning massive astronomical scales into kid-friendly comparisons.",
            "hook_preference": ["impossible_number", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG orbital diagrams, planet cutaways, and scale comparisons inside x=120..1176, y=280..1140 with Mascot ON.",
            "narrative_arc": "0.0s cosmic contrast -> zoom into space -> physical law in action -> kid-scale comparison -> stargazing question",
        },
        "magical_math": {
            "series": "Series 6: Magical Mathematics & Brain Tricks",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Clever, playful, empowering—turning numbers and geometry into instant superpowers kids can test immediately.",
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
    ],
    "winning_patterns": [
        "Put a concrete visual object, action, or surprising number in the very first 5 words.",
        "Use kid-relatable scale anchors (school bus, pizza slice, cricket field, teaspoon, mountain) to explain big numbers.",
        "Vary camera framing across the 7 scenes: wide wonder -> close-up detail -> mechanism/action -> big reveal -> warm payoff.",
        "Keep devotional and Indian history frames respectful, luminous, and strictly free of mascot overlays.",
        "In Science, Space, and Math explainers, tie every key spoken fact to a large animated diagram callout.",
    ],
    "critic_rubric": {
        "min_score": 82,
        "weights": {
            "hook_strength": 0.30,
            "clarity_for_ages_5_11": 0.25,
            "visual_specificity": 0.25,
            "retention_pacing": 0.20,
        },
    },
}


def _merge_defaults(raw: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge `raw` onto `DEFAULT_BRAIN` without discarding extra UI metadata."""
    merged = copy.deepcopy(DEFAULT_BRAIN)
    if not isinstance(raw, dict):
        return merged
    for key, val in raw.items():
        if key in ("hook_frameworks", "retention_rules", "series_directives", "critic_rubric") and isinstance(val, dict):
            base_sub = merged.get(key, {})
            if isinstance(base_sub, dict):
                for sub_k, sub_v in val.items():
                    if isinstance(sub_v, dict) and isinstance(base_sub.get(sub_k), dict):
                        base_sub[sub_k] = {**base_sub[sub_k], **sub_v}
                    else:
                        base_sub[sub_k] = sub_v
                merged[key] = base_sub
            else:
                merged[key] = val
        else:
            merged[key] = val
    return merged


def load_brain(path: Path = BRAIN_PATH) -> dict[str, Any]:
    """Load `data/content_brain.json` with safe schema defaults if absent or partial."""
    if not path.is_file():
        return copy.deepcopy(DEFAULT_BRAIN)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return copy.deepcopy(DEFAULT_BRAIN)
    return _merge_defaults(raw)


def save_brain(data: dict[str, Any], path: Path = BRAIN_PATH) -> dict[str, Any]:
    """Validate/normalize and persist `content_brain.json` atomically."""
    normalized = _merge_defaults(data)
    normalized["updated_at"] = get_ist_now().isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)
    try:
        from uploaders.supabase_store import can_write, upsert_content_brain

        if can_write():
            upsert_content_brain(normalized)
    except Exception:
        pass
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

    return errors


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

    lines = [
        f"VISUAL BRAIN DIRECTIVE ({skey} | mode={visual_mode} | mascot={'ON' if use_mascot else 'OFF'}):",
        f"- Visual Focus: {d.get('visual_focus', '')}",
        f"- Cut Rhythm: {cut_rule.get('rule', '7 distinct visual beats with zero repeated compositions.')}",
    ]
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


def _compute_weighted_score(scores: dict[str, Any], weights: dict[str, Any]) -> float:
    total_w = 0.0
    weighted = 0.0
    for k in REQUIRED_WEIGHT_KEYS:
        val = max(0.0, min(100.0, float(scores.get(k, 0.0))))
        w = max(0.0, float(weights.get(k, 0.25)))
        weighted += val * w
        total_w += w
    if total_w <= 0:
        return 0.0
    return round(weighted / total_w, 1)


def _find_banned_cliches(scenes: list[dict[str, Any]], banned: list[str]) -> list[str]:
    joined = " ".join(str(s.get("narration", "")) for s in scenes).lower()
    return [phrase for phrase in banned if phrase and phrase.lower() in joined]


def _validate_upgraded_scenes(
    candidate: Any,
    originals: list[dict[str, Any]],
    banned: list[str],
) -> list[dict[str, Any]] | None:
    if not isinstance(candidate, list) or len(candidate) != len(originals):
        return None
    cleaned: list[dict[str, Any]] = []
    for idx, (orig, item) in enumerate(zip(originals, candidate), start=1):
        if not isinstance(item, dict):
            return None
        narr = str(item.get("narration") or "").strip()
        vis = str(item.get("visual_prompt") or "").strip()
        if len(narr.split()) < 4 or len(vis) < 8:
            return None
        cleaned.append(
            {
                "id": int(orig.get("id", idx)),
                "title": str(item.get("title") or orig.get("title") or f"Scene {idx}").strip(),
                "narration": narr,
                "image_query": str(item.get("image_query") or orig.get("image_query") or "").strip(),
                "visual_prompt": vis,
            }
        )
    if _find_banned_cliches(cleaned, banned):
        return None
    return cleaned


def critique_and_upgrade_script(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    brain: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Score 7-scene script (0-100) and sharpen weak hooks/visuals in ONE structured pass if < threshold.

    Guarantees zero regression: if the LLM is unavailable or returns malformed data, returns the
    original `scenes` untouched along with a structured status report.
    """
    b = brain or load_brain()
    rubric = b.get("critic_rubric", {})
    min_score = float(rubric.get("min_score", 82))
    weights = rubric.get("weights", DEFAULT_BRAIN["critic_rubric"]["weights"])
    banned = [str(x) for x in b.get("banned_cliches", [])]

    draft_summary = [
        {
            "id": int(s.get("id", i)),
            "title": str(s.get("title", f"Scene {i}")),
            "narration": str(s.get("narration", "")),
            "image_query": str(s.get("image_query", "")),
            "visual_prompt": str(s.get("visual_prompt", "")),
        }
        for i, s in enumerate(scenes, start=1)
    ]

    cliche_hits = _find_banned_cliches(draft_summary, banned)
    script_ctx = build_script_brain_context(ep, b)
    visual_ctx = build_visual_brain_context(ep, b)

    prompt = (
        "You are the Tiny Genius AI Content Brain Critic.\n"
        f"Episode Title: {ep.get('title')}\n"
        f"Target Ages: 5-11 | Format: 38s vertical 9:16 Short (80-100 words total across 7 scenes).\n\n"
        f"{script_ctx}\n\n{visual_ctx}\n\n"
        f"Rubric Threshold: {min_score}/100.\n"
        f"Detected Banned Cliches in Draft: {cliche_hits or 'None'}\n\n"
        f"Draft 7 Scenes JSON:\n{json.dumps(draft_summary, ensure_ascii=False)}\n\n"
        "TASK (ONE STRUCTURED PASS):\n"
        "1. Score the draft 0-100 on each criterion:\n"
        "   - hook_strength (0.0s hook impact, zero slow intro, curiosity pull)\n"
        "   - clarity_for_ages_5_11 (simple vivid words, clear story/explanation)\n"
        "   - visual_specificity (concrete props/diagrams/actions, no cluttered text, matches series mascot rule)\n"
        "   - retention_pacing (10-15 punchy words/scene for 1-2 word pop captions, open curiosity loop in Scene 7)\n"
        f"2. If ANY score is weak, weighted overall < {min_score}, or a banned cliche is present, "
        "return `upgraded_scenes` with all 7 scenes sharpened (especially Scene 1 hook, concrete `visual_prompt`s, and Scene 7 curiosity loop). "
        f"If the draft already scores >= {min_score} with zero cliche issues, set `upgraded_scenes` to null.\n\n"
        "Return ONLY a valid JSON object:\n"
        "{\n"
        '  "scores": {"hook_strength": 0, "clarity_for_ages_5_11": 0, "visual_specificity": 0, "retention_pacing": 0},\n'
        '  "critique_notes": ["short specific note 1", "short specific note 2"],\n'
        '  "upgraded_scenes": null | [{"id": 1, "title": "...", "narration": "...", "image_query": "...", "visual_prompt": "..."}]\n'
        "}"
    )

    raw_txt, source = generate_text_best(prompt, timeout=55, max_tokens=3200, temperature=0.45)
    parsed = extract_json_payload(raw_txt)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("scores"), dict):
        report = {
            "scored": False,
            "source": source,
            "min_score": min_score,
            "overall_score": None,
            "scores": {},
            "cliche_hits": cliche_hits,
            "upgraded": False,
            "critique_notes": ["LLM critic unavailable or invalid JSON; preserved original scenes."],
        }
        log_event("content_brain.critique", status="skipped", episode_id=ep.get("episode_id"), details=report)
        return scenes, report

    raw_scores = parsed["scores"]
    scores = {k: round(max(0.0, min(100.0, float(raw_scores.get(k, 0.0)))), 1) for k in REQUIRED_WEIGHT_KEYS}
    overall = _compute_weighted_score(scores, weights)
    notes = [str(n).strip() for n in (parsed.get("critique_notes") or []) if str(n).strip()][:4]

    needs_upgrade = overall < min_score or bool(cliche_hits)
    upgraded_scenes: list[dict[str, Any]] | None = None
    if needs_upgrade and parsed.get("upgraded_scenes") is not None:
        upgraded_scenes = _validate_upgraded_scenes(parsed.get("upgraded_scenes"), draft_summary, banned)

    final_scenes = upgraded_scenes if upgraded_scenes is not None else scenes
    report = {
        "scored": True,
        "source": source,
        "min_score": min_score,
        "overall_score": overall,
        "scores": scores,
        "cliche_hits": cliche_hits,
        "upgraded": upgraded_scenes is not None,
        "critique_notes": notes,
    }
    log_event(
        "content_brain.critique",
        status="ok",
        episode_id=ep.get("episode_id"),
        details={
            "source": source,
            "overall_score": overall,
            "min_score": min_score,
            "upgraded": report["upgraded"],
            "scores": scores,
        },
    )
    return final_scenes, report


def _build_draft_scenes_for_test(ep: dict[str, Any]) -> list[dict[str, Any]]:
    """Create a non-mutating 7-scene draft from episode metadata for `--test-ep`."""
    title = str(ep.get("title") or "Amazing Discovery!")
    hook = str(ep.get("hook") or f"Wait! What makes {title} so surprising?")
    takeaway = str(ep.get("takeaway") or "Curiosity unlocks big discoveries every day!")
    visual = str(ep.get("visual_idea") or title)
    topic_words = [w for w in re.findall(r"[A-Za-z0-9]+", f"{title} {visual}") if len(w) > 2]
    base_q = " ".join(topic_words[:3]) or "kids learning discovery"
    return [
        {"id": 1, "title": "Hook", "narration": hook, "image_query": base_q, "visual_prompt": visual},
        {
            "id": 2,
            "title": "Setup",
            "narration": f"Long ago, everyone wondered what made {title} so unforgettable.",
            "image_query": base_q,
            "visual_prompt": f"Wide storybook view of {visual}",
        },
        {
            "id": 3,
            "title": "Challenge",
            "narration": f"At first, the challenge seemed impossible for anyone to solve.",
            "image_query": base_q,
            "visual_prompt": f"Close-up dramatic moment of {visual}",
        },
        {
            "id": 4,
            "title": "Turning Point",
            "narration": "Then a clever clue changed everything in an instant.",
            "image_query": base_q,
            "visual_prompt": f"Glowing key detail inside {visual}",
        },
        {
            "id": 5,
            "title": "Big Reveal",
            "narration": takeaway,
            "image_query": base_q,
            "visual_prompt": f"Bright joyful climax illustrating {takeaway}",
        },
        {
            "id": 6,
            "title": "Takeaway",
            "narration": f"That is why {title} still inspires curious kids today!",
            "image_query": base_q,
            "visual_prompt": f"Warm celebration scene of {visual}",
        },
        {
            "id": 7,
            "title": "Curiosity Loop",
            "narration": "What would you try first? Tell a friend and follow for more!",
            "image_query": base_q,
            "visual_prompt": f"Inspiring sunset wonder scene of {visual}",
        },
    ]


def _load_env_safe() -> None:
    try:
        from daily_runner import load_env

        load_env()
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius AI Content Brain CLI")
    parser.add_argument("--check", action="store_true", help="Validate data/content_brain.json schema & mascot rules")
    parser.add_argument("--test-ep", type=int, default=0, help="Non-mutating live score test on an episode_id (e.g. 62)")
    args = parser.parse_args()

    _load_env_safe()

    if not args.check and not args.test_ep:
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
        story_m = [k for k in STORYTELLING_SERIES_KEYS if not directives[k]["use_mascot"]]
        exp_m = [k for k in EXPLAINER_SERIES_KEYS if directives[k]["use_mascot"]]
        print(
            f"[PASS] Content Brain v{brain['version']} ({brain['active_strategy']}): "
            f"{len(directives)} series directives | Mascot OFF={len(story_m)}/3 storytelling, "
            f"ON={len(exp_m)}/3 explainers | rubric min_score={brain['critic_rubric']['min_score']}"
        )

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
