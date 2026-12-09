---
name: kids-shorts-factory
description: >-
  Use this skill when generating kids educational YouTube Shorts and Instagram
  Reels, checking the daily 2x/day production pipeline state in
  tinygenius/data/episodes_status.json, or running/automating script, TTS voiceover,
  Whisper subtitle alignment, 9:16 FFmpeg rendering, and auto-uploading to
  YouTube Shorts and Instagram Reels.
---

# Kids Shorts Factory (2x/Day Automation Pipeline)

Use this skill to produce and publish daily educational 9:16 vertical videos for children ages 4–10 (2 slots/day: **Morning** History, Heritage & Wonders; **Afternoon** STEM, Space, Nature & Inventions).

## Workspace Map

- `core/` — Shared multi-channel orchestration (`core/runner.py`, `core/config.py`, `core/channels/`, `core/shared/`, `core/plugins/`, `core/scripts/`, `core/cloudflare/`).
- `tinygenius/docs/ideas_catalog.md` — Master 60-episode catalog, 30-day 2x/day launch calendar, platform strategy, and AI prompt templates.
- `tinygenius/data/episodes_status.json` — Live week-wise state tracker (`launch_start_date: "2026-12-07"`, `timezone: "Asia/Kolkata"`, `daily_quota: 2`) recording `day`, `scheduled_date` (`2026-12-07`..`2027-01-05`), `week` (`1`–`5`), `week_label`, `slot`, `episode_id`, `status` (`pending` | `generated` | `uploaded`), `video_path`, `youtube_url`, `instagram_url`, `facebook_url`, and `updated_at`.
- `tinygenius/` — Modular video pipeline scripts (`episode_generator.py`, `pipeline_logger.py`, `generate_audio.py`, `tts_providers.py`, `whisper_sync.py`, `render_video.py`, `poster_generator.py`, `metadata_builder.py`, `plugin.py`).
- `tinygenius/colab/free_t4_scene_generator.ipynb` — Free ($0) Google Colab T4 GPU weekly batch notebook (`TARGET_WEEK="next_pending"` or `1..5`, `SKIP_EXISTING=True`, `MAX_EPISODES=14`) exporting `week_<N>_scenes.zip` with `ep_<ID>/scene_1.png..scene_7.png`.
- `tinygenius/custom_scenes/ep_<ID>/` — Drop-in folder for custom 1080×1920 PNG scenes (`scene_1.png`..`scene_7.png`); extract `week_<N>_scenes.zip` directly into `tinygenius/custom_scenes/`.
- `tinygenius/uploaders/youtube_uploader.py` — YouTube Data API v3 OAuth (`--check`, `--auth`, `upload_short()`) with `categoryId="27"`, `YOUTUBE_DEFAULT_PRIVACY=public`, and `selfDeclaredMadeForKids=False` (comments enabled).
- `tinygenius/uploaders/instagram_uploader.py` — Instagram Graph API v21.0 Reels uploader (`CLOUDINARY_URL` with cleanup or `PUBLIC_MEDIA_BASE_URL`).
- `tinygenius/uploaders/facebook_uploader.py` — Facebook Page Reels Graph API v21.0 uploader (`FB_PAGE_ID` + `META_ACCESS_TOKEN` with `pages_manage_posts`).
- `tinygenius/daily_runner.py` — Date/week-aware orchestrator (`python -m tinygenius.daily_runner`) supporting `--status` (Week 1–5 table), `--dry-run`, `--date YYYY-MM-DD`, `--week N`, `--catch-up`, and `--logs`.
- `tinygenius/logs/` — Structured runtime logs (`daily_runner_YYYY-MM-DD.log`, `pipeline_events.jsonl`, and per-episode `ep_<ID>_<slot>.log`) with automatic secret redaction.
- `tinygenius/.env` / `.env.example` — API keys and credentials for Gemini Free Tier (`FREE_TIER_ONLY=true`), TTS, visuals, YouTube OAuth, and Instagram Graph API.
- `zinker/` — Isolated Zinker stickman comedy channel (`zinker/runner.py`, `zinker/plugin.py`, `zinker/data/`, `zinker/uploaders/`, `zinker/dashboard/`, `zinker/web/`).

## End-to-End Daily Workflow

1. **Check Daily 2x/Day Pipeline State & Logs**
   - Run `python -m tinygenius.daily_runner --status` to view the Week 1–5 schedule table and counts, `python -m tinygenius.daily_runner --dry-run` for today (`Asia/Kolkata` via `scheduled_date`), or target a specific window with `--date YYYY-MM-DD`, `--week N`, `--catch-up`, or `--schedule-days N` (travel mode: batch-generates and pre-schedules YouTube `publishAt` + Facebook `scheduled_publish_time` at `07:30`/`16:30` IST while queueing Instagram via `--ig-schedule-mode queue`).
   - Inspect recent pipeline events and log file paths with `python -m tinygenius.daily_runner --logs` (logs live in `tinygenius/logs/`).
   - Do not regenerate episodes already marked `"generated"`, `"scheduled"`, or `"uploaded"` unless explicitly requested.

