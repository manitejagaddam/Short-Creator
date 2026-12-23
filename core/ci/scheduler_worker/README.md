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
3. Once verified in Cloudflare **Workers & Pages -> Triggers -> Logs**, the existing `schedule:` blocks in the workflow YAMLs remain safe as backups (protected by `already_delivered` / `late_already_delivered` / `late_missed_window` gates).
