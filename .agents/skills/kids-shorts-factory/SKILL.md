---
name: kids-shorts-factory
description: >-
  Use this skill when generating Telugu-first kids educational YouTube Shorts,
  Instagram Reels, and Facebook Reels for Tiny Genius (daily_quota=4 in
  core/channels/tiny_genius/channel.yaml), inspecting live pipeline state
  restored from private Supabase pipeline-runtime-v1 (ephemerally unpacked to
  tinygenius/data/episodes_status.json), customizing Telugu TTS voices/subtitles,
  integrating Space/NASA B-roll, running Content Brain/preflight checks, or
  coordinating isolated Zinker stickman comedy Shorts (including Space Comedies).
---

# Kids Shorts Factory (Tiny Genius & Isolated Zinker Pipeline)

Use this skill to produce and publish daily vertical `9:16` educational Shorts for **Tiny Genius** (`tts_lang: te-IN`, Telugu families & kids ages 4–11) and keep its sibling comedy channel **Zinker** strictly isolated.

## Workspace Map

- `core/` — Multi-channel orchestration (`core/runner.py`, `core/config.py`, `core/auth.py`, `core/uploaders.py`, `core/telemetry.py`, `core/engagement.py`, `core/scripts_store.py`, `core/trends.py`, `core/channels/tiny_genius/channel.yaml`, `core/channels/zinker/channel.yaml`).
- Private Supabase `pipeline-runtime-v1` (`core/ci/cloud_state.py`, restored ephemerally to `tinygenius/data/episodes_status.json` & `tinygenius/data/scripts.json` — not tracked live state in git) — Live episode queue & synced script manifest (`launch_start_date: "2026-12-07"`, `timezone: "Asia/Kolkata"`, `daily_quota: 4` across `slot_1_0730` 09:30 IST, `slot_2_1230` 12:30 IST, `slot_4_1630` 16:30 IST, and `slot_5_1900` 19:00 IST; retired slots `slot_2_1030`, `slot_3_1330`, and `slot_6_2100` removed; statuses `pending` | `generated` | `scheduled` | `uploaded`).
- `tinygenius/data/content_brain.json` & `tinygenius/content_brain.py` — Series directives (`use_mascot=false` strictly for Series 1–3; `true` for Series 4–6), 7 micro-critics, rubric validation (`python tinygenius/content_brain.py --check`), and analytics tuning.
- `tinygenius/` — Core pipeline:
  - `daily_runner.py` (`python -m tinygenius.daily_runner`) & `plugin.py`
  - `queue_planner.py` (daily topic mix: 1 `library` + 1 `tech` + 1 `god` + 1 `free`, anti-repetition diversity, Telugu/Space topic planning)
  - `episode_generator.py` (adaptive Telugu script generation, `custom_storyline`/`setting_hint`/`dynamic_insights_note` injection, TTS synthesis, broadcast audio DSP/loudnorm, timing sync, render)
  - `tts_providers.py` (`tts_provider: auto`, 25 Gemini 3.8 Telugu voices in `GEMINI_TELUGU_VOICE_CATALOG`, 6 Edge-TTS Telugu personas in `TELUGU_EDGE_PERSONAS`)
  - `generate_audio.py` (multi-mood procedural BGM + speech-safe SFX stingers)
  - `visual_fetcher.py` (Cloudflare FLUX / Gemini Image + `is_nasa_space_episode()` + `fetch_nasa_video_broll()` for real NASA imagery/video B-roll on Scenes 3 & 5)
  - `render_video.py` (Ken Burns + Playwright Chromium native Telugu Unicode caption cards when `subtitle_style: "telugu"`, Pillow high-contrast kinetic cards for `tenglish`, NASA B-roll compositing, H.264/AAC)
  - `metadata_builder.py` & `poster_generator.py` (`1080x1920` cover posters & platform metadata)
  - `automation/preflight_check.py` (16-check preflight validation covering assets, toolchain, TTS/AI keys, YouTube OAuth, Meta, Cloudinary, Supabase)
  - `colab/free_t4_scene_generator.ipynb` + `custom_scenes/ep_<ID>/scene_1.png..scene_7.png` (optional weekly $0 GPU batch art)
