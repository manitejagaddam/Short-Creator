# Tiny Genius — Addons & Growth Roadmap (`addons.md`)

> Living backlog of engineering, UX, deployment, and algorithm growth addons for **Tiny Genius Shorts & Studio**.
> **Core Constraint:** Strictly **$0 / Free-Tier only** (`FREE_TIER_ONLY=true`). Whenever a new idea comes up, append it under the relevant priority section or in the **Future Addons Inbox** at the bottom.

---

## Quick Status Legend

- `[ ]` Planned / Ready to implement
- `[~]` In progress / Partially wired
- `[x]` Completed & verified

---

## Priority 0 — Immediate Fixes & Unattended Cloud Sync (Tomorrow First)

These close the remaining gaps discovered during Cloudflare deployment and Supabase verification:

- [x] **0.1 Fix Cloudflare Workers Deployment & SPA Routing (`tiny-genius-shorts.tiny-genius-tiny.workers.dev`)**
  - **Problem:** Neither `wrangler.jsonc` nor `wrangler.toml` exists in the repo, and `.github/workflows/deploy_web.yml` still deploys via `actions/deploy-pages@v4` (which 404s on a private GitHub repo), while `CLOUDFLARE_API_TOKEN` lacks Cloudflare Pages permissions (`403`).
  - **Target Files:** `wrangler.jsonc`, `stickman/wrangler.jsonc`, `.github/workflows/deploy_web.yml`, `web/vite.config.js`
  - **Implementation Notes:**
    - Added & aligned `wrangler.jsonc` (`tiny-genius-shorts`) and `stickman/wrangler.jsonc` (`zinker-shorts`) with `"not_found_handling": "single-page-application"` and `"run_worker_first": ["/api/*"]`.
    - Replaced GitHub Pages deploy in `.github/workflows/deploy_web.yml` with `cloudflare/wrangler-action@v3` deploying `web/dist` on push to `main` using `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`, plus build-time verification of `web/dist/index.html`, `brand/*`, and `mascot/*.png` (verified locally via `npm --prefix web run build` and `yaml.safe_load`).

- [~] **0.2 Configure Supabase Auth Redirects & Sync New Content Brain Critiques**
  - **Problem:** Deployed Workers domain needs authorization in Supabase Auth, and the 6 newly added `micro_critics` + 3 `critic_rubric.presets` in `data/content_brain.json` still need a cloud sync into `public.content_brain`.
  - **Target Files:** `data/content_brain.json`, `web/src/services/supabaseClient.js`, `uploaders/supabase_store.py`, Supabase Dashboard (`tiny-genius-studio`, `ap-south-1`)
  - **Implementation Notes:**
    - Verified `uploaders/supabase_store.py --check` (`writable=true`, `episode_count=85`) and `stickman/uploaders/supabase_zinker.py --check` (`writable=true`, `episode_count=24`); remaining external step is ensuring `https://tiny-genius-shorts.tiny-genius-tiny.workers.dev/**` is saved in Supabase **Authentication → URL Configuration** (`Site URL` & `Redirect URLs`) and confirming live `content_brain` sync after deploy.

- [~] **0.3 Enable Unattended GitHub Actions → Supabase Cloud Sync**
  - **Problem:** `SUPABASE_SECRET_KEY` was blank in `.env` and needed in GitHub Actions Secrets so unattended runs in `.github/workflows/tiny_genius_pipeline.yml` can push live `.mp4` renders and DB rows to Supabase.
  - **Target Files:** `.env`, `stickman/.env`, `.github/workflows/tiny_genius_pipeline.yml`, `.github/workflows/zinker_pipeline.yml`, `uploaders/supabase_store.py`, `stickman/uploaders/supabase_zinker.py`, `automation/preflight_check.py`
  - **Implementation Notes:**
    - Hardened `uploaders/supabase_store.py` and fixed `stickman/uploaders/supabase_zinker.py` `upsert_zinker_episodes` (`23514` `zinker_episodes_slot_check` compatibility + 25-row chunking + per-row fallback). Both `.env` & `stickman/.env` Supabase connections verified live (`writable=true`, 85 TG / 24 Zinker episodes). External GitHub Repository Secrets (`SUPABASE_SECRET_KEY`, `ZINKER_SUPABASE_SECRET_KEY`) remain outside local verification.

