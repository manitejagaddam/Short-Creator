"""Reusable end-to-end episode generator for 9:16 Kids Educational Shorts & Reels.

Visual priority:
  1. Drop-in Colab T4 PNGs in `custom_scenes/ep_<ID>/scene_1.png..scene_7.png`
  2. `VISUAL_PROVIDER=gemini_svg` (Gemini Free Tier SVG -> Playwright PNG)
  3. `playwright_svg` fallback (themed storybook SVG -> Playwright PNG)

Audio & Sync:
  - `demo_short.tts_providers.get_tts_provider()` (Gemini 3.8 Flash TTS `Kore` -> Edge-TTS)
  - Background marimba/flute music + SFX from `demo_short.generate_audio`
  - Word-level subtitle alignment via `demo_short.whisper_sync`
  - 1080x1920 30fps H.264+AAC render via `demo_short.render_video` helpers
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests
from playwright.sync_api import sync_playwright

from demo_short.generate_audio import (
    SAMPLE_RATE,
    add_scene_sfx,
    add_stereo,
    build_background_music,
    decode_to_mono_f32,
    trim_silence,
    write_wav_stereo,
)
from demo_short.generate_scenes import COMMON_DEFS, HEIGHT, WIDTH, sparkles_svg, tara_svg
from demo_short.pipeline_logger import get_logger, log_event, stage_timer
from demo_short.poster_generator import generate_poster, load_poster_bgr
from demo_short.render_video import (
    FPS,
    OUT_H,
    OUT_W,
    TRANSITION_SEC,
    SparkleField,
    load_watermark,
    overlay_subtitle,
    overlay_watermark,
    render_subtitle_rgba,
    sample_ken_burns,
)
from demo_short.tts_providers import EdgeTTSProvider, get_tts_provider
from demo_short.whisper_sync import transcribe_word_timestamps

ROOT_DIR = Path(__file__).resolve().parent.parent
EPISODES_WORK_DIR = Path(__file__).resolve().parent / "episodes"
CUSTOM_SCENES_DIR = ROOT_DIR / "custom_scenes"
OUTPUT_DIR = ROOT_DIR / "output"

SERIES_PALETTES: dict[str, tuple[str, str, str]] = {
    "indian": ("#1b1448", "#3c1b6e", "#ff9f1c"),
    "space": ("#070b24", "#18225c", "#4cc9f0"),
    "animal": ("#103b28", "#1b6b47", "#ffd166"),
    "invention": ("#1b263b", "#415a77", "#ffca3a"),
    "science": ("#240046", "#5a189a", "#7bf1a8"),
    "wonder": ("#4a1c1a", "#9c4221", "#ffd166"),
}


def _series_palette(series: str) -> tuple[str, str, str]:
    low = series.lower()
    for key, pal in SERIES_PALETTES.items():
        if key in low:
            return pal
    return ("#131946", "#2a2b70", "#ffd166")


def _default_7_scenes(ep: dict[str, Any]) -> list[dict[str, Any]]:
    title = ep.get("title", "Amazing Discovery!")
    hook = ep.get("hook", f"Wait! Have you ever wondered about {title}?")
    takeaway = ep.get("takeaway", "Curiosity helps us discover amazing things!")
    visual = ep.get("visual_idea", "a colorful storybook adventure")
    series = ep.get("series", "Tiny Genius")

    # Keep each scene crisp (<= 15 words) so total spoken duration stays ~40-50s
    short_visual = " ".join(str(visual).split()[:12]).rstrip(".,")
    short_takeaway = " ".join(str(takeaway).split()[:16])

    scenes_raw = [
        (1, "Hook", hook, [hook]),
        (2, "Curiosity", f"Today in {series}, let's explore {title}!", [f"Explore {title}"]),
        (3, "Discovery", f"Picture {short_visual}!", ["Picture this!"]),
        (4, "Story Beat", "Let's zoom in closer to see how it really works!", ["How does it work?"]),
        (5, "Big Takeaway", short_takeaway, [short_takeaway]),
        (6, "Fun Fact", "Our universe is full of awesome surprises for curious minds!", ["Awesome surprises!"]),
        (7, "Outro", "What amazed you most today? Comment your answer below!", ["Comment below!"]),
    ]

    out: list[dict[str, Any]] = []
    for sid, stitle, narration, subs in scenes_raw:
        words = narration.split()
        if len(words) > 7:
            mid = len(words) // 2
            chunks = [" ".join(words[:mid]), " ".join(words[mid:])]
        else:
            chunks = subs
        out.append(
            {
                "id": sid,
                "title": stitle,
                "narration": narration,
                "visual_prompt": f"{visual} — Scene {sid}: {stitle}",
                "subtitles": [{"text": c, "highlights": [], "weight": max(1.0, len(c.split()))} for c in chunks],
                "pad_after": 0.30 if sid < 7 else 0.70,
            }
        )
    return out


def _gemini_generate_script(ep: dict[str, Any]) -> list[dict[str, Any]] | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.8-flash").strip()
    prompt = (
        "Write a 45-second (95-115 words total) 7-scene educational YouTube Short script for kids ages 5-9.\n"
        f"Title: {ep.get('title')}\nSeries: {ep.get('series')}\n"
        f"Hook: {ep.get('hook')}\nTakeaway: {ep.get('takeaway')}\nVisual Idea: {ep.get('visual_idea')}\n"
        "Return ONLY valid JSON array of 7 objects with keys: "
        'id (1..7), title, narration (12-18 words), visual_prompt, subtitle_chunks (list of 2-3 short strings).'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json"},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=45,
        )
        if not resp.ok:
            return None
        txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        match = re.search(r"\[.*\]", txt, re.S)
        if not match:
            return None
        parsed = json.loads(match.group(0))
        if not isinstance(parsed, list) or len(parsed) != 7:
            return None
        out = []
        for idx, item in enumerate(parsed, start=1):
            chunks = item.get("subtitle_chunks") or [item["narration"]]
            out.append(
                {
                    "id": idx,
                    "title": item.get("title", f"Scene {idx}"),
                    "narration": item["narration"],
                    "visual_prompt": item.get("visual_prompt", ep.get("visual_idea", "")),
                    "subtitles": [{"text": c, "highlights": [], "weight": max(1.0, len(c.split()))} for c in chunks],
                    "pad_after": 0.45 if idx < 7 else 1.0,
                }
            )
        return out
    except Exception:
        return None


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

    # Soft bottom scrim so white/gold subtitles always remain readable
    scrim = np.linspace(0.0, 0.65, 650, dtype=np.float32)[:, None, None]
    cropped[-650:] = (cropped[-650:].astype(np.float32) * (1.0 - scrim)).astype(np.uint8)
    cv2.imwrite(str(dst_png), cropped)


def _gemini_svg_markup(scene: dict[str, Any], ep: dict[str, Any]) -> str | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.8-flash").strip()
    prompt = (
        f"Generate ONLY a standalone colorful kid-friendly 2D/3D-style SVG (<svg viewBox='0 0 {WIDTH} {HEIGHT}' "
        f"width='{WIDTH}' height='{HEIGHT}'>...</svg>) for scene {scene['id']}/7 of '{ep.get('title')}'. "
        f"Visual description: {scene['visual_prompt']}. Keep key action in top 70% and bottom 25% dark/uncluttered."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json"},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=45,
        )
        if not resp.ok:
            return None
        txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        match = re.search(r"<svg[\s\S]*?</svg>", txt, re.I)
        return match.group(0) if match else None
    except Exception:
        return None


def _fallback_svg_markup(scene: dict[str, Any], ep: dict[str, Any]) -> str:
    c1, c2, accent = _series_palette(ep.get("series", ""))
    poses = ["amazed", "puzzled", "peeking", "amazed", "cheering", "amazed", "waving"]
    pose = poses[(scene["id"] - 1) % len(poses)]
    short_title = (ep.get("title") or "Story Time")[:34]
    badge_label = scene.get("title", f"Scene {scene['id']}")[:26]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
      {COMMON_DEFS}
      <linearGradient id="epbg" x1="0" y1="0" x2="0.2" y2="1">
        <stop offset="0%" stop-color="{c1}"/>
        <stop offset="55%" stop-color="{c2}"/>
        <stop offset="100%" stop-color="#0b0d24"/>
      </linearGradient>
      <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#epbg)"/>
      <circle cx="648" cy="640" r="420" fill="{accent}" opacity="0.16" filter="url(#strongGlow)"/>
      {sparkles_svg(800 + scene['id'] * 17, 44, 1550)}
      <g transform="translate(648, 250)" filter="url(#dropShadow)">
        <rect x="-470" y="-82" width="940" height="164" rx="52" fill="#0d1030" opacity="0.72" stroke="{accent}" stroke-width="6"/>
        <text x="0" y="18" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="50" fill="{accent}">{short_title}</text>
      </g>
      <g transform="translate(648, 520)" filter="url(#dropShadow)">
        <circle cx="0" cy="0" r="150" fill="{accent}" opacity="0.22"/>
        <circle cx="0" cy="0" r="110" fill="#ffffff" opacity="0.12" stroke="{accent}" stroke-width="6"/>
        <text x="0" y="16" text-anchor="middle" font-family="Trebuchet MS, sans-serif" font-weight="900" font-size="44" fill="#ffffff">{badge_label}</text>
      </g>
      {tara_svg(648, 1080, scale=1.85, pose=pose)}
      <rect x="0" y="1520" width="{WIDTH}" height="784" fill="url(#safeBottom)"/>
    </svg>"""


