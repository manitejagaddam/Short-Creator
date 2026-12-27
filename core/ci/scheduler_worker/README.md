# Punctual Cloudflare Worker Scheduler

Replaces best-effort GitHub Actions `schedule:` lag (4–6 hours late) with exact-minute
`workflow_dispatch` triggers carrying an immutable IST `target_date`.

## Free-tier setup (2 minutes, zero secrets in git)

1. Create a fine-grained GitHub Personal Access Token scoped **only** to `Short-Creator` with permission **Actions: Read and write**.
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
Short retries one hour later. A successful receipt check in any matching live
dispatch skips the retry. Only the latest attempt of each run can provide
that receipt. Sunday analytics previews have a separate title. The scheduled
report skips covered channels and reserves 16 minutes per remaining job.
If usage cannot be verified, dispatch stops for that tick. The last watchdog runs every day at 21:43 IST.

Supabase stores per-attempt elapsed minute estimates under compute-v1 per channel.
The 23:00 bonus requires regular delivery, a saved long checkpoint, no bonus
allocation and under 750 estimated channel minutes this UTC month. This is
a conservative optional-work cutoff, not an account billing meter. It excludes
other repositories, CI, jobs failing before restore and runner startup time.
After updating worker.js run node --test tests/scheduler_worker.mjs and redeploy.


## Monthly budget

One SQLite-backed Durable Object serializes both channels. It stores only
run IDs, timestamps, minute totals and reservations. GitHub job details
stay in memory. No new external credentials are required.

* The UTC monthly dispatch ceiling is 1,850 minutes. This leaves 150 of
  the requested 2,000 for unobserved activity. The initial public month
  starts at BUDGET_START. Subsequent months start at UTC midnight.
* Each scheduled action reserves its job timeout plus one minute per runner.
  Keep reserveMinutes and the YAML timeouts synchronized. Completed runs
  release the unused portion after rounding each job up to whole minutes.
  Missing or ambiguous dispatch results retain the reservation.
* Every tick counts visible manual and CI jobs too. These jobs, other repos
  and GitHub billing are outside the scheduler's control. Check account
  usage before returning to private operation. Capacity limits can defer
  publication. Long and weekly compilation work hold back 44 minutes per
  future day. Analytics and bonus work hold back 57 minutes per future day.
* Review Worker logs for monthly spend, holds and deferred ticks. If the
  GitHub API is unavailable or job history is incomplete, resolve the error
  before a manual dispatch. Never dispatch a second copy of a live job.