---

## Priority 1 — Algorithm & Retention Addons (More Views, Likes & Subscribers)

High-ROI upgrades aimed directly at swipe-away rate, average view percentage (`>100%`), comments, saves, and repeat series subscriptions:

- [x] **1.1 Royalty-Free Background Music (BGM) + Auto-Ducking + Scene SFX**
  - **Target Files:** `demo_short/episode_generator.py`, `demo_short/generate_audio.py`, `demo_short/render_video.py`, `zinker_v2/audio_engine.py`
  - **Implementation Notes:**
    - Synthesized `$0` marimba/flute curiosity loops, `add_scene_sfx` scene-aligned pops/whooshes/sparkles, and smoothed voice-over auto-ducking (`duck_gain`) are active in `demo_short/episode_generator.py` + `demo_short/generate_audio.py` (and Zinker audio mixing in `zinker_v2/audio_engine.py`).

- [x] **1.2 Tighter 24–32s Pacing & Seamless Loop Endings (`>100%` Watch-Through)**
  - **Target Files:** `data/content_brain.json`, `demo_short/content_brain.py`, `demo_short/episode_generator.py`
  - **Implementation Notes:**
    - `caption_pop_rhythm` in `data/content_brain.json` targets `68-86` words (`26-34s` runtime, `1-2` word pop captions) and `demo_short/episode_generator.py` enforces Scene 7 `"Seamless Loop & Comment Bait"` endings.

- [x] **1.3 Auto-Posted YouTube Comment Quiz & Curiosity CTA**
  - **Target Files:** `uploaders/youtube_uploader.py`, `demo_short/metadata_builder.py`, `stickman/uploaders/youtube_stickman.py`, `zinker_v2/metadata_builder.py`
  - **Implementation Notes:**
    - Added `build_youtube_comment_quiz` (Tiny Genius) and `build_zinker_comment_cta` (Zinker, zero proper character names) plus non-fatal `post_youtube_comment` / `post_zinker_comment` (`commentThreads().insert` with `youtube.force-ssl` scope check) immediately after `videos().insert()` succeeds.

- [x] **1.4 Series Continuity Hooks (`Part X/Y`) & Saveable IG/FB Utility Captions**
  - **Target Files:** `demo_short/metadata_builder.py`, `uploaders/facebook_uploader.py`, `uploaders/youtube_playlist_manager.py`, `zinker_v2/metadata_builder.py`, `stickman/uploaders/youtube_stickman.py`, `stickman/uploaders/instagram_stickman.py`
  - **Implementation Notes:**
    - Added `resolve_series_continuity` / `resolve_zinker_continuity` (`Part X of Y` + next-episode tease + playlist URL) and saveable IG/FB Reels caption formatting (`format_saveable_reels_caption`, `format_facebook_reel_description`, `format_zinker_reel_caption`) across both channels with strict Zinker name-scrubbing.

---

## Priority 2 — Closed-Loop AI Analytics & QA Intelligence

Turn the existing `public.episode_analytics` schema into an automated self-improving growth engine:

- [x] **2.1 Automated YouTube Analytics & Meta Insights Collector**
  - **Target Files:** `uploaders/analytics_collector.py` (new), `zinker_v2/insights_engine.py`, `supabase/migrations/20261207160500_init_tiny_genius_schema.sql`, `.github/workflows/tiny_genius_pipeline.yml`, `.github/workflows/zinker_pipeline.yml`
  - **Implementation Notes:**
    - Implemented `uploaders/analytics_collector.py` (Tiny Genius YT Data v3 + best-effort Analytics `averageViewPercentage` + IG/FB Reels insights upserting `public.episode_analytics`) and wired `collect_analytics` dispatch support in both workflows (`zinker_v2/insights_engine.py` remains strictly isolated and name-free).

