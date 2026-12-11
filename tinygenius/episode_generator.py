"""Reusable end-to-end episode generator for high-retention 9:16 Kids Shorts & Reels.

Visual & Script Pipeline (ZERO static scene templates or fallback gradients):
  1. LLM script & scene visual prompts (`Groq openai/gpt-oss-120b` -> `Gemini`) + Content Brain critic
  2. Real per-scene images: Cloudflare Workers AI FLUX -> Gemini Image API -> NASA/Pexels
  3. Postpones cleanly (`EpisodePostponeError`) if LLM or image generation fails rather than posting unfinished shorts.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests

from tinygenius.generate_audio import (
    SAMPLE_RATE,
    add_scene_sfx,
    add_stereo,
    build_background_music,
    decode_to_mono_f32,
    trim_silence,
    write_wav_stereo,
)
from tinygenius.content_brain import (
    build_script_brain_context,
    build_visual_brain_context,
    classify_hook_framework,
    critique_and_upgrade_script,
)
from tinygenius.llm_router import extract_json_payload, generate_text_best
from tinygenius.output_paths import episode_media_rel
from tinygenius.pipeline_logger import get_logger, log_event, stage_timer
from tinygenius.render_video import (
    FPS,
    OUT_H,
    OUT_W,
    TRANSITION_SEC,
    SparkleField,
    apply_opening_hook_burst,
    load_watermark,
    overlay_subtitle,
    overlay_watermark,
    render_subtitle_rgba,
    sample_ken_burns,
)
from tinygenius.tts_providers import EdgeTTSProvider, get_tts_provider, resolve_edge_tts_voice
from tinygenius.visual_fetcher import (
    HEIGHT,
    WIDTH,
    fetch_scene_media,
    generate_cloudflare_scene_image,
    generate_gemini_scene_image,
    has_scene_visual_detail,
)
from tinygenius.whisper_sync import transcribe_word_timestamps


class EpisodePostponeError(RuntimeError):
    """Raised when LLM script or AI image generation fails so the episode is postponed cleanly."""

ROOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = ROOT_DIR.parent
EPISODES_WORK_DIR = ROOT_DIR / "episodes"
CUSTOM_SCENES_DIR = ROOT_DIR / "custom_scenes"
OUTPUT_DIR = ROOT_DIR / "output"

SERIES_PALETTES: dict[str, tuple[str, str, str]] = {
    "devotional": ("#1f0c3a", "#511c74", "#ffd166"),
    "indian": ("#1b1448", "#3c1b6e", "#ff9f1c"),
    "space": ("#070b24", "#18225c", "#4cc9f0"),
    "animal": ("#103b28", "#1b6b47", "#ffd166"),
    "invention": ("#1b263b", "#415a77", "#ffca3a"),
    "science": ("#0d2638", "#175470", "#7bf1a8"),
    "math": ("#1b1742", "#2d2a78", "#ffd166"),
    "wonder": ("#4a1c1a", "#9c4221", "#ffd166"),
}

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "they",
    "were", "was", "are", "have", "has", "just", "like", "what", "how", "why", "did",
}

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

    Female voices default to `en-IN-NeerjaNeural` (with `en-GB-SoniaNeural` as
    secondary female) and male-focused stories use `en-US-ChristopherNeural`.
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


def _series_palette(series: str) -> tuple[str, str, str]:
    low = series.lower()
    for key, pal in SERIES_PALETTES.items():
        if key in low:
            return pal
    return ("#131946", "#2a2b70", "#ffd166")


def _gemini_model_cascade() -> list[str]:
    primary = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite").strip()
    cands = [primary, "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]
    seen: list[str] = []
    for m in cands:
        if m and m not in seen:
            seen.append(m)
    return seen


def _call_gemini_text(prompt: str, timeout: int = 40) -> str | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    for model in _gemini_model_cascade():
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                resp = requests.post(
                    url,
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=timeout,
                )
                if resp.ok:
                    data = resp.json()
                    cands = data.get("candidates") or []
                    if cands:
                        return cands[0]["content"]["parts"][0]["text"]
                if resp.status_code in {429, 503} and attempt == 0:
                    time.sleep(1.5)
                    continue
                break
            except Exception:
                break
    return None


def _default_7_scenes(ep: dict[str, Any]) -> list[dict[str, Any]]:
    title = ep.get("title", "Amazing Discovery!")
    hook = ep.get("hook", f"Wait! Have you ever wondered about {title}?")
    takeaway = ep.get("takeaway", "Curiosity helps us discover amazing things!")
    visual = ep.get("visual_idea", "")
    series = ep.get("series", "Tiny Genius")

    topic_words = [w for w in re.findall(r"[A-Za-z0-9]+", f"{title} {visual}") if w.lower() not in STOPWORDS]
    base_q = " ".join(topic_words[:3]) or title
    takeaway_words = [w for w in re.findall(r"[A-Za-z0-9]+", takeaway) if w.lower() not in STOPWORDS]

    scenes_raw = [
        (1, "Hook", hook, base_q),
        (2, "Origin", f"Long ago, people discovered something awesome about {title}.", " ".join(topic_words[1:4]) or base_q),
        (3, "Close Look", f"Here is the coolest part: {' '.join(takeaway.split()[:14])}", " ".join(takeaway_words[:3]) or base_q),
        (4, "Secret Detail", f"Look closely! {' '.join(str(visual).split()[:12])}", " ".join(topic_words[2:5]) or base_q),
        (5, "Big Reveal", takeaway, " ".join(takeaway_words[1:4]) or base_q),
        (6, "Why It Matters", f"That is why {title} still amazes scientists and explorers today!", f"{series.split(':')[-1].strip()} discovery"),
        (7, "Curiosity Loop", "What surprised you most? Tell someone today, and follow for more!", base_q),
    ]
    return [
        {
            "id": sid,
            "title": stitle,
            "narration": narr,
            "image_query": q,
            "visual_prompt": f"{visual} — {stitle}: {narr}",
        }
        for sid, stitle, narr, q in scenes_raw
    ]


def _llm_generate_script(ep: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
    visual_mode = str(ep.get("visual_mode") or "storybook_ai")
    is_explainer = visual_mode == "explainer_mascot"
    script_brain_ctx = build_script_brain_context(ep)
    visual_brain_ctx = build_visual_brain_context(ep)
    skey = str(ep.get("series_key") or ep.get("series") or "").lower()
    is_devotional = "devotional" in skey or "god" in skey or "devi" in skey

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

    prompt = (
        "Write a high-retention 28-32 second (68-86 spoken words total) 7-scene YouTube Short script for curious kids & families.\n"
        f"Title: {ep.get('title')}\nSeries: {ep.get('series')}\n"
        f"Hook Seed: {ep.get('hook')}\nCore Fact / Moral: {ep.get('takeaway')}\nVisual Seed: {ep.get('visual_idea')}\n\n"
        f"{script_brain_ctx}\n\n{visual_brain_ctx}\n\n"
        "Storytelling & Retention Rules (tuned from live watch-time & drop-off analytics):\n"
        "- Scene 1 (0.0s Sensory/Personal Question Hook — MANDATORY): Open immediately by putting the viewer INSIDE a weird sensory contrast, impossible number, or immediate action question in 8-13 words ending with '?'. BANNED openers: 'Long ago...', 'In ancient times...', 'Have you heard...', or textbook definitions.\n"
        f"{story_technique}\n"
        "- Each scene has 9-13 tight, punchy spoken words (conversational read-aloud rhythm, 68-86 words total).\n"
        "- Simple Everyday Words (Grade-5/6 Clarity — MANDATORY): Use short, natural spoken words kids and parents understand instantly. NEVER use formal textbook jargon or >=12-letter essay words (ban words like 'extraordinary', 'simultaneously', 'phenomenon', 'electromagnetic', 'catastrophic').\n"
        "- Scene 3 (7-second Retention Anchor): Drop a fast micro-tease before the reveal ('Wait—nobody expected what happened next!' or 'Look at the hidden catch!') so viewers stay past second 6.\n"
        "- Scene 4 or Scene 5: Deliver the jaw-dropping 'Wait—what?!' twist kids repeat at school.\n"
        f"{visual_instruction}\n"
        "- Each scene MUST have a unique 2-4 word `image_query`.\n"
        "- Scene 7 (Saveable Payoff & A-vs-B Comment Loop): End with one vivid parent/kid A-vs-B challenge or saveable question ending in '?' (never generic 'like and subscribe').\n"
        "Return ONLY a valid JSON array of 7 objects with keys: id (1..7), title, narration, image_query, visual_prompt."
    )
    txt, src = generate_text_best(
        prompt,
        system_prompt=system_prompt,
        timeout=65,
        max_tokens=3600,
        temperature=0.82,
        reasoning_effort="medium",
    )
    parsed = extract_json_payload(txt)
    if not isinstance(parsed, list) or len(parsed) != 7:
        return None, src
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed, start=1):
        if not isinstance(item, dict):
            return None, src
        narr = str(item.get("narration", "")).strip()
        if not narr:
            return None, src
        out.append(
            {
                "id": idx,
                "title": str(item.get("title", f"Scene {idx}")).strip(),
                "narration": narr,
                "image_query": str(item.get("image_query") or ep.get("title") or "").strip(),
                "visual_prompt": str(item.get("visual_prompt") or ep.get("visual_idea") or "").strip(),
            }
        )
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


def _llm_animated_explainer_stage(ep: dict[str, Any], scenes: list[dict[str, Any]]) -> str | None:
    """Use Groq `openai/gpt-oss-120b` to build one cohesive 7-scene expressive cartoon HTML5/SVG story stage."""
    c1, c2, accent = _series_palette(ep.get("series", ""))
    visual_brain_ctx = build_visual_brain_context(ep)
    scene_list_txt = "\n".join(
        f"- Scene {s['id']} ({s['title']} | spoken: \"{s['narration']}\"): {s['visual_prompt']}"
        for s in scenes
    )
    system_prompt = (
        "You are an expert 2D YouTube Shorts cartoon animator and SVG illustrator. "
        "Your SVG frames look like high-viewership viral comic/Kurzgesagt shorts: thick dark ink outlines, "
        "expressive cartoon faces (big eyes, angled brows, sweat drops, tears, comic mouths), radiating speed lines, "
        "bold visual contrasts, and crisp animated reveals."
    )
    prompt = (
        f"Build a SINGLE self-contained HTML5 + SVG document (exact viewport width={WIDTH}px height={HEIGHT}px, overflow:hidden) "
        f"that renders 7 expressive, bold, high-contrast 2D cartoon story + explainer scenes for:\n"
        f"Title: {ep.get('title')}\nPalette: deep rich backdrop {c1}->{c2}, punchy highlight {accent}\n"
        f"{visual_brain_ctx}\n"
        f"Scenes:\n{scene_list_txt}\n\n"
        "CRITICAL VISUAL STORYTELLING & LAYOUT CONTRACT:\n"
        "1. Render a full-canvas atmospheric backdrop + illuminated rounded story stage frame inside x=60..1236, y=220..1210.\n"
        "2. Inside <svg id='stage' viewBox='0 0 1296 2304' width='1296' height='2304'>, include reusable <defs> gradients and 7 scene groups: <g id='scene-1'> ... <g id='scene-7'>.\n"
        "3. STYLE LIKE VIRAL 2D COMIC EXPLAINERS: Give key objects/planets/numbers/creatures expressive cartoon eyes, eyebrows, arms/props, speech/thought cues, or comic radial speed-lines when shocked/contrasted. Use chunky opaque fills and bold dark ink strokes (`stroke='#0f172a' stroke-width='7' stroke-linejoin='round'`). Keep EVERY artwork element clearly centered inside x=110..1186, y=260..1170!\n"
        "4. Reserve top y=0..210 cleanly and bottom y=1220..2304 dark/clean for pop-up captions and the corner Mascot.\n"
        "5. Define `window.__setScene(sceneId, p)` (`sceneId` 1..7, `p` 0.0..1.0): explicitly set `g.style.display = (id === sceneId ? 'block' : 'none')` AND visibly animate character expressions, bounce, scale pop, orbital paths, arrows, or comparison bars smoothly across `p=0..1`.\n"
        "6. Keep any numeric/symbol callouts short & bold ONLY inside the art (e.g. 'VS', '4°C', 'x100', '?!'), font-size >= 52px font-weight='900'.\n"
        "7. Return ONLY complete `<!doctype html>...</html>` markup."
    )
    txt, _src = generate_text_best(
        prompt,
        system_prompt=system_prompt,
        timeout=90,
        max_tokens=7600,
        temperature=0.6,
        reasoning_effort="medium",
    )
    if not txt:
        return None
    cleaned = re.sub(r"^```(?:html)?\s*|\s*```$", "", txt.strip(), flags=re.I | re.M).strip()
    m = re.search(r"<!doctype html[\s\S]*</html>|<html[\s\S]*</html>", cleaned, re.I)
    html = m.group(0) if m else None
    if not html or "scene-1" not in html or "__setScene" not in html:
        return None
    return html


def _gemini_svg_markup(scene: dict[str, Any], ep: dict[str, Any]) -> str | None:
    prompt = (
        f"Create a vibrant, layered, kid-friendly 2D storybook illustration as a standalone SVG "
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {WIDTH} {HEIGHT}' width='{WIDTH}' height='{HEIGHT}'>...</svg> "
        f"for scene {scene['id']}/7 of '{ep.get('title')}'.\n"
        f"Scene action: {scene['visual_prompt']}\n"
        "Use rich gradients, layered shapes, expressive props/landmarks/animals/objects (NO stick people), "
        "NO text inside SVG, keep bottom 700px dark for captions. Return ONLY raw <svg>...</svg>."
    )
    txt, _src = generate_text_best(prompt, timeout=50, max_tokens=2800, temperature=0.65)
    if not txt:
        return None
    match = re.search(r"<svg[\s\S]*?</svg>", txt, re.I)
    return match.group(0) if match else None


def _render_scenes_for_episode(ep: dict[str, Any], scenes: list[dict[str, Any]], scenes_dir: Path) -> str:
    """Generate/fetch real per-scene images for all 7 scenes (no static templates or blank gradients)."""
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

    used_urls: set[str] = set()
    sources_used: list[str] = []
    first_scene_ref: Path | None = None

    for idx, s in enumerate(scenes):
        sid = int(s["id"])
        dst = scenes_dir / f"scene_{sid}.png"
        dst.unlink(missing_ok=True)
        ref_arg = first_scene_ref if idx > 0 else None

        if generate_cloudflare_scene_image(ep, s, dst, ref_image_path=ref_arg) and has_scene_visual_detail(dst):
            if first_scene_ref is None:
                first_scene_ref = dst
            sources_used.append("cloudflare_flux")
            continue
        if generate_gemini_scene_image(ep, s, dst) and has_scene_visual_detail(dst):
            if first_scene_ref is None:
                first_scene_ref = dst
            sources_used.append("gemini_image")
            continue
        src = fetch_scene_media(ep, s, dst, used_urls)
        if src and has_scene_visual_detail(dst):
            sources_used.append(src)
            continue

        # Clean partial scenes so a later retry starts fresh, and postpone cleanly.
        for p in scenes_dir.glob("scene_*.png"):
            p.unlink(missing_ok=True)
        raise EpisodePostponeError(
            f"Could not generate real AI/fetched image for scene {sid}/{len(scenes)} "
            "(Cloudflare FLUX, Gemini Image, and media search unavailable or exhausted)."
        )

    unique_sources = sorted(set(sources_used))
    return "+".join(unique_sources)


def _build_kinetic_subtitles_from_whisper(
    whisper_words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
) -> tuple[list[dict[str, Any]], list[tuple[float, float, np.ndarray]]]:
    """Build exact 7-scene boundaries + snappy 2-3 word Whisper-aligned pop-up subtitles."""
    n_scenes = len(scenes)
    if not whisper_words:
        # Fallback proportional boundaries
        seg = total_dur / n_scenes
        timeline = [
            {"id": s["id"], "title": s["title"], "start": round(i * seg, 3), "end": round((i + 1) * seg, 3), "duration": round(seg, 3)}
            for i, s in enumerate(scenes)
        ]
        cards = []
        for i, s in enumerate(scenes):
            words = s["narration"].split()
            chunks = [" ".join(words[j : j + 3]) for j in range(0, len(words), 3)]
            cs = seg / max(1, len(chunks))
            for j, ch in enumerate(chunks):
                cards.append((i * seg + j * cs, i * seg + (j + 1) * cs, render_subtitle_rgba(ch, [])))
        return timeline, cards

    # Partition Whisper words evenly across the 7 scenes by scene narration word counts
    target_counts = [max(1, len(s["narration"].split())) for s in scenes]
    total_target = sum(target_counts)
    n_w = len(whisper_words)

    boundaries: list[float] = [0.0]
    cum = 0
    for tc in target_counts[:-1]:
        cum += tc
        w_idx = min(n_w - 1, max(1, int(round((cum / total_target) * n_w))))
        boundaries.append(float(whisper_words[w_idx]["start"]))
    boundaries.append(total_dur)

    timeline: list[dict[str, Any]] = []
    for i, s in enumerate(scenes):
        st = round(boundaries[i], 3)
        en = round(max(st + 0.5, boundaries[i + 1]), 3)
        timeline.append({"id": s["id"], "title": s["title"], "start": st, "end": en, "duration": round(en - st, 3)})

    # Group Whisper words into crisp 1-2 word viral center-punch pop captions
    sub_cards: list[tuple[float, float, np.ndarray]] = []
    idx = 0
    while idx < n_w:
        grp = whisper_words[idx : idx + 2]
        for k, w in enumerate(grp):
            if k >= 0 and any(p in str(w["word"]) for p in (".", "!", "?")):
                grp = grp[: k + 1]
                break
        text = " ".join(str(w["word"]).strip() for w in grp).strip()
        if text:
            highlights = [
                str(w["word"]).strip(".,!?\"")
                for w in grp
                if any(ch.isdigit() for ch in str(w["word"])) or len(str(w["word"]).strip(".,!?\"")) >= 5
            ][:1]
            start_t = max(0.0, float(grp[0]["start"]) - 0.04)
            end_t = min(total_dur, float(grp[-1]["end"]) + 0.12)
            sub_cards.append((start_t, end_t, render_subtitle_rgba(text, highlights)))
        idx += len(grp)

    return timeline, sub_cards


def _load_scene_visual_tracks(scenes_dir: Path, scenes: list[dict[str, Any]]) -> dict[int, list[np.ndarray]]:
    """Load animated keyframe sequences when available, else single still frame per scene."""
    out: dict[int, list[np.ndarray]] = {}
    for sc in scenes:
        sid = int(sc["id"])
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

    try:
        # 1. Script via curated `script_override` or Groq/Gemini + Content Brain critic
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
            scenes, brain_meta = critique_and_upgrade_script(ep, llm_scenes)
            meta["source"] = llm_src
            meta["scene_count"] = len(scenes)
            meta["brain_score"] = brain_meta.get("overall_score")
            meta["brain_upgraded"] = brain_meta.get("upgraded", False)
            meta["brain_source"] = brain_meta.get("source", "none")
            ep["llm_source"] = llm_src
            ep["critic_score"] = brain_meta.get("overall_score")
            hook_line = str((scenes[0] if scenes else {}).get("narration") or ep.get("hook") or "").strip()
            if hook_line and not ep.get("hook"):
                ep["hook"] = hook_line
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

        # 2. TTS voiceover (single-call when uniform voice, per-scene when multi-voice) + music/SFX mix
        with stage_timer("episode.tts_mix", logger, ep_id, slot) as meta:
            tts_lang = str(ep.get("tts_lang") or "").strip() or None
            ep_voice, ep_role = resolve_episode_voice_profile(ep)
            scene_voices = [_resolve_scene_voice(sc, ep_voice, ep_role, tts_lang) for sc in scenes]
            multi_voice = len(set(scene_voices)) > 1

            tts = get_tts_provider(lang=tts_lang, voice=ep_voice, gender=ep_role)
            active_tts_name = tts.name
            used_voices: list[str] = []

            if multi_voice and tts.name == "edge_tts":
                parts: list[np.ndarray] = []
                gap = np.zeros(int(0.08 * SAMPLE_RATE), dtype=np.float32)
                for idx, (sc, sc_voice) in enumerate(zip(scenes, scene_voices), start=1):
                    sc_mp3 = audio_dir / f"scene_{idx:02d}.mp3"
                    sc_tts = EdgeTTSProvider(lang=tts_lang, voice=sc_voice)
                    res = sc_tts.synthesize(sc["narration"].strip(), sc_mp3)
                    used_voices.append(res.voice)
                    clip = trim_silence(decode_to_mono_f32(sc_mp3))
                    parts.append(clip)
                    if idx < len(scenes):
                        parts.append(gap)
                speech = np.concatenate(parts) if parts else np.zeros(int(SAMPLE_RATE), dtype=np.float32)
            else:
                full_text = " ".join(sc["narration"].strip() for sc in scenes)
                raw_speech = audio_dir / "full_speech.mp3"
                try:
                    res = tts.synthesize(full_text, raw_speech)
                    used_voices.append(res.voice)
                except Exception as tts_exc:
                    if tts.name == "edge_tts":
                        raise
                    logger.warning("Primary TTS '%s' failed (%s); falling back to edge_tts.", tts.name, tts_exc)
                    tts = EdgeTTSProvider(lang=tts_lang, voice=ep_voice, gender=ep_role)
                    active_tts_name = "edge_tts (fallback)"
                    res = tts.synthesize(full_text, raw_speech)
                    used_voices.append(res.voice)
                speech = trim_silence(decode_to_mono_f32(raw_speech))

            active_voice_summary = ", ".join(dict.fromkeys(used_voices)) or ep_voice
            speech_dur = len(speech) / SAMPLE_RATE

            # Keep duration tightly in high-retention 24s-36s Shorts sweet spot
            if speech_dur > 38.0:
                tempo = min(1.35, speech_dur / 34.0)
                wav_in = audio_dir / "tmp_speed_in.wav"
                wav_out = audio_dir / "tmp_speed_out.wav"
                write_wav_stereo(wav_in, np.column_stack([speech, speech]))
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-i", str(wav_in), "-filter:a", f"atempo={tempo:.4f}", str(wav_out)],
                    check=True,
                )
                speech = decode_to_mono_f32(wav_out)
                wav_in.unlink(missing_ok=True)
                wav_out.unlink(missing_ok=True)
                speech_dur = len(speech) / SAMPLE_RATE

            total_dur = max(24.0, speech_dur + 0.75)
            n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
            voice_buf = np.zeros((n_samples, 2), dtype=np.float32)
            sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)

            peak = float(np.max(np.abs(speech))) or 1.0
            add_stereo(voice_buf, speech * (0.80 / peak), 0.15, pan=0.0)

            # Subtle chimes across 7 scene cuts
            seg_d = total_dur / len(scenes)
            for idx, sc in enumerate(scenes):
                add_scene_sfx(sfx_buf, sc["id"], idx * seg_d, seg_d)

            music_buf = build_background_music(total_dur)
            voice_env = np.abs(voice_buf[:, 0])
            duck_win = int(0.15 * SAMPLE_RATE)
            smooth_env = np.convolve(voice_env, np.ones(duck_win, dtype=np.float32) / duck_win, mode="same")
            duck_gain = np.where(smooth_env > 0.03, 0.55, 1.0).astype(np.float32)[:, None]
            mixed = np.tanh((voice_buf + music_buf * duck_gain * 0.42 + sfx_buf * 0.50) * 0.95) / np.tanh(0.95)
            full_wav = audio_dir / "full_audio.wav"
            write_wav_stereo(full_wav, mixed)
            meta["tts_provider"] = active_tts_name
            meta["tts_voice"] = active_voice_summary
            meta["duration_sec"] = round(total_dur, 2)

        # 3. Whisper word-level alignment -> exact scene boundaries & 2-3 word kinetic captions
        with stage_timer("episode.whisper_sync", logger, ep_id, slot) as meta:
            w_res = transcribe_word_timestamps(
                audio_path=full_wav,
                out_json=audio_dir / "whisper_words.json",
                out_srt=audio_dir / "whisper_words.srt",
            )
            whisper_words = w_res.get("words", [])
            timeline_scenes, sub_cards = _build_kinetic_subtitles_from_whisper(whisper_words, scenes, total_dur)
            meta["word_count"] = len(whisper_words)
            meta["backend"] = w_res.get("backend")

        # 4. Real per-scene images (AI generated / NASA / Pexels) — postpones if any scene lacks visual detail
        with stage_timer("episode.visuals", logger, ep_id, slot) as meta:
            visual_used = _render_scenes_for_episode(ep, scenes, scenes_dir)
            meta["visual_provider"] = visual_used
            meta["scene_count"] = len(scenes)
            ep["visual_source"] = visual_used
        print(f"  [episode_generator] Visuals={visual_used}, TTS={active_tts_name} ({active_voice_summary}), duration={total_dur:.2f}s")

        # 5. FFmpeg 1080x1920 render (instant 0.0s motion hook, zero static mascot cutouts)
        with stage_timer("episode.ffmpeg_render", logger, ep_id, slot) as meta:
            scene_tracks = _load_scene_visual_tracks(scenes_dir, scenes)
            sparkles = SparkleField()
            watermark = load_watermark()
            total_frames = int(round(total_dur * FPS))
            ffmpeg_log = work_dir / "ffmpeg.log"

            cmd = [
                "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "pipe:0", "-i", str(full_wav),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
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