def _render_scenes_for_episode(ep: dict[str, Any], scenes: list[dict[str, Any]], scenes_dir: Path) -> str:
    scenes_dir.mkdir(parents=True, exist_ok=True)
    ep_id = ep["episode_id"]
    custom_dir = CUSTOM_SCENES_DIR / f"ep_{ep_id}"
    custom_ready = custom_dir.exists() and all((custom_dir / f"scene_{s['id']}.png").exists() for s in scenes)

    if custom_ready:
        for s in scenes:
            _prepare_custom_png(custom_dir / f"scene_{s['id']}.png", scenes_dir / f"scene_{s['id']}.png")
        return f"custom_scenes/ep_{ep_id}"

    visual_mode = os.getenv("VISUAL_PROVIDER", "playwright_svg").strip().lower()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        for s in scenes:
            svg = _gemini_svg_markup(s, ep) if visual_mode == "gemini_svg" else None
            if not svg:
                svg = _fallback_svg_markup(s, ep)
            html = (
                "<!doctype html><html><body style='margin:0;padding:0;overflow:hidden;background:#000'>"
                f"{svg}</body></html>"
            )
            page.set_content(html, wait_until="load")
            page.screenshot(path=str(scenes_dir / f"scene_{s['id']}.png"), type="png")
        browser.close()
    return visual_mode


