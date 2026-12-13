# CLAUDE.md — Shorts/Reels automation (Tiny Genius + Zinker)

Guidance for future Claude sessions. Built from the audit + implementation work done on 2026-12-13; verify any
file/function named here still exists before relying on it. Nothing below was tested live on GitHub Actions or
against real YouTube/IG/FB unless stated.

## What this repo is
Two fully automated short-video channels (YouTube Shorts + Instagram Reels + Facebook Reels) sharing one engine:

| Channel | Package | Content | Cadence |
|---|---|---|---|
| **Tiny Genius** (`@tiny_genius_001`) | `tinygenius/` | Kids education, 24–32 s vertical videos | 6 posts/day (`slot_1_0730` … `slot_6_2100`, IST) |
| **Zinker** | `zinker/` | Indian teen/college relatable stickman comedy | 3 posts/day (`morning_0900`, `afternoon_1430`, `evening_2000`) |

Shared engine: `core/` (`core/runner.py` `BasePipelineRunner`, `core/storage.py`, `core/config.py`, `core/telemetry.py`,
`core/shared/*`, `core/plugins/base.py`). Channels are thin plugins over it; channel config lives in
`core/channels/<slug>/channel.yaml`. Studio dashboards: `tinygenius/web/`, `zinker/web/` (React/Vite, Supabase, deployed to
Cloudflare Workers). Pipelines run on GitHub Actions (`.github/workflows/`), state is committed back to git.

## Hard constraints (never break)
- **$0 / free-tier only** (`FREE_TIER_ONLY=true`). No paid APIs, no paid hosting. Flag anything that could cost money
  (e.g. Gemini Google-Search grounding is billed past the free allowance on Gemini 3.x).
- **Zinker public metadata must never contain character proper names** (title, description, tags, captions, comments,
  playlist names). One shared scrubber: `zinker/name_scrub.py` (`scrub_text`, `assert_nameless`). Use it at every boundary.
- **Tiny Genius mascot rule:** Mascot OFF = Series 1–3, Mascot ON = Series 4–6. Daily mix tech → Series 4, god → Series 1.
- **Kid-safety** for Tiny Genius content and any web-sourced context (safe-search on, blocklists, topical whitelist).
- Never print/log/commit secrets. `.env`, `credentials/` are gitignored; CI rebuilds `.env` from GitHub secrets and
  scrubs it after the run. Don't read or edit `.env` files.
- `made_for_kids: false` is intentional on both channels (keeps comments on) — it is a known policy risk; don't flip it silently.

