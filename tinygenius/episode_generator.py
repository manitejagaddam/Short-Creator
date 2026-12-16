"""Reusable end-to-end episode generator for high-retention 9:16 Kids Shorts & Reels.

Visual & Script Pipeline (ZERO static scene templates or fallback gradients):
  1. LLM script & scene visual prompts (`Groq openai/gpt-oss-120b` -> `Gemini`, JSON mode with fallback) +
     deterministic Content Brain critic (LLM only rewrites failing scenes)
  2. Real per-scene images (generated concurrently, cached by prompt hash, resumable):
     Cloudflare Workers AI FLUX -> Gemini Image API -> NASA/Pexels
  3. Voice: Edge-TTS (exact WordBoundary timings) with Whisper fallback on the DRY speech track
  4. Smooth-ducked synthesised BGM + SFX placed on the real scene timeline, two-pass loudnorm to -14 LUFS
  5. Postpones cleanly (`EpisodePostponeError`) if LLM or image generation fails rather than posting unfinished shorts.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.media_qa import ease_in_out
from core.shared.whisper_align import build_srt_chunks
from tinygenius.content_brain import (
    EXPLAINER_SERIES_KEYS,
    SCRIPT_SPEC,
    build_script_brain_context,
    build_visual_brain_context,
    classify_hook_framework,
    critique_and_upgrade_script,
    parse_strict_bool,
    resolve_series_key,
    score_micro_critics,
    script_spec_line,
)
from tinygenius.generate_audio import (
    SAMPLE_RATE,
    add_scene_sfx,
    add_stereo,
    build_background_music,
    decode_to_mono_f32,
    select_bgm_preset,
    trim_silence,
    write_wav_stereo,
)
from tinygenius.llm_router import generate_json_best
from tinygenius.output_paths import episode_media_rel
from tinygenius.pipeline_logger import get_logger, log_event, stage_timer
from tinygenius.render_video import (
    CHEAT_SHEET_SAFE_BOX,
    FPS,
    GUESS_PROMPT_SAFE_BOX,
    OUT_H,
    OUT_W,
    TRANSITION_SEC,
    SparkleField,
    apply_opening_hook_burst,
    draw_living_motion_overlays,
    load_mascot,
    load_watermark,
    overlay_mascot,
    overlay_rgba_card,
    overlay_subtitle,
    overlay_watermark,
    render_cheat_sheet_card_rgba,
    render_guess_prompt_rgba,
    render_subtitle_cards_batch,
    render_subtitle_rgba,
    sample_ken_burns,
)
from tinygenius.tts_providers import (
    GEMINI_TELUGU_ROLE_POOL,
    GEMINI_TELUGU_VOICE_CATALOG,
    REGIONAL_INDIAN_EDGE_VOICES,
    EdgeTTSProvider,
    get_tts_provider,
    is_edge_tts_voice_name,
    is_gemini_voice_name,
    normalize_edge_lang,
    resolve_edge_tts_voice,
)
from tinygenius.visual_fetcher import (
    fetch_nasa_video_broll,
    fetch_scene_media,
    fetch_third_party_visual,
    generate_cloudflare_scene_image,
    generate_gemini_scene_image,
    has_scene_visual_detail,
    is_nasa_space_episode,
    series_style_lock,
    WIDTH,
    HEIGHT,
)
from tinygenius.whisper_sync import transcribe_word_timestamps


class EpisodePostponeError(RuntimeError):
    """Raised when LLM script or AI image generation fails so the episode is postponed cleanly."""


ROOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = ROOT_DIR.parent
EPISODES_WORK_DIR = ROOT_DIR / "episodes"
CUSTOM_SCENES_DIR = ROOT_DIR / "custom_scenes"
OUTPUT_DIR = ROOT_DIR / "output"

VOICE_OFFSET_SEC = 0.15  # speech starts this far into the mix
TAIL_SEC = 0.6  # music/visual tail after the last spoken word
MIN_VIDEO_SEC = 24.2  # channel.yaml video_duration_range floor (24.0) + safety margin
VISUAL_WORKERS = 3
LOUDNESS_TARGET = {"I": -14.0, "TP": -1.5, "LRA": 7.0}

_TELUGU_SCRIPT_RE = re.compile(r"[\u0C00-\u0C7F]")

_FEMALE_TOPIC_RE = re.compile(
    r"(?:\b(?:maa\s+durga|saraswati|lakshmi|parvati|devi\s+maa|rani|lakshmibai|queen|"
    r"sita|seetha|radha|ammamma|naanamma|amma|akka|padmavati|rudrama|rudramadevi|"
    r"kanakadurga|sarojini|kalpana)\b|శృతి|సీత|సరస్వతి|లక్ష్మి|దుర్గ|రుద్రమ)",
    re.IGNORECASE,
)
_MALE_TOPIC_RE = re.compile(
    r"(?:\b(?:ganesha|hanuman|krishna|shiva|prahlad|rama|vishnu|buddha|aryabhata|brahmagupta|"
    r"ashoka|chanakya|shivaji|tansen|sushruta|raman|garrett\s+morgan|king|emperor|gauss|11-year-old|"
    r"venkateswara|balaji|narasimha|tenali|ramakrishna|krishnadevaraya|potana|annamayya|"
    r"visvesvaraya|pingali|satish\s+dhawan|kalam|bheem|arjuna|abhimanyu|tatayya|thatha|nanna|anna|raju|maharaju)\b|"
    r"రామ|కృష్ణ|హనుమాన్|వినాయక|గణేశ|నరసింహ|తెనాలి|వేంకటేశ్వర)",
    re.IGNORECASE,
)
_INDIA_TOPIC_RE = re.compile(
    r"(?:\b(?:india|indian|harappa|nalanda|konark|ellora|hampi|jaipur|delhi|meghalaya|"
    r"sindhudurg|chandrayaan|panchatantra|rani\s+ki\s+vav|chaturanga|"
    r"telugu|andhra|telangana|hyderabad|tirupati|amaravati|warangal|godavari|sriharikota|"
    r"ugadi|sankranti|bathukamma|bonalu|kuchipudi|charminar|golconda|lepakshi|bhadrachalam|basara|vijayawada|visakhapatnam)\b|"
    r"తెలుగు|ఆంధ్ర|తెలంగాణ|హైదరాబాద్|తిరుపతి|శ్రీహరికోట)",
    re.IGNORECASE,
)


def _infer_episode_tts_lang(ep: dict[str, Any], scenes: list[dict[str, Any]] | None = None) -> str | None:
    raw = str(ep.get("tts_lang") or os.getenv("EDGE_TTS_LANG", "") or "").strip()
    if raw:
        return normalize_edge_lang(raw)
    if scenes and any(_TELUGU_SCRIPT_RE.search(str(s.get("narration") or "")) for s in scenes):
        return "te-IN"
    return None


def _voice_matches_lang(voice: str, lang: str | None) -> bool:
    if not voice or not lang:
        return True
    if is_gemini_voice_name(voice):
        v_low = voice.strip().lower()
        norm_lang = normalize_edge_lang(lang).lower()
        if re.match(r"^[a-z]{2}-[a-z]{2}-", v_low):
            return v_low.startswith(norm_lang + "-")
        return True
    v_low = voice.strip().lower()
    l_prefix = normalize_edge_lang(lang).lower() + "-"
    if re.match(r"^[a-z]{2}-[a-z]{2}-", v_low):
        return v_low.startswith(l_prefix)
    return True


def resolve_episode_voice_profile(ep: dict[str, Any]) -> tuple[str, str]:
    """Select `(voice_name, gender_role)` for a Tiny Genius episode.

    Supports both Gemini 3.8 native Telugu voices (`te-in-*` + Studio voices) and regional
    Edge-TTS presets (`te-IN-ShrutiNeural`, `te-IN-MohanNeural`, plus prosody personas).
    """
    tts_lang = _infer_episode_tts_lang(ep)
    explicit_voice = str(ep.get("tts_voice") or "").strip()
    channel_default_voice = str(ep.get("_channel_default_voice") or "").strip()
    usable_explicit = (
        explicit_voice
        if (
            explicit_voice
            and explicit_voice != channel_default_voice
            and _voice_matches_lang(explicit_voice, tts_lang)
        )
        else ""
    )
    if usable_explicit:
        cat_entry = GEMINI_TELUGU_VOICE_CATALOG.get(usable_explicit)
        if cat_entry and cat_entry.get("role") in {"primary", "secondary", "male"}:
            return usable_explicit, cat_entry["role"]
        low_v = usable_explicit.lower()
        if (
            "mohan" in low_v
            or "madhur" in low_v
            or "valluvar" in low_v
            or "christopher" in low_v
            or "achird" in low_v
            or "puck" in low_v
            or "fenrir" in low_v
            or "sadachbia" in low_v
            or "charon" in low_v
            or ("male" in low_v and "female" not in low_v)
        ):
            return usable_explicit, "male"
        if "sonia" in low_v or "leda" in low_v or "aoede" in low_v:
            return usable_explicit, "secondary"
        return usable_explicit, "primary"

    explicit_gender = str(ep.get("voice_gender") or "").strip().lower()
    if explicit_gender in {"male", "alternate", "christopher", "mohan"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="male")
        return voice, "male"
    if explicit_gender in {"secondary", "female_alt", "sonia"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="secondary")
        return voice, "secondary"
    if explicit_gender in {"female", "primary", "neerja", "shruti"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, voice=None, gender="primary")
        return voice, "primary"

    title_blob = f"{ep.get('title', '')} {ep.get('hook', '')}"
    ep_id = int(ep.get("episode_id") or 0)
    use_mascot = bool(ep.get("use_mascot"))

    if _FEMALE_TOPIC_RE.search(title_blob):
        role = "primary"
    elif use_mascot:
        role = "secondary" if (not _INDIA_TOPIC_RE.search(title_blob) and ep_id % 4 == 0) else "primary"
    elif _MALE_TOPIC_RE.search(title_blob):
        role = "male"
    elif not _INDIA_TOPIC_RE.search(title_blob) and ep_id % 4 == 0:
        role = "secondary"
    else:
        role = "primary"

    if role == "secondary" and tts_lang:
        preset = REGIONAL_INDIAN_EDGE_VOICES.get(normalize_edge_lang(tts_lang), {})
        if not preset.get("secondary"):
            role = "primary"

    voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, voice=None, gender=role)
    return voice, role


def _resolve_scene_voice(sc: dict[str, Any], default_voice: str, default_role: str, tts_lang: str | None) -> str:
    explicit_sc_voice = str(sc.get("tts_voice") or "").strip()
    if explicit_sc_voice:
        return explicit_sc_voice
    raw = str(sc.get("voice_gender") or sc.get("speaker") or "").strip().lower()
    if not raw:
        return default_voice
    if raw in {
        "male", "boy", "man", "narrator_male", "christopher", "mohan",
        "maindoodle", "hyperfriend", "chillfriend", "zink", "boing", "pebble",
    }:
        v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="male")
        return v
    if raw in {"secondary", "female_alt", "sonia", "inventorfriend", "spark"}:
        v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="secondary")
        return v
    if raw in {"female", "girl", "woman", "neerja", "shruti", "calmfriend", "plum"}:
        v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="primary")
        return v
    v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender=default_role)
    return v


# ----------------------------------------------------------------------------------------------
# Script generation (LLM JSON mode, shared pacing spec, daily context, topic-specific quiz)
# ----------------------------------------------------------------------------------------------
_CATEGORY_RULES = {
    "god": (
        "- GOD-INFORMATION RULES: respectful, factual, story-based and warm. Attribute beliefs and stories to their "
        "tradition ('In the Ramayana...', 'Devotees celebrate...'). Never mock, never claim one tradition is better, "
        "never tell kids to pray or worship, no preaching, no scary imagery. Keep it simple and joyful."
    ),
    "tech": (
        "- TECH RULES: explain how the technology really works with ONE everyday analogy a 7-year-old knows "
        "(school bus, pizza slice, cricket field). Facts must be correct; no brand promotion; no unsafe DIY."
    ),
}


_PART_BLOAT_RE = re.compile(
    r"(?:\[\s*Part\s+\d+\s+of\s+\d+\s*\]|\(\s*Part\s+\d+\s+of\s+\d+\s*\)|\bPart\s+\d+\s+of\s+\d+\b)",
    re.IGNORECASE,
)


def _clip_at_word_boundary(text: str, max_len: int) -> str:
    cleaned = _PART_BLOAT_RE.sub("", str(text or "")).replace("#shorts", "").replace("#Shorts", "")
    cleaned = re.sub(r"[*_`]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t\r\n,;:-–—|•")
    if len(cleaned) <= max_len:
        return cleaned
    words = cleaned.split()
    out: list[str] = []
    cur_len = 0
    for w in words:
        add_len = len(w) + (1 if out else 0)
        if cur_len + add_len > max_len:
            break
        out.append(w)
        cur_len += add_len
    if out:
        return " ".join(out).rstrip(" ,;:-–—|•")
    return cleaned[:max_len].rstrip(" ,;:-–—|•")


def _build_fallback_cheat_sheet(ep: dict[str, Any]) -> dict[str, Any]:
    """Deterministically build a saveable 2-3 bullet (<=38 chars each) cheat-sheet from `title` + `takeaway`."""
    raw_title = str(ep.get("title") or ep.get("youtube_title") or "Quick Recap").strip()
    title = _clip_at_word_boundary(raw_title, 42) or "Quick Recap"

    takeaway = str(ep.get("takeaway") or "").strip()
    takeaway_clean = _PART_BLOAT_RE.sub("", takeaway)
    takeaway_clean = re.sub(r"[*_`]+", "", takeaway_clean)
    takeaway_clean = re.sub(r"\s+", " ", takeaway_clean).strip()

    raw_clauses = [
        c.strip(" ,;:-–—|•")
        for c in re.split(r"[.!?]+|[;—–]+|,\s+", takeaway_clean)
        if c.strip(" ,;:-–—|•")
    ]
    bullets: list[str] = []
    for clause in raw_clauses:
        if len(clause) <= 38:
            if len(clause) >= 8:
                bullets.append(clause)
        else:
            words = clause.split()
            cur: list[str] = []
            cur_len = 0
            for w in words:
                add_len = len(w) + (1 if cur else 0)
                if cur and cur_len + add_len > 38:
                    chunk = " ".join(cur).strip(" ,;:-–—")
                    if len(chunk) >= 8:
                        bullets.append(chunk)
                    cur = [w]
                    cur_len = len(w)
                else:
                    cur.append(w)
                    cur_len += add_len
                if len(bullets) >= 3:
                    break
            if cur and len(bullets) < 3:
                chunk = _clip_at_word_boundary(" ".join(cur), 38)
                if len(chunk) >= 8:
                    bullets.append(chunk)
        if len(bullets) >= 3:
            break

    if len(bullets) < 2:
        hook_fallback = _clip_at_word_boundary(str(ep.get("hook") or ""), 38)
        if len(hook_fallback) >= 8 and hook_fallback.lower() not in {b.lower() for b in bullets}:
            bullets.append(hook_fallback)
    if len(bullets) < 2:
        title_bullet = _clip_at_word_boundary(raw_title, 38)
        if len(title_bullet) >= 8 and title_bullet.lower() not in {b.lower() for b in bullets}:
            bullets.append(title_bullet)
    if not bullets:
        bullets = ["Save this short for quick recap!"]
    if len(bullets) == 1:
        bullets.append("Share with friends & family!")

    return {
        "title": title,
        "bullets": [_clip_at_word_boundary(b, 38) for b in bullets[:3] if _clip_at_word_boundary(b, 38)],
    }


def _normalize_cheat_sheet(raw: Any, ep: dict[str, Any]) -> dict[str, Any]:
    """Validate/normalize LLM `cheat_sheet` (`<=38 char` bullets) with deterministic fallback."""
    fallback = _build_fallback_cheat_sheet(ep)
    if not isinstance(raw, dict):
        return fallback
    title = _clip_at_word_boundary(str(raw.get("title") or ""), 44) or fallback["title"]
    raw_bullets = raw.get("bullets")
    bullets: list[str] = []
    if isinstance(raw_bullets, (list, tuple)):
        for item in raw_bullets:
            b = _clip_at_word_boundary(str(item or ""), 38)
            if len(b) >= 4 and b.lower() not in {x.lower() for x in bullets}:
                bullets.append(b)
            if len(bullets) >= 3:
                break
    if len(bullets) < 2:
        for fb in fallback["bullets"]:
            if fb.lower() not in {x.lower() for x in bullets}:
                bullets.append(fb)
            if len(bullets) >= 2:
                break
    return {"title": title, "bullets": bullets[:3]}


def _resolve_guess_prompt(ep: dict[str, Any], raw: Any = None) -> str:
    candidate = _clip_at_word_boundary(str(raw or ep.get("guess_prompt") or ""), 64)
    if len(candidate) >= 6:
        return candidate
    raw_lang = str(ep.get("tts_lang") or os.getenv("EDGE_TTS_LANG") or "te-IN").strip()
    if normalize_edge_lang(raw_lang) == "te-IN":
        return "A na B na? Munduga guess cheyandi!"
    return "A or B? Guess before the reveal!"


def _parse_script_payload(parsed: Any) -> tuple[list[Any] | None, dict[str, Any]]:
    """Accept a 7-12 scene JSON array (legacy) or `{"scenes": [...], "quiz_question": ..., "keywords": [...], "guess_prompt": ..., "cheat_sheet": {...}}`."""
    if isinstance(parsed, dict):
        scenes = parsed.get("scenes")
        extras = {
            k: parsed.get(k)
            for k in ("quiz_question", "keywords", "guess_prompt", "cheat_sheet")
        }
        return (scenes if isinstance(scenes, list) else None), extras
    if isinstance(parsed, list):
        return parsed, {}
    return None, {}


def _llm_generate_script(ep: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
    """Generate the 10-scene rapid-beat script (accepts 7-12 scenes). Side effect: stores `quiz_question` / `script_keywords` on `ep`."""
    visual_mode = str(ep.get("visual_mode") or "storybook_ai")
    is_explainer = visual_mode == "explainer_mascot"
    script_brain_ctx = build_script_brain_context(ep)
    visual_brain_ctx = build_visual_brain_context(ep)
    skey = str(ep.get("series_key") or ep.get("series") or "").lower()
    is_devotional = "devotional" in skey or "god" in skey or "devi" in skey
    category = str(ep.get("topic_category") or ("god" if is_devotional else "")).strip().lower()
    raw_lang = str(ep.get("tts_lang") or os.getenv("EDGE_TTS_LANG") or "te-IN").strip()
    is_telugu = normalize_edge_lang(raw_lang) == "te-IN"

    lo_s, hi_s = SCRIPT_SPEC["words_per_scene"]
    lo_t, hi_t = SCRIPT_SPEC["total_words"]
    min_sc = int(SCRIPT_SPEC.get("min_scenes", 7))
    max_sc = int(SCRIPT_SPEC.get("max_scenes", 12))
    target_sc = int(SCRIPT_SPEC.get("scenes", 10))

    if is_telugu:
        system_prompt = (
            "You are a viral Telugu children's YouTube Shorts story director whose videos get millions of views "
            "across Andhra Pradesh and Telangana families. You write warm, expressive, conversational spoken Telugu "
            "(Telugu Unicode script) that sounds like a loving Ammamma or joyful storyteller speaking to 4-to-10-year-old kids—"
            "NEVER stiff textbook Granthika prose—and pair every scene with crisp, word-aligned Romanized Tenglish subtitles."
        )
    else:
        system_prompt = (
            "You are a viral children's YouTube Shorts story director whose videos get millions of views. "
            "You NEVER write dry textbook encyclopedia facts. You turn every single topic into a gripping, "
            "character-driven mini-story with emotion, surprise, vivid sensory detail, and crystal-clear 4-to-10-year-old language."
        )

    story_technique = (
        f"- Frame it as a reverent, emotionally vivid {target_sc}-beat hero drama: drop immediately into the sharpest moment of challenge, "
        "courage, or tender divine wit so kids feel awe and warmth with fast 2-3s visual cuts."
        if is_devotional
        else "- Turn the subject into a playful CHARACTER STORY or MINI-RIVALRY with emotion/dialogue! "
        "(Example style: instead of listing nutrition facts about onions, two crying onions argue underground: "
        "'Wait—why do I make everyone cry way more than you?!'). Give objects, animals, numbers, or inventors vivid feelings, surprises, or friendly conflict!"
    )

    visual_instruction = (
        "- Each scene's `visual_prompt` (in English) must describe ONE distinct, vivid 2D cartoon confrontation, character reaction, or animated diagram "
        "(big expressive eyes, dramatic speed lines, side-by-side VS comparison, zoomed cross-section, ZERO embedded text inside art)."
        if is_explainer
        else "- Each scene's `visual_prompt` (in English) must describe ONE distinct, vivid 2D cartoon/storybook storytelling moment with clear character emotion, "
        "expressive faces, dynamic camera close-ups vs wide shots, and dramatic action (ZERO embedded text inside art)."
    )

    ctx_parts = [
        str(ep.get("daily_context_block") or "").strip(),
        (f"Why this topic is timely today: {ep['daily_context']}" if str(ep.get("daily_context") or "").strip() else ""),
    ]
    ctx_text = "\n".join(p for p in ctx_parts if p)
    custom_storyline = str(ep.get("custom_storyline") or ep.get("user_storyline") or "").strip()
    setting_hint = str(ep.get("setting_hint") or "").strip()
    dyn_note = str(ep.get("dynamic_insights_note") or "").strip()
    custom_block = (
        f"CUSTOM STORYLINE DIRECTION (follow every plot beat cleanly for kids): {custom_storyline}\n"
        if custom_storyline
        else ""
    )
    setting_block = f"REQUIRED SETTING / WORLD: {setting_hint}\n" if setting_hint else ""
    insights_block = f"AUDIENCE ADAPTATION NOTE: {dyn_note}\n" if dyn_note else ""
    rules_extra = _CATEGORY_RULES.get(category, "")
    nasa_rule = (
        "- NASA VIDEO B-ROLL RULE (MANDATORY for Space/Rocket/Cosmos episodes): Mid-video space beats (e.g., Scenes 3, 5, 7) automatically fetch and blend real NASA video/photo footage! "
        "Keep those mid-video beats anchored in real outer-space, rocket, orbital, lunar, or planetary wonder, and make their `image_query` "
        "clean 2-4 word English NASA-archive search terms (e.g., 'rocket launch liftoff', 'spacecraft earth orbit', 'moon craters surface', "
        "'galaxy nebula hubble', 'astronaut floating space', 'solar flare sun') — NEVER abstract/off-topic props.\n"
        if is_nasa_space_episode(ep)
        else ""
    )

    if is_telugu:
        prompt = (
            f"Write a high-retention {script_spec_line()} Telugu YouTube Short script for curious kids & families.\n"
            f"Title: {ep.get('title')}\nSeries: {ep.get('series')}\n"
            f"Hook Seed: {ep.get('hook')}\nCore Fact / Moral: {ep.get('takeaway')}\nVisual Seed: {ep.get('visual_idea')}\n\n"
            f"{custom_block}{setting_block}{insights_block}"
            f"{script_brain_ctx}\n\n{visual_brain_ctx}\n\n"
            + (f"{ctx_text}\n(Weave today's context in ONLY if it fits naturally; never invent facts.)\n\n" if ctx_text else "")
            + "Telugu Voiceover, Adaptability & Tenglish Subtitle Rules (MANDATORY):\n"
            "- ADAPT TO THE TOPIC WORLD: Match the setting, characters, and analogy authentically to THIS episode's subject! "
            "Use ISRO Sriharikota/orbit for Space, royal court/ancient workshop for History, forest/ocean for Animals, temple/epic drama for Devotional, "
            "or a Telugu home/classroom ONLY when an everyday analogy truly clarifies the science. NEVER shoehorn a school bus, Amma kitchen, or cricket pitch where it feels forced.\n"
            "- `narration`: Warm, conversational everyday spoken Telugu in **Telugu Unicode script (`తెలుగు`)** ONLY—natural AP/Telangana family tone, easy for a 6-year-old, ZERO stiff textbook Sanskritized prose. Avoid mixing Latin/English letters into `narration` so Telugu TTS reads smoothly.\n"
            "- `subtitle_tenglish`: Crisp, natural **Romanized Tenglish** aligned word-by-word and beat-by-beat with `narration` (match word count and punctuation `.`, `!`, `?` for 1:1 pop-up caption timing).\n"
            "- Scene 1 (0.0s Sensory/Mystery Hook — MANDATORY): Open mid-mystery with a fresh curiosity question, impossible number, or playful paradox in 5-9 words ending with '?' in BOTH `narration` and `subtitle_tenglish` (vary openers—do NOT overuse 'మీకు తెలుసా?'). BANNED openers/fillers: 'నమస్కారం', 'హలో పిల్లలు', 'ఒకప్పుడు', 'చాలా కాలం క్రితం', 'పూర్వం', 'ఈ రోజు మనం', 'అరెరే', 'Namaskaram', 'Hello pillalu', 'Ee roju manam', 'Long ago', 'Arere', 'Areare'.\n"
            f"{story_technique}\n"
            "- Scene 2 MUST continue the story/action — NEVER write a dry dictionary definition. Put a kid, explorer, creature, or hero in motion.\n"
            "- RHYTHMIC CONTRAST (MANDATORY): Mix 6-9 word story beats with at least ONE sharp 3-5 word tension/punch line (e.g. 'అప్పుడే అసలు మ్యాజిక్ జరిగింది.' / 'Appude asalu magic jarigindi.') so the narration breathes naturally.\n"
            "- SHOW IN VISUAL, TELL IN STORY: Never read picture colors aloud. Put vivid visual details in `visual_prompt` (English) and tell the action/wonder in `narration`.\n"
            f"- BEAT-BY-BEAT PACING: Total spoken length {lo_t}-{hi_t} words across {target_sc} rapid visual scenes ({lo_s}-{hi_s} words/scene; 1 beat = 1 vivid visual moment every 2.2-3.2s).\n"
            "- Scenes 5-8 (Interactive Curiosity Climax & Reveal): Build curiosity (invite a quick kid guess before the twist) and deliver a jaw-dropping reveal kids repeat at school, with a dramatic pause (`pause_after_sec: 0.40-0.50`) right before the big reveal (vary natural Telugu surprise lines—do NOT force literal 'నిజమా?!' into every script, and NEVER use 'అరెరే'/'Arere'/'Areare').\n"
            "- Per-scene `delivery` (2-4 words English acting note, e.g. 'curious, leaning in', 'suspenseful whisper', 'warm wonder') and `pause_after_sec` (0.10-0.16s fast cut, 0.40-0.50s right before the reveal).\n"
            f"{visual_instruction}\n"
            f"{nasa_rule}"
            f"- Each of the {target_sc} scenes MUST have a UNIQUE 2-4 word English `image_query` and distinct `visual_prompt` matching that exact beat's setting, with ZERO text in art.\n"
            f"- Scene {target_sc} (Saveable Payoff & Rewatch/Comment Loop): End with ONE topic-specific parent/kid guess, vote, or rewatch mystery ending in '?' (vary the phrasing naturally; avoid robotic 'కామెంట్ చేయండి!' on every video).\n"
            + (f"{rules_extra}\n" if rules_extra else "")
            + "Also write `quiz_question` in natural **Tenglish**: ONE topic-specific A-or-B comment prompt for this exact topic "
            "(<=170 chars, start with an emoji, name the two options A and B, end with 'Comment A or B!'), `keywords`: 4-6 lowercase "
            "Tenglish/English search keywords relevant to the story, optional `guess_prompt`: one ultra-short mid-video interactive "
            "prompt in Tenglish (e.g. 'A na B na? Munduga guess cheyandi!', <=48 chars), and optional `cheat_sheet`: "
            "{\"title\": \"<3-5 word recap title>\", \"bullets\": [\"<bullet 1 <=38 chars>\", \"<bullet 2 <=38 chars>\"]} "
            "(2-3 crisp saveable Tenglish/Telugu bullets <=38 chars each).\n"
            f'Return ONLY a valid JSON object: {{"scenes": [{target_sc} objects with keys id (1..{target_sc}), title, narration, subtitle_tenglish, delivery, pause_after_sec, image_query, visual_prompt], '
            '"quiz_question": "...", "keywords": ["..."], "guess_prompt": "...", "cheat_sheet": {"title": "...", "bullets": ["...", "..."]}}'
        )
    else:
        prompt = (
            f"Write a high-retention {script_spec_line()} YouTube Short script for curious kids & families.\n"
            f"Title: {ep.get('title')}\nSeries: {ep.get('series')}\n"
            f"Hook Seed: {ep.get('hook')}\nCore Fact / Moral: {ep.get('takeaway')}\nVisual Seed: {ep.get('visual_idea')}\n\n"
            f"{custom_block}{setting_block}{insights_block}"
            f"{script_brain_ctx}\n\n{visual_brain_ctx}\n\n"
            + (f"{ctx_text}\n(Weave today's context in ONLY if it fits naturally; never invent facts.)\n\n" if ctx_text else "")
            + "Storytelling & Retention Rules (adapt naturally to every topic):\n"
            "- ADAPT TO THE TOPIC WORLD: Match the setting, cast, and metaphors organically to THIS episode's subject (orbital spacecraft for Space, wildlife habitat for Animals, invention workshop for Science/Tech) instead of forcing repetitive stock locations.\n"
            "- Scene 1 (0.0s Sensory/Personal Question Hook — MANDATORY): Drop straight into an immediate mystery, weird sensory contrast, or impossible number in 5-9 words ending with '?'. BANNED openers: 'Long ago...', 'In ancient times...', 'Have you heard...', or textbook definitions.\n"
            f"{story_technique}\n"
            "- Scene 2 MUST continue the story/action — NEVER write a dry dictionary definition like 'A black hole is a giant star...'. Put a character, creature, or object in trouble or motion.\n"
            "- RHYTHMIC CONTRAST (MANDATORY): Mix 6-9 word story beats with at least ONE sharp 3-5 word tension/punch line (e.g., 'Nobody touched it.', 'Then everything stopped.', 'Except one tiny catch.') so the narration breathes like a real storyteller.\n"
            "- SHOW IN VISUAL, TELL IN STORY: NEVER read picture colors or background details out loud (never 'purple-gold whirlwinds swirl'). Put visual details in `visual_prompt`, and tell the meaning/emotion/action in `narration`.\n"
            f"- BEAT-BY-BEAT PACING: Total spoken length {lo_t}-{hi_t} words across {target_sc} rapid visual scenes ({lo_s}-{hi_s} words/scene; 1 beat = 1 vivid visual moment every 2.2-3.2s), Grade-5/6 everyday words (zero >=12-letter textbook jargon).\n"
            "- Scenes 5-8 (Interactive Curiosity Climax & Reveal): Build curiosity and deliver a jaw-dropping twist kids repeat at school, with a dramatic pause right before the reveal.\n"
            "- Per-scene `delivery` (2-4 words acting note for voiceover, e.g. 'curious, leaning in', 'suspenseful whisper', 'excited gasp', 'warm wonder') and `pause_after_sec` (0.10-0.16s fast cut, 0.40-0.50s right before the reveal).\n"
            f"{visual_instruction}\n"
            f"{nasa_rule}"
            f"- Each of the {target_sc} scenes MUST have a UNIQUE 2-4 word `image_query` and distinct `visual_prompt`.\n"
            f"- Scene {target_sc} (Saveable Payoff & Rewatch/Comment Loop): End with one vivid parent/kid A-vs-B challenge or visual-clue rewatch question ending in '?' (never generic 'like and subscribe').\n"
            + (f"{rules_extra}\n" if rules_extra else "")
            + "Also write `quiz_question`: ONE topic-specific A-or-B comment prompt for this exact topic (<=170 chars, "
            "start with an emoji, name the two options, end with 'Comment A or B!'), `keywords`: 4-6 lowercase search keywords "
            "that actually appear in your script, optional `guess_prompt`: one short mid-story interactive prompt "
            "(<=48 chars, e.g. 'A or B? Guess before the reveal!'), and optional `cheat_sheet`: "
            "{\"title\": \"<3-5 word recap title>\", \"bullets\": [\"<bullet 1 <=38 chars>\", \"<bullet 2 <=38 chars>\"]} "
            "(2-3 ultra-short saveable bullets <=38 chars each).\n"
            f'Return ONLY a valid JSON object: {{"scenes": [{target_sc} objects with keys id (1..{target_sc}), title, narration, delivery, pause_after_sec, image_query, visual_prompt], '
            '"quiz_question": "...", "keywords": ["..."], "guess_prompt": "...", "cheat_sheet": {"title": "...", "bullets": ["...", "..."]}}'
        )
    parsed, src = generate_json_best(
        prompt,
        system_prompt=system_prompt,
        timeout=65,
        max_tokens=4500,
        temperature=0.82,
        reasoning_effort="medium",
        expect_type=(dict, list),
        retries=1,
    )
    raw_scenes, extras = _parse_script_payload(parsed)
    if not isinstance(raw_scenes, list) or not (min_sc <= len(raw_scenes) <= max_sc):
        return None, src
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_scenes, start=1):
        if not isinstance(item, dict):
            return None, src
        narr = str(item.get("narration", "")).strip()
        if not narr:
            return None, src
        raw_pause = item.get("pause_after_sec")
        try:
            pause_val = max(0.08, min(0.65, float(raw_pause))) if raw_pause is not None else None
        except (TypeError, ValueError):
            pause_val = None
        sc_obj: dict[str, Any] = {
            "id": idx,
            "title": str(item.get("title", f"Scene {idx}")).strip(),
            "narration": narr,
            "delivery": str(item.get("delivery") or "").strip(),
            "image_query": str(item.get("image_query") or ep.get("title") or "").strip(),
            "visual_prompt": str(item.get("visual_prompt") or ep.get("visual_idea") or "").strip(),
        }
        sub_ten = str(item.get("subtitle_tenglish") or "").strip()
        if sub_ten:
            sc_obj["subtitle_tenglish"] = sub_ten
        if pause_val is not None:
            sc_obj["pause_after_sec"] = round(pause_val, 2)
        out.append(sc_obj)
    quiz = str(extras.get("quiz_question") or "").strip()
    if quiz and 12 <= len(quiz) <= 260 and re.search(r"\bA\b", quiz) and re.search(r"\bB\b", quiz):
        ep["quiz_question"] = quiz
    kws = [str(k).strip().lower() for k in (extras.get("keywords") or []) if str(k).strip()][:6]
    if kws:
        ep["script_keywords"] = kws
    ep["guess_prompt"] = _resolve_guess_prompt(ep, extras.get("guess_prompt"))
    ep["cheat_sheet"] = _normalize_cheat_sheet(extras.get("cheat_sheet"), ep)
    return out, src


def _prepare_custom_png(src_png: Path, dst_png: Path) -> None:
    """Resize/crop a Colab T4 PNG cleanly to 1296x2304 with bottom subtitle scrim."""
    img = cv2.imread(str(src_png), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"Could not read custom scene image: {src_png}")
    sh, sw = img.shape[:2]
    scale = max(WIDTH / sw, HEIGHT / sh)
    nw, nh = int(round(sw * scale)), int(round(sh * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    x0 = (nw - WIDTH) // 2
    y0 = (nh - HEIGHT) // 2
    cropped = resized[y0 : y0 + HEIGHT, x0 : x0 + WIDTH].copy()
    scrim = np.linspace(0.0, 0.72, 680, dtype=np.float32)[:, None, None]
    cropped[-680:] = (cropped[-680:].astype(np.float32) * (1.0 - scrim)).astype(np.uint8)
    cv2.imwrite(str(dst_png), cropped)


# ----------------------------------------------------------------------------------------------
# Scene visuals: concurrent, cached by prompt hash, resumable
# ----------------------------------------------------------------------------------------------
def _scene_prompt_hash(ep: dict[str, Any], scene: dict[str, Any]) -> str:
    blob = "|".join(
        [
            series_style_lock(ep),
            str(ep.get("series", "")),
            str(scene.get("title", "")),
            str(scene.get("visual_prompt") or scene.get("image_query") or ep.get("visual_idea") or ep.get("title") or ""),
            str(scene.get("image_query", "")),
        ]
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _get_cloudflare_ledger() -> CloudflareNeuronLedger:
    """Instantiate Tiny Genius's isolated daily Cloudflare neuron ledger."""
    daily_limit = 10000
    neurons_per_image = 200
    ledger_path = ROOT_DIR / "data" / "cloudflare_ledger.json"
    try:
        from core.config import ChannelRegistry

        cfg = ChannelRegistry.load("tiny_genius")
        daily_limit = int(getattr(cfg.quotas, "cloudflare_neurons_day", 10000) or 10000)
        neurons_per_image = int(getattr(cfg.quotas, "cloudflare_neurons_per_image", 200) or 200)
        ledger_path = Path(cfg.paths.data_dir) / "cloudflare_ledger.json"
    except Exception:
        pass
    return CloudflareNeuronLedger(
        ledger_path,
        daily_limit=daily_limit,
        neurons_per_image=neurons_per_image,
    )


