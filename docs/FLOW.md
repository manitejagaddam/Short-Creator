# Tiny Genius — 2x/Day Shorts & Reels Automation Flow

End-to-end **$0 Free-Tier** production and publishing pipeline for **Tiny Genius** (`@tiny_genius_001`), delivering 2 vertical (`1080x1920`) educational videos per day across a 30-day launch calendar (`2026-12-07` to `2027-01-05`, 60 episodes total).

---

## 1. System Flowchart

```mermaid
flowchart TD
    A["Weekly Colab T4 Batch (colab/free_t4_scene_generator.ipynb)"] --> B["Upload data/episodes_status.json & Pick TARGET_WEEK"]
    B --> C["Generate 7 PNGs per Episode (1080x1920) -> week_N_scenes.zip"]
    C --> D["Unzip into custom_scenes/ep_ID/"]

    E["Windows Task Scheduler (07:30 & 16:30 IST) -> automation/run_daily.bat"] --> F["python daily_runner.py --catch-up --live"]
    F --> G["Read data/episodes_status.json (Morning & Afternoon Slots)"]
    G --> H{"Video Generated?"}

    H -- "No (status=pending)" --> I["demo_short/episode_generator.py"]
    I --> J["Script: Gemini 3.8 Flash Free Tier or Template"]
    J --> K["TTS: Gemini 3.8 Flash TTS (Kore) / Edge-TTS Fallback"]
    K --> L["Word Sync: faster-whisper (base) -> whisper_words.json + .srt"]
    L --> M{"custom_scenes/ep_ID/ exists?"}
    M -- "Yes" --> N["Use Colab T4 PNGs"]
    M -- "No" --> O["Fallback: gemini_svg -> playwright_svg"]
    N --> P["FFmpeg 1080x1920 Render + Ken Burns + Subtitles + Tiny Genius Watermark"]
    O --> P
    P --> Q["ffprobe Verification (1080x1920, 30-60s, H.264 + AAC)"]

    H -- "Yes (status=generated)" --> Q
    Q --> R["demo_short/metadata_builder.py -> build_upload_metadata(ep)"]
    R --> S["uploaders/youtube_uploader.py (YT Data API v3, Public & Comments Enabled)"]
    R --> T["uploaders/instagram_uploader.py (Cloudinary Signed Temp -> IG Graph API v21.0 Reels)"]
    R --> TF["uploaders/facebook_uploader.py (FB Page Reels Graph API v21.0)"]
    S --> U["Update data/episodes_status.json (youtube_url, instagram_url, facebook_url, status=uploaded)"]
    T --> U
    TF --> U
    U --> V["Redacted Logs (logs/daily_runner_YYYY-MM-DD.log, pipeline_events.jsonl, ep_ID_slot.log)"]
```

---

## 2. Weekly Colab T4 Visual Batching (Optional $0 GPU Upgrade)

1. Open [free_t4_scene_generator.ipynb](file:///c:/Users/manit/OneDrive/Desktop/Projects/Self/yt%20shorts/colab/free_t4_scene_generator.ipynb) in Google Colab (**Runtime -> Change runtime type -> T4 GPU**).
2. Upload `data/episodes_status.json` when prompted (or mount Google Drive).
3. Keep `TARGET_WEEK = "next_pending"` (or `1..5`) and run all cells to generate 7 storybook 9:16 PNGs per episode.
4. Download `week_<N>_scenes.zip` and extract its `ep_<ID>/` folders into `custom_scenes/`:
   ```powershell
   Expand-Archive -Path "$env:USERPROFILE\Downloads\week_1_scenes.zip" -DestinationPath ".\custom_scenes" -Force
   ```
   *(If `custom_scenes/ep_<ID>/` is not present for an episode, `episode_generator.py` automatically falls back to `gemini_svg` or local `playwright_svg`.)*

---

## 3. Daily Commands & Manual Testing

- **Run full preflight health & catalog order audit:**
  ```powershell
  python automation/preflight_check.py
  ```
- **Inspect Week 1–5 schedule & counts (`Asia/Kolkata`, starting `2026-12-07`):**
  ```powershell
  python daily_runner.py --status
  ```
- **Safe dry-run for today's morning + afternoon slots:**
  ```powershell
  python daily_runner.py --dry-run
  ```
- **Dry-run a specific date or week:**
  ```powershell
  python daily_runner.py --date 2026-12-08 --dry-run
  python daily_runner.py --week 1 --dry-run
  ```
- **Travel / Away Mode — Pre-schedule `N` days ahead in one command (laptop can stay off):**
  ```powershell
  # Preview next N days (e.g. 5 days from tomorrow):
  python daily_runner.py --date 2026-12-08 --schedule-days 5 --dry-run

  # Generate & pre-schedule all N days onto YouTube (publishAt) & Facebook (scheduled_publish_time):
  python daily_runner.py --date 2026-12-08 --schedule-days 5 --live
  ```
  *(Note: Instagram's Graph API v21.0 does not support native future `publishAt`, so `--ig-schedule-mode queue` holds Instagram Reels ready with their poster + caption for `--catch-up` or Meta Business Suite Planner, or pass `--ig-schedule-mode publish_now` to post IG immediately.)*
- **Run live generation & upload for today (plus any missed earlier slots):**
  ```powershell
  python daily_runner.py --catch-up --live
  ```
- **View recent JSONL pipeline events & log file paths:**
  ```powershell
  python daily_runner.py --logs
  ```
- **Check platform upload readiness (no secrets printed):**
  ```powershell
  python uploaders/youtube_uploader.py --check
  python uploaders/instagram_uploader.py --check
  python uploaders/facebook_uploader.py --check
  ```

---

## 4. Automated Windows Task Scheduler Setup

- **Check scheduler task status:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\automation\setup_windows_scheduler.ps1 -Status
  ```
- **Install twice-daily tasks (`07:30` Morning & `16:30` Afternoon with missed-run catch-up):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\automation\setup_windows_scheduler.ps1 -Install
  ```
- **Remove scheduled tasks:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\automation\setup_windows_scheduler.ps1 -Uninstall
  ```
