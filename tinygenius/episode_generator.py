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

import difflib
import hashlib
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from core.shared.whisper_align import build_srt_chunks
from tinygenius.content_brain import (
    SCRIPT_SPEC,
    build_script_brain_context,
    build_visual_brain_context,
    classify_hook_framework,
    critique_and_upgrade_script,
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
    FPS,
    OUT_H,
    OUT_W,
    TRANSITION_SEC,
    SparkleField,
    apply_opening_hook_burst,
    draw_living_motion_overlays,
    load_watermark,
    overlay_subtitle,
    overlay_watermark,
    render_subtitle_rgba,
    sample_ken_burns,
)
from tinygenius.tts_providers import EdgeTTSProvider, get_tts_provider, resolve_edge_tts_voice
from tinygenius.visual_fetcher import (
    fetch_nasa_video_broll,
    fetch_scene_media,
    generate_cloudflare_scene_image,
    generate_gemini_scene_image,
    has_scene_visual_detail,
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
LOUDNESS_TARGET = {"I": -14.0, "TP": -1.5, "LRA": 11.0}

_FEMALE_TOPIC_RE = re.compile(
    r"\b(maa\s+durga|saraswati|lakshmi|parvati|devi\s+maa|rani|lakshmibai|queen)\b",
    re.IGNORECASE,
)
_MALE_TOPIC_RE = re.compile(
    r"\b(ganesha|hanuman|krishna|shiva|prahlad|rama|vishnu|buddha|aryabhata|brahmagupta|"
    r"ashoka|chanakya|shivaji|tansen|sushruta|raman|garrett\s+morgan|king|emperor|gauss|11-year-old)\b",
    re.IGNORECASE,
)
_INDIA_TOPIC_RE = re.compile(
    r"\b(india|indian|harappa|nalanda|konark|ellora|hampi|jaipur|delhi|meghalaya|"
    r"sindhudurg|chandrayaan|panchatantra|rani\s+ki\s+vav|chaturanga)\b",
    re.IGNORECASE,
)


def resolve_episode_voice_profile(ep: dict[str, Any]) -> tuple[str, str]:
    """Select `(voice_name, gender_role)` for a Tiny Genius episode.

    Edge-TTS is the pinned default provider, so the brand voice stays consistent: female/most episodes use
    `en-IN-NeerjaNeural` (with `en-GB-SoniaNeural` as secondary female) and male-focused stories use
    `en-US-ChristopherNeural`, unless `tts_voice`/`voice_gender` is set explicitly on the episode.
    """
    explicit_voice = str(ep.get("tts_voice") or "").strip()
    if explicit_voice:
        low_v = explicit_voice.lower()
        if "christopher" in low_v or "male" in low_v and "female" not in low_v:
            return explicit_voice, "male"
        if "sonia" in low_v:
            return explicit_voice, "secondary"
        return explicit_voice, "primary"

    tts_lang = str(ep.get("tts_lang") or "").strip() or None
    explicit_gender = str(ep.get("voice_gender") or "").strip().lower()
    if explicit_gender in {"male", "alternate", "christopher"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="male")
        return voice, "male"
    if explicit_gender in {"secondary", "female_alt", "sonia"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="secondary")
        return voice, "secondary"
    if explicit_gender in {"female", "primary", "neerja"}:
        voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="primary")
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

    voice, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender=role)
    return voice, role


def _resolve_scene_voice(sc: dict[str, Any], default_voice: str, default_role: str, tts_lang: str | None) -> str:
    raw = str(sc.get("voice_gender") or sc.get("speaker") or "").strip().lower()
    if not raw:
        return default_voice
    if raw in {"male", "boy", "man", "narrator_male", "christopher", "maindoodle", "hyperfriend", "chillfriend", "zink", "boing", "pebble"}:
        v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="male")
        return v
    if raw in {"secondary", "female_alt", "sonia", "inventorfriend", "spark"}:
        v, _, _ = resolve_edge_tts_voice(lang=tts_lang, gender="secondary")
        return v
    if raw in {"female", "girl", "woman", "neerja", "calmfriend", "plum"}:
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


def _parse_script_payload(parsed: Any) -> tuple[list[Any] | None, dict[str, Any]]:
    """Accept a bare 7-scene JSON array (legacy) or `{"scenes": [...], "quiz_question": ..., "keywords": [...]}`."""
    if isinstance(parsed, dict):
        scenes = parsed.get("scenes")
        extras = {k: parsed.get(k) for k in ("quiz_question", "keywords")}
        return (scenes if isinstance(scenes, list) else None), extras
    if isinstance(parsed, list):
        return parsed, {}
    return None, {}