## Working rules for this repo
- **Never run `--live`, perform real uploads, or call real APIs with real credentials while developing.** Test with
  `py_compile`/`python -m compileall -q core tinygenius zinker`, `--dry-run`, `--status`, and offline scripts with stubbed LLM/
  network on **copies** of data JSON (use the session scratchpad, not `*/data/*.json`). Blank `SUPABASE_*`, `GEMINI_API_KEY`,
  `GROQ_API_KEY` env vars when running dry-runs so nothing hits real services (a past render test accidentally tried to
  write to Supabase `pipeline_runs`; it failed on a FK, but don't repeat it).
- Don't `git commit`/`push` unless asked. Commit messages end with the attribution line given by the session reminder.
- Keep public function signatures in `core/` backward compatible (both channels import them). Preserve existing JSON
  state schemas (`tinygenius/data/episodes_status.json`, `zinker/data/stickman_episodes.json`) — read old formats.
- Working tree uses LF in places but git warns about CRLF; SQL/yaml files may be CRLF — preserve line endings when scripting edits.
- Prefer one shared helper over per-channel copies; recent shared modules: `core/shared/util.py`, `core/shared/quota_ledger.py`,
  `core/shared/web_search.py`, `core/studio_readback.py`.

## Architecture notes you will need
- **Plugin contract** (`core/plugins/base.py`): `generate_episode_media`, `build_metadata`, `prepare_episode_script`,
  `generate_daily_trend_episode`, `apply_sunday_decisions`, `extra_editable_fields`, and **`replenish_queue(state, *, dry_run)`**
  (mutates `state["episodes"]` in place, returns `{"added": N, ...}`; return `"modified": True` if you only rescheduled).
  Core calls it first in `prepare_script_batch` and `run_trend_daily`, and saves state if `added > 0` or `modified`.
- **Every-2-days LLM script batch:** scheduled runs call `prepare_script_batch` on even IST day-of-year (`batch_cadence_days: 2`).
  `script_batch_size` must cover 2 days of slots (Tiny Genius 12, Zinker 6).
- **Tiny Genius queue:** `tinygenius/queue_planner.py` builds each day as exactly **1 tech + 1 god-information + 4 LLM-chosen free
  topics**, reusing catalog episodes first (50 pending run to 2027-01-05), dedupes against ALL titles, and skips (never inserts
  "Mystery #N" placeholders) when the LLM fails. Episodes carry `topic_category` = `tech|god|free`.
- **Zinker queue:** `zinker/queue_extender.py` appends 6–9 LLM premises when pending < 8 (cap 24); `zinker/daily_context.py` supplies
  context; `zinker/story_engine.py` writes scripts (brain + bible + last-40 titles + rotating hook styles; CTA is an on-screen
  end card, last spoken line is the punchline, video loops).
- **Daily context order:** per-IST-day cache file `*/data/daily_context.json` (committed by CI so runs share it) → Gemini grounded
  search → DuckDuckGo news (`core/shared/web_search.py`, needs `ddgs` in `requirements-ci.txt`; may be rate-limited from CI IPs) →
  `core/trends.py` → brain-only. Never raises.
- **Crash safety:** state is saved and synced after EACH episode (`_process_episodes_safely`); CI commit step is `if: always()`,
  5-attempt fetch/rebase/push loop that fails loudly; duplicate-upload guard (existing URLs + 72 h recent-uploads title match).
- **Retry cap:** after 3 failed attempts an episode gets `quarantined: true` (stays `pending`, skipped by catch-up);
  `--ep N --force` clears `attempts/last_error/quarantined`. Quota/“not due yet” postponements do not count.
- **YouTube quota ledger:** `core/shared/quota_ledger.py` → `<data_dir>/quota_ledger.json` (Pacific-date keys). ~2,150 units/episode with
  captions; captions are now OFF (`upload_yt_captions: false`) and optional calls are skipped when budget is tight; uploads that
  don't fit are postponed cleanly. Ledger is advisory (can't see other tools on the same Google project).
- **Studio edits read-back:** `core/studio_readback.py` merges Supabase edits into pending/generated episodes at run start
  (never uploaded ones); best-effort, skipped on dry-run.
- **CI efficiency:** `core/scripts/due_check.py` (exit 10 = nothing due) gates the expensive install/render steps for plain scheduled
  `run_catchup` only; manual dispatches always run. GitHub keeps only ONE pending run per concurrency group — all jobs that write a
  channel's state share its group (`tiny-genius-pipeline` / `zinker-pipeline`).
- **Audio/video:** loudness `loudnorm=I=-14:TP=-1.5:LRA=11`; encode `-crf 21 -tune animation -profile:v high -b:a 128k -movflags +faststart`
  with bt709 tags; per-episode deterministic BGM presets (Tiny Genius 10, Zinker 12 in `zinker/bgm_presets.py`), never the same
  preset on consecutive episodes; edge-tts WordBoundary timings preferred over Whisper; scene images generated concurrently with
  resume cache.
- **LLM router** (`core/shared/llm_router.py`): Groq (gpt-oss) first, Gemini fallback; handles `finish_reason=length`, per-key circuit
  breaker, outermost-JSON extraction, Gemini JSON mode. Prefer `LLMClient.generate_json(...)` over `generate_text_best` for JSON.
  Tiny Genius keeps a thin `tinygenius/llm_router.py` shim for the `using_llm_config` contextvar.
- **Metadata conventions:** no `#shorts` in titles (it goes in the description), title ≤ ~66–70 chars, description opens with a keyword
  hook sentence, 3–5 hashtags, Tiny Genius quiz comment is topic-specific (`quiz_question`), `ep["hook"]` = final scene-1 narration.
  Zinker: no kid-targeted copy, no fake “Part X of 24”, per-track playlists, `DEFAULT_PLAYLIST_NAME = "Zinker Comedy Shorts"`
  (old names are lookup-only aliases).
- **Graph API** version is one constant, kept at v21.0 (bumping would change insight metrics in `core/telemetry.py`).

