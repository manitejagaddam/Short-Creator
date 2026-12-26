# Incident Addendum: 25–26 December 2026 Corrections & Related Failures

**Status:** Factual addendum to PR #10 (`docs/incident-2026-12-26-long-video-source-gate.md`, head `3811423`). Documentation only — no runtime code changes. **Evidence baseline:** [`1fae103880b3da23ebc84c0c924d1544058b2c3c`](https://github.com/manitejagaddam/tiny-genius-shorts/commit/1fae103880b3da23ebc84c0c924d1544058b2c3c) and GitHub Actions run/job annotations verified on 26 Dec 2026. All times are IST unless marked UTC.

> **Unread private state:** No read-only Supabase tool access was used during this audit. All private Supabase Storage objects (`pipeline-runtime-v1`, `diagnostics/*`, `long-priority-v1`) listed in Section 5 remain **unread / unknown**.

## 1. Corrections to PR #10 (`docs/incident-2026-12-26-long-video-source-gate.md`)

1. **`a3ccf3f` DID pass `verify_facts` three times on Dec 25–26 (3 omitted runs):**
   PR #10 claims the Dec 26 source-gate failures precede `verify_facts` and therefore neither reproduce the Dec 24 JSON error nor validate `a3ccf3f` in a live run. Three Tiny Genius runs on `1fae103` (post-`a3ccf3f`) **did** pass the source gate and `verify_facts`, then failed one stage later at `act_1_story`:

   | Run / job | Time (IST / UTC) | Trigger & action | Outcome |
   | --- | --- | --- | --- |
   | `51817272521` / job `160195796151` | Dec 25 22:20 IST (`16:50Z`) | `workflow_dispatch`, `long_step` | **Failed:** `module=core.ci.dispatch exit=1 slot=none reason=Deep dive generation deferred: missing JSON (act_1_story)` (120s in `dispatch`). |
   | `51869666324` / job `160363563977` | Dec 26 05:49 IST (`00:19Z`) | `workflow_dispatch`, `create_scripts` | **Green with warning (`continue-on-error`):** `core.ci.long_script` failed `missing JSON (act_1_story)` (124s); `tinygenius.series_scripts` also exited 1 (`reason=nonzero_exit`, 75s). |
   | `51882813982` / job `160405945738` | Dec 26 07:47 IST (`02:17Z`) | `workflow_dispatch`, `create_scripts` | **Green with warning (`continue-on-error`):** `core.ci.long_script` failed `missing JSON (act_1_story)` (90s); `tinygenius.series_scripts` ran 7m37s with `illustrator_fallback category=devotional detail=incomplete_scene_count`. |

   By contrast, `51851979136` (job `160306736869`, Dec 26 03:11 IST, `schedule`, `long_step`, 20.4s) and `51906820686` (job `160482707800`, Dec 26 11:35 IST, `schedule`, `create_scripts`, 13.0s) failed earlier at `Not enough independent sources for deep dive`. Because both outcomes occurred on the **same IST date (`2026-12-26`)** on commit `1fae103` with `ddgs==9.16.1` installed, the source shortage is **intermittent** rather than a permanent topic block or missing package. *(Trigger correlation — 2/2 `schedule` hitting source-gate vs 3/3 `workflow_dispatch` hitting `act_1_story` — is unverified coincidence pending private diagnostics.)*

2. **Line-range correction for `verify_facts`:**
   PR #10 cites `tinygenius/long_episode.py:266–338` for `verify_facts`. On HEAD `1fae103`, `verify_facts` (`tinygenius/long_episode.py:229–349`) has its `for attempt in range(2):` loop at **L279–L343** and its `raise ValueError(...)` ending at **L349** (not L338, which is inside the `defect = (...)` message).

3. **Per-query counts are guaranteed absent (not merely "may not include"):**
   PR #10 states private diagnostics "may not include per-query counts". On HEAD `1fae103`, code guarantees they cannot appear:
   - `core/shared/web_search.py` (`_via_library` L34–54, `_via_html` L62–91, `ddg_text` L94–119) swallows exceptions and emits no structured status or per-query counts.
   - `tinygenius/long_episode.py:250–265` prints no per-query/filter counters before raising `ValueError("Not enough independent sources for deep dive")`.
   - `core/ci/private_run.py:43–50, 146–149, 389–390` only matches the exact string `"Not enough independent sources for deep dive"` and discards all unrecognized stdout/stderr output.

## 2. `1fae103` Shorts Prompt Regression & Masked `series_scripts` Failure

- **Schema contradiction (`1fae103`):** `core/story_prompts.py:91–99` (`TINY_OUTPUT_CHECK` and `TINY_OUTPUT_CHECK_WITH_VERSE`) instructs `"Use only title and scenes at the top level."`, whereas `core/topics.py:468–478` raises `StoryRevision` unless non-empty `takeaway`, `guess_prompt`, and `cheat_sheet` are returned (matching `tests/test_daily_topics.py:584–588`).
- **Unhandled exception masked green:** `tinygenius/series_scripts.py:86–93` catches only `ValueError("Writer returned no JSON")`, not `StoryRevision`. In `.github/workflows/_channel_pipeline.yml:394–398`, `tinygenius.series_scripts` runs with `continue-on-error: true` and no `id:` / warning step, which masked `series_scripts` `exit=1` in **`51869666324`** (exact exception inside `diagnostics/51869666324/1/tinygenius.series_scripts.json` is **unread**).