- [x] **2.2 Content Brain Auto-Tuning Feedback Loop & Studio Analytics Overlay**
  - **Target Files:** `demo_short/content_brain.py`, `data/content_brain.json`, `zinker_v2/insights_engine.py`, `web/src/components/OverviewView.jsx`, `web/src/components/BrainView.jsx`, `web/src/components/EpisodeInspectorDrawer.jsx`
  - **Implementation Notes:**
    - Added `rank_hooks_and_series` / `tune_brain_from_analytics` (`demo_short/content_brain.py --check` PASS, Mascot OFF=3/3 stories / ON=3/3 explainers preserved), `rank_zinker_tracks_and_hooks` (Zinker, name-free), and live `episode_analytics` Views/Likes/Comments/Retention overlays across Studio Overview, BrainView, and EpisodeInspectorDrawer.

- [x] **2.3 Pre-Render Visual Contrast, Safe-Zone & Thumbnail Critic**
  - **Target Files:** `demo_short/poster_generator.py`, `zinker_v2/cinema_renderer.py`, `data/content_brain.json`
  - **Implementation Notes:**
    - Added programmatic Shorts/Reels UI safe-zone, Lady Mascot bounding-box occlusion, and WCAG contrast verification helpers (`verify_poster_qa` in `demo_short/poster_generator.py`, `verify_cinema_frame_qa` in `zinker_v2/cinema_renderer.py`) without altering existing renders.

---

## Priority 3 — Regional Scale, Asset Automation & Studio Performance

- [x] **3.1 Multilingual Regional Indian Audio & Subtitle Tracks (Hindi / Telugu / Tamil)**
  - **Target Files:** `demo_short/tts_providers.py`, `zinker_v2/audio_engine.py`, `demo_short/whisper_sync.py`, `demo_short/episode_generator.py`, `data/content_brain.json`
  - **Implementation Notes:**
    - Added opt-in regional Indian `edge-tts` presets (`en-IN`, `hi-IN`, `te-IN`, `ta-IN`) via `resolve_edge_tts_voice` / `EDGE_TTS_LANG` (`demo_short/tts_providers.py`) and `_REGIONAL_SPEAKER_CASTS` / `ZINKER_TTS_LANG` (`zinker_v2/audio_engine.py`) while preserving default English behavior.

- [x] **3.2 Studio Web Bundle Code-Splitting (`731 kB` → `<300 kB` Initial Load)**
  - **Target Files:** `web/vite.config.js`, `web/package.json`, `web/src/App.jsx`
  - **Implementation Notes:**
    - Added `React.lazy` + `Suspense` route/drawer/modal splitting and Rollup `manualChunks`; verified `npm --prefix web run build` outputs `index-DsJyjPHo.js` at **71.12 kB** (`gzip: 24.60 kB`, largest chunk `vendor-supabase` `225.93 kB`, zero warnings).

- [x] **3.3 Automated Colab T4 Scene Sync & Historical Video Backfill to Supabase Storage**
  - **Target Files:** `colab/free_t4_scene_generator.ipynb`, `uploaders/supabase_store.py`, `dashboard/server.py`
  - **Implementation Notes:**
    - Added Cell 6 (opt-in) in `colab/free_t4_scene_generator.ipynb` (7 cells, valid JSON) to upload `custom_scenes/ep_<ID>/scene_1..7.png` and backfill local `.mp4`/poster files to Supabase Storage `studio-media` + `public.episodes`.

---

## Priority 4 — Additional High-Leverage Addons

Ideas identified from inspecting the current pipeline and Studio setup:

- [x] **4.1 Best-Time-to-Post Cron Slot Optimizer**
  - **Target Files:** `uploaders/slot_optimizer.py` (new), `.github/workflows/tiny_genius_pipeline.yml`, `.github/workflows/zinker_pipeline.yml`, `uploaders/analytics_collector.py`
  - **Implementation Notes:** Verified `python uploaders/slot_optimizer.py --recommend` analyzing Tiny Genius (6x/day) & Zinker (3x/day, isolated) peak IST/US windows and cron recommendations.

- [x] **4.2 Cross-Episode YouTube Related-Video & Playlist End-Linking**
  - **Target Files:** `uploaders/youtube_playlist_manager.py`, `uploaders/youtube_uploader.py`, `stickman/uploaders/youtube_stickman.py`, `uploaders/slot_optimizer.py`
  - **Implementation Notes:** Verified 6/6 Tiny Genius playlists & 1/1 Zinker playlist (100% uploaded episode mapping) with sequential `"Next Part"` continuity badges & links in descriptions and auto-posted comments.

