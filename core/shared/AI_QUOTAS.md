# Shared AI quotas

Both channel workflows select the same private Supabase ledger. Each request reserves its maximum estimated cost before contacting a provider. Each text or speech response with complete usage data replaces the reservation with reported usage. A missing response keeps the reservation. Failed calls count toward request limits. An unavailable ledger blocks the request.

## Shorts first

The scheduler waits for four Tiny Genius and three Zinker primary slots to be generated, scheduled or uploaded for the current IST date before starting a live long step or preparation. Duplicate slots do not count. Distinct same-day YouTube receipts can satisfy the target during backlog recovery. Between 00:00 and 05:30 IST, the previous IST evening's Shorts readiness also satisfies this check because it still shares the current Cloudflare UTC day (`shorts_ready()` re-evaluates at each provider call). A deferred Short can therefore delay both channels' long preparation for that day. Explicit publishing of an already rendered long video remains available. Long AI requests also check readiness at the provider boundary.

| Resource | Default policy |
|---|---|
| Groq GPT-OSS 120B | Pool by hashed API key (`groq:<hash>`, falling back to unhashed `groq` when no key is supplied). Shared rolling 24 hours, 200,000 tokens and 100 requests. Rolling minute, 8,000 tokens and 10 requests. |
| Groq allocations | Protect 65,000 tokens and 32 requests per channel for Shorts on shared/legacy pools (dedicated per-channel hashed keys let Shorts use 100% of that key's cap and reserve only that channel's Shorts floor for non-Short work). Long videos (`long` and `long_script` combined) can use up to 45,000 tokens. Analytics and other work can use up to 10,000. Keep 25,000 tokens available to Shorts for retries. |
| Gemini | Use hashed per-key pools by model (`gemini:<model>:<hash>`, or legacy unhashed `gemini:<model>` when no key is supplied). Dedicated per-channel keys do not withhold a cross-channel Shorts floor; shared/unhashed pools protect 40% of each daily cap per channel for Shorts. Reset daily at Pacific midnight. Default per model is 20 requests per day, 5 per minute, 200,000 tokens per day and 10,000 per minute. Speech defaults to 10 requests per day and 3 per minute. |
| Cloudflare Workers AI | Pool by hashed account ID. Reserve at least 200 neurons per image attempt, including retries and references. Stop at 10,000 per account per UTC day. When `ZINKER_MANGA_JOB=1`, leave a 4,000-neuron reserve per UTC day (`used + amount + 4000 <= cap`) so two full ten-scene Shorts remain intact. The channel-specific ledgers still apply as additional limits. |

The existing usage ledger was migrated from the previous accounting branch before enabling cloud reservations.

## Reading the report

Run the read-only quota report below for remaining allowances, provider and workload totals, estimated calls and deferral reasons. Token totals include estimated requests. Input and output columns cover reconciled usage, including thinking tokens when included in the provider total. Cloudflare units are estimated neurons. Remaining allowances exclude priority checks and minute limits, so a request can still be deferred.

The shared-accounting-v1 record in the Tiny Genius Supabase project is authoritative. Each write checks the revision and retries on concurrent updates. Configure QUOTA_SUPABASE_URL and QUOTA_SUPABASE_SECRET_KEY for both jobs. Restore an existing ledger before running a new installation. No workflow needs Git write access.

Local runs share an ignored SQLite file per checkout. To include local live calls in the shared allowance, select the same store before launching either channel from a checkout with private Supabase access. The following PowerShell example only reads the remote report.

```powershell
$env:AI_QUOTA_STORE = "supabase"
python -m core.shared.ai_quota
```

## Matching provider limits

Use free-tier projects and verify [Groq organization limits](https://console.groq.com/settings/limits), [Gemini project limits](https://aistudio.google.com/rate-limit) and [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/). Local ceilings cannot switch a paid project to free billing. Gemini defaults are operating limits, not verified account entitlements. Use GitHub repository variables or local environment variables for lower limits. Zero disables the corresponding capacity.

- `AI_GROQ_LIMITS` accepts a JSON object such as `{"tpd":160000,"rpd":90,"tpm":7000,"rpm":8}`. Overrides cannot exceed the built-in caps.
- `AI_GEMINI_LIMITS` accepts per-model objects such as `{"*":{"rpd":12,"rpm":3},"gemini-3.8-flash-tts":{"rpd":6,"rpm":2}}`. An exact model entry replaces the wildcard. Omitted fields use built-in defaults.

Gemini image generation and grounded search are blocked to avoid separate billing. Existing Cloudflare, stock footage, RSS, DuckDuckGo and Edge speech fallbacks remain available subject to channel rules. Unknown Groq and Cloudflare models are blocked pending explicit cost rules.