def generate_episode(ep: dict[str, Any]) -> Path:
    """Generate a full 1080x1920 MP4 for `ep` and return the output MP4 path."""
    ep_id = int(ep["episode_id"])
    slot = ep["slot"]
    logger = get_logger("episode_generator", episode_id=ep_id, slot=slot)
    work_dir = EPISODES_WORK_DIR / f"ep_{ep_id}"
    audio_dir = work_dir / "audio"
    scenes_dir = work_dir / "scenes"
    audio_dir.mkdir(parents=True, exist_ok=True)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_mp4 = OUTPUT_DIR / f"ep_{ep_id:02d}_{slot}.mp4"
    logger.info("Generating Ep %s (%s): %s", ep_id, slot, ep.get("title"))

    try:
        # 1. Script
        with stage_timer("episode.script", logger, ep_id, slot) as meta:
            gemini_scenes = _gemini_generate_script(ep)
            scenes = gemini_scenes or _default_7_scenes(ep)
            meta["source"] = "gemini" if gemini_scenes else "template"
            meta["scene_count"] = len(scenes)

        # 2. TTS Voiceover per scene
        with stage_timer("episode.tts_mix", logger, ep_id, slot) as meta:
            tts = get_tts_provider()
            active_tts_name = tts.name
            cursor = 0.30
            clips: list[tuple[dict[str, Any], np.ndarray, float, float]] = []
            for sc in scenes:
                sc_audio = audio_dir / f"scene_{sc['id']}.mp3"
                try:
                    tts.synthesize(sc["narration"], sc_audio)
                except Exception as tts_exc:
                    if tts.name == "edge_tts":
                        raise
                    logger.warning("Primary TTS '%s' failed (%s); falling back to edge_tts.", tts.name, tts_exc)
                    tts = EdgeTTSProvider()
                    active_tts_name = "edge_tts (fallback)"
                    tts.synthesize(sc["narration"], sc_audio)
                trimmed = trim_silence(decode_to_mono_f32(sc_audio))
                speech_dur = len(trimmed) / SAMPLE_RATE
                s_dur = speech_dur + sc["pad_after"]
                clips.append((sc, trimmed, cursor, s_dur))
                cursor += s_dur

            total_dur = cursor
            # Enforce strict 30-60s Shorts duration window (target <= 54s) via gentle time-scale if needed
            tempo = 1.0
            if total_dur > 54.0:
                tempo = min(1.45, total_dur / 50.0)
                scaled_clips: list[tuple[dict[str, Any], np.ndarray, float, float]] = []
                new_cursor = 0.30 / tempo
                for sc, speech, _, s_dur in clips:
                    sc_wav_in = audio_dir / f"tmp_in_{sc['id']}.wav"
                    sc_wav_out = audio_dir / f"tmp_out_{sc['id']}.wav"
                    write_wav_stereo(sc_wav_in, np.column_stack([speech, speech]))
                    subprocess.run(
                        ["ffmpeg", "-y", "-v", "error", "-i", str(sc_wav_in), "-filter:a", f"atempo={tempo:.4f}", str(sc_wav_out)],
                        check=True,
                    )
                    sp_scaled = decode_to_mono_f32(sc_wav_out)
                    sc_wav_in.unlink(missing_ok=True)
                    sc_wav_out.unlink(missing_ok=True)
                    new_s_dur = (len(sp_scaled) / SAMPLE_RATE) + (sc["pad_after"] / tempo)
                    scaled_clips.append((sc, sp_scaled, new_cursor, new_s_dur))
                    new_cursor += new_s_dur
                clips = scaled_clips
                total_dur = new_cursor
                cursor = new_cursor

            n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
            voice_buf = np.zeros((n_samples, 2), dtype=np.float32)
            sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
            timeline_scenes: list[dict[str, Any]] = []

            for sc, speech, s_start, s_dur in clips:
                speech_dur = len(speech) / SAMPLE_RATE
                peak = float(np.max(np.abs(speech))) or 1.0
                add_stereo(voice_buf, speech * (0.78 / peak), s_start, pan=0.0)
                add_scene_sfx(sfx_buf, sc["id"], s_start, s_dur)

                total_w = sum(sub["weight"] for sub in sc["subtitles"])
                sub_cursor = s_start
                sub_entries = []
                for idx, sub in enumerate(sc["subtitles"]):
                    chunk_dur = speech_dur * (sub["weight"] / total_w)
                    end_t = sub_cursor + chunk_dur + (
                        min(0.32, sc["pad_after"] * 0.7) if idx == len(sc["subtitles"]) - 1 else 0.0
                    )
                    sub_entries.append(
                        {"text": sub["text"], "highlights": sub["highlights"], "start": round(sub_cursor, 3), "end": round(end_t, 3)}
                    )
                    sub_cursor += chunk_dur

                timeline_scenes.append(
                    {
                        "id": sc["id"],
                        "title": sc["title"],
                        "start": round(s_start, 3),
                        "end": round(s_start + s_dur, 3),
                        "duration": round(s_dur, 3),
                        "subtitles": sub_entries,
                    }
                )

            music_buf = build_background_music(total_dur)
            voice_env = np.abs(voice_buf[:, 0])
            duck_win = int(0.15 * SAMPLE_RATE)
            smooth_env = np.convolve(voice_env, np.ones(duck_win, dtype=np.float32) / duck_win, mode="same")
            duck_gain = np.where(smooth_env > 0.03, 0.55, 1.0).astype(np.float32)[:, None]
            mixed = np.tanh((voice_buf + music_buf * duck_gain * 0.42 + sfx_buf * 0.55) * 0.95) / np.tanh(0.95)
            full_wav = audio_dir / "full_audio.wav"
            write_wav_stereo(full_wav, mixed)
            meta["tts_provider"] = active_tts_name
            meta["duration_sec"] = round(total_dur, 2)

        # 3. Whisper alignment
        with stage_timer("episode.whisper_sync", logger, ep_id, slot) as meta:
            w_res = transcribe_word_timestamps(
                audio_path=full_wav,
                out_json=audio_dir / "whisper_words.json",
                out_srt=audio_dir / "whisper_words.srt",
            )
            meta["word_count"] = len(w_res.get("words", []))
            meta["backend"] = w_res.get("backend")

        # 4. Visuals (custom_scenes/ep_<ID>/ -> gemini_svg -> playwright_svg) + Branded Cover Poster
        with stage_timer("episode.visuals", logger, ep_id, slot) as meta:
            visual_used = _render_scenes_for_episode(ep, scenes, scenes_dir)
            poster_path = OUTPUT_DIR / f"ep_{ep_id:02d}_{slot}_poster.png"
            generate_poster(ep, out_poster_path=poster_path, scene1_path=scenes_dir / "scene_1.png")
            meta["visual_provider"] = visual_used
            meta["scene_count"] = len(scenes)
            meta["poster_path"] = str(poster_path.relative_to(ROOT_DIR))
        print(f"  [episode_generator] Visuals source={visual_used}, poster={poster_path.name}, TTS={tts.name}, duration={total_dur:.2f}s")

        # 5. FFmpeg 1080x1920 render
        with stage_timer("episode.ffmpeg_render", logger, ep_id, slot) as meta:
            scene_imgs = {sc["id"]: cv2.imread(str(scenes_dir / f"scene_{sc['id']}.png"), cv2.IMREAD_COLOR) for sc in scenes}
            poster_bgr = load_poster_bgr(poster_path)
            poster_hold_sec = 0.55
            poster_fade_sec = 0.25
            sub_cards = [
                (float(sub["start"]), float(sub["end"]), render_subtitle_rgba(sub["text"], sub["highlights"]))
                for sc in timeline_scenes
                for sub in sc["subtitles"]
            ]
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
                    frame = sample_ken_burns(scene_imgs[sc["id"]], sc["id"], (t - sc["start"]) / max(0.001, sc["duration"]))
                    if cur_idx < len(timeline_scenes) - 1:
                        time_to_end = sc["end"] - t
                        if 0.0 <= time_to_end < TRANSITION_SEC:
                            nxt = timeline_scenes[cur_idx + 1]
                            nxt_frame = sample_ken_burns(
                                scene_imgs[nxt["id"]], nxt["id"], max(0.0, (t - nxt["start"]) / max(0.001, nxt["duration"]))
                            )
                            frame = cv2.addWeighted(
                                nxt_frame, 1.0 - (time_to_end / TRANSITION_SEC), frame, time_to_end / TRANSITION_SEC, 0
                            )
                    sparkles.draw(frame, t)
                    overlay_watermark(frame, watermark)
                    for s_start, s_end, card in sub_cards:
                        if s_start <= t <= s_end:
                            overlay_subtitle(frame, card, t - s_start)
                            break
                    # Crisp content-name poster on Frame 0..0.55s so every platform's Frame-0 thumbnail matches
                    if poster_bgr is not None and t < poster_hold_sec:
                        fade_start = poster_hold_sec - poster_fade_sec
                        if t <= fade_start:
                            frame = poster_bgr.copy()
                        else:
                            w_scene = (t - fade_start) / poster_fade_sec
                            frame = cv2.addWeighted(frame, w_scene, poster_bgr, 1.0 - w_scene, 0)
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
            meta["output"] = str(out_mp4.relative_to(ROOT_DIR))
            meta["size_bytes"] = int(p_info["format"]["size"])
            meta["duration_sec"] = round(float(p_info["format"]["duration"]), 2)
        return out_mp4
    except Exception as exc:
        logger.exception("Episode generation failed for Ep %s (%s): %s", ep_id, slot, exc)
        log_event("episode.generate", episode_id=ep_id, slot=slot, status="error", details={"error": str(exc)})
        raise
