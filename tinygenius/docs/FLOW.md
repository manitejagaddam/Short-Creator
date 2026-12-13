# Tiny Genius — 6/Day Shorts & Reels Automation Flow

End-to-end **$0 Free-Tier** production and publishing pipeline for **Tiny Genius** (`@tiny_genius_001`), delivering 6 vertical (`1080x1920`, 24-32s) educational videos per day (one per slot: 07:30, 10:30, 13:30, 16:30, 19:00, 21:00 IST). The launch calendar starts `2026-12-07`; the catalog in `tinygenius/data/episodes_status.json` currently holds 85 episodes and is topped up automatically (see Daily Mix).

### Daily Mix (every day = exactly 6 slots)

| Share | `topic_category` | Series (Mascot) | Notes |
|---|---|---|---|
| 1 | `tech` | Series 4 Science Mysteries (Mascot ON) | How everyday technology works, one kid-friendly analogy |
| 1 | `god` | Series 1 Devotional Stories (Mascot OFF) | Respectful, factual, story-based god/festival information |
| 4 | `free` | LLM-chosen from today's context (trends + grounded search + Content Brain winners) | Distinct series preferred; Mascot OFF = Series 1-3, Mascot ON = Series 4-6 |

`TinyGeniusPlugin.replenish_queue` (`tinygenius/queue_planner.py`) runs at the start of every script batch: it reuses catalog episodes where they fit, generates only the missing slots with the LLM, dedupes against ALL existing titles by normalised-token overlap, keeps slot/time/playlist consistency, and never inserts generic placeholder titles (a failed LLM call simply leaves the slot for the next run).

---

## 1. System Flowchart

```mermaid
flowchart TD
    A["Weekly Colab T4 Batch (tinygenius/colab/free_t4_scene_generator.ipynb)"] --> B["Upload tinygenius/data/episodes_status.json & Pick TARGET_WEEK"]
    B --> C["Generate 7 PNGs per Episode (1080x1920) -> week_N_scenes.zip"]
    C --> D["Unzip into tinygenius/custom_scenes/ep_ID/"]

    E["Windows Task Scheduler -> tinygenius/automation/run_daily.bat"] --> F["python -m tinygenius.daily_runner --catch-up --live"]
    F --> G["Read tinygenius/data/episodes_status.json"]
    G --> H{"Video Generated?"}

    H -- "No (status=pending)" --> I["tinygenius/episode_generator.py"]
    I --> J["Script: Groq/Gemini JSON mode (+1 retry) + deterministic Content Brain critic (LLM only rewrites failing scenes); no static template"]
    J --> K["TTS: Gemini 3.8 Flash TTS (Kore) / Edge-TTS Fallback"]
    K --> L["Word Sync: Edge-TTS WordBoundary (exact) or faster-whisper on the dry speech track -> whisper_words.json + .srt"]
    L --> M{"tinygenius/custom_scenes/ep_ID/ exists?"}
    M -- "Yes" --> N["Use Colab T4 PNGs"]
    M -- "No" --> O["Concurrent per-scene visuals (cached by prompt hash): Cloudflare FLUX -> Gemini Image -> NASA/Pexels"]
    N --> P["Mix (per-episode BGM preset, smooth ducking, loudnorm -14 LUFS) + FFmpeg 1080x1920 CRF21 Render + Ken Burns + Subtitles + Watermark"]
    O --> P
    P --> Q["ffprobe Verification (1080x1920, 24-60s, H.264 + AAC)"]

    H -- "Yes (status=generated)" --> Q
    Q --> R["tinygenius/metadata_builder.py -> build_upload_metadata(ep)"]
    R --> S["tinygenius/uploaders/youtube_uploader.py (YT Data API v3, Public & Comments Enabled)"]
    R --> T["tinygenius/uploaders/instagram_uploader.py (Cloudinary Signed Temp -> IG Graph API v21.0 Reels)"]
    R --> TF["tinygenius/uploaders/facebook_uploader.py (FB Page Reels Graph API v21.0)"]
    S --> U["Update tinygenius/data/episodes_status.json (youtube_url, instagram_url, facebook_url, status=uploaded)"]
    T --> U
    TF --> U
    U --> V["Redacted Logs (tinygenius/logs/daily_runner_YYYY-MM-DD.log, pipeline_events.jsonl, ep_ID_slot.log)"]
```

