# Shared AI quotas

Both channel workflows select the same Git-backed ledger. Each request reserves its maximum estimated cost before contacting a provider. Each text or speech response with complete usage data replaces the reservation with reported usage. A missing response keeps the reservation. Failed calls count toward request limits. An unavailable ledger blocks the request.

## Shorts first

The scheduler waits for four Tiny Genius and three Zinker primary slots to be generated, scheduled or uploaded for the current IST date before starting a live long step or preparation. Duplicate slots do not count. Distinct same-day YouTube receipts can satisfy the target during backlog recovery. A deferred Short can therefore delay both channels' long preparation for that day. Explicit publishing of an already rendered long video remains available. Long AI requests also check readiness at the provider boundary.

| Resource | Default policy |
|---|---|
| Groq GPT-OSS 120B | Shared rolling 24 hours, 200,000 tokens and 100 requests. Rolling minute, 8,000 tokens and 10 requests. |
| Groq allocations | Protect 65,000 tokens and 32 requests per channel for Shorts. Long videos can use up to 35,000 tokens combined. Analytics and other work can use up to 10,000. Keep 25,000 tokens available to Shorts for retries. |
| Gemini | Pool keys across channels by model. Reset daily at Pacific midnight. Default per model is 20 requests per day, 5 per minute, 200,000 tokens per day and 10,000 per minute. Speech defaults to 10 requests per day and 3 per minute. Protect 40% of each daily cap per channel for Shorts. |
| Cloudflare Workers AI | Pool by hashed account ID. Reserve at least 200 neurons per image attempt, including retries and references. Stop at 10,000 per account per UTC day. The channel-specific ledgers still apply as additional limits. |

The first Git-backed reservation imports the current UTC day's previously committed Cloudflare estimates. Old ledgers lack account IDs, so each account conservatively reserves the combined opening balance until midnight UTC. No historical Groq or Gemini token measurements are available. External usage and other applications are outside the ledger.

## Reading the report

Open a channel run's GitHub Actions summary for remaining allowances, provider and workload totals, estimated calls and deferral reasons. Token totals include estimated requests. Input and output columns cover reconciled usage, including thinking tokens when included in the provider total. Cloudflare units are estimated neurons. Remaining allowances exclude priority checks and minute limits, so a request can still be deferred.

The first live job creates the separate `ai-quota-state` branch with `usage.json`. It needs contents write access. This branch receives frequent accounting commits. Each update is a fast-forward from the snapshot it read. A concurrent writer must retry against the latest snapshot. The current file retains active windows. Branch history retains prior snapshots. The ledger stores counts, timestamps, model and workload identifiers, and hashed account IDs. It contains no prompts, API keys or generated media. Do not merge it into main.

Local runs share an ignored SQLite file per checkout. To include local live calls in the GitHub allowance, select the same store before launching either channel from a checkout with Git push access. The following PowerShell example only reads the remote report.

```powershell
$env:AI_QUOTA_STORE = "github"
python -m core.shared.ai_quota
```

## Matching provider limits

Use free-tier projects and verify [Groq organization limits](https://console.groq.com/settings/limits), [Gemini project limits](https://aistudio.google.com/rate-limit) and [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/). Local ceilings cannot switch a paid project to free billing. Gemini defaults are operating limits, not verified account entitlements. Use GitHub repository variables or local environment variables for lower limits. Zero disables the corresponding capacity.

- `AI_GROQ_LIMITS` accepts a JSON object such as `{"tpd":160000,"rpd":90,"tpm":7000,"rpm":8}`. Overrides cannot exceed the built-in caps.
- `AI_GEMINI_LIMITS` accepts per-model objects such as `{"*":{"rpd":12,"rpm":3},"gemini-3.8-flash-tts":{"rpd":6,"rpm":2}}`. An exact model entry replaces the wildcard. Omitted fields use built-in defaults.

Gemini image generation and grounded search are blocked to avoid separate billing. Existing Cloudflare, stock footage, RSS, DuckDuckGo and Edge speech fallbacks remain available subject to channel rules. Unknown Groq and Cloudflare models are blocked pending explicit cost rules.
