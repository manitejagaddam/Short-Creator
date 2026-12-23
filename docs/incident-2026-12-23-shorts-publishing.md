# Incident review: delayed/missed Shorts generation and publishing
**Date:** 2026-12-23, 10:21 IST (04:51 UTC)  
**Repository:** `manitejagaddam/tiny-genius-shorts`  
**Reviewed baseline:** [f2d5651](https://github.com/manitejagaddam/tiny-genius-shorts/commit/f2d5651c89bb5a4df014cb71cf056fbd5f3421aa), `main`  
**Status:** investigation / proposed work only. This document changes no application code, workflows, configuration, runtime data or publication state.

## 1. Executive summary

There are two distinct incident classes: (A) scheduled jobs are arriving hours late or have not been created; (B) an executed job may intentionally skip, fail before rendering, defer content, or finish without the required platform receipts. A green Actions job is not proof that a new video was generated or uploaded.

The immediate December 23 morning failure is **before generation starts**: the Actions run collection returned **zero runs created on December 23 UTC** at ~10:15 IST and again ~10:21 IST. Both main-branch channel workflows were active and contain scheduled triggers. This does not prove that a specific GitHub outage occurred; it establishes that no visible workflow run has been created for the expected morning windows. December 22 evening/night jobs did arrive several hours late. Separately, several earlier executed publishing jobs failed the new YouTube/Instagram receipt check. Some subsequently recovered. Actual content-specific failure reasons after the private-state migration cannot be read from the public-facing Actions log alone.

### Evidence classification

- **Confirmed:** a log, workflow config, or receipt check supports the finding.
- **Code-level risk:** current source plus observed timings supports a plausible defect; runtime behavior has not been reproduced independently.
- **Historical/needs revalidation:** observed before the recent pipeline fixes or private-state migration, not claimed to be today's cause.

## 2. Expected vs. observed timing

All schedule times are India Standard Time. UTC timestamps from the Actions API have been converted to IST; delayed starts can cross midnight.

| Channel/job | Configured primary | Configured retry | Observed December 23 as of 10:21 IST |
|---|---:|---:|---|
| Both: script preparation | 05:45 | none separately | No run created |
| Tiny Genius morning | 07:30 | 08:30 | No run created |
| Zinker morning | 09:00 | 10:00 | No run created |
| Tiny Genius midday | 12:30 | 13:30 | Not yet due |
| Tiny Genius afternoon | 16:30 | 17:30 | Not yet due |
| Tiny Genius evening | 19:00 | 20:00 | Not yet due |
| Zinker afternoon | 14:30 | 15:30 | Not yet due |
| Zinker evening | 20:00 | 21:00 | Not yet due |
| Both: long step | 22:20 | none separately | Not yet due |
| Both: optional bonus | 23:00 | starts allowed only through 23:39 | Not yet due |

Source: [Tiny Genius schedule/action/slot mappings](../.github/workflows/tiny_genius_pipeline.yml), [Zinker mappings](../.github/workflows/zinker_pipeline.yml). The recent [scheduler change](https://github.com/manitejagaddam/tiny-genius-shorts/commit/7341edb) moved away from site timers to scheduled channel jobs; the latest [f2d5651](https://github.com/manitejagaddam/tiny-genius-shorts/commit/f2d5651c89bb5a4df014cb71cf056fbd5f3421aa) isolates scheduled jobs from publishing retries and gates bonus installs. Schedule names and times above reflect the reviewed baseline, not legacy slots.

### Actual recent Actions evidence

| Run | Action / slot | Created IST | Outcome |
|---|---|---|---|
| [51070007462](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51070007462) Tiny Genius | evening `slot_5_1900` | Dec 22 19:00 | Failed verification: missing YouTube or Instagram receipt |
| [51082917171](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51082917171) Tiny Genius | same slot retry | Dec 22 20:00 | Same receipt failure |
| [51087716453](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51087716453) Tiny Genius | same slot | Dec 22 20:22 | Both platform receipts verified in private storage; recovery signal, not a new upload count |
| [51016920756](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51016920756) Zinker | afternoon | Dec 22 14:30 | Receipt verification failed |
| [51028662643](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51028662643) Zinker | afternoon retry | Dec 22 15:30 | Receipt verification failed |
| [51082916402](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51082916402) Zinker | evening | Dec 22 20:00 | Both platform receipts verified in private storage |
| [51168331191](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51168331191) Zinker | scheduled evening catch-up | Dec 23 02:29 | Missing YouTube or Instagram receipt; late across IST midnight |
| [51177338774](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51177338774) Tiny Genius | long step | Dec 23 03:12 | Green; long-video incomplete, bonus blocked |
| [51177259903](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51177259903) Zinker | long step | Dec 23 03:12 | Failed Prepare rendering tools, action timed out during OS package downloads; ~612 seconds |
| [51184181658](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51184181658) Tiny Genius | nightly | Dec 23 03:46 | Green; explicit skip outside 23:00–23:40 IST window |
| [51183992921](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51183992921) Zinker | nightly | Dec 23 03:45 | Same explicit skip |

The receipt checker accepts a matching slot on the current IST date, even when the input episode ID is empty. Therefore “both receipts verified” is evidence for a slot and day, not proof that a particular episode ID rendered or that a fresh video was publicly visible. These observations are based on run inputs, logs, and the job-step conclusions.

## 3. Findings and proposed fixes (not implemented)

### P0 — Scheduled trigger delay / absence (confirmed)

**Evidence:** the schedules are active, yet no new morning run existed at either check. The 23:00 nightly jobs were created about 4h45 late; 22:20 long jobs about 4h52 late. This happened independently of image generation or YouTube API calls. [GitHub’s official scheduled workflow guidance](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows) documents possible delays at busy times and recommends spreading schedules away from the top of the hour.

**Proposal:**

- Stagger clock minutes (including the primary and retry for each channel) so multiple jobs do not all request a runner at the same time. Update the slot mappings and due-time rules together; keep the intended IST publishing cadence explicit.
- Establish a reliable, independently scheduled watchdog with a bounded dispatch window, not a high-frequency loop. Read authoritative delivery status before dispatching; dispatch only the missing channel/date/slot, with one retry maximum per window and a clear terminal state. Consider a private external timer or existing supported scheduler only after reviewing ownership, auth scope and current cost. Do not revive retired site timers without a decision.
- Give each scheduled slot an immutable identity and expected time; record creation/start/finish timestamps and scheduling lag. Alert on no run or no receipt past the grace period. A workflow-created event, runner start, and publication are distinct.
- Verify actual scheduling actor/permissions and account budgets only through authorized account access. There is no current evidence that storage or billing blocked the morning runs; do not increase spend as a speculative fix.

**Acceptance checks:** primary missing but retry succeeds; both missing -> bounded watchdog intervention; already-delivered slot -> no extra dispatch; no receipts -> alert includes explicit cause and slot; slow runner cannot result in simultaneous writers or duplicate platform operation. Simulate 30 min and 5 hour delays using an offline clock and fixtures.

### P0 — Delayed scheduled retries crossing midnight use the wrong logical date (code-level risk, high confidence)

**Evidence:** `core/ci/execution_plan.py` (already_delivered) looks only at current wall-clock IST date; `core/ci/cloud_state.py` (`verify-delivery`) passes current IST date to `require_delivery`; `core/ci/publication_status.py` matches slot plus a YouTube timestamp on that date and Instagram receipt; `core/pipeline/scheduling.py` resolves cutoff based on supplied date or current state/clock. Scheduled YAML supplies the slot, but blank date. Zinker's Dec 22 evening slot had successful verified receipts at 20:00, then a late scheduled evening run at 02:29 Dec 23 failed same-slot receipt verification. It is consistent with a logical-day mismatch; not proof that the late run attempted an upload or that the earlier same-episode receipt was absent.

**Proposal:**

- Carry an explicit immutable `target_date`, `slot_id`, occurrence/tick ID, and intended publish window through dispatch, due gate, content selection, receipt checks, and status. For cron events arriving late, derive/validate the intended occurrence with a robust mechanism or an external scheduler supplying the occurrence. Do not guess the intended date from current wall time when it is ambiguous.
- Keep original scheduled-day identity separate from actual publication-day accounting (YouTube/quota and actual posted timestamp must remain correct). Late verified publication must not incorrectly consume a different slot or requeue an already posted episode.
- Use the existing receipt/operation identifiers and reconcile pending external platform attempts before any further upload. A delivery check should identify the target episode when known, not any row with the same slot.
- Explicit outcomes such as `late_already_delivered`, `late_missed_window`, `deferred_to_next_slot` and `receipt_missing` should be distinguishable from actual media/render errors. Never automatically publish a stale slot into a new day's slot.

**Acceptance checks:** Dec 22 20:00 delivered + Dec 23 02:29 delayed retry -> no duplicate and records original slot receipt; stale slot with no receipt -> policy-selected bounded recovery or deferral; next day's slot stays available. YouTube success/Instagram pending -> retry only missing platform after reconciliation; no duplicate upload if a response was lost. Actual upload on a different day still accounts against actual provider quota.

### P1 — Optional bonus and long episode gating can legitimately yield a green non-publish run (confirmed)

**Evidence:** `execution_plan.py:34–61` calls `bonus_blocker`; `core/ci/long_priority.py` requires a successful persisted long step checkpoint, not simply a green GitHub job, and limits starts to 23:00–23:39 IST. Both nightly logs explicitly say “Bonus skipped — outside the 23:00–23:40 IST start window.” Tiny Genius long-step output says “Long video incomplete. Bonus remains blocked.” This is correct behavior for the current requirements, **not** necessarily a defect. Zinker long-step did not reach its application action.

**Proposal:** retain priority rules (regular slots and long checkpoints first; bonus optional), but show deliberate skip status separately from successful delivery. Record reason and checkpoint day, next eligible window and whether retry is permissible. Do not relax the bonus window or bypass quota just to make late jobs publish. Schedule/prepare long steps sufficiently early and isolate them so slow optional work cannot block scheduled regular retries.

**Acceptance:** late nightly -> explicit SKIPPED reason, no uploads; missing checkpoint -> explicit blocked status; valid checkpoint and adequate provider budget in window -> bounded bonus only if regular requirements are met. Verify one channel's checkpoint does not unlock the other.

### P1 — Rendering tool bootstrap timed out (confirmed for Zinker long step)

**Evidence:** run 51177259903 failed the “Prepare rendering tools” step while downloading Ubuntu dependencies; the log shows approximately 612s before “The action has timed out.” This is before content/media generation and does not establish a TTS or AI-image problem for that run.

**Proposal:** prefer preinstalled/pinned known-good ffmpeg and required codecs/fonts when available; check binaries first, install only missing prerequisites, bound retries and use a time budget appropriate to rendering. If adopting caching or a prebuilt runtime, review Actions storage limits and image size; do not reintroduce full video artifacts or unbounded package caches. Separate dependency setup failure from content-stage failures, and preserve private runtime/state on early failures.

**Acceptance:** simulate missing ffmpeg, valid preinstalled ffmpeg, slow package download, and timeout; clear error category with no publishing attempt and no lost receipt. Benchmark dependency setup p50/p95 and keep compute/storage budget flat.

### P1 — Script readiness / image recovery / pacing may defer regular Shorts (historically confirmed; live state verification required)

December 21 evidence, before several fixes:
- Tiny Genius [50718132420](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/50718132420): episode 9 cached MP4 HTTP 404; old state later recorded missing real image scene 2/7 (Cloudflare FLUX/Gemini unavailable or exhausted). Previous episodes 88 and 96 had generated status awaiting YouTube with last recorded 60-minute upload pacing delay. Episode 9 had Instagram/Facebook URLs but no YouTube receipt in the historical Git record. These are historical and not a finding of current provider failure.
- Zinker [50728534022](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/50728534022): episode 42 lacked a pre-generated script. [50737722624](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/50737722624): episode 43 editorial output ValueError; morning slot missing; 44,45 approved scripts. Tiny Genius [50737408644](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/50737408644) also logged a missing morning script.
- Recent changes already attempt improved retry handling and imagery recovery: [7735da0](https://github.com/manitejagaddam/tiny-genius-shorts/commit/7735da0), [118e53a](https://github.com/manitejagaddam/tiny-genius-shorts/commit/118e53a). Do not reopen or undo them without verification.

**Proposal:** track the per-slot pipeline stages explicitly: approved script -> assets complete -> validated video -> durable private copy -> platform operation/receipt -> delivered. Keep a small reviewed script reserve, select only valid ready work, reuse verified assets/cached scenes across retry and distinguish provider quota deferral from editorial rejection. Check TTS/visual provider health and per-channel Cloudinary/Supabase availability read-only; preserve existing platform receipts, do not use unverified visuals or force rerenders. Respect upload spacing and daily provider quotas; defer deliberately with a visible next eligible timestamp. Confirm whether old pending slot IDs such as `slot_2_1030` survived the move to `slot_2_1230`; current exact-match selection can exclude an old-slot row. Episode 9 current private runtime status is unverified. Reconcile any legacy remapping without changing historical receipts or uploading duplicate content.

**Acceptance:** missing/invalid script -> clear blocked state and valid backup when available; individual scene failure -> cache successful scenes, retry only missing art; expired MP4 -> confirm trustworthy archive or rebuild from approved script without duplicate social uploads; pacing/quota -> visible next retry; old slot fixture -> durable mapped/reviewed recovery preserving original identity/receipts.

### P1 — Receipt failure is too generic to diagnose content-side failures (confirmed observability gap)

The current receipt check raises “Missing YouTube or Instagram receipt for the requested Short. Check private channel diagnostics.” This proves a required receipt was absent for that day/slot test, **not** which platform rejected it, whether rendering failed, whether a script was absent, or whether date matching was wrong. `core/ci/private_run.py` captures only selected structural events into private Supabase diagnostics and deliberately suppresses child stdout/step summary; logs sometimes record a private diagnostic location but not the exact cause. Runtime state was moved to private Supabase [6148539](https://github.com/manitejagaddam/tiny-genius-shorts/commit/6148539c0d90d8b6ce29038c8f74c700438026d8). The historical tracked JSON is no longer authoritative.

**Proposal:** expose a concise structured and sanitized run summary with channel, logical slot/date, episode ID, stage, outcome (skipped/deferred/failed/delivered/already delivered), stable error category, count of missing assets, retry-after, and receipt booleans per platform. Record detailed private diagnostic references only in appropriate private contexts; never log secrets, headers, signed URLs, raw provider responses, personal account data, or complete prompt/story text. Keep private diagnostics and receipt verification as the authoritative recovery source. For a missing receipt, distinguish upload never attempted, pending/unknown (reconcile before retry), provider rejection/retryable, and persisted successful receipt that mismatches date. Report both the workflow result and actual publication counts. Receipt checks must not mask a previous failed stage.

**Acceptance tests:** each failure family produces a stable safe summary; green no-op shows skipped, red receipt mismatch shows target and recorded reason; secret-looking/raw diagnostic inputs never appear in output; a simulated upload accepted with lost response reconciles without duplicating. Verify per-channel private data isolation.

## 4. Investigation still needed (read-only first)

1. Check current private Supabase state for Dec 23 morning slots: intended episode IDs, approved script, image/TTS completion, rendered MP4/private archive, upload operation state, YouTube/Instagram receipts (and Facebook receipt if applicable), postponed reason and retry timestamps. Locate relevant private diagnostics for the red Dec 22 runs. Do not expose private payloads in this report.
2. Check YouTube Studio and Instagram account receipts for the exact episodes if available; compare actual timestamps with intended dates and preserve existing posts. Check publication visibility separately from receipt existence.
3. Inspect current Cloudinary and AI/provider quota/availability using read-only authorized access; aggregate numeric usage/error categories only. Check current GitHub billing status without changing spend. Storage earlier was a separate issue, and the new jobs use private state; no evidence establishes current storage exhaustion as today's cause.
4. If the missing morning trigger later appears, correlate its actual run ID/time and logical slot with the above; do not conclude it published from green checks alone.

## 5. Implementation order and definition of done

**Phase 1:** deterministic slot/date contract, bounded independent watchdog + staggered UTC cron, idempotent receipt check and explicit states. Test offline with fake time on day boundaries, lag and duplicate schedules.  
**Phase 2:** reliable bounded rendering setup, private safe error summaries and stage-level reporting.  
**Phase 3:** read-only production state audit, then targeted recovery of only verified missing work under separate owner approval; script/asset/receipt continuity tests. No force regeneration, bulk publishing, quota increases, destructive cleanup, or change of channel credentials.

Definition of done: one verified result or explicit reason for each intended regular slot, no accidental duplicate publication, no cross-channel state or quota leakage, no loss of private unpublished media, no optional bonus before requirements, no unbounded runner spend. Offline tests for the above must pass before a separately reviewed implementation PR. Live smoke tests must use a separately approved exact episode/slot and verify actual platform receipts and publication outcome.

## 6. Scope of this PR

Documentation only. No code/config/workflow changes, no live dispatches, no publishing, no deletions, no changes to `main`. The repository's normal offline CI may run on the PR; no publishing workflows are triggered by the report itself. Existing legacy migration [PR #4](https://github.com/manitejagaddam/tiny-genius-shorts/pull/4) is unrelated and unchanged.
