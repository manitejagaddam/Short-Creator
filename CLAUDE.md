# CLAUDE.md — Shorts/Reels automation (Tiny Genius + Zinker)

Guidance for future Claude sessions. Built from the audit + implementation work done on 2026-12-13; verify any
file/function named here still exists before relying on it. Nothing below was tested live on GitHub Actions or
against real YouTube/IG/FB unless stated.

## What this repo is
Two fully automated short-video channels (YouTube Shorts + Instagram Reels + Facebook Reels) sharing one engine:

| Channel | Package | Content | Cadence |
|---|---|---|---|
| **Tiny Genius** (`@tiny_genius_001`) | `tinygenius/` | Kids education, 24–90 s vertical videos | 4 posts/day (`slot_1_0730` 09:30, `slot_2_1230` 12:30, `slot_4_1630` 16:30, `slot_5_1900` 19:00 IST) |
| **Zinker** | `zinker/` | Indian teen/college relatable stickman comedy | 3 posts/day (`morning_0900`, `afternoon_1430`, `evening_2000`) |

Shared engine: `core/` (`core/runner.py` `BasePipelineRunner`, `core/storage.py`, `core/config.py`, `core/telemetry.py`,
`core/shared/*`, `core/plugins/base.py`). Channels are thin plugins over it; channel config lives in
`core/channels/<slug>/channel.yaml`. Pipelines run on GitHub Actions. Runtime state lives in Supabase.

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
  `core/shared/web_search.py`, `core/pipeline/episode_sync.py`.

## Architecture notes you will need
- **Plugin contract** (`core/plugins/base.py`): `generate_episode_media`, `build_metadata`, `prepare_episode_script`,
  `generate_daily_trend_episode`, `apply_sunday_decisions`, `extra_editable_fields`, and **`replenish_queue(state, *, dry_run)`**
  (mutates `state["episodes"]` in place, returns `{"added": N, ...}`; return `"modified": True` if you only rescheduled).
  Core calls it first in `prepare_script_batch` and `run_trend_daily`, and saves state if `added > 0` or `modified`.
- **Scheduled LLM script batch:** per `channel.yaml`, Tiny Genius uses `batch_cadence_days: 1`, `script_batch_size: 4`; Zinker uses `batch_cadence_days: 2`, `script_batch_size: 3`.
- **Tiny Genius queue:** `tinygenius/queue_planner.py` builds each day per `queue_daily_mix` (**1 library + 1 tech + 1 god + 1 free**), reusing catalog episodes first, deduping against ALL titles, and skipping (never inserting
  "Mystery #N" placeholders) when the LLM fails. Episodes carry `topic_category` = `tech|god|free`.
- **Zinker queue:** `zinker/queue_extender.py` appends 6–9 LLM premises when pending < 8 (cap 24); `zinker/daily_context.py` supplies
  context; `zinker/story_engine.py` writes scripts (brain + bible + last-40 titles + rotating hook styles; CTA is an on-screen
  end card, last spoken line is the punchline, video loops).
- **Daily context order:** per-IST-day cache file `*/data/daily_context.json` (persisted in private Supabase `pipeline-runtime-v1` snapshots so runs share it) → Gemini grounded
  search → DuckDuckGo news (`core/shared/web_search.py`, needs `ddgs` in `requirements-ci.txt`; may be rate-limited from CI IPs) →
  `core/trends.py` → brain-only. Never raises.
- **Crash safety:** state is saved and synced after EACH episode (`_process_episodes_safely`); CI persists private runtime snapshots to Supabase `pipeline-runtime-v1` (`if: always()`) with compare-and-swap revision checks and SHA-256 readback (`core/ci/cloud_state.py`); duplicate-upload guard (existing URLs + 72 h recent-uploads title match).
- **Retry cap:** after 3 failed attempts an episode gets `quarantined: true` (stays `pending`, skipped by catch-up);
  `--ep N --force` clears `attempts/last_error/quarantined`. Quota/“not due yet” postponements do not count.
