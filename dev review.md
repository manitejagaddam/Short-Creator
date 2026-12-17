# Senior engineering review — Tiny Genius and Zinker

**Verdict — Keep the modular architecture. Fix targeting and state recovery before expanding unattended publishing.** The most consequential failures here can look like successful jobs. A green run can update the wrong poster, hide a failed long-video step or record less quota consumption than the remote ledger already showed.

This review covers the working tree based on `1970e1e`, including the local refactor. It is a source review with offline checks. No production services, credentials or uploads were exercised. The local credential preparation script already addresses the syntax error in the older shared YAML. Verify the deployed commit before diagnosing another failure as the same issue.

## Findings in release order

### 1. High — A targeted poster request can regenerate unrelated episodes

**Evidence** — `core/ci/dispatch.py` invokes the poster module. In `core/ci/poster.py:11–27`, selection reads day, date and slot but ignores `INPUT_EP`. An ID-only request therefore selects the entire catalog. An unmatched date falls back to the first episode. Both paths call the poster generator with `force=True`.

**Change** — Extract a pure selector. Apply all supplied filters together. Require an explicit bulk operation for an unfiltered request. Return a clear no-match result before rendering anything. Make Studio preview the target count and episode IDs.

**Acceptance** — ID 7 selects only 7. A missing ID, a conflicting date or no filters causes zero render calls. An explicit bulk run reports its scope before writing.

### 2. High — Conflicting quota updates can go backwards

**Evidence** — `core/ci/persist_state.py:29–54` handles episode documents specially but returns the local version for other unresolved conflicts. Both channel quota ledgers use a `days` structure. In a minimal offline reproduction with a counter starting at 10, local 11 and remote 14, reconciliation returned 11. This demonstrates the failure mode, not a confirmed production overrun.

**Change** — Give each state type an explicit merge policy. For ledgers, record spend events with stable operation IDs, union by ID and recompute per-day totals. Until those IDs exist, reject ambiguous same-day conflicts and retain a redacted recovery artifact. Taking the higher counter alone can still discard independent spend.

**Acceptance** — Test independent charges, duplicate retries, day rollover, different providers and malformed files. Replaying the same reconciliation twice must produce the same totals. The existing temporary Git index and non-force push are worth keeping.

### 3. High — Remote upload success can outlive its local checkpoint

**Evidence** — In `tinygenius/long_runner.py:118–133`, the uploader returns before quota accounting and the first save of the video URL. A crash in that interval leaves ambiguous state. The existing lookup before uploading reduces risk. Separately, `core/pipeline/recovery.py:214–222` catches checkpoint errors and warns. A warning is easy to miss after a successful external write.

**Change** — Persist a pending operation keyed by channel, episode, platform and render version before upload. Save the returned platform ID immediately, then handle quota and cleanup. An unresolved pending record should trigger reconciliation before a retry. If identity is ambiguous, stop that episode for review. Keep nonessential cleanup failures separate from publication failures.

**Acceptance** — Use a fake uploader. Inject failure after upload, during quota recording and during the first save. Restart with the same state and verify one upload, one charge and no premature deletion of staged art.

### 4. Medium — Workflow success can conceal missing work

**Evidence** — `core/ci/scheduled.py:42–56` warns on any nonzero child exit and returns normally. That includes the late long-video action. `core/ci/dispatch.py` also returns a successful preview for commands without simulators. A successful preview says nothing about whether that operation works live.

**Change** — Keep independent work running, then summarize each operation as completed, skipped, preview-only, deferred or failed. Surface unexpected long-step failures after state persistence. Keep ordinary quota deferrals separate. Collect the failure reason without including credentials or raw API bodies.

**Acceptance** — Simulate a failed long step after a successful Short and verify the summary identifies both. Verify the persistence step still runs. A preview must report zero operations executed.

### 5. Medium — Analytics can lose or misattribute Telugu titles

**Evidence** — `core/analytics/collector.py:38–40, 550–554, 618–620` strips everything outside ASCII letters and digits, then uses one episode per normalized title. Two different Telugu-only titles both normalized to an empty string in a local check. Duplicate English titles can overwrite one another. Platform ID matching remains the preferred path. In the saved YouTube snapshots, 2 of 30 Tiny Genius rows and 4 of 31 Zinker rows lack episode IDs. The snapshots alone do not establish why.

**Change** — Retain platform IDs as the authoritative join. Normalize fallback text with Unicode NFC, case folding and preservation of combining marks. Keep all candidates per key. Accept only a unique match and label ambiguous rows for review. Show match coverage and metric availability beside rankings.

**Acceptance** — Test Telugu vowel signs, mixed Telugu and English, duplicate titles, emoji, renamed uploads and conflicting IDs. A known video ID must win over the title.

## Performance and maintainability

- **Measure the whole render.** On the earlier combined synthetic Zinker fixture, peak Python RSS fell from 244,764 to 218,260 KiB, while elapsed time rose from 16.5 to 20.0 seconds. Decoded audio and video hashes matched. Keep the bounded caches for memory control. Benchmark at least five paired runs with fixed inputs, including FFmpeg memory, CPU time and median wall time, before claiming higher throughput.
- **Separate orchestration from side effects.** The runner modules are easier to navigate, but the mixins still depend on implicit attributes of the host runner. Start with an explicit persistence interface for checkpointing and an upload result type. Avoid a second large directory reorganization.
- **Make CI reproducible.** Cache keys hash the requirements files, while several dependencies use open version ranges. Generate reviewed Python 3.12 constraints for Linux and include them in the cache key. Test a clean install and a cache restore. Add a base-only import test so a new media import cannot silently break analytics.
- **Keep the safeguards already present.** The dashboard checks Host, Origin and a dashboard token. Older notes describing unrestricted access are stale. Add regression tests for rejected origins and missing tokens. Keep the channel-specific workflow secret mappings and the isolated local Git retry fixture.

## Suggested pull requests

1. Fix poster selection and workflow result reporting. Both changes can be tested without external access.
2. Add conflict fixtures and upload interruption tests, then implement ledger and checkpoint recovery. Require passing replay tests before a live rollout.
3. Improve analytics matching and display coverage in Studio. Compare old and new classifications on a copy of the snapshots before changing content recommendations.
4. Pin the CI dependency resolution and publish repeatable render benchmarks. Track regressions separately for Shorts and long videos.

## Verification record

All 25 offline tests passed during this review. Actionlint and YAML lint also passed. The counter conflict and Telugu normalization examples above were checked separately. The poster selection finding comes from code inspection. No GitHub-hosted job was triggered.
