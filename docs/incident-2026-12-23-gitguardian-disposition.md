# Incident Disposition: 2026-12-23 GitGuardian Bearer-Token Alert (`c572f83`)

## Summary
- **Commit:** `c572f83017c5577914665781c90a6980c621993d` (`2026-12-23 14:23:13 +0530`) — `fix(pipeline): isolate API keys, harden scheduling/retries, add watchdog, and clean up dead code`
- **Related PR:** PR #8 (`[Investigation only] GitGuardian bearer-token alert triage and remediation plan`) — already **CLOSED** (`2026-12-25T06:03:52Z`).
- **Finding:** **Zero real credentials were committed.** All flagged bearer-token literals are synthetic offline unit-test fixtures; all other `Bearer` strings introduced by `c572f83` are runtime variable references, prefix checks, or redaction regexes.
- **Disposition:** Safe to dismiss in the GitGuardian dashboard UI as **"Ignore — Test Credential"**. No key rotation or git history rewrite is required for these fixtures.

## Verified Provenance in `c572f83`

### Synthetic Test Fixtures (Mocked Offline Tests)
| File | Line(s) | Literal | Purpose |
|---|---|---|---|
| `tests/test_ai_quota.py` | 357, 365 | `"Bearer tg-groq-key"` | Synthetic Tiny Genius header fixture in `test_separate_groq_and_gemini_keys_do_not_share_pools` (mocked `requests.post`; asserted absent from persisted rows at line 380). |
| `tests/test_ai_quota.py` | 374 | `"Bearer zk-groq-key"` | Synthetic Zinker header fixture in the same mocked pool-isolation test (asserted absent from persisted rows at line 381). |
| `tests/test_ci.py` | 343 | `"Bearer sk-proj-abc123def456ghi789"` | Synthetic secret-shaped input in `test_private_run_preserves_review_codes_redacts_secrets_and_writes_summary` verifying `private_run.diagnostic()` collapses it to `"validation"`. |

*(Related non-bearer synthetic fixtures in `tests/test_ai_quota.py` lines 388–391: `"tg-gem-key"` and `"zk-gem-key"` passed as `account=` strings to `gemini_ticket`.)*

### Non-Credential `Bearer` References in `c572f83`
| File | Pattern | Notes |
|---|---|---|
| `.github/workflows/daily_watchdog.yml` | `f"Bearer {key}"` | Runtime env variable header construction (no literal token). |
| `core/ci/scheduler_worker/worker.js` | `` `Bearer ${env.GH_DISPATCH_TOKEN}` `` | Cloudflare Worker secret binding reference (no literal token). |
| `core/ci/private_run.py` | `bearer\s+\S+\|sk-[A-Za-z0-9_-]+` | Secret-redaction regex pattern. |
| `core/shared/ai_quota.py` | `auth.lower().startswith("bearer ")` | Authorization header prefix check. |

## Operator Action (Dashboard UI)
1. In GitGuardian, open the alert(s) referencing commit `c572f83017c5577914665781c90a6980c621993d` (`tests/test_ai_quota.py` / `tests/test_ci.py`).
2. Confirm the flagged value matches one of the synthetic test literals above.
3. Mark the alert as **Ignore — Test Credential**.
4. No follow-up PR action is needed; PR #8 is already closed.