2. **Write the Timed Kid-Friendly Script (35–55s)**
   - Pull the episode's `title`, `series`, `hook`, `takeaway`, and `visual_idea` from `tinygenius/data/episodes_status.json`.
   - Use the **Voiceover Script & Tone Prompt Template** in `tinygenius/docs/ideas_catalog.md` (Section 3.2) to produce 6–7 timed scenes (~95–112 spoken words total, ~42–48s spoken duration), 2–4 word burned-in subtitle chunks, 9:16 visual prompts, and SFX cues.
   - Keep tone warm, joyful, age-appropriate (no scary/graphic imagery), and end with a curiosity question instead of "like and subscribe".

3. **Generate Smooth Storyteller TTS Voiceover**
   - Synthesize speech using `tinygenius/tts_providers.py` / `tinygenius/episode_generator.py` (defaults to $0 `gemini-3.8-flash-tts` with `Kore` voice when `FREE_TIER_ONLY=true` and `GEMINI_API_KEY` is set, with local `kokoro` / `edge-tts` fallback, plus optional ElevenLabs/OpenAI adapters).
   - Mix narration with soft kids-friendly background music (-18 to -22 dB under voice) and playful SFX chimes (`full_audio.wav` / stereo track).

4. **Align Subtitles with Whisper (Word-Level Sync)**
   - Run `tinygenius/whisper_sync.py` on the generated voiceover audio to extract word-level timestamps via `faster-whisper`, producing `whisper_words.json` and `.srt` so burned-in captions snap tightly to every spoken phrase.

5. **Generate 9:16 AI Visuals / Video Clips (Weekly Colab Batch)**
   - Preferred $0 high-craft option: Upload `tinygenius/data/episodes_status.json` once a week into `tinygenius/colab/free_t4_scene_generator.ipynb` on a free Google Colab T4 GPU (`TARGET_WEEK="next_pending"` or `1..5`, `SKIP_EXISTING=True`, `MAX_EPISODES=14`), download `week_<N>_scenes.zip`, and extract it into `tinygenius/custom_scenes/` so each episode lands at `tinygenius/custom_scenes/ep_<ID>/scene_1.png..scene_7.png`.
   - Automated local/free fallbacks inside `tinygenius/episode_generator.py`: `gemini_svg` (`gemini-3.8-flash` / `gemini-3.5-flash-lite` SVG -> Playwright PNG) or `playwright_svg`.
   - Keep subjects framed in the upper-middle 60% so the lower-middle subtitle safe zone stays uncluttered.

6. **Generate Branded Content-Name Poster & Render 1080×1920 Video (FFmpeg)**
   - Generate a `1080×1920` cover poster via `tinygenius/poster_generator.py` (`tinygenius/output/ep_<ID>_<slot>_poster.png`) displaying the **Tiny Genius** badge, Scene 1 preview, and the episode's exact **Content Name** centered inside the `1:1` profile-grid safe box.
   - Run `tinygenius/episode_generator.py` (or `tinygenius/render_video.py` / `python -m tinygenius.daily_runner`) to embed a crisp `0.55s` Poster Intro Frame at `t=0` (so Frame 0 on all platforms shows the Content Name), assemble scenes with smooth Ken Burns zoom/pan, Tiny Genius top-left watermark, bold high-contrast kinetic subtitles in the safe zone, and H.264 + AAC stereo encoding.
   - Save clean master `.mp4` files (e.g., `tinygenius/output/ep_<ID>_<slot>.mp4`).

7. **Verify Video & Visual Quality Before Uploading**
   - Confirm via `ffprobe` that the rendered `.mp4` has a `1080x1920` (9:16) H.264 video stream, an AAC audio stream, and duration strictly between **30.0s and 60.0s**.
   - Extract 3–4 sample frames with `ffmpeg` and inspect them (plus the generated poster PNG) visually to confirm subtitles and content titles are legible and free of clipping or UI overlap.

8. **Upload to YouTube Shorts, Instagram Reels & Facebook Reels**
   - Use `tinygenius/metadata_builder.py` (`build_upload_metadata(ep)`) and pass the episode's `poster_path` consistently across all platforms.
   - **YouTube Shorts:** Verify OAuth readiness with `python tinygenius/uploaders/youtube_uploader.py --check` (run `--auth` once to save `tinygenius/credentials/youtube_token.json`), then upload via `tinygenius/uploaders/youtube_uploader.py` (`categoryId="27"`, `YOUTUBE_DEFAULT_PRIVACY=public`, `selfDeclaredMadeForKids=False` so comments stay enabled, best-effort `thumbnails/set` from `poster_path`).
   - **Instagram Reels & Facebook Page Reels:** Upload via `tinygenius/uploaders/instagram_uploader.py` (passes `cover_url` from `poster_path` via Cloudinary/public host) and `tinygenius/uploaders/facebook_uploader.py` (`FB_PAGE_ID`, `META_ACCESS_TOKEN` with `pages_manage_posts`, passing `title`).
   - Each platform uploads independently when its credentials are ready; if a platform is not yet configured, leave its URL `null` and never fake an upload.

9. **Update Pipeline State (`tinygenius/data/episodes_status.json`)**
   - `tinygenius/daily_runner.py` records `"video_path"`, `"youtube_url"`, `"instagram_url"`, `"facebook_url"`, `"updated_at"` (UTC ISO-8601), and sets `"status"` to `"generated"` or `"uploaded"` once all enabled platforms succeed.