- `tinygenius/logs/` & `tinygenius/.env` — Isolated logs/secrets (NEVER mix with `zinker/.env`, `zinker/credentials/`, or `zinker/data/`).
- `zinker/` — Strictly isolated teen/college watercolor stickman comedy channel (`zinker/runner.py`, `zinker/story_engine.py`, `zinker/flux_visuals.py`, `zinker/audio_engine.py`, `zinker/cinema_renderer.py`, `zinker/queue_extender.py`, `zinker/insights_engine.py`, `zinker/name_scrub.py`), supporting everyday Indian skits + Space Comedies (`WORLD_STYLE_SPACE`, bubble astronaut helmets) with zero proper character names.

## End-to-End Daily Workflow

1. **Check Pipeline State, Preflight & Logs**
   - Run `python tinygenius/content_brain.py --check` after any Content Brain edit.
   - Run `python tinygenius/automation/preflight_check.py` (16 checks) or `python -m zinker.runner --preflight` (12 checks) before live runs.
   - Inspect status/schedule with `python -m tinygenius.daily_runner --status` or `--dry-run [--ep ID]`; view logs with `--logs`.
   - Never overwrite episodes already marked `"generated"`, `"scheduled"`, or `"uploaded"` unless explicitly asked to repair/re-run them.

2. **Generate Adaptive Topic-Matched Telugu Scripts (10–12 Scenes, ~24–55s)**
   - Pull `title`, `series`, `hook`, `takeaway`, `visual_idea` (plus optional `custom_storyline`, `setting_hint`, `dynamic_insights_note`) from the live queue restored from private Supabase `pipeline-runtime-v1` into `tinygenius/data/episodes_status.json`.
   - `_llm_generate_script` targets `10–12` rapid-beat scenes (`7–12` accepted), adapts setting, cast, and metaphors naturally to each episode's world instead of forcing repetitive school bus/kitchen props, avoids banned fillers (`నమస్కారం`, `ఒకప్పుడు`, `అరెరే`, `Arere`, `Areare`), pairs conversational spoken Telugu Unicode `narration` with word-aligned `subtitle_tenglish`, attaches `guess_prompt` + `cheat_sheet` (`<=38` char bullets), and scores via `critique_and_upgrade_script`.
   - For Space/ISRO/NASA/Solar/Planet episodes (`is_nasa_space_episode(ep)`), keep Scenes 3 & 5 grounded in real outer-space imagery with clean 2–4 word English NASA queries (`rocket launch liftoff`, `spacecraft earth orbit`, `moon craters surface`).

3. **Synthesize Telugu TTS, Broadcast Vocal EQ & Clean Mix**
   - `tts_providers.py` defaults to `tts_provider: auto` (preferring `gemini-3.8-flash-tts` turn-based Telugu expressive voices in `GEMINI_TELUGU_VOICE_CATALOG`, falling back to per-scene `edge-tts` `TELUGU_EDGE_PERSONAS`). Call `list_telugu_voice_options()` for all curated Gemini + Edge options.
   - Audio DSP chain (`episode_generator.py` & `generate_audio.py`, mirrored in `zinker/audio_engine.py`): multi-band broadcast vocal EQ (`highpass=90 Hz`, `-2.6 dB @ 245 Hz` de-mud, `+2.6 dB @ 2.75 kHz` presence, `+1.6 dB @ 6.2 kHz` air, `acompressor`, `alimiter`), active-speech RMS leveling (`_normalize_active_speech_rms`), stereo BGM vocal-pocket EQ (`_shape_bgm_vocal_pocket`), lookahead RMS ducking (`smooth_duck_gain`, `duck=0.28`), speech-safe SFX levels, linear mix + two-pass EBU R128 `loudnorm` (`-14 LUFS`, `-1.5 dBTP`, `LRA 7.0`).

