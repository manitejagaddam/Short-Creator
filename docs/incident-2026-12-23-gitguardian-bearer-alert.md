# Security investigation: GitGuardian bearer-token alert (23 December 2026)

**Investigation-only. No application code, tests, workflows, secrets, access policies or runtime state changed.** Do not treat merging this report as remediation of an actual credential leak.

## Executive summary

GitGuardian reported one internal secret incident classified as a **Bearer Token** in the private repository `manitejagaddam/tiny-genius-shorts` on December 23, 2026. The notification names [commit c572f83](https://github.com/manitejagaddam/tiny-genius-shorts/commit/c572f83017c5577914665781c90a6980c621993d), a large pipeline-hardening change.

A read-only inspection identified deliberately secret-looking literals in two test files. One tests secret redaction, while the other uses mocked provider calls to test quota-pool isolation. These are plausible explanations for a generic bearer-token detector alert, **not confirmation that this particular incident is a false positive**. The exact flagged occurrence, token issuer and validity were not available in the email or verified from an authenticated GitGuardian dashboard. The owner should complete that narrow verification before classifying the incident.

## 1. Evidence and time line

| Time | Evidence |
|---|---|
| Dec 23 08:53:13 UTC (14:23:13 IST) | Commit c572f83017c5577914665781c90a6980c621993d, subject: pipeline API-key isolation, scheduling/retry hardening and watchdog. GitGuardian report detection time matches the commit timestamp. |
| Dec 23 08:53:22 UTC (14:23:22 IST) | GitGuardian's email from its notification address reports a single internal secret incident, detector: Bearer Token, repository and commit as above. |
| Dec 24 | Reviewed changed-file metadata, scoped added bearer references and the current corresponding test code. Current main at `35f0ffb5cd03a5b9354cc434242da89869e88903`. No token value printed, copied into this report or tested against an external service. |

The email is an alert of a candidate credential, not an assertion of successful authentication or a breach. Private repository visibility reduces public exposure, but does not eliminate possible access through repository collaborators, clones, CI output, backups or integrations. No public exposure, unauthorized use, credential validity or resolution was verified.

## 2. Code-level investigation (redacted)

All line references below are for the flagged commit, and the relevant test locations were independently found at the same lines on the reviewed main baseline. The links point to repository-controlled source; this report intentionally contains **no literal credential or bearer payload**.

### Candidate A: intentional redaction test

- File: [tests/test_ci.py, line 343](https://github.com/manitejagaddam/tiny-genius-shorts/blob/c572f83017c5577914665781c90a6980c621993d/tests/test_ci.py#L343)
- Test: `test_private_run_preserves_review_codes_redacts_secrets_and_writes_summary`.
- The test deliberately includes secret-like strings, URLs and key/value-shaped payloads to make sure unsafe raw values are collapsed into a safe validation reason rather than leaking into CI visibility. A bearer-shaped literal appears in that fixture list.
- This is a strong contextual candidate for a pattern-based detector. This does **not** establish that GitGuardian selected this line, nor that someone never reused a real token in a test. Verify against the incident's exact occurrence before deciding.

### Candidate B: mocked separate quota pools

- File: [tests/test_ai_quota.py, lines 357, 365, 374](https://github.com/manitejagaddam/tiny-genius-shorts/blob/c572f83017c5577914665781c90a6980c621993d/tests/test_ai_quota.py#L357-L374)
- Test: `test_separate_groq_and_gemini_keys_do_not_share_pools`.
- Added test calls pass different bearer-shaped strings to exercise hashed quota-pool isolation. The provider HTTP post is patched to a mock response, and token accounting is stubbed. The context indicates these calls are intended to be offline tests, not authenticated live requests.
- Same limitation: a mock does not itself prove a literal was never a real credential. Check the exact reported occurrence and fixture provenance.

### Other scoped observations

The inspected commit adds bearer-related references in the watchdog workflow, scheduler worker, private-run sanitizer and shared quota code. Those occurrences use runtime interpolation or schema/pattern logic rather than a literal payload following the Bearer scheme in the reviewed lines. This inspection is not a full repository secret audit and cannot rule out unrelated secrets, alternate encodings, abbreviated patches, binaries, previous commits, private artifacts or other detectors.

The test literals above are still present at the inspected main baseline. Their presence is not evidence of a live credential. The exact GitGuardian occurrence remains the decisive missing evidence.

## 3. Root-cause decision tree

| Dashboard evidence | Classification | Action |
|---|---|---|
| Exact occurrence matches a purpose-built synthetic string, with provenance establishing it was never an issued credential | False positive / dummy test fixture | Record the reasoning and mark only the verified incident with the appropriate GitGuardian ignore reason. No rotation or history rewrite required. |
| Exact occurrence matches a real credential that was or may still be active | Confirmed or suspected credential exposure | Treat as compromised. Identify issuer and scope, stop further leakage, revoke/rotate promptly; validate replacement and review usage. |
| Real credential now invalid or revoked | Historical credential exposure | Verify revocation with issuer and review historical access; document remediation. Do not classify as a string that never was a credential. |
| Flagged location differs from the inspected fixtures, is missing, or validity/provenance is uncertain | Unresolved security incident | Keep open; investigate only the relevant path/line, provider and issuance history. Do not authorize broad ignores or guess the issuer. |

The words “Bearer Token” alone are not sufficient to identify which provider, if any, issued the string. The test paths suggest possible false positives, not a reason to dismiss the incident.

## 4. Required owner verification

1. Sign in directly to GitGuardian, navigate to internal secret incidents and locate the December 23 incident for this repository and commit.
2. Record only non-secret metadata: incident ID, detector, exact file/line, commit, whether GitGuardian has a validity result, status, and whether the occurrence is in a fixture or production path. Do not paste the raw value into chat, an issue, a pull request or logs.
3. Compare that location with the candidate test locations above. Inspect the test's original intent and issuance provenance locally. If there is no way to establish that a string was never an issued credential, keep it open and treat it conservatively.
4. If a real key is involved, use its provider dashboard or authorized secret manager to identify the affected service and verify revocation status. Do not authenticate with a suspected leaked token just to determine whether it works.
5. Record a redacted classification, evidence, decision and owner sign-off. Only mark the case ignored or resolved when the evidence supports that status.

No GitGuardian incident status update, credential verification request, provider API call or access change has been performed.

## 5. Remediation if the credential is real (P0)

- **Contain quickly:** revoke the exposed credential at the issuing provider; where required to minimize outage, issue a least-privilege replacement, update dependent applications using the approved secret store, validate the replacement, and revoke the old credential without unnecessary delay. If misuse is suspected, prioritize immediate revocation over uptime. Never put replacement values into Git.
- **Scope:** identify only the affected credential and dependent jobs/services; avoid rotating all Tiny Genius, Zinker, shared accounting or publishing credentials blindly. A generic bearer-token alert does not establish which service is affected.
- **Review:** assess permissions, time of exposure, access/audit logs, usage or billing anomalies, and reachable resources. Record what is known and unknown, not unsubstantiated compromise claims.
- **Preserve operations:** run offline config and redaction tests; after separately approved deployment, verify the required auth path in a non-publishing read-only check when available. Do not trigger generation, upload, publishing or quota changes simply to validate a security fix.
- **Remove source exposure:** replace any confirmed hard-coded real credential with an approved runtime secret reference, and check affected logs/artifacts for persistent copies. Merely deleting the literal in a new commit does not invalidate the old credential.
- **History:** assess whether history cleanup is warranted only after revocation/rotation and impact review. History rewrite is disruptive and requires a separate explicit plan and approval; do not force-push or delete branches as an initial response.
- **Close:** verify that the old credential cannot be used by checking issuer status, that the replacement is stored securely and that the service works, and then resolve the incident in the security dashboard.

## 6. Proposed hardening if this is a verified false positive (P1)

- Keep the intentional redaction regression tests and mocked quota isolation coverage. These are important safeguards; do not delete tests or weaken the sanitizer to silence an alert.
- Establish a clear convention for synthetic fixtures: deterministic test-only values with documented provenance, no provider-issued credentials, no secrets copied from live environments, and no network access during these tests.
- Document that these tests deliberately exercise secret-shaped input. If targeted handling is necessary, use the security tool's narrow incident classification with justification, not broad file/directory/detector exclusion or scanner disablement.
- Consider a separately reviewed code change only if it improves the test design while preserving its ability to catch leakage. Do not obfuscate real secrets or change code simply to evade detection.
- Review CI secret scanning coverage against relevant Git history, runtime workflows, logs and artifacts under existing authorization. Apply appropriate least-privilege permissions and keep diagnostics redacted.

## 7. Acceptance criteria for any separate fix PR

- [ ] Exact GitGuardian occurrence confirmed with redacted metadata; no raw credential in the PR, logs or report.
- [ ] Synthetic fixture classification supported by provenance, **or** affected real credential revoked/rotated by issuer with replacement safely configured.
- [ ] Redaction tests demonstrate that fake secret-shaped strings do not appear in public CI summaries or private diagnostic records beyond explicitly permitted safe metadata.
- [ ] Mocked quota tests still prove independent pools and do not make live provider calls.
- [ ] No broad scanner exclusions, indiscriminate token rotation, or weakening of secret protections.
- [ ] Approved targeted changes pass existing offline CI and do not trigger rendering, publication or external side effects.
- [ ] Incident disposition and evidence recorded. If real, usage/audit review completed and history cleanup evaluated separately.

## 8. References

- [Flagged commit on GitHub](https://github.com/manitejagaddam/tiny-genius-shorts/commit/c572f83017c5577914665781c90a6980c621993d)
- [Review baseline on GitHub](https://github.com/manitejagaddam/tiny-genius-shorts/commit/35f0ffb5cd03a5b9354cc434242da89869e88903)
- [GitGuardian: detection FAQ and false positives](https://docs.gitguardian.com/secrets-detection/secrets-detection-engine/frequently_asked_questions)
- [GitGuardian: internal incident statuses and ignore reasons](https://docs.gitguardian.com/internal-repositories-monitoring/incidents/overview)
- [GitGuardian: investigate and remediate an incident](https://docs.gitguardian.com/platform/getting-started/first-incident)
- [GitHub: remediation of leaked secrets](https://docs.github.com/en/code-security/tutorials/remediate-leaked-secrets/remediating-a-leaked-secret)
- [GitHub: sensitive data removal and the importance of revocation first](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)

**Current recommendation:** confirm the reported occurrence before changing code or credentials. If the alert is for either known synthetic test fixture, verify the provenance and classify the specific incident. If there is a real token, perform targeted incident response. This PR adds investigation documentation only; it does not claim remediation.