- [x] **4.3 Printable Weekly Parent/Teacher Companion Cards**
  - **Target Files:** `web/src/components/CompanionCardsModal.jsx` (new), `web/src/components/CatalogView.jsx`, `web/src/index.css`
  - **Implementation Notes:** Added `$0` metadata-only Companion Cards export modal (5 fun facts + 3 quiz prompts, answer-key toggle, Print/PDF `@media print`, `.md` download, clipboard copy; verified via `npm --prefix web run lint` & `build`).

- [x] **4.4 Proactive Token Expiry & Quota Early-Warning Banner**
  - **Target Files:** `uploaders/token_health.py` (new), `stickman/uploaders/token_health_zinker.py` (new), `automation/preflight_check.py`, `web/src/components/TokenHealthBanner.jsx` (new), `web/src/components/SettingsView.jsx`, `web/src/components/OverviewView.jsx`, `.github/workflows/tiny_genius_pipeline.yml`, `.github/workflows/zinker_pipeline.yml`
  - **Implementation Notes:** Verified live isolated Meta/YouTube OAuth/Cloudflare/Gemini health probes (`token_health.py --live`, `token_health_zinker.py --live`), `preflight_check.py` (16/16 PASS with non-blocking alert surfacing), `token_health` workflow dispatch option, and Studio UI warning banners.

---

## Priority 5 — Closed-Loop Sunday Decisions & Dynamic Upload Timing (Phase 1)

- [x] **5.1 Dynamic Sunday Slot Re-Timer (`SlotOptimizer.apply_slot_adjustments`)**
  - **Target Files:** `core/telemetry.py`, `core/runner.py`, `.github/workflows/weekly_sunday_analytics.yml`
  - **Implementation Notes:**
    - Fixed Facebook timestamp attribution in `SlotOptimizer.analyze_channel()` and enabled `recommended_publish_time_ist` / `recommended_cron_utc` shifts toward `observed_hourly_peaks` when `sample_count >= 12`.
    - Added bounded `apply_slot_adjustments()` (`±2h`, `>= cfg.min_gap_minutes` spacing, pending future episodes only) and wired it into `BasePipelineRunner.run_sunday_analytics()` with `episodes_status.json` / `stickman_episodes.json` persisted to git & Supabase.

- [x] **5.2 Sunday Content Decision Engine (`apply_sunday_decisions`) & Weak-Hook Rewriter**
  - **Target Files:** `core/plugins/base.py`, `tinygenius/plugin.py`, `zinker/plugin.py`, `core/runner.py`, `tinygenius/uploaders/supabase_store.py`
  - **Implementation Notes:**
    - Added `CreativePlugin.apply_sunday_decisions()` across Tiny Genius (preserving Mascot OFF Series 1–3, ON Series 4–6) and Zinker (strictly character-name-free).
    - Sunday Analytics now annotates upcoming `pending` episodes with `dynamic_insights_note` + `sunday_target_hook`, feeds `engagement_inbox.json` comment cues into `content_brain.json`, and upgrades weak/passive hooks on unscripted pending episodes.

- [x] **5.3 Automated Sunday Low-View Title Rescue & Daily Tiny Genius Insights Sync**
  - **Target Files:** `core/runner.py`, `core/telemetry.py`, `.github/workflows/_channel_pipeline.yml`, `.github/workflows/tiny_genius_pipeline.yml`
  - **Implementation Notes:**
    - Wired `ChannelEngagementManager.refresh_low_view_titles()` into `run_sunday_analytics()`, added Section `6. Automated Sunday Actions Applied` to `weekly_report.md` / `weekly_report.json`, and enabled daily `auto_collect_analytics` on Tiny Genius's `21:04 IST` (`34 15 * * *`) cron tick.

---

## Priority 6 — Retention, Visuals & Cross-Platform Reach (Phase 2 — Implemented)

