# Incident analysis: Tiny Genius long-video source gate, 25–26 December 2026

**Status:** Investigation only; no executable changes. **Channel:** Tiny Genius long-form (not Shorts). **Priority:** P1 — repeated long-script deferral blocks further production. **Evidence baseline:** [`1fae103880b3da23ebc84c0c924d1544058b2c3c`](https://github.com/manitejagaddam/tiny-genius-shorts/commit/1fae103880b3da23ebc84c0c924d1544058b2c3c), inspected 26 Dec 2026. All times are IST unless otherwise noted.

## 1. Executive diagnosis

The long-video generation path has moved past the December 24 JSON-contract defect to a different, earlier failure. Two subsequent attempts reached the research evidence gate and stopped with the exact diagnostic:

> Not enough independent sources for deep dive

The immediate failure is **fewer than two acceptable, distinct normalized source hosts**. It occurs before the fact-verification model is called, before a new long episode is initialized/saved, and before its artwork, narration, video render, and upload. The root cause of the insufficient source pool is not yet established: a genuinely poorly sourced topic, empty/failed search, incomplete snippets, filtering, or same-host duplication can all lead to this result.

A green prebuild is not proof a long script was generated. The morning workflow tolerates failure of optional long preparation after its normal Shorts-script action succeeds. The safeguard is doing its job: do not lower evidence requirements simply to make the workflow turn green.

## 2. Run evidence and impact

| Run / job | Time of diagnostic | Observed result |
|---|---|---|
| [Dec 24 Tiny Genius long step](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51628413098), job 159581400582 | Dec 24, regular 22:20 cycle | `Deep dive generation deferred: missing JSON (verify_facts)`; previous incident. |
| [Dec 25 delayed Tiny Genius long step](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51851979136/job/160306736869), job 160306736869 | Dec 26 03:11:43 (Dec 25 21:41:43 UTC) | Failed Execute channel pipeline action: `module=core.ci.dispatch exit=1 slot=none reason=Not enough independent sources for deep dive`. Setup, dependency and rendering-tool preparation succeeded; runtime save and private Cloudinary verification succeeded. No long-success checkpoint. |
| [Dec 26 morning prebuild](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51906820686/job/160482707800), job 160482707800 | Dec 26 11:35:58 (06:05:58 UTC) | Main channel-script action succeeded; optional long-script module logged `module=core.ci.long_script exit=1 slot=none reason=Not enough independent sources for deep dive`; explicit warning says long script deferred and regular long cycle will retry. Job conclusion success. Rendering tools and delivery verification were skipped. |
| [Parallel Zinker long action](https://github.com/manitejagaddam/tiny-genius-shorts/actions/runs/51851858649) | Dec 26 early morning | Successful job, not proof of public publication or of Tiny Genius research health. |

Confirmed: neither of the failing Tiny Genius attempts produced a new long script through this gate. The ordinary Shorts preparation in the second run succeeded. Neither the source failure nor the green result establishes YouTube/Instagram upload status, actual billing/quota consumption, or the health of other channels. Late trigger timing is a separate scheduling issue; do not conflate it with the source error.

### Relationship to the preceding JSON incident

The Dec 24 failure was at `verify_facts` model response parsing. The later [JSON-contract patch `a3ccf3f`](https://github.com/manitejagaddam/tiny-genius-shorts/commit/a3ccf3fecf50a28daa1c1922ecca6d38387fdbcd) and the inspected baseline now request an explicit `{"facts": [...]}` object, accept dict/list responses at that stage and retry invalid evidence. The Dec 26 failures precede that model call, so they **neither reproduce the prior JSON error nor validate its fix in a successful live run**. Track the two states separately. Previous incident report PRs [#5](https://github.com/manitejagaddam/tiny-genius-shorts/pull/5), [#6](https://github.com/manitejagaddam/tiny-genius-shorts/pull/6) and GitGuardian PR [#8](https://github.com/manitejagaddam/tiny-genius-shorts/pull/8) concern other failure domains.

## 3. Code path and exact gate

References below are pinned to the inspected commit, not moving main.

1. [`core/ci/long_script.py:4–8`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/core/ci/long_script.py#L4-L8) calls `prepare_long_script`; [`core/ci/dispatch.py:161–177`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/core/ci/dispatch.py#L161-L177) uses Tiny Genius `run_long_step(..., mode="script")`. The ordinary long step shares that runner.
2. [`tinygenius/long_runner.py:136–187`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/tinygenius/long_runner.py#L136-L187) reads private long-episode state, determines the next job, calculates available budget, and for a new episode calls `generate_long_episode` at L165. Initialization, appending to state, and saving occur only after generation succeeds. This makes failure safe, but a retry may have to generate the outline again.
3. [`core/topics.py:319–325`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/core/topics.py#L319-L325) obtains candidate topics and picks the first available; a unique headline/topic is not proof that it has independent evidence.
4. [`tinygenius/long_episode.py:455–502`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/tinygenius/long_episode.py#L455-L502) selects the topic reference and category, requests an outline with three English research queries, validates title/chapters/queries and calls `verify_facts`. Outline validation accepts a non-empty query list rather than requiring exactly three distinct, meaningful queries. The outline loop handles malformed/duplicate outlines, not a later source shortage.
5. [`tinygenius/long_episode.py:218–265`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/tinygenius/long_episode.py#L218-L265) normalizes hosts, optionally accepts one HTTPS topic reference with a safe angle of at least 35 characters, then searches up to the first three nonempty query strings (`ddg_text`, six results per query, SafeSearch on, no date limit). Each accepted row must have a host, HTTPS URL, nonempty body, safe title/body and a host not previously accepted. At L264–265, `len(sources) < 2` raises the observed exception. Maximum nominal pool is one initial reference plus 18 returned rows, but many may be rejected.
6. Only after this gate does [`tinygenius/long_episode.py:266–338`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/tinygenius/long_episode.py#L266-L338) select up to six sources, ask the model for structured facts and check exact source-indexed quotes, minimum lengths, uniqueness and source diversity. A model cannot rescue a zero/one-source pool. Host diversity is a proxy rather than a guarantee of independent publishers; syndicated duplicates and subdomains need explicit provenance checks in any later improvement.

## 4. Likely causes to distinguish (not findings of live provider failure)

| Hypothesis | Evidence / mechanism | Diagnostic needed |
|---|---|---|
| Search backend empty or unavailable | [`core/shared/web_search.py:34–119`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/core/shared/web_search.py#L34-L119): library import/network/response errors and non-OK HTML responses may return an empty list; HTML parser may find no matching anchors. The wrapper returns first nonempty backend result or []. No error class/count is returned to caller. | Backend used, elapsed time, response class (success/empty/timeout/HTTP/parse), normalized result count; no headers or bodies. |
| Topic too narrow / ineffective outline queries | First candidate topic is selected; up to three queries, but not necessarily three distinct ones. An obscure subject or near-duplicate search terms could yield only one publisher. | Selected public topic title/identifier, category, query count, duplicate count; compare representative permitted sources. |
| Nonempty search response unusable | First nonempty backend result prevents trying HTML fallback even if all rows later fail the evidence filters. Missing snippet body or non-HTTPS links can discard otherwise relevant hits. | Per-query raw rows and filter outcomes: missing host, non-HTTPS, empty body, safety exclusion, accepted. |
| Source duplication | Normalized host deduplication collapses repeated same-site results; source selection may contain multiple links to the same publisher. | Count normalized hosts before/after filtering; inspect publisher identities rather than counting URLs. |
| Reference not admissible | The initial topic reference only counts if its angle is sufficiently long and passes URL/educational-safety checks. | Boolean reference eligibility and a safe exclusion code; do not log full article text. |

No search-provider outage, quota exhaustion, missing secret, bad API credential, storage failure or exact selected topic is confirmed. Both observed errors are consistent with any combination above. Do not immediately rotate credentials, buy quota, or rerun the full pipeline on this evidence.

## 5. Read-only evidence recovery (first action)

Both job logs confirm that the private diagnostics were written:

- `diagnostics/51851979136/1/core.ci.dispatch.json`
- `diagnostics/51906820686/1/core.ci.long_script.json`

Use the Tiny Genius private Supabase storage connection, not Zinker's. [`core/ci/private_run.py:373–410`](https://github.com/manitejagaddam/tiny-genius-shorts/blob/1fae103880b3da23ebc84c0c924d1544058b2c3c/core/ci/private_run.py#L373-L410) collects up to 45 recognized diagnostic events and writes `{exit, events}` to that relative key. The write is confirmed, but contents have not been read in this investigation; they may not include per-query counts given the current search wrapper. Do not assume the private files contain the selected topic or a full provider exception.

Owner-authorized read-only procedure:

1. In the signed-in Tiny Genius Supabase project, locate the exact diagnostic objects in the existing private storage namespace. Read only the two relevant events files; do not change policy or expose storage publicly.
2. Record stage, error class, target logical date, category, topic identifier (if available), safe query/result counts and normalized source hosts, with sensitive details omitted. If the evidence is absent, mark it unknown.
3. Compare with the existing long-episode checkpoint via read-only access. Confirm whether the next episode already existed, or no new episode was persisted; avoid using stale tracked JSON as current runtime truth.
4. If a candidate is known, manually verify that at least two credible genuinely independent educational/official publishers actually support the chosen angle. Do not treat search snippets alone as verified facts. A targeted search-only diagnostic on a controlled fixture is preferable to spending rendering or upload quota.
5. Record absence of required telemetry as an observability finding, not evidence of provider failure. Use the decision table above before choosing a patch.

## 6. Prioritized remediation plan (proposed only)

### P0 — Preserve guardrails and explicit outcomes
- Keep two genuinely independent credible sources, at least four verified distinct quotes, safety filters, quota limits and no duplication. Fewer than two qualifying sources must remain a safe defer; fabricated evidence/weakening filters is not a solution.
- Separate `long_script_ready`, `long_source_insufficient`, `long_search_unavailable`, `long_fact_json_invalid`, and `long_evidence_invalid` outcomes. A successful Shorts prep plus deferred long script is **partial** progress; make the distinction visible in the safe action summary.
- Do not permit long-priority or bonus checks to interpret a deferred script as completed long production; respect existing long, bonus and daily budget guards.

### P1 — Instrument and make retrieval quality-aware
- Add bounded, structured search diagnostics at the search-client and evidence acceptance layers. Store allowlisted numeric counters, backend/result class, a redacted correlation ID, stage, logical date and attempt. Keep source contents/private state in the private store; never print credentials, raw response headers, signed URLs, original prompts or arbitrary provider exception text.
- Validate that outline has several distinct useful, safe English queries; canonicalize whitespace and avoid repeats. Validate the selected topic against several credible education/official-source candidates. For devotional subjects, preserve attribution to tradition and references to source texts rather than unsupported factual assertions.
- Keep the current primary/fallback architecture, but distinguish a backend with usable evidence from one returning nonempty invalid rows. Where supported and authorized, use bounded fallback queries or a second approved retrieval path with provenance; continue to enforce SafeSearch and source checks. Prefer authoritative primary educational/scientific/cultural sources. If two credible independent sources cannot be established, stop.
- Add safe metrics for accept/reject totals by reason, normalized host count and deduplication/publisher diversity. Report only safe summaries. Explicitly distinguish actual timeout/HTTP failure from zero search results; back off and cap retries.

### P2 — Retry with a different evidenced topic, not brute force
- Prequalify a small candidate pool for source sufficiency before committing to outline and expensive model/render steps. If a topic lacks evidence after bounded search refinement, defer that candidate for a later date or pick the next valid, unique topic **only** within the existing category, safety and quota constraints.
- Preserve a sanitized deferred-topic/checkpoint record with a logical target date, reason and bounded attempt count; ensure the next retry does not repeatedly select the same failed topic on every scheduled invocation. Prefer one follow-up search attempt per cycle and an explicit cooldown, not unbounded loops or concurrent duplicate jobs.
- Reuse a successfully verified evidence pack while still valid; never reuse stale claims blindly or overwrite published/locked content. Respect existing runner idempotency and channel credential isolation.
- Increment budget consumption and use existing limiter checks as applicable; no automatic increase in model, image, storage or upload limits. No rerunning the full publishing workflow without a separate review.

### P3 — Validate the old JSON fix independently
- Once the retrieval stage supplies enough evidence, exercise a representative fact-validation fixture and one explicitly authorized non-publishing script test. Require a valid evidence sheet and saved script checkpoint; a green job that skips the stage is not acceptance.
- Compare verified source evidence, fact validation, script save and downstream long-state progression as distinct checkpoints. A full publishing test is a separate owner decision.

## 7. Proposed regression / acceptance test matrix

All tests below are recommendations, not tests executed or code changed by this PR. Prefer mocked search/model responses with no network or secret access; record fixture counts.

| Test | Setup | Expected |
|---|---|---|
| A | Empty search results, no eligible reference | Safe source-insufficient defer; model not called; no new long/media/upload state. |
| B | One credible host via six HTTPS results, including www/m variants | Host deduplication; only one qualifying source; defer. |
| C | Primary backend timeout vs successful empty search | Distinct safe outcome codes and counters; bounded fallback/backoff. |
| D | Primary returns only missing-body/non-HTTPS/unsafe rows, fallback has two credible hosts | Quality-aware fallback; rejects remain rejected; no false acceptance. |
| E | Two qualifying independent hosts with ≥4 valid distinct quoted facts | Evidence gate passes; correct structured contract; script checkpoint succeeds once. |
| F | Two hosts but duplicated syndicated content or unsupported quote | Independently validate provenance/quote; reject insufficient independent evidence. |
| G | Valid source pool; malformed JSON twice or quotes mismatch | Existing bounded fact model retry then explicit fact-JSON/evidence defer; no fabricated facts. |
| H | Repeated source shortage for same candidate across cycles | Bounded rotation/cooldown; no duplicate episode, no forced scenes, no unlimited calls. |
| I | Main Shorts script succeeds while long-script optional step defers | Overall safe continuation; explicit partial result; long checkpoint not established. |
| J | Resume existing ready/published long episode | No duplicate generation, new asset upload or mutation of already delivered content. |
| K | Provider error includes token, signed URL or raw sensitive payload | Diagnostic sanitization; no secrets or private payload in GitHub/PR logs. |
| L | Delayed run crosses IST midnight | Target date/slot remains explicit; no reuse of stale logical day; priority/quota gates upheld. |

Acceptance requires offline tests A–L to pass after implementation, followed by separately approved read-only/script-only validation for a previously failing or similarly sourced topic. Verify the actual successful `verify_facts` stage, evidence count and script checkpoint. Require explicit confirmation before any production publishing run. Denote unavailable evidence as unknown.

## 8. Review checklist and scope

- [ ] Locate the exact two private diagnostics; confirm current runtime checkpoint and actual selected topic if recorded.
- [ ] Decide whether the shortage is backend availability, query quality, filtering, duplicate sources or a combination.
- [ ] Approve instrumentation and bounded quality-aware fallback as a separate implementation PR.
- [ ] Approve test plan without weakening source, safety, quota, deduplication or long-priority safeguards.
- [ ] Validate the JSON change after a real evidence gate pass; confirm script readiness separately from workflow success.

This PR is deliberately **documentation only**. No Python, tests, YAML, runtime records, credentials, provider settings, Cloudinary objects, Supabase policy, quotas or channel uploads were changed; no workflow was manually dispatched or re-run. It is not a production fix and should not be represented as one.