- **YouTube quota ledger:** `core/shared/quota_ledger.py` → `<data_dir>/quota_ledger.json` (Pacific-date keys). ~2,150 units/episode with
  captions; captions are ON (`upload_yt_captions: true` on both channels, quota-guarded in `core/pipeline/execution.py` at 400 units/ep
  within 10k/day) and optional calls are skipped when budget is tight; uploads that
  don't fit are postponed cleanly. Ledger is advisory (can't see other tools on the same Google project).
- **Episode edits read-back:** `core/pipeline/episode_sync.py` merges Supabase edits into pending/generated episodes at run start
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

**Local pre-push checks (required because GitHub Pro branch protection/rulesets return HTTP 403 on this private free-tier repo):**
```powershell
ruff check --no-cache --select F821,F811 --exclude '*.ipynb' core tinygenius zinker script_creator tests
ruff check --no-cache --select F401 --exclude '*.ipynb' core tinygenius zinker script_creator tests
actionlint
PYTHONPATH=. python -m unittest discover -s tests -v
```

## Data files (persisted in private Supabase `pipeline-runtime-v1`, not committed by CI)
Live runtime files (`tinygenius/data/{episodes_status,playlists,insights_history,content_brain,slot_recommendations,engagement_inbox,quota_ledger,daily_context}.json`,
`zinker/data/{stickman_episodes,playlists,series_bible,content_brain,insights_history,…}.json`) are stored in private Supabase Storage via
`pipeline-runtime-v1` (`core/ci/cloud_state.py`) rather than committed back to git by CI. To inspect live state locally in a clean temp
checkout, set `RUNNER_TEMP` and run `python -m core.ci.cloud_state restore tiny_genius` or `python -m core.ci.cloud_state restore zinker`.

## Supabase gotchas
- Tiny Genius and Zinker use **separate Supabase projects**. **Skip re-running `zinker/supabase/init_zinker_schema.sql`** — it re-introduces
  the vulnerable `user_metadata` RLS check and creates `story_override` as `text`. Follow [`docs/db-persistence-upgrade.md`](docs/db-persistence-upgrade.md)
  and apply the idempotent `20261223223000_harden_persistence_and_rls.sql` migration in each project only. The Zinker slot check must allow `afternoon_1430` and `bonus_2300`.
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
- Slot re-timing (`apply_slot_adjustments`) only edits `publish_time_ist`; real publish time is whenever the cron fires.
- Analytics/learning is statistically weak: only the last 30 videos are collected; add 24h/48h/7d snapshots + age-normalised scoring.
- `telemetry.py` is ~3,200 lines; legacy `tinygenius/uploaders` and `zinker/uploaders` duplicate ~4.4k lines of core.
- New code is untested live: LLM-written Zinker/Tiny Genius scripts and hook styles, BGM/stinger/loudness by ear, DuckDuckGo from GitHub IPs,
  job-level `concurrency:` on reusable-workflow jobs, the `due_gate`, episode sync and scheduled retry deduplication.

## Backlog of ideas (not yet built)
Retention-curve scene autopsy (`audienceRetention`), performance ledger + Thompson-sampling bandit for slot/hook/track, title A/B swap
(`videos.update` after ~6 h), render-ahead + exact-minute publish via scheduled jobs, first-hour comment-reply sweeper on all
platforms, comment-to-episode loop, winner sequels/evergreen remix, weekly best-of/volume compilations, Threads/Telegram/Pinterest
cross-posting, quality-gated cadence governor (hold weak episodes; `4/day` on Tiny Genius / `3/day` on Zinker per `channel.yaml` avoids over-posting on a new channel), hook leaderboard,
posting-time heatmap, drag-reschedule calendar, weekly-clean-up of `addons.md` (gitignored backlog file at repo root).