---

## 2. Weekly Colab T4 Visual Batching (Optional $0 GPU Upgrade)

1. Open [free_t4_scene_generator.ipynb](file:///c:/Users/manit/OneDrive/Desktop/Projects/Self/yt%20shorts/tinygenius/colab/free_t4_scene_generator.ipynb) in Google Colab (**Runtime -> Change runtime type -> T4 GPU**).
2. Upload `tinygenius/data/episodes_status.json` when prompted (or mount Google Drive).
3. Keep `TARGET_WEEK = "next_pending"` (or `1..5`) and run all cells to generate 7 storybook 9:16 PNGs per episode.
4. Download `week_<N>_scenes.zip` and extract its `ep_<ID>/` folders into `tinygenius/custom_scenes/`:
   ```powershell
   Expand-Archive -Path "$env:USERPROFILE\Downloads\week_1_scenes.zip" -DestinationPath ".\tinygenius\custom_scenes" -Force
   ```
   *(If `tinygenius/custom_scenes/ep_<ID>/` is not present for an episode, `tinygenius/episode_generator.py` automatically generates concurrent AI visuals (Cloudflare FLUX, Gemini Image, NASA/Pexels; finished scenes are cached by prompt hash and resumed after a partial failure).)*

---

## 3. Daily Commands & Manual Testing

- **Run full preflight health & catalog order audit:**
  ```powershell
  python -m tinygenius.automation.preflight_check
  ```
- **Inspect schedule & counts (`Asia/Kolkata`, starting `2026-12-07`):**
  ```powershell
  python -m tinygenius.daily_runner --status
  ```
- **Safe dry-run for today's slots:**
  ```powershell
  python -m tinygenius.daily_runner --dry-run
  ```
- **Dry-run a specific date or week:**
  ```powershell
  python -m tinygenius.daily_runner --date 2026-12-08 --dry-run
  python -m tinygenius.daily_runner --week 1 --dry-run
  ```
- **Travel / Away Mode — Pre-schedule `N` days ahead in one command (laptop can stay off):**
  ```powershell
  # Preview next N days (e.g. 5 days from tomorrow):
  python -m tinygenius.daily_runner --date 2026-12-08 --schedule-days 5 --dry-run

  # Generate & pre-schedule all N days onto YouTube (publishAt) & Facebook (scheduled_publish_time):
  python -m tinygenius.daily_runner --date 2026-12-08 --schedule-days 5 --live
  ```
  *(Note: Instagram's Graph API v21.0 does not support native future `publishAt`, so `--ig-schedule-mode queue` holds Instagram Reels ready with their poster + caption for `--catch-up` or Meta Business Suite Planner, or pass `--ig-schedule-mode publish_now` to post IG immediately.)*
- **Run live generation & upload for today (plus any missed earlier slots):**
  ```powershell
  python -m tinygenius.daily_runner --catch-up --live
  ```
- **View recent JSONL pipeline events & log file paths:**
  ```powershell
  python -m tinygenius.daily_runner --logs
  ```
- **Check platform upload readiness (no secrets printed):**
  ```powershell
  python -m tinygenius.uploaders.youtube_uploader --check
  python -m tinygenius.uploaders.instagram_uploader --check
  python -m tinygenius.uploaders.facebook_uploader --check
  ```

---

## 4. Automated Windows Task Scheduler Setup

- **Check scheduler task status:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\tinygenius\automation\setup_windows_scheduler.ps1 -Status
  ```
- **Install daily tasks with missed-run catch-up:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\tinygenius\automation\setup_windows_scheduler.ps1 -Install
  ```
- **Remove scheduled tasks:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\tinygenius\automation\setup_windows_scheduler.ps1 -Uninstall
  ```
