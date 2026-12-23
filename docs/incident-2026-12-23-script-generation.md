# Dec 23 late script-creation failures: diagnosis and follow-up

**Investigation only — no executable code, workflow, configuration or runtime state changes.** Companion to [PR #5, publishing incident overview](https://github.com/manitejagaddam/tiny-genius-shorts/pull/5). This report addresses the new failures visible after the noon follow-up, rather than repeating the earlier missing-trigger diagnosis.

Baseline: main `f2d5651c89bb5a4df014cb71cf056fbd5f3421aa`. Evidence checked 23 Dec 2026 around 12:25 IST.

## 1. Confirmed incident chronology

Both channels schedule `create_scripts` at 00:15 UTC (05:45 IST), see [Tiny workflow](../.github/workflows/tiny_genius_pipeline.yml) and [Zinker workflow](../.github/workflows/zinker_pipeline.yml).

| Channel | Scheduled IST | Run created IST | Delay | Completed | Outcome |
|---|---|---|---|---|---|
| Tiny Genius | 05:45 | 11:22:33 | 5h 37m 33s | 11:23:47 approx. | Failed |
| Zinker | 05:45 | 11:36:35 | 5h 51m 35s | 11:39:33 | Failed |

- [Tiny Genius run 51260246752](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51260246752), [job 158340375736](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51260246752/job/158340375736).
- [Zinker run 51262477868](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51262477868), [job 158347621387](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51262477868/job/158347621387).

Both runs had event=schedule, action=create_scripts, slot=all, auto_prepare_script_batch=false, main at the baseline SHA. At the check, the only other UTC-Dec-23 run was quality CI for PR #5; it passed. No morning short publishing-trigger runs were visible. This is two separate failure domains: scheduler delay and script creation failure after trigger.

## 2. Stage-level evidence

| Step | Tiny Genius | Zinker |
|---|---|---|
| Checkout, setup Python 3.12 | Success | Success |
| Verify private runtime snapshot | Verified 20 files | Verified 17 files |
| Select execution mode and check due episodes | Success | Success |
| Install Python dependencies | Success | Success |
| Prepare rendering tools | Skipped (expected for script-only action) | Skipped (expected) |
| Reconstruct isolated credentials | Success (not proof external providers accepted credentials) | Success |
| Execute channel pipeline action | **Failed, exit code 1** | **Failed, exit code 1** |
| Checkpoint Shorts / save private runtime | Success | Success |
| Archive images / verify platform receipts | Skipped | Skipped |

The execution command was `python -m core.ci.private_run core.ci.dispatch`. Tiny dispatch ran from 11:23:08 to 11:23:30 (~22 s); Zinker from 11:37:03 to 11:39:21 (~138 s). Both printed a private-diagnostics save confirmation just before returning exit 1. No video render or uploader was reached by these script-generation jobs. These logs do not establish an image, FFmpeg, Cloudinary, YouTube API or artifact quota failure.

## 3. Code-path diagnosis

[dispatch.py](../core/ci/dispatch.py) maps `create_scripts` to `python -m core.topics --channel <channel> --live`; it invokes the child with `subprocess.run(..., check=True)` and re-raises exceptions. [topics.py:685–712](../core/topics.py#L685-L712) loads the channel runner and episode state, syncs edits, calls `prepare`, and exits non-zero if any required slot is unfilled. Exceptions from runner construction, state loading/syncing, preparation outside the per-slot try block, save, or close can also cause non-zero exit.

Within [topics.py:516–683](../core/topics.py#L516-L683), the per-slot process:

1. Selects each configured slot and matches the actual current IST date; duplicate same-date/slot episode rows append a failure without a slot-specific warning.
2. Preserves existing prepared/locked/published/recoverable episodes rather than overwriting them.
3. Resolves series/library content or researches candidates via Wikipedia or ScienceDaily. Requests have 12 s timeouts and raise on failed HTTP responses. Empty filtered candidates yield `No usable source`.
4. Uses the configured LLM client; writer accepts structured JSON, with at most two attempts and 120 s per generation call.
5. Validates title, narration, visual prompts, scenes, language/captions, devotional verse ordering where applicable, brand safety and originality. Rejects invalid or duplicate output rather than publishing it.
6. Saves every successful episode; records a safe warning for failed slots and continues. A non-empty failure list causes the whole script-preparation job to fail even if other slots succeeded.

**Verified:** non-zero exit originates during the shared script-generation dispatch; exact failing statement/slot is not visible in the Actions log. **Not verified:** that all seven scripts failed, quota exhaustion, invalid model output, particular provider outage, duplicate episode, or actual episode publication status. A script-generation run being red does not mean no scripts were saved; checkpoint/save steps succeeded and successful slots may have survived.

## 4. Why the exact error is missing and how to retrieve it safely

[private_run.py:13–93](../core/ci/private_run.py#L13-L93) intentionally suppresses raw stdout/stderr, collects at most 45 sanitized structural events (traceback file/line/function, exception classes, known reason strings, safe slot warnings), then stores `{"exit": ..., "events": [...]}` in the channel's private Supabase bucket. This is a correct confidentiality goal, but currently the Actions log provides no operational reason beyond the generic exit status.

Both jobs confirm these exact diagnostic objects were saved:

| Channel project | Bucket | Object path |
|---|---|---|
| Tiny Genius | pipeline-private | diagnostics/51260246752/1/core.ci.dispatch.json |
| Zinker | pipeline-private | diagnostics/51262477868/1/core.ci.dispatch.json |

[cloud_state.py:106–128](../core/ci/cloud_state.py#L106-L128) uses authenticated storage reads and verifies bytes after write; [connection()](../core/ci/cloud_state.py#L145-L154) selects the channel's state credentials. Use the already authorized channel project, not the shared quota database or an arbitrary public bucket. Dashboard: Storage → pipeline-private → diagnostics → run ID → 1 → core.ci.dispatch.json. Download only those two JSONs, review the exit and events fields. Do not fetch unrelated snapshots, create public URLs, reveal credentials, copy raw prompts, alter bucket permissions, or rotate keys.

Alternative read-only recovery on a trusted existing project checkout that already has the correct channel configuration:

```python
import json
from core.ci.cloud_state import connection
targets = {"tiny_genius": "51260246752", "zinker": "51262477868"}
for channel, run in targets.items():
    record = json.loads(connection(channel).object(
        f"diagnostics/{run}/1/core.ci.dispatch.json"
    ))
    print(channel, record.get("exit"))
    # Review the bounded, already-sanitized events locally.
    print(json.dumps(record.get("events", []), indent=2))
```

Run this only in a correctly authenticated project environment, never paste secrets into chat or CI. Do not enable new workflow just to read the diagnostics without review. Exact objects were not fetched in this investigation: no Supabase connector or authorized CLI credentials were present in the available cloud workspace; the cloud browser required sign-in, and the user's laptop was offline. Therefore the precise underlying exception is **pending evidence**. No live provider probes, rendering, uploads, retries, or writes to production storage were performed.

## 5. Root-cause decision tree once records are available

| Diagnostic signal | Interpretation | Targeted next action |
|---|---|---|
| Slot + HTTPError / Timeout / ConnectionError | Network/source or provider call failed; traceback determines which | Identify exact stage/source, use bounded fallback/backoff, keep error distinct from no usable source |
| quota deferred | Shared accounting says task was gated | Inspect read-only quota/time window/counters; defer safely until allocation available, no billing changes |
| Writer returned no JSON | Model returned unusable/empty structured response | Verify configured provider/model, schema/response handling, preserve strict bounded repair |
| Incomplete story / caption or Telugu missing / missing English mix / dialogue / repetition / speaker / validation | Generated story rejected by editorial/structural rules | Improve prompt-schema alignment or deterministic normalization for that precise validator, not blanket removal of quality gates |
| No usable source | Research yielded no accepted unique safe source | Verify dedup/filters, approved sources and previous evergreen content fallback |
| Duplicate title | Collision with existing history | Select another vetted topic within bounded candidate budget |
| KeyError / TypeError or file+line frames | Malformed response, unexpected state or code defect | Reproduce offline with minimal sanitized fixture and fix actual exception |
| unfilled slots without per-slot reason | Duplicate row or diagnostics loss is possible | Inspect slot counts, existing safe state, add explicit reason codes |
| Only CalledProcessError / trace frames | Wrapper observed child failure but original signal not retained | Recover prior safe event or improve diagnostic schema before attributing cause |

Do not use row status='pending' alone as permission to replace content. Keep locking, receipts and unpublished artifact preservation.

## 6. Proposed future implementation (not included here)

**P0 — Restore visibility without leaking secrets.** Emit a small allowlisted job summary for every requested slot: intended logical date, channel, slot, stage, disposition (prepared/already-ready/protected/deferred/rejected/error), bounded reason enum, safe exception type and diagnostics object reference. Never echo raw exceptions, prompts, file contents, provider payloads, tokens or signed URLs. Preserve private structural record. Carry explicit attempted/succeeded/failed counts and make zero-work, partial progress and total failure distinguishable. The current generic 'unfilled slots' event loses names and duplicate rows produce no slot diagnostic; fix that gap with controlled enums. If diagnostic writes fail, still log the stage and safe reason.

**P0 — Correct scheduling contract.** Link script preparation and publication to the intended logical date, rather than silently using wall-clock date after delay or midnight. Stagger preparation and publish schedules and provide an independently observed deadline/receipt watchdog (see PR #5). Avoid unbounded reruns or duplicate uploads. A delayed script job should not consume the next day's quota or overwrite the next day's slots.

**P1 — Handle partial generation correctly.** Preserve successful scripts and receipts; failed slots get bounded reattempt or approved fallback only. Do not reset previously prepared scripts. Separate script availability from media availability and per-platform receipt state. Avoid spending resources on rendering where no validated script exists. Surface why a job or slot is skipped.

**P1 — Fix only the diagnosed cause.** Read the two diagnostic records first, then change the failing dependency, state check, research fallback or validation path as indicated. No blanket weakening of content checks, hard-coded provider changes, quota increases, or blind reruns.

## 7. Acceptance tests before implementation is released

All can initially use mock providers, synthetic state and a local fake clock — no actual publishing or cloud writes:

- A successful slot alongside a failed slot survives save, and the report counts both.
- Invalid JSON and missing required fields trigger bounded repair and an explicit terminal reason; rejected content never enters publishing.
- HTTP timeout, HTTP rejection, empty unique-source list and quota deferral produce distinguishable reason codes with no credentials or payload leakage.
- Duplicate date/slot rows produce explicit invariant diagnostic; do not select or overwrite one arbitrarily.
- Existing prepared, creator-locked, published and private-recovery episodes remain untouched.
- Both channels' normal slots and late/midnight schedules use immutable date/slot identity; late retry cannot target the wrong day.
- Redact fake API keys, URLs, prompts, raw error bodies and trace source lines from visible logs; safe diagnostics remain useful even if cloud diagnostics fail to save.
- Distinguish green/no-op from both platform receipts verified for the exact episode; no duplicate publication on repeated runs.
- Read-only dry-run and offline tests do not spend provider quota, upload, or write to production.

## 8. Recommended next step

First read the two private diagnosis objects and record only safe reason enums, implicated code locations and slot identifiers. Use those facts to choose the smallest repair and open a separate implementation PR for review. This report is documentation only; no functional changes or manual workflow dispatch are included.