def _llm_generate_script(ep: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
    """Generate the 7-scene script. Side effect: stores `quiz_question` / `script_keywords` on `ep` when produced."""
    visual_mode = str(ep.get("visual_mode") or "storybook_ai")
    is_explainer = visual_mode == "explainer_mascot"
    script_brain_ctx = build_script_brain_context(ep)
    visual_brain_ctx = build_visual_brain_context(ep)
    skey = str(ep.get("series_key") or ep.get("series") or "").lower()
    is_devotional = "devotional" in skey or "god" in skey or "devi" in skey
    category = str(ep.get("topic_category") or ("god" if is_devotional else "")).strip().lower()

    system_prompt = (
        "You are a viral children's YouTube Shorts story director whose videos get millions of views. "
        "You NEVER write dry textbook encyclopedia facts. You turn every single topic into a gripping, "
        "character-driven mini-story with emotion, surprise, vivid sensory detail, and crystal-clear 4-to-10-year-old language."
    )

    story_technique = (
        "- Frame it as a reverent, emotionally vivid 7-beat hero drama: drop immediately into the sharpest moment of challenge, "
        "courage, or tender divine wit so kids feel awe and warmth."
        if is_devotional
        else "- Turn the subject into a playful CHARACTER STORY or MINI-RIVALRY with emotion/dialogue! "
        "(Example style: instead of listing nutrition facts about onions, two crying onions argue underground: "
        "'Wait—why do I make everyone cry way more than you?!'). Give objects, animals, numbers, or inventors vivid feelings, surprises, or friendly conflict!"
    )

    visual_instruction = (
        "- Each scene's `visual_prompt` must describe an expressive 2D cartoon confrontation, character reaction, or animated diagram "
        "(big expressive eyes, dramatic speed lines, side-by-side VS comparison, zoomed cross-section, ZERO long text inside art)."
        if is_explainer
        else "- Each scene's `visual_prompt` must describe vivid 2D cartoon/storybook storytelling art with clear character emotion, "
        "expressive faces, dynamic camera close-ups vs wide shots, and dramatic action (ZERO embedded text)."
    )

    lo_s, hi_s = SCRIPT_SPEC["words_per_scene"]
    lo_t, hi_t = SCRIPT_SPEC["total_words"]
    ctx_parts = [
        str(ep.get("daily_context_block") or "").strip(),
        (f"Why this topic is timely today: {ep['daily_context']}" if str(ep.get("daily_context") or "").strip() else ""),
    ]
    ctx_text = "\n".join(p for p in ctx_parts if p)
    rules_extra = _CATEGORY_RULES.get(category, "")

    prompt = (
        f"Write a high-retention {script_spec_line()} YouTube Short script for curious kids & families.\n"
        f"Title: {ep.get('title')}\nSeries: {ep.get('series')}\n"
        f"Hook Seed: {ep.get('hook')}\nCore Fact / Moral: {ep.get('takeaway')}\nVisual Seed: {ep.get('visual_idea')}\n\n"
        f"{script_brain_ctx}\n\n{visual_brain_ctx}\n\n"
        + (f"{ctx_text}\n(Weave today's context in ONLY if it fits naturally; never invent facts.)\n\n" if ctx_text else "")
        + "Storytelling & Retention Rules (what separates viral storytellers from flat reading):\n"
        "- Scene 1 (0.0s Sensory/Personal Question Hook — MANDATORY): Drop straight into an immediate mystery, weird sensory contrast, or impossible number in 7-13 words ending with '?'. BANNED openers: 'Long ago...', 'In ancient times...', 'Have you heard...', or textbook definitions.\n"
        f"{story_technique}\n"
        "- Scene 2 MUST continue the story/action — NEVER write a dry dictionary definition like 'A black hole is a giant star...'. Put a character, creature, or object in trouble or motion.\n"
        "- RHYTHMIC CONTRAST (MANDATORY): Mix 9-14 word story beats with at least ONE sharp 3-5 word tension/punch line (e.g., 'Nobody touched it.', 'Then everything stopped.', 'Except one tiny catch.') so the narration breathes like a real storyteller.\n"
        "- SHOW IN VISUAL, TELL IN STORY: NEVER read picture colors or background details out loud (never 'purple-gold whirlwinds swirl'). Put visual details in `visual_prompt`, and tell the meaning/emotion/action in `narration`.\n"
        f"- Total spoken length: {lo_t}-{hi_t} words across 7 scenes ({lo_s}-{hi_s} words/scene), Grade-5/6 everyday words (zero >=12-letter textbook jargon).\n"
        "- Scene 4 or Scene 5: Deliver a jaw-dropping 'Wait—what?!' twist kids repeat at school, with a dramatic pause right before the reveal.\n"
        "- Per-scene `delivery` (2-4 words acting note for voiceover, e.g. 'curious, leaning in', 'suspenseful whisper', 'excited gasp', 'warm wonder') and `pause_after_sec` (0.10-0.16s fast cut, 0.40-0.50s right before the reveal).\n"
        f"{visual_instruction}\n"
        "- Each scene MUST have a unique 2-4 word `image_query`.\n"
        "- Scene 7 (Saveable Payoff & Rewatch/Comment Loop): End with one vivid parent/kid A-vs-B challenge or visual-clue rewatch question ending in '?' (never generic 'like and subscribe').\n"
        + (f"{rules_extra}\n" if rules_extra else "")
        + "Also write `quiz_question`: ONE topic-specific A-or-B comment prompt for this exact topic (<=170 chars, "
        "start with an emoji, name the two options, end with 'Comment A or B!'), and `keywords`: 4-6 lowercase search keywords "
        "that actually appear in your script.\n"
        'Return ONLY a valid JSON object: {"scenes": [7 objects with keys id (1..7), title, narration, delivery, pause_after_sec, image_query, visual_prompt], '
        '"quiz_question": "...", "keywords": ["..."]}'
    )
    parsed, src = generate_json_best(
        prompt,
        system_prompt=system_prompt,
        timeout=65,
        max_tokens=3800,
        temperature=0.82,
        reasoning_effort="medium",
        expect_type=(dict, list),
        retries=1,
    )
    raw_scenes, extras = _parse_script_payload(parsed)
    if not isinstance(raw_scenes, list) or len(raw_scenes) != 7:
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
        if pause_val is not None:
            sc_obj["pause_after_sec"] = round(pause_val, 2)
        out.append(sc_obj)
    quiz = str(extras.get("quiz_question") or "").strip()
    if quiz and 12 <= len(quiz) <= 260 and re.search(r"\bA\b", quiz) and re.search(r"\bB\b", quiz):
        ep["quiz_question"] = quiz
    kws = [str(k).strip().lower() for k in (extras.get("keywords") or []) if str(k).strip()][:6]
    if kws:
        ep["script_keywords"] = kws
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


def _render_scenes_for_episode(ep: dict[str, Any], scenes: list[dict[str, Any]], scenes_dir: Path) -> str:
    """Generate/fetch real per-scene images for all 7 scenes (no static templates or blank gradients).

    Scene 1 is produced first (it is the continuity reference); scenes 2..N run on `VISUAL_WORKERS` threads.
    Finished scenes are cached (prompt-hash manifest) so a retry after a partial failure only regenerates the
    missing ones instead of deleting everything.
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
    used_urls: set[str] = set()
    sources: dict[int, str] = {}

    def _save_manifest() -> None:
        with manifest_lock:
            manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    reuse_cached_local = os.getenv("TINYGENIUS_REUSE_CACHED_SCENES", "0").strip().lower() in {"1", "true", "yes"}

    def _cached(scene: dict[str, Any]) -> bool:
        sid = int(scene["id"])
        dst = scenes_dir / f"scene_{sid}.png"
        entry = manifest.get(str(sid)) or {}
        if reuse_cached_local and has_scene_visual_detail(dst):
            sources[sid] = str(entry.get("source") or "cached")
            return True
        if entry.get("hash") == _scene_prompt_hash(ep, scene) and has_scene_visual_detail(dst):
            sources[sid] = str(entry.get("source") or "cached")
            return True
        return False

    def _generate(scene: dict[str, Any], ref: Path | None) -> bool:
        sid = int(scene["id"])
        dst = scenes_dir / f"scene_{sid}.png"
        dst.unlink(missing_ok=True)
        src_name: str | None = None
        if generate_cloudflare_scene_image(ep, scene, dst, ref_image_path=ref) and has_scene_visual_detail(dst):
            src_name = "cloudflare_flux"
        elif generate_gemini_scene_image(ep, scene, dst) and has_scene_visual_detail(dst):
            src_name = "gemini_image"
        else:
            with fetch_lock:
                fetched = fetch_scene_media(ep, scene, dst, used_urls)
            if fetched and has_scene_visual_detail(dst):
                src_name = fetched
        if not src_name:
            dst.unlink(missing_ok=True)
            return False
        sources[sid] = src_name
        with manifest_lock:
            manifest[str(sid)] = {"hash": _scene_prompt_hash(ep, scene), "source": src_name}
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

    # Blend real $0 NASA video B-roll into mid-video scenes (3, 5) on Space episodes without touching cached art
    if os.getenv("TINYGENIUS_NASA_VIDEO_BROLL", "1").strip().lower() not in {"0", "false", "no"}:
        series_blob = f"{ep.get('series', '')} {ep.get('series_key', '')}".lower()
        if any(k in series_blob for k in ("space", "cosmos", "planet", "star")):
            for s in scenes:
                sid = int(s["id"])
                if sid not in (3, 5):
                    continue
                broll_dst = scenes_dir / f"scene_{sid}_broll.mp4"
                if broll_dst.is_file() and broll_dst.stat().st_size > 40_000:
                    sources[sid] = f"{sources.get(sid, 'cached')}+nasa_video"
                    continue
                if fetch_nasa_video_broll(ep, s, broll_dst, used_urls):
                    sources[sid] = f"{sources.get(sid, 'cached')}+nasa_video"

    return "+".join(sorted(set(sources.values())))


# ----------------------------------------------------------------------------------------------
# Timing: word timelines, scene boundaries, subtitles
# ----------------------------------------------------------------------------------------------
def _norm_tok(tok: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(tok).lower())


def align_boundaries_to_script(
    boundaries: list[dict[str, Any]],
    script_text: str,
    *,
    min_ratio: float = 0.9,
) -> list[dict[str, Any]] | None:
    """Attach script punctuation to Edge-TTS WordBoundary timings; None if the two token streams disagree."""
    if not boundaries:
        return None
    script_tokens = script_text.split()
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
    scene_tokens = [str(s.get("narration", "")).split() for s in scenes]
    flat = [_norm_tok(t) for toks in scene_tokens for t in toks]
    starts_flat: list[int] = []
    cum = 0
    for toks in scene_tokens:
        starts_flat.append(cum)
        cum += len(toks)
    w_norm = [_norm_tok(w.get("word", "")) for w in words]
    n_w = len(words)
    sm = difflib.SequenceMatcher(None, flat, w_norm, autojunk=False)
    amap: dict[int, int] = {}
    for blk in sm.get_matching_blocks():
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
    return out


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


def _build_kinetic_subtitles_from_words(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
) -> tuple[list[dict[str, Any]], list[tuple[float, float, np.ndarray]]]:
    """Exact scene boundaries (from word timings) + snappy 1-2 word pop-up subtitles."""
    bounds = scene_boundaries_from_words(words, scenes, total_dur)
    timeline: list[dict[str, Any]] = []
    for i, s in enumerate(scenes):
        st, en = bounds[i], bounds[i + 1]
        timeline.append({"id": s["id"], "title": s["title"], "start": st, "end": en, "duration": round(max(0.2, en - st), 3)})

    if not words:
        cards: list[tuple[float, float, np.ndarray]] = []
        for i, s in enumerate(scenes):
            toks = s["narration"].split()
            chunks = [" ".join(toks[j : j + 3]) for j in range(0, len(toks), 3)]
            seg = timeline[i]["duration"]
            cs = seg / max(1, len(chunks))
            for j, ch in enumerate(chunks):
                cards.append((timeline[i]["start"] + j * cs, timeline[i]["start"] + (j + 1) * cs, render_subtitle_rgba(ch, [])))
        return timeline, cards

    _SUBTITLE_STOPWORDS = frozenset({
        "about", "after", "again", "around", "because", "before", "being", "between",
        "could", "every", "first", "inside", "little", "other", "really", "since",
        "still", "their", "there", "these", "thing", "things", "those", "through",
        "under", "until", "where", "which", "while", "would",
    })
    sub_cards: list[tuple[float, float, np.ndarray]] = []
    idx = 0
    n_w = len(words)
    while idx < n_w:
        grp = words[idx : idx + 2]
        for k, w in enumerate(grp):
            if any(p in str(w["word"]) for p in (".", "!", "?", "—")):
                grp = grp[: k + 1]
                break
        text = " ".join(str(w["word"]).strip() for w in grp).strip()
        if text:
            cleaned = [str(w["word"]).strip(".,!?\"—'") for w in grp]
            highlights = [
                cw for cw in cleaned
                if any(ch.isdigit() for ch in cw) or (len(cw) >= 4 and cw.lower() not in _SUBTITLE_STOPWORDS)
            ][:1]
            start_t = max(0.0, float(grp[0]["start"]) - 0.04)
            end_t = min(total_dur, float(grp[-1]["end"]) + 0.12)
            sub_cards.append((start_t, end_t, render_subtitle_rgba(text, highlights)))
        idx += len(grp)
    return timeline, sub_cards


def _load_broll_frames(broll_mp4: Path, max_frames: int = 120) -> list[np.ndarray]:
    """Load vertical 1080x1920 NASA B-roll frames with baked bottom caption readability scrim."""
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
    """Load real NASA video B-roll or animated keyframe sequences when available, else still PNG."""
    out: dict[int, list[np.ndarray]] = {}
    for sc in scenes:
        sid = int(sc["id"])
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
        return sample_ken_burns(frames[0], scene_id, p)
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


def _apply_voice_clarity_eq(voice_mono: np.ndarray) -> np.ndarray:
    """Apply gentle broadcast vocal presence EQ & compression so speech cuts cleanly through BGM."""
    if len(voice_mono) == 0:
        return voice_mono
    raw_in = np.ascontiguousarray(voice_mono, dtype=np.float32).tobytes()
    af = "highpass=f=85,equalizer=f=3100:t=q:w=1.4:g=2.5,acompressor=threshold=-16dB:ratio=2.8:attack=10:release=120"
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
    except Exception:
        pass
    return voice_mono


_SCENE_DEFAULT_STYLES = (
    "curious, leaning in, hook listener right away",
    "lively storyteller building tension",
    "intrigued, conspiratorial, keeping pace brisk",
    "dramatic suspense, slightly hushed before the reveal",
    "amazed and energetic, delivering the big twist",
    "clear, warm, smiling wonder",
    "warm, playful curiosity inviting the child to guess",
)
_SCENE_EDGE_RATES = ("+4%", "+1%", "+2%", "-3%", "+4%", "+1%", "+0%")


def _scene_pause_after(sc: dict[str, Any], idx: int, total_scenes: int) -> float:
    raw = sc.get("pause_after_sec")
    if raw is not None:
        try:
            return max(0.08, min(0.65, float(raw)))
        except (TypeError, ValueError):
            pass
    if idx == total_scenes:
        return 0.0
    if idx == 4:
        return 0.42  # intentional breath right before the Scene 5 twist/reveal
    n_words = len(str(sc.get("narration") or "").split())
    if n_words <= 6:
        return 0.24  # let short punch lines land
    return 0.14


def _synthesize_edge_scenes(
    scenes: list[dict[str, Any]],
    scene_voices: list[str],
    tts_lang: str | None,
    audio_dir: Path,
) -> tuple[np.ndarray, list[dict[str, Any]] | None, list[str]]:
    """Synthesize Edge-TTS scene-by-scene with beat-aware prosody rates and storytelling pauses."""
    parts: list[np.ndarray] = []
    used_voices: list[str] = []
    exact_words: list[dict[str, Any]] = []
    cursor = 0.0
    ok_words = True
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
        sc_words = align_boundaries_to_script(sc_tts.last_word_boundaries, narr)
        if sc_words is None:
            ok_words = False
        else:
            for w in sc_words:
                exact_words.append(
                    {**w, "start": round(cursor + max(0.0, w["start"] - lead), 3), "end": round(cursor + max(0.0, w["end"] - lead), 3)}
                )
        parts.append(clip)
        cursor += len(clip) / SAMPLE_RATE
        gap_sec = _scene_pause_after(sc, idx, n_sc)
        if idx < n_sc and gap_sec > 0.01:
            gap = np.zeros(int(round(gap_sec * SAMPLE_RATE)), dtype=np.float32)
            parts.append(gap)
            cursor += len(gap) / SAMPLE_RATE
    speech = np.concatenate(parts) if parts else np.zeros(int(SAMPLE_RATE), dtype=np.float32)
    return speech, (exact_words if ok_words else None), used_voices


def _resolve_gemini_voice(role: str) -> str:
    override = os.getenv("GEMINI_TTS_VOICE", "").strip()
    if override and role == "primary":
        return override
    if role == "male":
        return "Achird"
    if role == "secondary":
        return "Leda"
    return override or "Sulafat"


def _apply_voice_and_edge_tts(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    audio_dir: Path,
    logger: Any | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]] | None, str, str]:
    log = logger or get_logger("episode_generator", episode_id=int(ep.get("episode_id") or 0), slot=str(ep.get("slot") or ""))
    tts_lang = str(ep.get("tts_lang") or "").strip() or None
    ep_voice, ep_role = resolve_episode_voice_profile(ep)
    scene_voices = [_resolve_scene_voice(sc, ep_voice, ep_role, tts_lang) for sc in scenes]
    tts = get_tts_provider(lang=tts_lang, voice=ep_voice, gender=ep_role)
    active_tts_name = tts.name
    used_voices: list[str] = []
    exact_words: list[dict[str, Any]] | None = None

    if tts.name == "gemini" and hasattr(tts, "synthesize_turns"):
        turns: list[dict[str, Any]] = []
        for idx, sc in enumerate(scenes, start=1):
            narr = sc["narration"].strip()
            if idx == 5:
                narr = f"<short pause> {narr}"
            style = str(sc.get("delivery") or _SCENE_DEFAULT_STYLES[min(idx - 1, len(_SCENE_DEFAULT_STYLES) - 1)]).strip()
            turns.append({"text": narr, "style": style})
        raw_speech = audio_dir / "full_speech.wav"
        gem_voice = _resolve_gemini_voice(ep_role)
        try:
            res = tts.synthesize_turns(turns, raw_speech, voice=gem_voice)
            used_voices.append(res.voice)
            speech = trim_silence(decode_to_mono_f32(raw_speech))
            return speech, None, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or gem_voice
        except Exception as tts_exc:
            log.warning("Gemini TTS failed (%s); falling back to per-scene edge_tts.", tts_exc)
            active_tts_name = "edge_tts (fallback)"
            speech, exact_words, used_voices = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
            return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice

    if tts.name == "edge_tts":
        speech, exact_words, used_voices = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
        return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice

    full_text = " ".join(sc["narration"].strip() for sc in scenes)
    raw_speech = audio_dir / "full_speech.mp3"
    try:
        res = tts.synthesize(full_text, raw_speech)
        used_voices.append(res.voice)
        speech = trim_silence(decode_to_mono_f32(raw_speech))
    except Exception as tts_exc:
        log.warning("Primary TTS '%s' failed (%s); falling back to edge_tts.", tts.name, tts_exc)
        active_tts_name = "edge_tts (fallback)"
        speech, exact_words, used_voices = _synthesize_edge_scenes(scenes, scene_voices, tts_lang, audio_dir)
    return speech, exact_words, active_tts_name, ", ".join(dict.fromkeys(used_voices)) or ep_voice


def smooth_duck_gain(voice_mono: np.ndarray, duck: float = 0.45, threshold: float = 0.03) -> np.ndarray:
    """Per-sample music gain: ducks under speech with a smooth (Hann) attack/release instead of a hard step."""
    n = len(voice_mono)
    hop = 441  # 10 ms
    n_frames = max(1, n // hop)
    env = np.abs(voice_mono[: n_frames * hop]).reshape(n_frames, hop).mean(axis=1)
    sm = np.convolve(env, np.ones(15, dtype=np.float32) / 15.0, mode="same")  # ~150 ms RMS-ish smoothing
    present = (sm > threshold).astype(np.float32)
    k = np.hanning(21).astype(np.float32)
    k /= k.sum()
    present = np.convolve(present, k, mode="same")  # ~200 ms ramps
    gain_frames = 1.0 - (1.0 - duck) * np.clip(present, 0.0, 1.0)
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
    wav_in = audio_dir / "tmp_speed_in.wav"
    wav_out = audio_dir / "tmp_speed_out.wav"
    write_wav_stereo(wav_in, np.column_stack([speech, speech]))
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav_in), "-filter:a", f"atempo={tempo:.4f}", str(wav_out)],
        check=True,
    )
    out = decode_to_mono_f32(wav_out)
    wav_in.unlink(missing_ok=True)
    wav_out.unlink(missing_ok=True)
    return out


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
        # 1. Script via curated `script_override` or LLM JSON + deterministic Content Brain critic
        with stage_timer("episode.script", logger, ep_id, slot) as meta:
            override = ep.get("script_override")
            if isinstance(override, list) and len(override) == 7:
                llm_scenes, llm_src = override, "script_override"
            else:
                llm_scenes, llm_src = _llm_generate_script(ep)
            if not llm_scenes:
                raise EpisodePostponeError(
                    "LLM script generation failed (Groq & Gemini unavailable); postponing instead of using static template."
                )
            if llm_src == "script_override":
                micro_report = score_micro_critics(ep, llm_scenes)
                scenes = llm_scenes
                brain_meta = {
                    "overall_score": micro_report.get("overall_score"),
                    "upgraded": False,
                    "source": "deterministic_pre_script",
                }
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
            speech, exact_words, active_tts_name, active_voice_summary = _apply_voice_and_edge_tts(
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
                speech_dur = len(speech) / SAMPLE_RATE

            # Dead air is only added when still below the channel's 24s floor after the gentle slow-down.
            total_dur = max(MIN_VIDEO_SEC, VOICE_OFFSET_SEC + speech_dur + TAIL_SEC)
            n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
            voice_buf = np.zeros((n_samples, 2), dtype=np.float32)
            peak = float(np.max(np.abs(speech))) or 1.0
            add_stereo(voice_buf, speech * (0.84 / peak), VOICE_OFFSET_SEC, pan=0.0)

            dry_wav = audio_dir / "speech_dry.wav"  # voice only (no music/SFX) -> clean input for Whisper
            write_wav_stereo(dry_wav, voice_buf)
            if exact_words:
                exact_words = [
                    {**w, "start": round(w["start"] + VOICE_OFFSET_SEC, 3), "end": round(w["end"] + VOICE_OFFSET_SEC, 3)}
                    for w in exact_words
                ]
            meta["tts_provider"] = active_tts_name
            meta["tts_voice"] = active_voice_summary
            meta["duration_sec"] = round(total_dur, 2)
            meta["word_timing"] = "edge_wordboundary" if exact_words else "whisper"

        # 4. Word timeline -> scene boundaries & kinetic captions (WordBoundary exact, Whisper on the dry track otherwise)
        with stage_timer("episode.word_sync", logger, ep_id, slot) as meta:
            if exact_words:
                words = exact_words
                (audio_dir / "whisper_words.json").write_text(
                    json.dumps({"backend": "edge-tts-wordboundary", "words": words}, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                (audio_dir / "whisper_words.srt").write_text(build_srt_chunks(words), encoding="utf-8")
                meta["backend"] = "edge-tts-wordboundary"
            else:
                w_res = transcribe_word_timestamps(
                    audio_path=dry_wav,
                    out_json=audio_dir / "whisper_words.json",
                    out_srt=audio_dir / "whisper_words.srt",
                )
                words = w_res.get("words", [])
                meta["backend"] = w_res.get("backend")
            timeline_scenes, sub_cards = _build_kinetic_subtitles_from_words(words, scenes, total_dur)
            meta["word_count"] = len(words)

        # 5. Mix: music (per-episode preset) smooth-ducked under speech, SFX on the REAL scene timeline, loudnorm
        with stage_timer("episode.mix", logger, ep_id, slot) as meta:
            sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
            for sc in timeline_scenes:
                add_scene_sfx(sfx_buf, int(sc["id"]), float(sc["start"]), float(sc["duration"]))
            preset = select_bgm_preset(ep)
            music_buf = build_background_music(total_dur, seed=f"{ep_id}:{ep.get('series_key') or ep.get('series') or ''}", preset=preset)
            duck_gain = smooth_duck_gain(voice_buf[:, 0])
            # Momentary dramatic BGM dip right before the Scene 5 reveal so the twist lands cleanly
            if len(timeline_scenes) >= 5:
                rev_t = float(timeline_scenes[4]["start"])
                i0 = max(0, int((rev_t - 0.35) * SAMPLE_RATE))
                i1 = min(n_samples, int((rev_t + 0.08) * SAMPLE_RATE))
                if i1 > i0:
                    dip = 1.0 - 0.65 * np.hanning(i1 - i0).astype(np.float32)
                    duck_gain[i0:i1] *= dip
            mixed = np.tanh((voice_buf + music_buf * duck_gain[:, None] * 0.34 + sfx_buf * 0.48) * 0.95) / np.tanh(0.95)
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