4. **Align Captions (Em-Dash Safe) & Render Native Subtitles**
   - Word timing supports Gemini turn-aligned phrasing, per-scene Edge-TTS WordBoundary events (`_SPLIT_DASH_RE` handles em-dashes/hyphens), Whisper fallback on clean `speech_dry.wav`, and pause-DP segmentation guard against degenerate alignment.
   - `subtitle_style` in `channel.yaml` or episode config selects `"tenglish"` (Pillow kinetic pop cards) or `"telugu"` (Playwright Chromium + `Noto Sans Telugu` complex shaping cards via `_render_telugu_cards_playwright` in `render_video.py`; ensure `fonts-noto-core` is installed in Linux CI).

5. **Visuals, NASA B-Roll, Overlays & 1080×1920 Video Render**
   - Generates per-scene visuals concurrently (custom Colab PNGs -> free 3rd-party NASA/Wikimedia/Pexels/Pixabay B-roll/photos -> Cloudflare FLUX `@cf/black-forest-labs/flux-1-schnell` -> Gemini Image), then composites real downloaded NASA/Pexels video B-roll on eligible mid-video scenes (`TINYGENIUS_NASA_VIDEO_BROLL=1`). `metadata_builder.py` automatically appends 3rd-party attribution credits & source hashtags (`#NASA`, `#WikimediaCommons`, `#Pexels`, `#Pixabay`) from `media_attributions`.
   - `episode_generator.py` / `render_video.py` add a `0.55s` Cover Poster Intro Frame at `t=0`, Ken Burns motion, sparkles, watermark, bottom caption scrim, mid-video `guess_prompt` interactive card + final `1.5s` saveable `cheat_sheet` overlay (`total_dur - 1.5`), and H.264/AAC encoding (`24.0–60.0s`).
   - Before publishing any video, confirm via `ffprobe` (`1080x1920`, H.264 + AAC) and visually inspect extracted frames (`scene_*` / rendered keyframes) to verify artwork detail and zero clipped/missing-glyph subtitles.

6. **Zinker Stickman & Space Comedy Pipeline (Isolated, 8–10 Scenes)**
   - `zinker/story_engine.py` targets `8–10` rapid scenes (`1.8–2.6s`/cut, `40–62` spoken words, `15–24s` Short pacing in `audio_engine.py`) and auto-triggers `WORLD_STYLE_SPACE` (watercolor cosmos/spaceship + stickmen in clear bubble helmets) when metadata/prompts match `_SPACE_COMEDY_RE`.
   - Always pass text through `zinker.name_scrub` (`has_name` must be `False` — role IDs only, zero proper names).

7. **Upload, Crosspost Mode & Analytics Readback (`yt-analytics.readonly`)**
   - `core/runner.py` handles independent YouTube (`youtube_units_day: 10000`, `min_gap_minutes`), Instagram (`cloudinary` temporary relay, auto-cleaned after publish), and Facebook (`fb_upload_mode: ig_crosspost` in both `channel.yaml` files delegates FB Reels via Instagram crosspost instead of direct FB Graph uploads).
   - Engagement & retention readback uses `yt-analytics.readonly` OAuth scope (`YT_ANALYTICS_URL`, checked in preflight via `token_has_analytics_scope`) to populate `averageViewPercentage` and sync deduplicated `(episode_id, platform)` rows into Supabase (`episode_analytics` for Tiny Genius via `BaseAnalyticsCollector`, `zinker_analytics` for Zinker via `zinker/insights_engine.py` + `ZinkerPlugin.sync_insights`). If 401/403 (`yt_analytics_scope_unavailable`), re-run per-channel `--auth` (`python tinygenius/uploaders/youtube_uploader.py --auth` or `python -m zinker.uploaders.youtube_stickman --auth`). When tuning for reach/retention, keep captions/titles language-matched, avoid burst uploads outside peak IST slots, and prefer saveable/DM-share prompts over repetitive bot-seeded comments.
