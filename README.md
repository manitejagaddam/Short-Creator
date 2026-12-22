# Tiny Genius and Zinker

Two channel plugins share a Python publishing pipeline, analytics engine and Cloudflare scheduler. Each channel has its own catalog, credentials, creative rules and React Studio. Read [the repository guidance](CLAUDE.md) before developing. Keep development offline, use free-tier services only, and never use production credentials for tests.

## Local development

Use Python 3.12, Node 22, Git, FFmpeg with ffprobe, DejaVu and Noto fonts including Telugu. Run these commands from the repository root in a clean checkout without production environment variables.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip check
python -m playwright install chromium
python -m unittest discover -s tests -v
actionlint
yamllint .github core/channels
ruff check --select F821,F811 --exclude '*.ipynb' core tinygenius zinker tests
ruff check --select F401 core/ci core/pipeline core/analytics tests
```

On the prepared Codex machine, use the existing virtual environment and set `PLAYWRIGHT_BROWSERS_PATH=0` to use the configured system Chromium. The base manifest includes imports required by channel plugins, including OpenCV and the Playwright Python library. The full CI manifest adds speech and alignment dependencies. Development adds lint tools.

For synthetic offline render checks, use the following commands. They create temporary images and audio and validate the encoded streams. No API tokens are required.

```bash
for channel in tiny zinker; do
  PYTHONPATH=. python tests/short_render_smoke.py "$channel"
  PYTHONPATH=. python tests/long_render_smoke.py "$channel"