- [x] **6.1 True Per-Episode `hook_framework` Tracking (`episodes_status.json` & `stickman_episodes.json`)**
  - **Target Files:** `tinygenius/episode_generator.py`, `tinygenius/plugin.py`, `tinygenius/uploaders/supabase_store.py`, `zinker/story_engine.py`, `zinker/plugin.py`
  - **Implementation Notes:** Persisted true `hook_framework` onto Tiny Genius and Zinker episodes at script/media generation time and added `hook_framework` to `_LOCAL_ONLY_EPISODE_FIELDS` so `rank_hooks_and_series()` and `classify_zinker_hook()` track true hook performance across cloud syncs.

- [x] **6.2 Frame-0 Motion/Zoom Burst (`t=0.0s`) for Scroll-Stopping IG Thumbnails**
  - **Target Files:** `core/shared/video_effects.py` (new), `tinygenius/render_video.py`, `tinygenius/episode_generator.py`, `zinker/cinema_renderer.py`
  - **Implementation Notes:** Added `apply_opening_hook_burst()` delivering a smooth `1.055x -> 1.000x` ease-out punch-in and gentle contrast pop across `0.0s–0.30s` at Frame 0 for sharp `thumb_offset=0` Reels covers.

- [x] **6.3 Native 9:16 Cloudflare `flux-2-klein-4b` Upgrade (`multipart/form-data`)**
  - **Target Files:** `core/shared/cloudflare_flux.py` (new), `tinygenius/visual_fetcher.py`, `tinygenius/episode_generator.py`, `zinker/flux_visuals.py`
  - **Implementation Notes:** Added `call_cloudflare_flux_image()` using `multipart/form-data` (`768x1344` native 9:16 + Scene-1 `input_image_0` character continuity) for `@cf/black-forest-labs/flux-2-klein-4b` with automatic JSON fallback to `@cf/black-forest-labs/flux-1-schnell` and fast bailout on 10k-neuron quota exhaustion.

- [x] **6.4 Dedicated Facebook Reels Caption Optimizer (Fix 0–5 Views)**
  - **Target Files:** `tinygenius/metadata_builder.py`, `zinker/metadata_builder.py`
  - **Implementation Notes:** Added `format_facebook_reel_caption()` and dedicated Facebook formatting using punchy 1–2 sentence hooks, explicit question CTAs, and 3–4 broad Facebook discovery hashtags instead of copied 16-hashtag IG blocks.

- [x] **6.5 First-Hour Safe Comment Auto-Reply & Kid-Safe Tiny Genius Trends**
  - **Target Files:** `core/engagement.py`, `core/runner.py`, `core/trends.py`, `tinygenius/plugin.py`, `core/channels/tiny_genius/channel.yaml`, `core/channels/zinker/channel.yaml`, `.github/workflows/_channel_pipeline.yml`, `.github/workflows/tiny_genius_pipeline.yml`
  - **Implementation Notes:** Added `ChannelEngagementManager.reply_to_new_comments()` (max 3/run, spam-filtered, `replied_comment_ids` deduped, zero character names on Zinker), `--reply-comments`, `generate_tiny_genius_trend_concept()`, `TinyGeniusPlugin.generate_daily_trend_episode()`, and Tue/Fri IST scheduled trend automation (`auto_trend_days_ist: '1,4'`).

- [x] **6.6 YouTube `averageViewPercentage` Scope & Studio Web Sunday Decisions Card**
  - **Target Files:** `core/shared/youtube_core.py`, `core/telemetry.py`, `tinygenius/web/src/components/OverviewView.jsx`, `zinker/web/src/App.jsx`, `zinker/web/src/services/zinkerApi.js`, `zinker/web/src/components/OverviewView.jsx`
  - **Implementation Notes:** Added `https://www.googleapis.com/auth/yt-analytics.readonly` to `YOUTUBE_SCOPES` + `has_analytics_scope` diagnostics in `probe_youtube_oauth()`, and surfaced Sunday Brain top series/hooks, queued episode updates, and IST slot shifts directly on both Tiny Genius and Zinker Studio Overview pages.

---

## Future Addons Inbox (Append New Ideas Here Anytime)

| Date | Idea / Addon | Category | Target Files | Priority | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| _YYYY-MM-DD_ | _Add new addon description here_ | _Growth / UI / Infra / AI_ | _Files or module_ | _P0–P4_ | `[ ]` |
