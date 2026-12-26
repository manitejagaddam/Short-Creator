# Punctual Cloudflare Worker Scheduler

Replaces best-effort GitHub Actions `schedule:` lag (4–6 hours late) with exact-minute
`workflow_dispatch` triggers carrying an immutable IST `target_date`.

## Free-tier setup (2 minutes, zero secrets in git)

1. Create a fine-grained GitHub Personal Access Token scoped **only** to `tiny-genius-shorts` with permission **Actions: Read and write**.
2. Deploy from this directory using your Cloudflare account:
   ```powershell
   cd core/ci/scheduler_worker
   npx wrangler secret put GH_DISPATCH_TOKEN
   npx wrangler deploy
   ```
3. Verify the trigger and a scheduled dispatch on main. Keep GitHub cron disabled.
   A failed Worker or expired token requires manual workflow dispatch with the original IST date.

The Worker checks GitHub run names and step outcomes. Keep these in sync with
the channel workflows. The second script check runs two hours later and the
Short retries one hour later. A successful verification skips the retry.
If GitHub status lookup fails, essential jobs still dispatch with runner-side
receipt checks. The last watchdog runs every day at 21:43 IST.

Supabase stores per-attempt elapsed minute estimates under compute-v1 per channel.
The 23:00 bonus requires regular delivery, a saved long checkpoint, no bonus
allocation and under 750 estimated channel minutes this UTC month. This is
a conservative optional-work cutoff, not an account billing meter. It excludes
other repositories, CI, jobs failing before restore and runner startup time.
After updating worker.js run node --test tests/scheduler_worker.mjs and redeploy.