## 3. Dec 25–26 Cross-Midnight Backup Cron & Delivery Incidents

Backup GitHub Actions `schedule:` crons leave `target_date` empty (`tiny_genius_pipeline.yml`, `zinker_pipeline.yml`), unlike the Cloudflare Worker dispatcher (`core/ci/scheduler_worker/worker.js:67–69`), which pins IST `target_date`. When backup crons lagged past `18:30 UTC` (`00:00 IST`), `target_date` drifted to `2026-12-26`:

- **Tiny Genius `ep 181` consumed Dec 26 `4/4` quota early:** Run `51836016131` (`schedule`, `19:24Z` Dec 25 / `00:54 IST` Dec 26, `slot_5_1900`, empty `target_date`) resolved `target_date=2026-12-26` and published `ep 181` at `00:59 IST` Dec 26. Together with `51893771531` (`slot_1_0730`), `51912562033` (`slot_2_1230`), and `51938099811` (`slot_4_1630`), all **4/4** Dec 26 Tiny Genius daily quota slots were consumed before `19:00 IST`.
- **Zinker `ep 54` `receipt_missing`:** Run `51840443582` (`schedule`, `20:02Z` Dec 25 / `01:32 IST` Dec 26, `evening_2000`, empty `target_date`) resolved `target_date=2026-12-26`. `core.ci.dispatch` exited `0` (32s, `matched=0`, no upload, zero diagnostics saved), `Evening analytics` ran unconditionally, state save and recovery succeeded, and `verify-delivery` failed with `receipt_missing channel=zinker ... episode_id=54, slot=evening_2000, target_date=2026-12-26, youtube=False, instagram=False, status_ok=False`. The live cloud row for `ep 54` is **unread** (tracked local `zinker/data/stickman_episodes.json` is stale as of Dec 21).
- **Zinker `51851858649` wall-clock `long-priority-v1`:** Run `51851858649` (`schedule`, `21:39Z` Dec 25 / `03:09 IST` Dec 26, `long_step`, empty `target_date`) re-ran `long_step` 4.5 hours after `51817272375` and wrote `Long step saved`. Because `core/ci/long_priority.py:36` stamps `day=str(datetime.now(IST).date())`, it would stamp `2026-12-26` from wall-clock IST rather than `2026-12-25` (live `long-priority-v1` row is **unread**).

## 4. CI Blockers Discovered on `1fae103`

- PR #10 CI run `51921711039` failed at `ruff check --select F401` on the pre-existing unused import `from xml.etree import ElementTree` at `tests/test_daily_topics.py:591` (introduced directly on `main` in `1fae103`), skipping `tests/offline_catalog.py` and `unittest`.
- `.github/workflows/quality_checks.yml` lacked a `push: branches: [main]` trigger, excluded `core/`, `tinygenius/`, and `zinker/` from `F401`, and coupled lint and tests in one job. GitHub branch protection / rulesets return HTTP 403 on this private free-tier repository.
- Five additional `F401` findings existed outside the previous CI subset (`core/engagement.py:10`, `core/telemetry.py:67` — note `_channel_now` is actively re-exported to `core/engagement.py:17`, so it is retained with `# noqa: F401`, `tinygenius/episode_generator.py:85` — note `fetch_third_party_visual` was restored with `# noqa: F401` for `tests/test_script_creator.py:1261`, `zinker/insights_engine.py:30`, `zinker/plugin.py:50`).

## 5. Unread / Unknown Private Evidence

The following objects were **not read** during this audit and must be checked via read-only operator access before manual live retries or assuming root causes inside model outputs:

- **Tiny Genius Supabase (`pipeline-private`):**
  - `diagnostics/51817272521/1/core.ci.dispatch.json`
  - `diagnostics/51851979136/1/core.ci.dispatch.json`
  - `diagnostics/51869666324/1/core.ci.long_script.json` and `diagnostics/51869666324/1/tinygenius.series_scripts.json`
  - `diagnostics/51882813982/1/core.ci.long_script.json` and `diagnostics/51882813982/1/tinygenius.series_scripts.json`
  - `diagnostics/51906820686/1/core.ci.long_script.json` and `diagnostics/51906820686/1/tinygenius.series_scripts.json`
  - Live `long_episodes.json`, `episodes_status.json` (`ep 177`, `ep 181`–`184`), and `ready-v1-tiny_genius`
- **Zinker Supabase (`pipeline-private`):**
  - Live `stickman_episodes.json` (`ep 54`, `ep 58`, `ep 60`, `ep 61`)
  - Live `long-priority-v1` row (confirming whether `51851858649` stamped `2026-12-26`)
  - `diagnostics/51799945824/1/core.ci.dispatch.json`
- **GitHub API gap:** Dec 24 run `51628413098` returned HTTP 404 when queried on 26 Dec 2026.