def _select_third_party_scene_ids(ep: dict[str, Any], scenes: list[dict[str, Any]]) -> set[int]:
    """Choose 2-4 eligible mid-video scene ids for free 3rd-party APIs BEFORE FLUX.

    Scene 1 (continuity reference), final payoff scene, and penultimate climax beat (on 10-12 scene
    episodes) remain on style-locked FLUX.
    """
    n = len(scenes)
    if n < 5:
        return set()
    sids = [int(s.get("id") or i + 1) for i, s in enumerate(scenes)]
    # Protect Scene 1 and final payoff (+ penultimate payoff on 10-12 scene episodes).
    mid_pool = sids[1:-2] if n >= 10 else sids[1:-1]
    if not mid_pool:
        return set()

    skey = str(ep.get("series_key") or ep.get("series") or "").lower()
    tcat = str(ep.get("topic_category") or "").strip().lower()
    rich_broll_series = (
        is_nasa_space_episode(ep)
        or any(k in skey for k in ("space", "cosmos", "history", "wonder", "animal", "invention"))
        or tcat == "tech"
    )
    if n <= 8:
        desired = 2
    elif n == 9:
        desired = 3 if rich_broll_series else 2
    else:
        desired = 4 if (rich_broll_series and n >= 11) else (3 if rich_broll_series else 2)

    preferred_order = [3, 5, 7, 8, 6, 4, 9, 2]
    chosen: list[int] = []
    for cand in preferred_order:
        if cand in mid_pool and cand not in chosen:
            chosen.append(cand)
            if len(chosen) >= desired:
                break
    for cand in mid_pool:
        if len(chosen) >= desired:
            break
        if cand not in chosen:
            chosen.append(cand)
    return set(chosen)