## Common commands (all safe, no uploads)
```powershell
python -m compileall -q core tinygenius zinker
python -m tinygenius.daily_runner --status        # also: --dry-run, --date YYYY-MM-DD, --week N, --logs
python -m core.runner --channel tiny_genius --dry-run --catch-up
python -m core.runner --channel zinker --dry-run --catch-up
python core/scripts/due_check.py --channel zinker  # exit 0 = something due, 10 = nothing due
python -m tinygenius.content_brain --check
python -m tinygenius.automation.preflight_check
npm --prefix tinygenius/web run build              # also run lint
```
Live/CI actions (`run_catchup`, `schedule_days`, `regenerate_ep`, `collect_analytics`, `sunday_analytics`, `prepare_script_batch`,
`trend_daily`, `token_health`, …) are dispatched through the workflows, not run locally.

## Data files (committed back by CI — avoid hand-editing while a run could be in flight)
`tinygenius/data/{episodes_status,playlists,insights_history,content_brain,slot_recommendations,engagement_inbox,quota_ledger,daily_context}.json`,
`zinker/data/{stickman_episodes,playlists,series_bible,content_brain,insights_history,…}.json`. `episodes_status.json` is ~300 KB and rewritten
many times a day — expect rebase conflicts when pushing local changes to these; the CI push loop resolves in favour of the CI-written state.

## Supabase gotchas
- Tiny Genius and Zinker use **separate Supabase projects**. Zinker schema: `zinker/supabase/init_zinker_schema.sql` (run in the Zinker
  project only). The Zinker slot check must allow `afternoon_1430`.
- The Supabase SQL editor runs a pasted file as **one transaction**: an error rolls back everything before it, and long scripts that take
  table locks can deadlock with the dashboard's background Advisor queries. Keep SQL idempotent **and lock-light** (conditional
  `do $$` blocks, `drop policy if exists` before `create policy`, no unconditional `alter table`); close the Advisors tab when running.
- `supabase_store.pull_cloud_state` can overwrite local-only brain keys (`analytics_tuning`, `insights_summary`); tuning is mirrored to
  `insights_history.json[brain_tuning]` and reloaded in `load_brain` to survive this.

## Known open issues / not done (do before assuming they are fixed)
- **Local dashboard security hole:** `core/dashboard.py` serves with `Access-Control-Allow-Origin: *`, no auth, no Host/Origin check —
  any website can POST `/api/actions/run` to `127.0.0.1:8787` (live uploads, settings). Fix: same-origin only, Host check, per-start token.
- **Zinker cover thumbnail never attaches:** `zinker/cinema_renderer.py` writes `keyframe_<n>.png`, `zinker/plugin.py` `prepare_cover_media`
  looks for `keyframe_01/02/00.png`; `verify_cinema_frame_qa` has no caller. A baked-in-caption keyframe is also not a good cover.
- Studio: GitHub PAT in `localStorage`, raw `youtube_url`/`instagram_url`/`facebook_url` used in `href` (use an https-only `safeUrl()`),
  public `studio-media` bucket listing, `dispatch-github` edge function doesn't pin `ref`/enum-validate inputs, both web apps are near-duplicates.
- Slot re-timing (`apply_slot_adjustments`) only edits `publish_time_ist`; real publish time is whenever the cron fires.
- Analytics/learning is statistically weak: only the last 30 videos are collected; add 24h/48h/7d snapshots + age-normalised scoring.
- `telemetry.py` is ~3,200 lines; legacy `tinygenius/uploaders` and `zinker/uploaders` duplicate ~4.4k lines of core.
- New code is untested live: LLM-written Zinker/Tiny Genius scripts and hook styles, BGM/stinger/loudness by ear, DuckDuckGo from GitHub IPs,
  job-level `concurrency:` on reusable-workflow jobs, the `due_gate`, Studio read-back against real data, `cron_worker.js` dedupe
  (deploy the worker only after the workflow changes are on `main`).

## Backlog of ideas (not yet built)
Retention-curve scene autopsy (`audienceRetention`), performance ledger + Thompson-sampling bandit for slot/hook/track, title A/B swap
(`videos.update` after ~6 h), render-ahead + exact-minute publish via Cloudflare cron worker, first-hour comment-reply sweeper on all
platforms, comment-to-episode loop, winner sequels/evergreen remix, weekly best-of/volume compilations, Threads/Telegram/Pinterest
cross-posting, quality-gated cadence governor (hold weak episodes; 6/day on a new channel may cannibalise itself), Studio hook leaderboard,
posting-time heatmap, drag-reschedule calendar, weekly-clean-up of `addons.md` (gitignored backlog file at repo root).