done
```

For either Studio, set `app=tinygenius` or `app=zinker`. Run each dev server in a separate terminal. Tiny Genius requires sign-in for cloud data. Zinker can display demo data.

```bash
app=tinygenius
npm --prefix "$app/web" ci
npm --prefix "$app/web" run lint
npm --prefix "$app/web" run build
npm --prefix "$app/web" run dev -- --host 127.0.0.1
```

Build output is ignored. Zinker's Wrangler configuration rebuilds from the web lockfile during its existing deployment process. Only the Tiny Genius Studio has an automatic deployment workflow. Changes to shared Studio modules also trigger that build on main.

## Where changes belong

| Responsibility | Location |
| --- | --- |
| Channel identity, upload settings, slots and quota defaults | `core/channels/<slug>/channel.yaml` |
| Runner CLI and compatibility imports | `core/runner.py` |
| Scheduling, execution, recovery, publishing and orchestration | `core/pipeline/` |
| Token checks, data collection, slot optimization and weekly reports | `core/analytics/`, re-exported by `core/telemetry.py` |
| Workflow decisions, command arguments, isolated credential preparation and state reconciliation | `core/ci/` |
| Short-form rendering | `tinygenius/rendering/` and `zinker/cinema_renderer.py` |
| Long-form planning, staged artwork, captions and encoding | Each channel's `long_runner.py`, `long_episode.py`, `long_video/` and `long_renderer.py` |
| Shared Studio formatting and GitHub input conversion | `core/studio/` |
| Channel-specific components and API clients | Each channel's `web/src/` |

Keep changes to creative logic in each channel. Tiny Genius uses age-appropriate sources and the existing mascot policy. Zinker public metadata must pass name scrubbing. Preserve relative paths in channel data and the existing Supabase schema.

## GitHub Actions

The numbered workflow names organize the Actions menu. Cloudflare and the Studios use the existing filenames. Keep those filenames and dispatch input types stable.

| Entry point | UTC start times | India start times |
| --- | --- | --- |
| Both channels, script preparation | 00:15 | 05:45 |
| 01 Tiny Genius, regular Shorts | 02:00, 07:00, 11:00, 13:30 | 07:30, 12:30, 16:30, 19:00 |
| 02 Zinker, regular Shorts | 03:30, 09:00, 14:30 | 09:00, 14:30, 20:00 |
| Both channels, long video step | 16:50 | 22:20 |
| 03 Weekly analytics | Sunday 15:30 | Sunday 21:00 |
| 04 Studio deployment | Selected main changes or manual | Same trigger |
| 05 Quality checks | Pull request or manual | Same trigger |
| 06 Render diagnostics | Manual, both channels | Same trigger |

Cloudflare dispatches both script jobs at 05:45 IST and each Short at its scheduled time. GitHub runs the jobs with separate channel concurrency groups. An hour after each slot, the Worker checks its private Supabase receipt summary. It requests one targeted catch-up when the slot still lacks YouTube or Instagram confirmation, unless the channel already has an active run. The runner checks durable receipts again before processing. These are dispatch targets. Rendering and platform processing take additional time. GitHub cron handles the regular long step and weekly analytics.

Ordinary Shorts use Cloudinary while awaiting delivery. After both platform receipts are confirmed the relay can be removed and the video is excluded from recovery uploads. Series chapters and compilation inputs stay available for assembly. Long originals have their own recovery path. Only an exact file match with verified platform receipts qualifies an older ordinary video for cleanup.

The long step starts 140 minutes after Zinker's final regular slot so its 120-minute upload gap can elapse. A delayed evening job may count the previous IST day's seven regular Shorts until 05:30 IST, when Cloudflare's UTC allocation resets. Image and YouTube reserves still use current demand. When regular media is incomplete, an untargeted long step can prepare text only within the shared script budget. The daily image ceilings of 12 for Tiny Genius and 15 for Zinker allow up to 36 and 44 scenes respectively in three batches if enough free quota remains.

At 05:45 IST, `core.topics` selects up to two distinct candidates per slot from encyclopedia extracts or the past week of ScienceDaily stories. It ranks them locally and asks for a story per open slot. Repeated lines, character dialogue or missing Tenglish can trigger one focused revision. A single narrator tells each story, with a 90-second video limit. Tiny Genius runs the scripture library, technology, a separate devotional story and a current educational story in spoken Tenglish. Zinker runs school, friends and everyday comedy. Prepared scripts and existing media stay in the queue. Each successful story saves independently. A due slot without a draft can retry during catch-up. No scheduled graph, reserve refill or bonus run remains.

### Tiny Genius story library

The 07:30 IST serial starts with [Bhagavata Purana, Canto 10](https://vedabase.io/en/library/sb/10/). Its 90 chapters have 124 story beats. The [14 previously scripted stories](docs/krishna_leela.md) are reused at the corresponding points. A chapter can take several days. Each Short has one Tenglish narrator, original wording and an independent publication receipt. A missing receipt holds that storyline in place. A transient source outage uses the curated brief. The 16:30 slot separately starts Ramayana (21 days), followed by Durga (7 days) and the regular deity rotation. The 12:30 and 19:00 slots cover technology and general education.

After daily preparation, spare script quota fills a rolling two-week window for both serials. Each script is saved immediately in `series_scripts.json`. Append new books to `tinygenius/data/story_library.json` with a unique key, name, source canto, starting chapter, appearance and an ordered list of chapters. Each inner list holds the beats for one chapter. Never reorder published entries. Dhruva and Prahlada are queued after Krishna. Add the next book before the queue runs out. Review source suitability and write original briefs for each new book.

After the regular long step, Sunday night closes the library week in IST. Only aired Shorts enter Part 1, Part 2 and subsequent parts, including partial opening and closing weeks. Delayed runs resume on the next evening. The final part also triggers the complete story. Each book and each rotating deity has separate daily and compilation playlists. Regular longs use Long Videos. Missing playlist assignments retry during the evening step.

Library editions use a single optional landscape backdrop per week from surplus image quota, with the full captioned Short centred over it. Without spare capacity they use a blurred frame. The Cloudinary master grows by stream copy, sealing sections near 90 MB to fit single uploads. Each section is downloaded and checked against its SHA-256 digest, audio, resolution and duration. A later run verifies the saved replacement before retiring only the covered library clips and superseded section. Published YouTube content is never removed. Inspect `library_archive.json` for the ordered sections, pending cleanup and receipts. The original vertical files cannot be recovered from the landscape master after cleanup.

The separate afternoon series uses `compilations.json` and keeps its own source clips. A seven-day arc gets a single edition. Longer arcs receive a part per seven Shorts plus the complete story. Both compilation paths require actual daily Short receipts and reserve capacity for regular longs.

Regular Tiny Genius longs alternate devotional and educational stories, rotating science and technology on educational turns. Compilations do not enter that sequence. New long videos use local selection before multi-act writing. Preview topics without generating scripts with `python -m core.topics --channel tiny_genius --dry-run` or `--channel zinker`.

Weekly and channel jobs share each channel's concurrency group. GitHub may replace an older pending run. Check for a replaced weekly report before rerunning it.

To finish an existing long episode early, manually choose `finish_long` and enter its episode ID after confirming enough spare quota. This permits an additional batch and immediate release of that episode. It keeps the Shorts readiness check, account limits and duplicate upload protection.

See the [sample Shorts](docs/short_story_examples.md) for narration and visual timing in both channels.

### Recover an unpublished video

The manual `publish_next` action can publish one Short immediately, including a later slot today. It skips normal spacing, keeps the three-per-day limit and checks existing upload receipts. Choose a specific slot for targeted recovery. Scheduled jobs keep their usual timing.

Check the **Verify private Cloudinary originals** step. The private Supabase bucket `pipeline-private` holds Cloudinary recovery receipts under `receipts/` and artwork references under `artwork/`. Download authenticated originals from Cloudinary using the stored public IDs, verify SHA-256 and reconcile platform receipts before retrying.

### Private runtime storage

Both channels restore their own scripts, queues, reports and receipts from private Supabase Storage. The corresponding config row `pipeline-runtime-v1` references the current and previous snapshots. A failed restore stops execution. Concurrent saves require matching revisions. The shared quota ledger lives in the Tiny Genius project. The `scenes-v1` row points to authenticated Cloudinary originals and Supabase JSON manifests. The private `diagnostics/` folder contains structured failures by run and attempt. Zinker manga panels and chapters remain in the private `zinker-originals` bucket. GitHub holds code, static assets and synthetic test fixtures. Actions runners use ephemeral working files.

The remaining tracked JSON files are application inputs. The two web apps require their npm manifests and lockfiles. The six editorial reference files in `script_creator/knowledge/` define static visual rules, character references, storytelling rules and evergreen research examples. They contain no daily episodes or user edits. The old queue fingerprints are in the shared private Supabase config row `legacy-script-fingerprints-v1`.

For a fresh local checkout with the channel credentials configured, create a private temporary directory, set `RUNNER_TEMP` to it and run `python -m core.ci.cloud_state restore tiny_genius` or `python -m core.ci.cloud_state restore zinker`. Use a separate empty workspace and temp directory for each restore. Never seed over an existing deployment. The catch-up Worker receives a signed read-only URL for each channel's daily receipt counts. Redeploy Studio before the one-year signatures expire to renew them.

For offline tests in a disposable clean checkout, run `PYTHONPATH=. python tests/offline_catalog.py` before unittest discovery. This command creates synthetic catalogs and refuses to replace existing files. Never run live jobs against test fixtures.

### Manual operation

The channel workflows default to live catch-up. **Select dry_run=true for simulation.** An action without a safe simulator prints a preview and skips execution. This includes token health, authentication, playlist mutations, poster generation, render-only and preflight. Use diagnostics for real offline encoding. The dry workflow does not reconstruct publishing credentials or commit state.

- Use `run_catchup` for due work and `run_slot` with the channel's filters for a specific slot. Use `regenerate_ep` only with an explicit episode. Force can clear quarantine and regenerate content.
- For long videos use `long_status`, `long_prep`, `long_step` or `long_publish`. Check the target ID and recorded upload URL before retrying. Preparation stages artwork across days within the channel budget. A deferred step can indicate a quota reserve, missing art or a story awaiting review.
- Use `collect_analytics` for current insights and `sunday_analytics` for the full report. Additional operations and supported filters are declared in the two channel workflows.
- The due check uses only standard Python before dependency installation. Exit 10 means nothing is due. A check error falls back to catch-up. The summary shows the selected mode and elapsed time.

### Credential ownership

The explicit secret mappings in each caller are authoritative. Zinker normally uses the `ZINKER_` prefix. Configure only the providers enabled for that channel through GitHub settings. Never commit credential files or include values in logs.

| Service | Secret names or settings |
| --- | --- |
| YouTube OAuth and identity | `YOUTUBE_CLIENT_SECRETS_JSON`, `YOUTUBE_TOKEN_JSON`, `YOUTUBE_CHANNEL_ID` where mapped |
| Instagram and Facebook | `IG_USER_ID`, `FB_PAGE_ID`, `META_ACCESS_TOKEN` |
| Scripts, speech, imagery and media | `GEMINI_API_KEY`, `GROQ_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `CLOUDINARY_URL`, optional `PEXELS_API_KEY`, `PIXABAY_API_KEY`, `HF_TOKEN` |
| Studio and state | `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `SUPABASE_ADMIN_EMAIL`, `SUPABASE_ADMIN_PASSWORD` |
| Operational settings | `FREE_TIER_ONLY`, `LAUNCH_START_DATE`, `YOUTUBE_DEFAULT_PRIVACY`, `CLOUDFLARE_IMAGE_MODEL` |

### Recovery and extension

1. Review the failing step, summary and private recovery receipts. Check both remote state and platform upload IDs before retrying a publishing job. Persistent upload URLs protect against duplicate work.
2. For incomplete long episodes, inspect staged URLs, rendered scene IDs, status, UTC prep date and quotas. Restore missing assets before forcing new generation. Never reset a published episode solely because a runner timed out.
3. The state writer uses a temporary Git index and up to five attempts against the latest remote head. It merges episode progress and preserves known upload links. Conflicting generated reports and ledgers favor the current run. If retries fail, reconcile the recorded platform IDs and remote catalog before another live run.
4. To add a channel, copy the channel template, implement the plugin, and give it separate data, credential bindings, locks, dispatch options and a concurrency group. Register the slug in configuration, CI dispatch, state path validation, credential cleanup and Worker routing. Add offline tests for its CLI, schedule, metadata and state recovery before enabling publishing.