def _extract_broll_poster_frame(broll_mp4: Path, dst_png: Path) -> bool:
    """Save a crisp fallback still PNG from a downloaded B-roll clip if `dst_png` is missing."""
    if dst_png.is_file() and has_scene_visual_detail(dst_png):
        return True
    cap = cv2.VideoCapture(str(broll_mp4))
    try:
        ok, frame = cap.read()
        if ok and frame is not None:
            dst_png.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(dst_png), frame)
            return dst_png.is_file()
    finally:
        cap.release()
    return False


def _dedupe_media_attributions(raw_attrs: list[dict[str, str]]) -> list[dict[str, str]]:
    """Deduplicate attribution dicts by `(source, credit, license)` preserving order."""
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw_attrs:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or "").strip()
        credit = str(item.get("credit") or "").strip()
        lic = str(item.get("license") or "").strip()
        if not source and not credit:
            continue
        key = (source.lower(), credit.lower(), lic.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({"source": source, "credit": credit, "license": lic})
    return out


def _render_scenes_for_episode(ep: dict[str, Any], scenes: list[dict[str, Any]], scenes_dir: Path) -> str:
    """Generate/fetch real per-scene images for all 7-12 scenes (no static templates or blank gradients).

    Scene 1 is produced first (it is the continuity reference); scenes 2..N run on `VISUAL_WORKERS` threads.
    Up to 2-4 eligible mid-video scenes try free 3rd-party APIs (NASA/Wikimedia/Pexels/Pixabay) BEFORE FLUX
    to save neurons and capture `ep["media_attributions"]`; Cloudflare FLUX uses atomic `reserve_image()` /
    `refund_image()` on `CloudflareNeuronLedger`. Finished scenes are cached (prompt-hash manifest).
    """
    scenes_dir.mkdir(parents=True, exist_ok=True)
    for old_kf in scenes_dir.glob("scene_*_f*.jpg"):
        old_kf.unlink(missing_ok=True)

    ep_id = int(ep["episode_id"])
    custom_dir = CUSTOM_SCENES_DIR / f"ep_{ep_id}"
    custom_ready = custom_dir.exists() and all((custom_dir / f"scene_{s['id']}.png").exists() for s in scenes)
    if custom_ready:
        for s in scenes:
            dst = scenes_dir / f"scene_{s['id']}.png"
            _prepare_custom_png(custom_dir / f"scene_{s['id']}.png", dst)
            if not has_scene_visual_detail(dst):
                raise EpisodePostponeError(f"Custom scene {s['id']} lacks visual detail.")
        return f"custom_scenes/ep_{ep_id}"

    manifest_path = scenes_dir / "manifest.json"
    manifest = _load_manifest(manifest_path)
    manifest_lock = threading.Lock()
    fetch_lock = threading.Lock()
    ledger = _get_cloudflare_ledger()
    third_party_sids = _select_third_party_scene_ids(ep, scenes)
    allow_third_party = os.getenv("TINYGENIUS_THIRD_PARTY_VISUALS", "1").strip().lower() not in {"0", "false", "no"}
    used_urls: set[str] = set()
    sources: dict[int, str] = {}
    scene_attrs: dict[int, dict[str, str]] = {}

    def _save_manifest() -> None:
        with manifest_lock:
            manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    reuse_cached_local = os.getenv("TINYGENIUS_REUSE_CACHED_SCENES", "0").strip().lower() in {"1", "true", "yes"}

    def _cached(scene: dict[str, Any]) -> bool:
        sid = int(scene["id"])
        dst = scenes_dir / f"scene_{sid}.png"
        broll_dst = scenes_dir / f"scene_{sid}_broll.mp4"
        has_broll = broll_dst.is_file() and broll_dst.stat().st_size > 40_000
        entry = manifest.get(str(sid)) or {}
        attr = entry.get("attribution") if isinstance(entry.get("attribution"), dict) else None
        if reuse_cached_local and (has_scene_visual_detail(dst) or has_broll):
            sources[sid] = str(entry.get("source") or "cached")
            if attr:
                scene_attrs[sid] = dict(attr)
            return True
        if entry.get("hash") == _scene_prompt_hash(ep, scene) and (has_scene_visual_detail(dst) or has_broll):
            sources[sid] = str(entry.get("source") or "cached")
            if attr:
                scene_attrs[sid] = dict(attr)
            return True
        return False

    def _try_third_party(scene: dict[str, Any], dst: Path, broll_dst: Path) -> tuple[str | None, dict[str, str] | None]:
        with fetch_lock:
            src_tag, attr = fetch_third_party_visual(ep, scene, dst, broll_dst, used_urls)
        if not src_tag:
            return None, None
        if src_tag.endswith("_video"):
            if broll_dst.is_file() and broll_dst.stat().st_size > 40_000:
                _extract_broll_poster_frame(broll_dst, dst)
                return src_tag, attr
            return None, None
        if has_scene_visual_detail(dst):
            return src_tag, attr
        dst.unlink(missing_ok=True)
        return None, None

    def _generate(scene: dict[str, Any], ref: Path | None) -> bool:
        sid = int(scene["id"])
        dst = scenes_dir / f"scene_{sid}.png"
        broll_dst = scenes_dir / f"scene_{sid}_broll.mp4"
        dst.unlink(missing_ok=True)
        src_name: str | None = None
        scene_attr: dict[str, str] | None = None

        # 1. Eligible mid-video scenes try free 3rd-party APIs BEFORE FLUX to save daily neurons.
        if allow_third_party and sid in third_party_sids:
            src_name, scene_attr = _try_third_party(scene, dst, broll_dst)

        # 2. Style-locked Cloudflare FLUX (thread-safe atomic neuron reservation + refund on failure).
        if not src_name:
            if ledger.reserve_image(1, label=f"ep_{ep_id}_s{sid}"):
                cf_ok = False
                try:
                    cf_ok = generate_cloudflare_scene_image(ep, scene, dst, ref_image_path=ref) and has_scene_visual_detail(dst)
                except Exception:
                    cf_ok = False
                if cf_ok:
                    src_name = "cloudflare_flux"
                else:
                    ledger.refund_image(1, label=f"ep_{ep_id}_s{sid}")

        # 3. Google Gemini Image fallback.
        if not src_name and generate_gemini_scene_image(ep, scene, dst) and has_scene_visual_detail(dst):
            src_name = "gemini_image"

        # 4. Final 3rd-party free API fallback if AI generators are exhausted/unavailable.
        if not src_name:
            src_name, scene_attr = _try_third_party(scene, dst, broll_dst)

        if not src_name:
            dst.unlink(missing_ok=True)
            return False

        sources[sid] = src_name
        if scene_attr:
            scene_attrs[sid] = scene_attr
        entry_payload: dict[str, Any] = {"hash": _scene_prompt_hash(ep, scene), "source": src_name}
        if scene_attr:
            entry_payload["attribution"] = scene_attr
        with manifest_lock:
            manifest[str(sid)] = entry_payload
        _save_manifest()
        return True

    first, rest = scenes[0], scenes[1:]
    if not _cached(first) and not _generate(first, None):
        raise EpisodePostponeError(
            f"Could not generate real AI/fetched image for scene {first['id']}/{len(scenes)} "
            "(Cloudflare FLUX, Gemini Image, and media search unavailable or exhausted)."
        )
    first_ref = scenes_dir / f"scene_{int(first['id'])}.png"

    todo = [s for s in rest if not _cached(s)]
    failed: list[int] = []
    if todo:
        with ThreadPoolExecutor(max_workers=VISUAL_WORKERS, thread_name_prefix="scene") as pool:
            futures = {pool.submit(_generate, s, first_ref): int(s["id"]) for s in todo}
            for fut, sid in futures.items():
                try:
                    if not fut.result():
                        failed.append(sid)
                except Exception:
                    failed.append(sid)
    if failed:
        raise EpisodePostponeError(
            f"Could not generate real AI/fetched image for scene(s) {sorted(failed)}/{len(scenes)} "
            "(Cloudflare FLUX, Gemini Image, and media search unavailable or exhausted); "
            "finished scenes are cached and will be reused on retry."
        )

    ordered_attrs = [scene_attrs[int(s["id"])] for s in scenes if int(s["id"]) in scene_attrs]
    deduped_attrs = _dedupe_media_attributions(ordered_attrs)
    if deduped_attrs:
        ep["media_attributions"] = deduped_attrs
    else:
        ep.pop("media_attributions", None)

    return "+".join(sorted(set(sources.values())))


# ----------------------------------------------------------------------------------------------
# Timing: word timelines, scene boundaries, subtitles
# ----------------------------------------------------------------------------------------------
_SPLIT_DASH_RE = re.compile(r"(?<=\S)[—–\-/]+(?=\S)")


def _norm_tok(tok: str) -> str:
    norm = unicodedata.normalize("NFC", str(tok).lower())
    return re.sub(r"[^a-z0-9\u0C00-\u0C7F]", "", norm)


def _split_script_tokens_for_wb(script_text: str) -> list[str]:
    """Split script text on whitespace and intra-word dashes/slashes (matching Edge-TTS WordBoundary)."""
    tokens: list[str] = []
    for raw in str(script_text or "").split():
        parts = [p for p in _SPLIT_DASH_RE.split(raw) if p]
        tokens.extend(parts if parts else [raw])
    return tokens


def align_boundaries_to_script(
    boundaries: list[dict[str, Any]],
    script_text: str,
    *,
    min_ratio: float = 0.85,
) -> list[dict[str, Any]] | None:
    """Attach script punctuation to Edge-TTS WordBoundary timings; None if the two token streams disagree."""
    if not boundaries:
        return None
    script_tokens = _split_script_tokens_for_wb(script_text)
    a = [_norm_tok(t) for t in script_tokens]
    b = [_norm_tok(w.get("word", "")) for w in boundaries]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    matched = sum(blk.size for blk in sm.get_matching_blocks())
    if matched / max(1, len(a)) < min_ratio or matched / max(1, len(b)) < min_ratio:
        return None
    words = [dict(w) for w in boundaries]
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            words[blk.b + k]["word"] = script_tokens[blk.a + k]
    return words


def _scene_start_word_indices(words: list[dict[str, Any]], scenes: list[dict[str, Any]]) -> list[int]:
    """Index in `words` of each scene's first spoken word (aligned by text, proportional only as last resort)."""
    if not words or not scenes:
        return [0] * len(scenes)
    n_w = len(words)

    if all("scene_id" in w for w in words):
        by_sid: dict[int, int] = {}
        for idx, w in enumerate(words):
            sid = int(w["scene_id"])
            if sid not in by_sid:
                by_sid[sid] = idx
        if any(int(s.get("id") or i + 1) in by_sid for i, s in enumerate(scenes)):
            out_sid: list[int] = []
            for i, s in enumerate(scenes):
                sid = int(s.get("id") or i + 1)
                if sid in by_sid:
                    out_sid.append(by_sid[sid])
                else:
                    out_sid.append(out_sid[-1] + 1 if out_sid and out_sid[-1] + 1 < n_w else (out_sid[-1] if out_sid else 0))
            for i in range(1, len(out_sid)):
                out_sid[i] = max(out_sid[i], out_sid[i - 1] + 1) if out_sid[i - 1] + 1 < n_w else out_sid[i - 1]
            return out_sid

    w_norm = [_norm_tok(w.get("word", "")) for w in words]

    def _align_field(field: str) -> tuple[float, list[int]]:
        scene_tokens = [str(s.get(field, "") or "").split() for s in scenes]
        flat = [_norm_tok(t) for toks in scene_tokens for t in toks]
        if not any(flat):
            return -1.0, []
        starts_flat: list[int] = []
        cum = 0
        for toks in scene_tokens:
            starts_flat.append(cum)
            cum += len(toks)
        sm = difflib.SequenceMatcher(None, flat, w_norm, autojunk=False)
        amap: dict[int, int] = {}
        matched = 0
        for blk in sm.get_matching_blocks():
            matched += blk.size
            for k in range(blk.size):
                amap[blk.a + k] = blk.b + k

        out: list[int] = []
        total = max(1, len(flat))
        for si, st in enumerate(starts_flat):
            end = starts_flat[si + 1] if si + 1 < len(starts_flat) else len(flat)
            idx = next((amap[j] for j in range(st, end) if j in amap), None)
            if idx is None:
                idx = int(round(st / total * n_w))
            out.append(max(0, min(n_w - 1, idx)))
        for i in range(1, len(out)):  # strictly increasing
            out[i] = max(out[i], out[i - 1] + 1) if out[i - 1] + 1 < n_w else out[i - 1]
        return matched / max(1, len(flat)), out

    score_narr, out_narr = _align_field("narration")
    score_ten, out_ten = _align_field("subtitle_tenglish")
    if score_ten > score_narr and out_ten:
        return out_ten
    if out_narr:
        return out_narr
    return [min(n_w - 1, int(round(i / max(1, len(scenes)) * n_w))) for i in range(len(scenes))]


def _map_scene_words_to_tenglish(
    sc_words: list[dict[str, Any]],
    tenglish_text: str,
    *,
    fallback_start: float,
    fallback_end: float,
    scene_id: int | None = None,
) -> list[dict[str, Any]]:
    """Map spoken word timings for one scene onto Romanized `subtitle_tenglish` tokens.

    Pairs 1:1 when token counts match; otherwise distributes the scene's spoken `[start, end]`
    span proportionally by alphanumeric character weight.
    """
    t_toks = str(tenglish_text or "").split()
    if not t_toks:
        return [
            {**w, **({"scene_id": scene_id} if scene_id is not None else {})}
            for w in sc_words
        ]

    if sc_words and len(t_toks) == len(sc_words):
        mapped: list[dict[str, Any]] = []
        for tok, w in zip(t_toks, sc_words):
            item: dict[str, Any] = {
                "word": tok,
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
                "tenglish_mapped": True,
            }
            if scene_id is not None:
                item["scene_id"] = scene_id
            mapped.append(item)
        return mapped

    if sc_words:
        span_start = float(sc_words[0]["start"])
        span_end = max(span_start + 0.05, float(sc_words[-1]["end"]))
    else:
        span_start = float(fallback_start)
        span_end = max(span_start + 0.05, float(fallback_end))

    weights = [max(1, len(re.sub(r"[^a-zA-Z0-9]", "", tok))) for tok in t_toks]
    total_w = max(1, sum(weights))
    span_dur = max(0.05, span_end - span_start)
    cur_t = span_start
    mapped = []
    for tok, wt in zip(t_toks, weights):
        dur = span_dur * (wt / total_w)
        nxt_t = min(span_end, cur_t + dur)
        item = {
            "word": tok,
            "start": round(cur_t, 3),
            "end": round(max(cur_t + 0.02, nxt_t), 3),
            "tenglish_mapped": True,
        }
        if scene_id is not None:
            item["scene_id"] = scene_id
        mapped.append(item)
        cur_t = nxt_t
    if mapped:
        mapped[-1]["end"] = round(span_end, 3)
    return mapped


def scene_boundaries_from_words(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
) -> list[float]:
    """Scene cut times (len = n_scenes + 1) snapped to the natural pause between the last/first words of neighbours."""
    n = len(scenes)
    if not words:
        return [round(i * total_dur / n, 3) for i in range(n + 1)]
    starts = _scene_start_word_indices(words, scenes)
    bounds = [0.0]
    for w_idx in starts[1:]:
        if w_idx <= 0:
            cut = float(words[0]["start"])
        else:
            cut = (float(words[w_idx - 1]["end"]) + float(words[w_idx]["start"])) / 2.0
        bounds.append(cut)
    bounds.append(total_dur)
    min_len = 0.9
    for i in range(1, n):  # enforce monotonic + minimum scene length
        bounds[i] = max(bounds[i], bounds[i - 1] + min_len)
    for i in range(n - 1, 0, -1):
        bounds[i] = min(bounds[i], bounds[i + 1] - min_len)
    return [round(max(0.0, b), 3) for b in bounds]


_SUBTITLE_STOPWORDS = frozenset({
    "about", "after", "again", "around", "because", "before", "being", "between",
    "could", "every", "first", "inside", "little", "other", "really", "since",
    "still", "their", "there", "these", "thing", "things", "those", "through",
    "under", "until", "where", "which", "while", "would",
    "oka", "ani", "kani", "mari", "nundi", "lo", "ki", "ku", "tho", "ela",
    "enduku", "mana", "ante", "kooda", "kuda", "inka", "ikkada", "akkada",
    "undi", "unna", "unnayi", "valla", "kosam", "gurunchi", "gurinchi",
})


def _subtitle_highlights(tokens: list[str]) -> list[str]:
    return [
        cw for cw in tokens
        if any(ch.isdigit() for ch in cw) or (len(cw) >= 4 and cw.lower() not in _SUBTITLE_STOPWORDS)
    ][:1]


def _resolve_subtitle_style(ep: dict[str, Any] | None = None) -> str:
    raw = str((ep or {}).get("subtitle_style") or os.getenv("SUBTITLE_STYLE") or "tenglish").strip().lower()
    if raw in {"telugu", "te", "unicode", "telugu_unicode"}:
        return "telugu"
    return "tenglish"


def _compute_scene_timeline(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
    scene_bounds: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Compute per-scene start/end/duration dicts from explicit bounds or word timings."""
    if isinstance(scene_bounds, list) and len(scene_bounds) == len(scenes) + 1:
        bounds = [round(max(0.0, min(total_dur, float(b))), 3) for b in scene_bounds]
        bounds[0] = 0.0
        bounds[-1] = round(total_dur, 3)
        for i in range(1, len(scenes)):
            bounds[i] = max(bounds[i], bounds[i - 1] + 0.85)
        for i in range(len(scenes) - 1, 0, -1):
            bounds[i] = min(bounds[i], bounds[i + 1] - 0.85)
    else:
        bounds = scene_boundaries_from_words(words, scenes, total_dur)
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "start": bounds[i],
            "end": bounds[i + 1],
            "duration": round(max(0.2, bounds[i + 1] - bounds[i]), 3),
        }
        for i, s in enumerate(scenes)
    ]


def _remap_tenglish_words_to_telugu(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Remap Tenglish-mapped word timings onto Telugu Unicode `narration` tokens per scene."""
    by_sid: dict[int, list[dict[str, Any]]] = {}
    for w in words:
        sid_val = int(w.get("scene_id") or 0)
        if sid_val:
            by_sid.setdefault(sid_val, []).append(w)
    te_words: list[dict[str, Any]] = []
    for i, s in enumerate(scenes):
        sid_val = int(s.get("id") or i + 1)
        sc_slice = by_sid.get(sid_val, [])
        te_words.extend(
            _map_scene_words_to_tenglish(
                sc_slice,
                str(s.get("narration") or ""),
                fallback_start=timeline[i]["start"],
                fallback_end=timeline[i]["end"],
                scene_id=sid_val,
            )
        )
    return te_words


def _build_kinetic_subtitles_from_words(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
    *,
    scene_bounds: list[float] | None = None,
    subtitle_style: str = "tenglish",
) -> tuple[list[dict[str, Any]], list[tuple[float, float, np.ndarray]]]:
    """Exact scene boundaries (explicit or from word timings) + snappy 1-2 word pop-up subtitles."""
    use_telugu_subs = subtitle_style == "telugu"
    timeline = _compute_scene_timeline(words, scenes, total_dur, scene_bounds=scene_bounds)

    if not words:
        raw_specs: list[tuple[float, float, str, list[str]]] = []
        for i, s in enumerate(scenes):
            caption_text = (
                str(s.get("narration") or "").strip()
                if use_telugu_subs
                else str(s.get("subtitle_tenglish") or s.get("narration") or "").strip()
            )
            toks = caption_text.split()
            chunks = [" ".join(toks[j : j + 3]) for j in range(0, len(toks), 3)]
            seg = timeline[i]["duration"]
            cs = seg / max(1, len(chunks))
            for j, ch in enumerate(chunks):
                cleaned = [tok.strip(".,!?\"'—–-:;“”‘’…") for tok in ch.split()]
                raw_specs.append((timeline[i]["start"] + j * cs, timeline[i]["start"] + (j + 1) * cs, ch, _subtitle_highlights(cleaned)))
        rendered = render_subtitle_cards_batch([(txt, hl) for _, _, txt, hl in raw_specs])
        return timeline, [(st, en, card) for (st, en, _, _), card in zip(raw_specs, rendered)]

    has_tenglish = any(str(s.get("subtitle_tenglish") or "").strip() for s in scenes)
    render_words = words
    if use_telugu_subs and any(bool(w.get("tenglish_mapped")) for w in words):
        # Remap word timings onto Telugu Unicode `narration` tokens per scene when `subtitle_style == "telugu"`.
        te_words = _remap_tenglish_words_to_telugu(words, scenes, timeline)
        if te_words:
            render_words = te_words
    elif not use_telugu_subs and has_tenglish and not all(bool(w.get("tenglish_mapped")) for w in words):
        has_telugu_words = any(_TELUGU_SCRIPT_RE.search(str(w.get("word") or "")) for w in words)
        starts = _scene_start_word_indices(words, scenes)
        mapped_all: list[dict[str, Any]] = []
        for i, s in enumerate(scenes):
            st_idx = starts[i]
            en_idx = starts[i + 1] if i + 1 < len(starts) else len(words)
            sc_slice = words[st_idx:en_idx] if en_idx > st_idx else []
            sub_ten = str(s.get("subtitle_tenglish") or "").strip()
            if sub_ten:
                mapped_all.extend(
                    _map_scene_words_to_tenglish(
                        sc_slice,
                        sub_ten,
                        fallback_start=timeline[i]["start"],
                        fallback_end=timeline[i]["end"],
                        scene_id=int(s.get("id") or i + 1),
                    )
                )
            elif sc_slice and not has_telugu_words:
                mapped_all.extend(sc_slice)
            else:
                mapped_all.extend(
                    _map_scene_words_to_tenglish(
                        sc_slice,
                        str(s.get("narration") or ""),
                        fallback_start=timeline[i]["start"],
                        fallback_end=timeline[i]["end"],
                        scene_id=int(s.get("id") or i + 1),
                    )
                )
        if mapped_all:
            render_words = mapped_all

    card_specs: list[tuple[float, float, str, list[str]]] = []
    idx = 0
    n_w = len(render_words)
    while idx < n_w:
        grp = render_words[idx : idx + 2]
        for k, w in enumerate(grp):
            if any(p in str(w["word"]) for p in (".", "!", "?", "—")):
                grp = grp[: k + 1]
                break
        text = " ".join(str(w["word"]).strip() for w in grp).strip()
        if text:
            cleaned = [str(w["word"]).strip(".,!?\"'—–-:;“”‘’…") for w in grp]
            highlights = _subtitle_highlights(cleaned)
            start_t = max(0.0, float(grp[0]["start"]) - 0.04)
            end_t = min(total_dur, float(grp[-1]["end"]) + 0.12)
            card_specs.append((start_t, end_t, text, highlights))
        idx += len(grp)
    rendered_cards = render_subtitle_cards_batch([(txt, hl) for _, _, txt, hl in card_specs])
    sub_cards: list[tuple[float, float, np.ndarray]] = [
        (st, en, card) for (st, en, _, _), card in zip(card_specs, rendered_cards)
    ]
    # Prevent consecutive subtitle cards from overlapping and delaying the next pop-in.
    for i in range(len(sub_cards) - 1):
        st, en, card = sub_cards[i]
        nxt_st = sub_cards[i + 1][0]
        if en > nxt_st - 0.01:
            sub_cards[i] = (st, max(st + 0.08, nxt_st - 0.01), card)
    return timeline, sub_cards


def _load_broll_frames(broll_mp4: Path, max_frames: int = 120) -> list[np.ndarray]:
    """Load vertical 1080x1920 NASA/Pexels B-roll frames with baked bottom caption readability scrim."""
    if not broll_mp4.is_file() or broll_mp4.stat().st_size < 20_000:
        return []
    cap = cv2.VideoCapture(str(broll_mp4))
    frames: list[np.ndarray] = []
    scrim = np.linspace(0.0, 0.78, 720, dtype=np.float32)[:, None, None]
    try:
        while len(frames) < max_frames:
            ok, f = cap.read()
            if not ok or f is None:
                break
            if f.shape[1] != OUT_W or f.shape[0] != OUT_H:
                f = cv2.resize(f, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
            f[-720:] = (f[-720:].astype(np.float32) * (1.0 - scrim)).astype(np.uint8)
            frames.append(f)
    finally:
        cap.release()
    return frames


def _load_scene_visual_tracks(scenes_dir: Path, scenes: list[dict[str, Any]]) -> dict[int, list[np.ndarray]]:
    """Load real video B-roll (NASA/Pexels) or animated keyframe sequences across 7-12 scenes, else still PNG."""
    out: dict[int, list[np.ndarray]] = {}
    for idx, sc in enumerate(scenes, start=1):
        sid = int(sc.get("id") or idx)
        broll_frames = _load_broll_frames(scenes_dir / f"scene_{sid}_broll.mp4")
        if len(broll_frames) >= 12:
            out[sid] = broll_frames
            continue
        kfs = sorted(scenes_dir.glob(f"scene_{sid}_f*.jpg"))
        if kfs:
            loaded = [cv2.imread(str(p), cv2.IMREAD_COLOR) for p in kfs]
            loaded = [im for im in loaded if im is not None]
            if loaded:
                out[sid] = loaded
                continue
        still = cv2.imread(str(scenes_dir / f"scene_{sid}.png"), cv2.IMREAD_COLOR)
        if still is None:
            raise FileNotFoundError(f"Missing scene visual for scene_{sid}")
        out[sid] = [still]
    return out


def _sample_scene_frame(frames: list[np.ndarray], scene_id: int, progress: float) -> np.ndarray:
    p = max(0.0, min(1.0, progress))
    if len(frames) <= 1:
        kb_id = ((max(1, int(scene_id)) - 1) % 7) + 1
        return sample_ken_burns(frames[0], kb_id, p)
    pos = p * (len(frames) - 1)
    i0 = int(pos)
    i1 = min(len(frames) - 1, i0 + 1)
    frac = pos - i0
    if i0 == i1 or frac < 0.01:
        base = frames[i0]
    else:
        base = cv2.addWeighted(frames[i0], 1.0 - frac, frames[i1], frac, 0)
    if base.shape[1] != OUT_W or base.shape[0] != OUT_H:
        return cv2.resize(base, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
    return base.copy()


# ----------------------------------------------------------------------------------------------
# Audio helpers: trim offsets, smooth ducking, loudness
# ----------------------------------------------------------------------------------------------
def _trim_start_samples(samples: np.ndarray, threshold: float = 0.008, pre_pad_sec: float = 0.04) -> int:
    """Leading samples removed by `trim_silence` (mirrors its formula) so word timings can be re-based."""
    idx = np.where(np.abs(samples) > threshold)[0]
    if len(idx) == 0:
        return 0
    return max(0, int(idx[0]) - int(pre_pad_sec * SAMPLE_RATE))


def _apply_voice_clarity_eq(voice_mono: np.ndarray, *, long_form: bool = False) -> np.ndarray:
    """Apply broadcast vocal presence EQ, boxiness cleanup, smooth compression & safety limiting."""
    if len(voice_mono) == 0:
        return voice_mono
    raw_in = np.ascontiguousarray(voice_mono, dtype=np.float32).tobytes()
    af = (
        "highpass=f=90,"
        "equalizer=f=245:t=q:w=1.2:g=-2.6,"
        "equalizer=f=2750:t=q:w=1.1:g=2.6,"
        "equalizer=f=6200:t=q:w=1.0:g=1.6,"
        "acompressor=threshold=-18dB:ratio=3.0:attack=8:release=110:makeup=1.5,"
        "alimiter=limit=0.89:attack=3:release=50"
    )
    if long_form:
        af = af.replace("f=2750:t=q:w=1.1:g=2.6", "f=3200:t=q:w=1.1:g=3")
    try:
        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-i", "pipe:0",
                "-af", af,
                "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if res.stdout:
            out = np.frombuffer(res.stdout, dtype=np.float32).copy()
            if len(out) >= len(voice_mono):
                return out[: len(voice_mono)]
            padded = np.zeros_like(voice_mono)
            padded[: len(out)] = out
            return padded
    except Exception as exc:
        logging.getLogger("tinygenius.episode_generator").warning(
            "Voice clarity EQ ffmpeg filter failed (%s); falling back to raw speech.", exc
        )
    return voice_mono


def _normalize_active_speech_rms(
    speech: np.ndarray,
    target_rms: float = 0.185,
    max_peak: float = 0.86,
) -> np.ndarray:
    """Scale active speech regions consistently so TTS voices stay upfront regardless of transient peaks."""
    if len(speech) == 0:
        return speech
    out = np.asarray(speech, dtype=np.float32).copy()
    active = out[np.abs(out) > 0.015]
    if active.size < 64:
        active = out
    rms = float(np.sqrt(np.mean(active**2))) if active.size else 0.0
    if rms > 1e-5:
        out *= target_rms / rms
    peak = float(np.max(np.abs(out)))
    if peak > max_peak:
        excess = np.maximum(0.0, np.abs(out) - max_peak)
        capped = max_peak + 0.06 * np.tanh(excess / 0.12)
        out = np.where(np.abs(out) > max_peak, np.sign(out) * capped, out)
        p2 = float(np.max(np.abs(out)))
        if p2 > 0.94:
            out *= 0.94 / p2
    return out.astype(np.float32)


def _shape_bgm_vocal_pocket(music_buf: np.ndarray) -> np.ndarray:
    """Carve a clean mid-band vocal pocket in stereo BGM so narrator consonants never compete with music."""
    if len(music_buf) == 0:
        return music_buf
    raw_in = np.ascontiguousarray(music_buf, dtype=np.float32).tobytes()
    af = "highpass=f=75,equalizer=f=1100:t=q:w=0.8:g=-3.5,lowpass=f=8500"
    try:
        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "-i", "pipe:0",
                "-af", af,
                "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if res.stdout:
            out = np.frombuffer(res.stdout, dtype=np.float32).reshape(-1, 2).copy()
            if len(out) >= len(music_buf):
                return out[: len(music_buf)]
            padded = np.zeros_like(music_buf)
            padded[: len(out)] = out
            return padded
    except Exception as exc:
        logging.getLogger("tinygenius.episode_generator").warning(
            "BGM vocal pocket ffmpeg filter failed (%s); falling back to unshaped BGM.", exc
        )
    return music_buf


_SCENE_DEFAULT_STYLES = (
    "curious, leaning in, hook listener right away",
    "lively storyteller building tension",
    "intrigued, conspiratorial, keeping pace brisk",
    "lively discovery, quickening curiosity",
    "dramatic suspense, slightly hushed before the reveal",
    "playful challenge inviting the child to guess",
    "amazed and energetic, delivering the big twist",
    "bright wonder, connecting the twist",
    "clear, warm, smiling takeaway",
    "warm, playful curiosity inviting the child to guess",
)
_SCENE_EDGE_RATES = ("+4%", "+1%", "+2%", "+1%", "-3%", "+0%", "+4%", "+2%", "+1%", "+0%")


def _scene_pause_after(sc: dict[str, Any], idx: int, total_scenes: int) -> float:
    raw = sc.get("pause_after_sec")
    if raw is not None:
        try:
            return max(0.08, min(0.65, float(raw)))
        except (TypeError, ValueError):
            pass
    if idx == total_scenes:
        return 0.0
    reveal_pause_idx = max(4, (total_scenes // 2) + 1)
    if idx == reveal_pause_idx:
        return 0.42  # intentional breath right before the mid-story twist/reveal
    n_words = len(str(sc.get("narration") or "").split())
    if n_words <= 6:
        return 0.22  # let short punch lines land
    return 0.12


def _synthesize_edge_scenes(
    scenes: list[dict[str, Any]],
    scene_voices: list[str],
    tts_lang: str | None,
    audio_dir: Path,
) -> tuple[np.ndarray, list[dict[str, Any]], list[str], list[float]]:
    """Synthesize Edge-TTS scene-by-scene with beat-aware prosody rates, exact scene bounds, and word timings."""
    parts: list[np.ndarray] = []
    used_voices: list[str] = []
    exact_words: list[dict[str, Any]] = []
    scene_bounds: list[float] = [0.0]
    cursor = 0.0
    n_sc = len(scenes)
    for idx, (sc, sc_voice) in enumerate(zip(scenes, scene_voices), start=1):
        sc_mp3 = audio_dir / f"scene_{idx:02d}.mp3"
        rate = _SCENE_EDGE_RATES[min(idx - 1, len(_SCENE_EDGE_RATES) - 1)]
        sc_tts = EdgeTTSProvider(lang=tts_lang, voice=sc_voice, rate=rate)
        narr = sc["narration"].strip()
        res = sc_tts.synthesize(narr, sc_mp3)
        used_voices.append(res.voice)
        raw_clip = decode_to_mono_f32(sc_mp3)
        lead = _trim_start_samples(raw_clip) / SAMPLE_RATE
        clip = trim_silence(raw_clip)
        clip_dur = len(clip) / SAMPLE_RATE
        sid = int(sc.get("id") or idx)
        sub_ten = str(sc.get("subtitle_tenglish") or "").strip()

        sc_words = align_boundaries_to_script(sc_tts.last_word_boundaries, narr)
        if sc_words is not None:
            sc_timed = [
                {
                    **w,
                    "start": round(cursor + max(0.0, w["start"] - lead), 3),
                    "end": round(cursor + max(0.0, w["end"] - lead), 3),
                }
                for w in sc_words
            ]
            if sub_ten:
                exact_words.extend(
                    _map_scene_words_to_tenglish(
                        sc_timed,
                        sub_ten,
                        fallback_start=cursor,
                        fallback_end=cursor + max(0.05, clip_dur),
                        scene_id=sid,
                    )
                )
            else:
                for w in sc_timed:
                    exact_words.append({**w, "scene_id": sid})
        else:
            # Never discard the episode to Whisper if one scene's WordBoundary count differs:
            # map this scene's caption across its exact synthesized speech span.
            raw_wb = sc_tts.last_word_boundaries
            if raw_wb:
                sp_start = cursor + max(0.0, float(raw_wb[0]["start"]) - lead)
                sp_end = min(cursor + clip_dur, cursor + max(0.08, float(raw_wb[-1]["end"]) - lead))
                if sp_end <= sp_start + 0.04:
                    sp_start, sp_end = cursor + 0.02, cursor + max(0.08, clip_dur - 0.02)
            else:
                sp_start, sp_end = cursor + 0.02, cursor + max(0.08, clip_dur - 0.02)
            exact_words.extend(
                _map_scene_words_to_tenglish(
                    [],
                    sub_ten or narr,
                    fallback_start=sp_start,
                    fallback_end=sp_end,
                    scene_id=sid,
                )
            )

        parts.append(clip)
        cursor += clip_dur
        gap_sec = _scene_pause_after(sc, idx, n_sc)
        if idx < n_sc:
            if gap_sec > 0.01:
                gap = np.zeros(int(round(gap_sec * SAMPLE_RATE)), dtype=np.float32)
                parts.append(gap)
                scene_bounds.append(round(cursor + (len(gap) / SAMPLE_RATE) * 0.5, 3))
                cursor += len(gap) / SAMPLE_RATE
            else:
                scene_bounds.append(round(cursor, 3))
    scene_bounds.append(round(cursor, 3))
    speech = np.concatenate(parts) if parts else np.zeros(int(SAMPLE_RATE), dtype=np.float32)
    return speech, exact_words, used_voices, scene_bounds


async def _probe_edge_scenes_async(
    scenes: list[dict[str, Any]],
    tts_lang: str | None,
) -> list[dict[str, Any]]:
    import edge_tts

    voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="primary")

    async def _one(sc: dict[str, Any]) -> dict[str, Any]:
        narr = str(sc.get("narration") or "").strip()
        if not narr:
            return {"wb": [], "dur": 1.0}
        try:
            comm = edge_tts.Communicate(narr, voice, boundary="WordBoundary")
        except TypeError:
            comm = edge_tts.Communicate(narr, voice)
        wb: list[dict[str, Any]] = []
        try:
            async for ch in comm.stream():
                if ch.get("type") == "WordBoundary":
                    st = float(ch.get("offset", 0)) / 1e7
                    du = float(ch.get("duration", 0)) / 1e7
                    wb.append({"word": str(ch.get("text") or "").strip(), "start": round(st, 3), "end": round(st + du, 3)})
        except Exception:
            wb = []
        dur = (wb[-1]["end"] - wb[0]["start"]) if wb else max(0.9, len(re.sub(r"\s+", "", narr)) * 0.085)
        return {"wb": wb, "dur": max(0.6, dur)}

    return list(await asyncio.wait_for(asyncio.gather(*(_one(s) for s in scenes)), timeout=12.0))


def _probe_edge_scene_timings(
    scenes: list[dict[str, Any]],
    tts_lang: str | None,
) -> list[dict[str, Any]] | None:
    """Best-effort concurrent Edge-TTS WordBoundary timing probe for aligning Gemini TTS audio."""
    try:
        try:
            asyncio.get_running_loop()
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(lambda: asyncio.run(_probe_edge_scenes_async(scenes, tts_lang))).result(timeout=14.0)
        except RuntimeError:
            return asyncio.run(_probe_edge_scenes_async(scenes, tts_lang))
    except Exception:
        return None


def _align_audio_to_scenes_and_words(
    speech: np.ndarray,
    scenes: list[dict[str, Any]],
    tts_lang: str | None,
) -> tuple[list[dict[str, Any]], list[float]]:
    """Segment multi-turn TTS audio (e.g. Gemini 3.8 TTS) at natural inter-scene pauses and map words."""
    total_dur = max(0.5, len(speech) / SAMPLE_RATE)
    n_sc = len(scenes)
    if n_sc <= 0:
        return [], [0.0, round(total_dur, 3)]

    probes = _probe_edge_scene_timings(scenes, tts_lang)
    if probes and len(probes) == n_sc:
        weights = np.array([max(0.6, float(p["dur"])) for p in probes], dtype=np.float64)
    else:
        probes = None
        weights = np.array(
            [max(4.0, float(len(re.sub(r"\s+", "", str(s.get("narration") or ""))))) for s in scenes],
            dtype=np.float64,
        )
    weights /= max(1e-6, float(weights.sum()))
    exp_cum = np.cumsum(weights)[:-1]

    # Detect silence pauses >= 0.12s using 10ms peak envelope.
    hop = max(1, int(0.01 * SAMPLE_RATE))
    n_f = len(speech) // hop
    pauses: list[tuple[float, float, float, float]] = []
    if n_f > 10:
        env = np.abs(speech[: n_f * hop]).reshape(n_f, hop).max(axis=1)
        silent = env < 0.015
        st_idx: int | None = None
        for i, is_sil in enumerate(silent):
            if is_sil and st_idx is None:
                st_idx = i
            elif not is_sil and st_idx is not None:
                pdur = (i - st_idx) * 0.01
                if pdur >= 0.12:
                    pauses.append((st_idx * 0.01, i * 0.01, pdur, ((st_idx + i) * 0.5) * 0.01))
                st_idx = None

    k_cuts = n_sc - 1
    bounds: list[float] | None = None
    if k_cuts > 0 and len(pauses) >= k_cuts:
        m_pauses = len(pauses)
        inf = 1e9
        dp = np.full((k_cuts, m_pauses), inf, dtype=np.float64)
        parent = np.full((k_cuts, m_pauses), -1, dtype=int)
        for k in range(k_cuts):
            target_t = float(exp_cum[k]) * total_dur
            exp_seg = float(weights[k]) * total_dur
            exp_tail = float(weights[-1]) * total_dur
            for j in range(m_pauses):
                _, _, pdur, mid = pauses[j]
                pos_cost = ((mid - target_t) / max(1.4, total_dur * 0.10)) ** 2
                # Inter-turn Gemini pauses are typically 0.38-0.75s; intra-sentence breaths are <0.25s.
                sil_bonus = (min(1.0, pdur / 0.50) * 2.4) if pdur >= 0.30 else (pdur * 1.2)
                cost = pos_cost - sil_bonus
                if k == k_cuts - 1:
                    tail_dur = total_dur - mid
                    if tail_dur < 0.85:
                        continue
                    cost += ((tail_dur - exp_tail) / max(0.9, exp_tail * 0.40)) ** 2 * 1.2
                if k == 0:
                    if mid < 0.85:
                        continue
                    dur_cost = ((mid - exp_seg) / max(0.9, exp_seg * 0.40)) ** 2 * 1.2
                    dp[k, j] = cost + dur_cost
                else:
                    for prev in range(j):
                        if dp[k - 1, prev] >= inf * 0.5:
                            continue
                        seg_dur = mid - pauses[prev][3]
                        if seg_dur < 0.85:
                            continue
                        dur_cost = ((seg_dur - exp_seg) / max(0.9, exp_seg * 0.40)) ** 2 * 1.2
                        tot = dp[k - 1, prev] + cost + dur_cost
                        if tot < dp[k, j]:
                            dp[k, j] = tot
                            parent[k, j] = prev
        best_last = int(np.argmin(dp[k_cuts - 1]))
        if dp[k_cuts - 1, best_last] < inf * 0.5:
            chosen: list[float] = []
            cur = best_last
            for k in range(k_cuts - 1, -1, -1):
                chosen.append(round(pauses[cur][3], 3))
                cur = int(parent[k, cur])
            chosen.reverse()
            if total_dur - chosen[-1] >= 0.85:
                bounds = [0.0, *chosen, round(total_dur, 3)]

    if bounds is None:
        bounds = [0.0, *[round(float(f) * total_dur, 3) for f in exp_cum], round(total_dur, 3)]
        for i in range(1, n_sc):
            bounds[i] = max(bounds[i], bounds[i - 1] + 0.85)
        for i in range(n_sc - 1, 0, -1):
            bounds[i] = min(bounds[i], bounds[i + 1] - 0.85)
        bounds = [round(max(0.0, b), 3) for b in bounds]

    words: list[dict[str, Any]] = []
    for i, sc in enumerate(scenes):
        sid = int(sc.get("id") or i + 1)
        s_start = bounds[i]
        s_end = bounds[i + 1]
        i0 = max(0, int(round(s_start * SAMPLE_RATE)))
        i1 = min(len(speech), int(round(s_end * SAMPLE_RATE)))
        seg = speech[i0:i1]
        nz = np.where(np.abs(seg) > 0.012)[0]
        if len(nz) > 0:
            sp_start = s_start + int(nz[0]) / SAMPLE_RATE
            sp_end = s_start + int(nz[-1]) / SAMPLE_RATE
        else:
            sp_start, sp_end = s_start + 0.04, max(s_start + 0.12, s_end - 0.04)
        if sp_end <= sp_start + 0.06:
            sp_end = min(s_end, sp_start + 0.12)

        narr = str(sc.get("narration") or "").strip()
        sub_ten = str(sc.get("subtitle_tenglish") or "").strip()
        target_text = sub_ten or narr

        sc_probe_wb = probes[i]["wb"] if probes else []
        if sc_probe_wb:
            wb_0 = float(sc_probe_wb[0]["start"])
            wb_1 = max(wb_0 + 0.05, float(sc_probe_wb[-1]["end"]))
            wb_span = wb_1 - wb_0
            sp_span = max(0.05, sp_end - sp_start)
            stretched = [
                {
                    "word": w["word"],
                    "start": round(sp_start + ((float(w["start"]) - wb_0) / wb_span) * sp_span, 3),
                    "end": round(sp_start + ((float(w["end"]) - wb_0) / wb_span) * sp_span, 3),
                }
                for w in sc_probe_wb
            ]
            if not sub_ten:
                aligned = align_boundaries_to_script(stretched, narr)
                if aligned is not None:
                    words.extend({**w, "scene_id": sid} for w in aligned)
                    continue
            words.extend(
                _map_scene_words_to_tenglish(
                    stretched,
                    target_text,
                    fallback_start=sp_start,
                    fallback_end=sp_end,
                    scene_id=sid,
                )
            )
        else:
            words.extend(
                _map_scene_words_to_tenglish(
                    [],
                    target_text,
                    fallback_start=sp_start,
                    fallback_end=sp_end,
                    scene_id=sid,
                )
            )
    return words, bounds


def _whisper_words_look_sane(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
) -> bool:
    """Reject degenerate Whisper timelines (e.g. missing first 25s or <35% of spoken words)."""
    if not words:
        return False
    expected_words = sum(len(str(s.get("narration") or "").split()) for s in scenes)
    if expected_words > 0 and len(words) < max(8, int(expected_words * 0.35)):
        return False
    first_t = float(words[0].get("start", 0.0))
    last_t = float(words[-1].get("end", 0.0))
    if first_t > min(8.0, total_dur * 0.30):
        return False
    if last_t < total_dur * 0.55:
        return False
    return True


def _resolve_gemini_voice(ep: dict[str, Any], role: str, tts_lang: str | None) -> str:
    explicit_ep = str(ep.get("tts_voice") or "").strip()
    channel_def = str(ep.get("_channel_default_voice") or "").strip()
    if explicit_ep and explicit_ep != channel_def and is_gemini_voice_name(explicit_ep):
        return explicit_ep

    is_te = bool(tts_lang and normalize_edge_lang(tts_lang) == "te-IN")
    if is_te:
        env_te = os.getenv("GEMINI_TELUGU_VOICE", "").strip()
        if env_te and env_te in GEMINI_TELUGU_VOICE_CATALOG:
            return env_te
        override = os.getenv("GEMINI_TTS_VOICE", "").strip()
        if override and override in GEMINI_TELUGU_VOICE_CATALOG and override not in {"Kore", "Sulafat", "Callirrhoe"}:
            return override
        pool = GEMINI_TELUGU_ROLE_POOL.get(role) or GEMINI_TELUGU_ROLE_POOL["primary"]
        ep_id = abs(int(ep.get("episode_id") or 0))
        return pool[ep_id % len(pool)]

    override = os.getenv("GEMINI_TTS_VOICE", "").strip()
    if override and role == "primary":
        return override
    if role == "male":
        return "Fenrir"
    if role == "secondary":
        return "Leda"
    return override or "Callirrhoe"


def _apply_voice_and_edge_tts(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    audio_dir: Path,
    logger: Any | None = None,
    *, gemini_api_key: str | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]] | None, str, str, list[float] | None]:
    log = logger or get_logger("episode_generator", episode_id=int(ep.get("episode_id") or 0), slot=str(ep.get("slot") or ""))
    tts_lang = _infer_episode_tts_lang(ep, scenes)
    eff_ep = ep if (not tts_lang or ep.get("tts_lang")) else {**ep, "tts_lang": tts_lang}
    ep_voice, ep_role = resolve_episode_voice_profile(eff_ep)
    scene_voices = [_resolve_scene_voice(sc, ep_voice, ep_role, tts_lang) for sc in scenes]
    tts_pref = str(ep.get("tts_provider") or "").strip() or None
    explicit_ep_voice = str(ep.get("tts_voice") or "").strip()
    channel_def_voice = str(ep.get("_channel_default_voice") or "").strip()
    if (
        not tts_pref
        and explicit_ep_voice
        and explicit_ep_voice != channel_def_voice
        and is_edge_tts_voice_name(explicit_ep_voice)
    ):
        tts_pref = "edge_tts"
    tts = get_tts_provider(preferred=tts_pref, lang=tts_lang, voice=ep_voice, gender=ep_role,
                           gemini_api_key=gemini_api_key)
    active_tts_name = tts.name
    used_voices: list[str] = []

    if tts.name == "gemini" and hasattr(tts, "synthesize_turns"):
        turns: list[dict[str, Any]] = []
        reveal_turn = min(len(scenes), max(5, (len(scenes) // 2) + 2))
        for idx, sc in enumerate(scenes, start=1):
            narr = sc["narration"].strip()
            if idx == reveal_turn:
                narr = f"<short pause> {narr}"
            style = str(sc.get("delivery") or _SCENE_DEFAULT_STYLES[min(idx - 1, len(_SCENE_DEFAULT_STYLES) - 1)]).strip()
            turns.append({"text": narr, "style": style})
        raw_speech = audio_dir / "full_speech.wav"
        gem_voice = _resolve_gemini_voice(eff_ep, ep_role, tts_lang)
        try:
            res = tts.synthesize_turns(turns, raw_speech, voice=gem_voice)
            used_voices.append(res.voice)
            speech = trim_silence(decode_to_mono_f32(raw_speech))
            aligned_words, scene_bounds = _align_audio_to_scenes_and_words(speech, scenes, tts_lang)
            return speech, aligned_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or gem_voice, scene_bounds
        except Exception as tts_exc:
            log.warning("Gemini TTS failed (%s); falling back to per-scene edge_tts.", tts_exc)
            active_tts_name = "edge_tts (fallback)"
            speech, exact_words, used_voices, scene_bounds = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
            return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice, scene_bounds

    if tts.name == "edge_tts":
        speech, exact_words, used_voices, scene_bounds = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
        return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice, scene_bounds

    full_text = " ".join(sc["narration"].strip() for sc in scenes)
    raw_speech = audio_dir / "full_speech.mp3"
    try:
        res = tts.synthesize(full_text, raw_speech)
        used_voices.append(res.voice)
        speech = trim_silence(decode_to_mono_f32(raw_speech))
        return speech, None, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice, None
    except Exception as tts_exc:
        log.warning("Primary TTS '%s' failed (%s); falling back to edge_tts.", tts.name, tts_exc)
        active_tts_name = "edge_tts (fallback)"
        speech, exact_words, used_voices, scene_bounds = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
        return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice, scene_bounds


def smooth_duck_gain(
    voice_mono: np.ndarray,
    duck: float = 0.28,
    threshold: float = 0.022,
    lookahead_sec: float = 0.065,
) -> np.ndarray:
    """Per-sample music gain: lookahead RMS speech detector with fast attack and smooth release."""
    n = len(voice_mono)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    hop = 441  # 10 ms
    hop_sec = hop / SAMPLE_RATE
    n_frames = max(1, n // hop)
    frames = voice_mono[: n_frames * hop].reshape(n_frames, hop)
    rms_env = np.sqrt(np.mean(frames**2, axis=1))
    activity = np.clip((rms_env - threshold) / max(1e-4, threshold * 2.2), 0.0, 1.0)
    la_frames = int(round(lookahead_sec / hop_sec))
    if la_frames > 0 and len(activity) > la_frames:
        activity = np.concatenate((activity[la_frames:], np.zeros(la_frames, dtype=np.float32)))
    a_att = 1.0 - np.exp(-hop_sec / 0.032)
    a_rel = 1.0 - np.exp(-hop_sec / 0.200)
    smoothed = np.empty_like(activity)
    s = 0.0
    for k, a in enumerate(activity):
        s += (a_att if a > s else a_rel) * (a - s)
        smoothed[k] = s
    gain_frames = 1.0 - (1.0 - duck) * np.clip(smoothed, 0.0, 1.0)
    xp = (np.arange(n_frames) + 0.5) * hop
    return np.interp(np.arange(n), xp, gain_frames).astype(np.float32)


def _run_ffmpeg_quiet(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", *args], capture_output=True, text=True)


def loudnorm_two_pass(in_wav: Path, out_wav: Path) -> dict[str, Any]:
    """EBU R128 normalise to -14 LUFS / -1.5 dBTP / LRA 11 (measured pass + linear apply pass)."""
    t = LOUDNESS_TARGET
    base = f"loudnorm=I={t['I']}:TP={t['TP']}:LRA={t['LRA']}"
    meas = _run_ffmpeg_quiet(["-i", str(in_wav), "-af", f"{base}:print_format=json", "-f", "null", "-"])
    stats: dict[str, Any] = {}
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", meas.stderr or "", re.S)
    if m:
        try:
            stats = json.loads(m.group(0))
        except Exception:
            stats = {}
    if stats and stats.get("input_i") not in (None, "-inf"):
        af = (
            f"{base}:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:measured_LRA={stats['input_lra']}"
            f":measured_thresh={stats['input_thresh']}:offset={stats['target_offset']}:linear=true:print_format=summary"
        )
    else:
        af = base
    res = _run_ffmpeg_quiet(["-y", "-i", str(in_wav), "-af", af, "-ar", str(SAMPLE_RATE), "-ac", "2", str(out_wav)])
    if res.returncode != 0 or not out_wav.is_file():
        raise RuntimeError(f"loudnorm failed: {(res.stderr or '')[-300:]}")
    return {"input_lufs": stats.get("input_i"), "input_tp": stats.get("input_tp"), "two_pass": bool(stats)}


def _atempo(speech: np.ndarray, tempo: float, audio_dir: Path) -> np.ndarray:
    tag = uuid.uuid4().hex[:10]
    wav_in = audio_dir / f"tmp_speed_in_{tag}.wav"
    wav_out = audio_dir / f"tmp_speed_out_{tag}.wav"
    write_wav_stereo(wav_in, np.column_stack([speech, speech]))
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(wav_in), "-filter:a", f"atempo={tempo:.4f}", str(wav_out)],
            check=True,
        )
        return decode_to_mono_f32(wav_out)
    finally:
        wav_in.unlink(missing_ok=True)
        wav_out.unlink(missing_ok=True)


def _set_final_hook(ep: dict[str, Any], scenes: list[dict[str, Any]], logger: Any) -> str:
    """`ep["hook"]` must equal the spoken scene-1 narration so description/caption/hook_framework match the video."""
    hook_line = str((scenes[0] if scenes else {}).get("narration") or ep.get("hook") or "").strip()
    if hook_line:
        if ep.get("hook") and str(ep["hook"]).strip() != hook_line:
            ep["hook_seed"] = ep.get("hook_seed") or ep["hook"]
            ep["hook_changed"] = True
        ep["hook"] = hook_line
    return hook_line


def generate_episode(ep: dict[str, Any]) -> Path:
    """Generate a full 1080x1920 MP4 for `ep` and return the output MP4 path."""
    ep_id = int(ep["episode_id"])
    slot = ep["slot"]
    logger = get_logger("episode_generator", episode_id=ep_id, slot=slot)
    work_dir = EPISODES_WORK_DIR / f"ep_{ep_id}"
    audio_dir = work_dir / "audio"
    scenes_dir = work_dir / "scenes"
    audio_dir.mkdir(parents=True, exist_ok=True)

    out_mp4 = REPO_ROOT / episode_media_rel(ep, "video")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Generating Ep %s (%s): %s", ep_id, slot, ep.get("title"))

    visual_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="visuals")
    try:
        # 1. Script via curated `script_override` (7-12 scenes) or LLM JSON + deterministic Content Brain critic
        with stage_timer("episode.script", logger, ep_id, slot) as meta:
            override = ep.get("script_override")
            min_sc = int(SCRIPT_SPEC.get("min_scenes", 7))
            max_sc = int(SCRIPT_SPEC.get("max_scenes", 12))
            if isinstance(override, list) and min_sc <= len(override) <= max_sc:
                llm_scenes, llm_src = override, "script_override"
            else:
                llm_scenes, llm_src = _llm_generate_script(ep)
            if not llm_scenes:
                raise EpisodePostponeError(
                    "LLM script generation failed (Groq & Gemini unavailable); postponing instead of using static template."
                )
            if llm_src == "script_override":
                micro_report = score_micro_critics(ep, llm_scenes)
                if micro_report.get("passed", False):
                    scenes = llm_scenes
                    brain_meta = {
                        "overall_score": micro_report.get("overall_score"),
                        "upgraded": False,
                        "source": "deterministic_pre_script",
                    }
                else:
                    scenes, brain_meta = critique_and_upgrade_script(ep, llm_scenes)
                    recheck = score_micro_critics(ep, scenes)
                    if not recheck.get("passed", False):
                        raise EpisodePostponeError(
                            f"script_override failed micro-critic gate ({recheck.get('overall_score')}/"
                            f"{recheck.get('min_score')}) even after repair."
                        )
                    ep["script_override"] = scenes
            else:
                scenes, brain_meta = critique_and_upgrade_script(ep, llm_scenes)
                ep["script_override"] = scenes
            meta["source"] = llm_src
            meta["scene_count"] = len(scenes)
            meta["brain_score"] = brain_meta.get("overall_score")
            meta["brain_upgraded"] = brain_meta.get("upgraded", False)
            meta["brain_source"] = brain_meta.get("source", "none")
            ep["llm_source"] = llm_src
            ep["critic_score"] = brain_meta.get("overall_score")
            hook_line = _set_final_hook(ep, scenes, logger)
            if not str(ep.get("hook_framework") or "").strip():
                resolved_hf = classify_hook_framework({**ep, "hook": hook_line, "script_override": scenes})
                if (
                    (not resolved_hf or resolved_hf in {"other", "general", "direct_statement"})
                    and str(ep.get("sunday_target_hook") or "").strip()
                ):
                    resolved_hf = str(ep["sunday_target_hook"]).strip()
                if resolved_hf:
                    ep["hook_framework"] = resolved_hf
            meta["hook_framework"] = ep.get("hook_framework")

        # 2. Start scene visuals in the background (independent of audio) so they overlap TTS + alignment.
        visual_future = visual_pool.submit(_render_scenes_for_episode, ep, scenes, scenes_dir)

        # 3. TTS voiceover (Gemini 3.8 expressive turns or per-scene Edge-TTS prosody) -> clarity-EQ'd dry speech
        with stage_timer("episode.tts", logger, ep_id, slot) as meta:
            speech, exact_words, active_tts_name, active_voice_summary, scene_bounds = _apply_voice_and_edge_tts(
                ep, scenes, audio_dir, logger=logger
            )
            speech = _apply_voice_clarity_eq(speech)
            speech_dur = len(speech) / SAMPLE_RATE

            # Keep duration inside the high-retention window: speed up very long reads (>38s) a little...
            tempo = 1.0
            if speech_dur > 38.0:
                tempo = min(1.35, speech_dur / 34.0)
            # ...and, when a read is too short for the 24s channel floor, slow it slightly (<= 7%) before padding.
            elif VOICE_OFFSET_SEC + speech_dur + TAIL_SEC < MIN_VIDEO_SEC:
                tempo = max(0.93, speech_dur / (MIN_VIDEO_SEC - VOICE_OFFSET_SEC - TAIL_SEC))
            if abs(tempo - 1.0) > 1e-3:
                speech = _atempo(speech, tempo, audio_dir)
                if exact_words:
                    exact_words = [{**w, "start": round(w["start"] / tempo, 3), "end": round(w["end"] / tempo, 3)} for w in exact_words]
                if scene_bounds:
                    scene_bounds = [round(b / tempo, 3) for b in scene_bounds]
                speech_dur = len(speech) / SAMPLE_RATE

            # Dead air is only added when still below the channel's 24s floor after the gentle slow-down.
            total_dur = max(MIN_VIDEO_SEC, VOICE_OFFSET_SEC + speech_dur + TAIL_SEC)
            n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
            voice_buf = np.zeros((n_samples, 2), dtype=np.float32)
            speech_leveled = _normalize_active_speech_rms(speech, target_rms=0.185, max_peak=0.86)
            add_stereo(voice_buf, speech_leveled, VOICE_OFFSET_SEC, pan=0.0)

            dry_wav = audio_dir / "speech_dry.wav"  # voice only (no music/SFX) -> clean input for Whisper
            write_wav_stereo(dry_wav, voice_buf)
            if exact_words:
                exact_words = [
                    {**w, "start": round(w["start"] + VOICE_OFFSET_SEC, 3), "end": round(w["end"] + VOICE_OFFSET_SEC, 3)}
                    for w in exact_words
                ]
            if scene_bounds and len(scene_bounds) == len(scenes) + 1:
                scene_bounds = [0.0] + [round(b + VOICE_OFFSET_SEC, 3) for b in scene_bounds[1:-1]] + [round(total_dur, 3)]
            meta["tts_provider"] = active_tts_name
            meta["tts_voice"] = active_voice_summary
            meta["duration_sec"] = round(total_dur, 2)
            meta["word_timing"] = (
                "gemini_turn_aligned"
                if (exact_words and active_tts_name == "gemini")
                else ("edge_wordboundary" if exact_words else "whisper")
            )

        # 4. Word timeline -> scene boundaries & kinetic captions (exact/turn-aligned, Whisper fallback with sanity guard)
        with stage_timer("episode.word_sync", logger, ep_id, slot) as meta:
            sub_style = _resolve_subtitle_style(ep)
            if exact_words:
                words = exact_words
                words_for_export = words
                if sub_style == "telugu" and any(bool(w.get("tenglish_mapped")) for w in words):
                    pre_timeline = _compute_scene_timeline(words, scenes, total_dur, scene_bounds=scene_bounds)
                    te_words = _remap_tenglish_words_to_telugu(words, scenes, pre_timeline)
                    if te_words:
                        words_for_export = te_words
                serializable_words = [
                    {k: v for k, v in w.items() if k != "tenglish_mapped"}
                    for w in words_for_export
                ]
                backend_label = "gemini-turn-aligned" if active_tts_name == "gemini" else "edge-tts-wordboundary"
                (audio_dir / "whisper_words.json").write_text(
                    json.dumps({"backend": backend_label, "words": serializable_words}, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                (audio_dir / "whisper_words.srt").write_text(build_srt_chunks(serializable_words), encoding="utf-8")
                meta["backend"] = backend_label
            else:
                eff_lang = _infer_episode_tts_lang(ep, scenes)
                whisper_lang = (
                    REGIONAL_INDIAN_EDGE_VOICES.get(normalize_edge_lang(eff_lang), {}).get("whisper_lang")
                    if eff_lang
                    else None
                )
                w_res = transcribe_word_timestamps(
                    audio_path=dry_wav,
                    out_json=audio_dir / "whisper_words.json",
                    out_srt=audio_dir / "whisper_words.srt",
                    language=whisper_lang,
                )
                words = w_res.get("words", [])
                if not _whisper_words_look_sane(words, scenes, total_dur):
                    logger.warning(
                        "Whisper returned degenerate alignment (%d words); falling back to pause-DP scene alignment.",
                        len(words),
                    )
                    dp_words, dp_bounds = _align_audio_to_scenes_and_words(speech, scenes, eff_lang)
                    words = [
                        {**w, "start": round(w["start"] + VOICE_OFFSET_SEC, 3), "end": round(w["end"] + VOICE_OFFSET_SEC, 3)}
                        for w in dp_words
                    ]
                    scene_bounds = [0.0] + [round(b + VOICE_OFFSET_SEC, 3) for b in dp_bounds[1:-1]] + [round(total_dur, 3)]
                    meta["backend"] = "pause-dp-fallback"
                else:
                    meta["backend"] = w_res.get("backend")
            timeline_scenes, sub_cards = _build_kinetic_subtitles_from_words(
                words, scenes, total_dur, scene_bounds=scene_bounds, subtitle_style=sub_style
            )
            meta["word_count"] = len(words)

        # 5. Mix: music (per-episode preset) smooth-ducked under speech, SFX on the REAL scene timeline, loudnorm
        with stage_timer("episode.mix", logger, ep_id, slot) as meta:
            sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
            rev_idx = min(len(timeline_scenes) - 1, max(4, (len(timeline_scenes) // 2) + 1)) if len(timeline_scenes) > 7 else min(len(timeline_scenes) - 1, 4)
            n_tl = len(timeline_scenes)
            for idx, sc in enumerate(timeline_scenes, start=1):
                if idx == 1:
                    sfx_id = 1
                elif idx == n_tl:
                    sfx_id = 7
                elif idx == rev_idx + 1:
                    sfx_id = 5
                elif idx <= 6:
                    sfx_id = idx
                else:
                    continue
                add_scene_sfx(sfx_buf, sfx_id, float(sc["start"]), float(sc["duration"]))
            preset = select_bgm_preset(ep)
            music_buf = _shape_bgm_vocal_pocket(
                build_background_music(total_dur, seed=f"{ep_id}:{ep.get('series_key') or ep.get('series') or ''}", preset=preset)
            )
            duck_gain = smooth_duck_gain(voice_buf[:, 0])
            # Momentary dramatic BGM dip right before the mid-story reveal so the twist lands cleanly
            if len(timeline_scenes) >= 5:
                rev_t = float(timeline_scenes[rev_idx]["start"])
                i0 = max(0, int((rev_t - 0.35) * SAMPLE_RATE))
                i1 = min(n_samples, int((rev_t + 0.08) * SAMPLE_RATE))
                if i1 > i0:
                    dip = 1.0 - 0.65 * np.hanning(i1 - i0).astype(np.float32)
                    duck_gain[i0:i1] *= dip
            mixed = voice_buf + music_buf * duck_gain[:, None] * 0.27 + sfx_buf * 0.30
            m_peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
            if m_peak > 0.94:
                mixed = np.where(np.abs(mixed) > 0.94, np.sign(mixed) * (0.94 + 0.04 * np.tanh((np.abs(mixed) - 0.94) / 0.08)), mixed)
            full_wav = audio_dir / "full_audio.wav"
            write_wav_stereo(full_wav, mixed)
            norm_wav = audio_dir / "full_audio_norm.wav"
            try:
                ln = loudnorm_two_pass(full_wav, norm_wav)
                meta.update({f"loudnorm_{k}": v for k, v in ln.items()})
            except Exception as ln_exc:
                logger.warning("loudnorm failed (%s); using un-normalised mix.", ln_exc)
                norm_wav = full_wav
            ep["bgm_preset"] = preset
            meta["bgm_preset"] = preset

        # 6. Real per-scene images (generated concurrently in the background since step 2)
        with stage_timer("episode.visuals", logger, ep_id, slot) as meta:
            visual_used = visual_future.result()
            meta["visual_provider"] = visual_used
            meta["scene_count"] = len(scenes)
            ep["visual_source"] = visual_used
        print(f"  [episode_generator] Visuals={visual_used}, TTS={active_tts_name} ({active_voice_summary}), duration={total_dur:.2f}s")

        # 7. FFmpeg 1080x1920 render (instant 0.0s motion hook, zero static mascot cutouts)
        with stage_timer("episode.ffmpeg_render", logger, ep_id, slot) as meta:
            scene_tracks = _load_scene_visual_tracks(scenes_dir, scenes)
            sparkles = SparkleField()
            watermark = load_watermark()
            skey = resolve_series_key(ep)
            mascot_enabled = (skey in EXPLAINER_SERIES_KEYS) and parse_strict_bool(
                ep.get("use_mascot"), default=False
            )
            mascot_bgra = load_mascot({**ep, "series_key": skey}) if mascot_enabled else None
            guess_prompt_text = _resolve_guess_prompt(ep)
            cheat_sheet_data = _normalize_cheat_sheet(ep.get("cheat_sheet"), ep)
            ep["guess_prompt"] = guess_prompt_text
            ep["cheat_sheet"] = cheat_sheet_data
            guess_card = render_guess_prompt_rgba(guess_prompt_text, width=820)
            cheat_card = render_cheat_sheet_card_rgba(cheat_sheet_data, width=820)
            gp_x = GUESS_PROMPT_SAFE_BOX[0] + max(
                0, (GUESS_PROMPT_SAFE_BOX[2] - GUESS_PROMPT_SAFE_BOX[0] - guess_card.shape[1]) // 2
            )
            gp_y = GUESS_PROMPT_SAFE_BOX[1] + max(
                0, (GUESS_PROMPT_SAFE_BOX[3] - GUESS_PROMPT_SAFE_BOX[1] - guess_card.shape[0]) // 2
            )
            cs_x = CHEAT_SHEET_SAFE_BOX[0] + max(
                0, (CHEAT_SHEET_SAFE_BOX[2] - CHEAT_SHEET_SAFE_BOX[0] - cheat_card.shape[1]) // 2
            )
            cs_y = CHEAT_SHEET_SAFE_BOX[1] + max(
                0, (CHEAT_SHEET_SAFE_BOX[3] - CHEAT_SHEET_SAFE_BOX[1] - cheat_card.shape[0]) // 2
            )
            guess_idx = min(4, max(0, len(timeline_scenes) - 2))
            gp_sc = timeline_scenes[guess_idx]
            gp_start = float(gp_sc["start"])
            gp_end = min(float(gp_sc["end"]), max(gp_start + 0.4, total_dur - 1.6))
            gp_fade = min(0.15, max(0.05, (gp_end - gp_start) * 0.35))
            cs_start = max(0.0, total_dur - 1.5)
            cs_fade_in = 0.18
            total_frames = int(round(total_dur * FPS))
            ffmpeg_log = work_dir / "ffmpeg.log"

            cmd = [
                "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "pipe:0", "-i", str(norm_wav),
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-tune", "animation", "-profile:v", "high",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                "-shortest", "-movflags", "+faststart", str(out_mp4),
            ]
            with open(ffmpeg_log, "w", encoding="utf-8") as log_f:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
                assert proc.stdin is not None
                for f_idx in range(total_frames):
                    t = f_idx / FPS
                    cur_idx = len(timeline_scenes) - 1
                    for idx, sc in enumerate(timeline_scenes):
                        if t < sc["end"]:
                            cur_idx = idx
                            break
                    sc = timeline_scenes[cur_idx]
                    frame = _sample_scene_frame(
                        scene_tracks[sc["id"]], sc["id"], (t - sc["start"]) / max(0.001, sc["duration"])
                    )
                    if cur_idx < len(timeline_scenes) - 1:
                        time_to_end = sc["end"] - t
                        if 0.0 <= time_to_end < TRANSITION_SEC:
                            nxt = timeline_scenes[cur_idx + 1]
                            nxt_frame = _sample_scene_frame(
                                scene_tracks[nxt["id"]], nxt["id"], max(0.0, (t - nxt["start"]) / max(0.001, nxt["duration"]))
                            )
                            frame = cv2.addWeighted(
                                nxt_frame, 1.0 - (time_to_end / TRANSITION_SEC), frame, time_to_end / TRANSITION_SEC, 0
                            )
                    frame = apply_opening_hook_burst(frame, t, burst_sec=0.30)
                    frame = draw_living_motion_overlays(
                        frame,
                        t,
                        scene_id=int(sc["id"]),
                        scene_age=max(0.0, t - sc["start"]),
                        series_key=str(ep.get("series_key") or ep.get("series") or ""),
                        style="tiny_genius",
                    )
                    sparkles.draw(frame, t)
                    overlay_watermark(frame, watermark)
                    if mascot_bgra is not None:
                        overlay_mascot(frame, mascot_bgra, t)
                    if gp_start <= t <= gp_end:
                        gp_in = (t - gp_start) / gp_fade
                        gp_out = (gp_end - t) / gp_fade
                        gp_alpha = ease_in_out(min(1.0, gp_in, gp_out))
                        overlay_rgba_card(frame, guess_card, gp_x, gp_y, opacity=gp_alpha)
                    if t >= cs_start:
                        cs_alpha = ease_in_out(min(1.0, (t - cs_start) / cs_fade_in))
                        overlay_rgba_card(frame, cheat_card, cs_x, cs_y, opacity=cs_alpha)
                    for s_start, s_end, card in sub_cards:
                        if s_start <= t <= s_end:
                            overlay_subtitle(frame, card, t - s_start)
                            break
                    proc.stdin.write(frame.tobytes())
                proc.stdin.close()
                ret = proc.wait()
            if ret != 0:
                raise RuntimeError(f"FFmpeg failed ({ret}): {ffmpeg_log.read_text(encoding='utf-8', errors='replace')[:500]}")

            probe = subprocess.run(
                [
                    "ffprobe", "-v", "error", "-show_entries",
                    "format=duration,size:stream=codec_type,width,height", "-of", "json", str(out_mp4),
                ],
                capture_output=True, text=True, check=True,
            )
            p_info = json.loads(probe.stdout)
            meta["output"] = str(out_mp4.relative_to(REPO_ROOT))
            meta["size_bytes"] = int(p_info["format"]["size"])
            meta["duration_sec"] = round(float(p_info["format"]["duration"]), 2)
        return out_mp4
    except Exception as exc:
        logger.exception("Episode generation failed for Ep %s (%s): %s", ep_id, slot, exc)
        log_event("episode.generate", episode_id=ep_id, slot=slot, status="error", details={"error": str(exc)})
        raise
    finally:
        visual_pool.shutdown(wait=False)
