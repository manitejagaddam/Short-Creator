# Legacy Shorts archive recovery

Use the **Migrate legacy video artifacts** workflow from main. It does not run
automatically. Pick one channel and pass 1–10 exact artifact IDs. Leave **Apply**
unchecked for the first run; this only checks quota, downloads and inspects ZIPs,
and reports candidate paths, hashes and sizes. Start with one small archive.

Before checking **Apply**, confirm that all MP4s in each selected archive should be recovered; pass their
reviewed lowercase SHA-256 hashes in approved_sha256, comma-separated. If a
single MP4 is not on that list, the ZIP stays untouched. Also confirm that the selected Cloudinary account has headroom. The two channels use
separate existing repository secrets. This job never changes a subscription or
turns on billing. It refuses apply when shared credit figures are missing or the
batch exceeds conservative limits. The credit check is not a financial guarantee:
Cloudinary's numbers are refreshed periodically and normal publishing may use the
same plan.

The workflow limits downloads to 150 MiB per run and video processing to 150 MiB
per run, with caps of 95 MiB compressed per archive and 90 MiB per individual
video. It refuses unexpected, expired, wrong-channel, too-new, or unsafe archives.
An archive over either limit needs a separate reviewed recovery path, not a forced
deletion.

Legacy ZIPs lack reliable per-file publication receipts. Independently decide
which archive IDs contain video worth preserving; only apply when every MP4 hash in each selected mixed ZIP is approved. Do not
approve ambiguous files without a separate decision to rescue them.
It uses private authenticated objects named
shorts-recovery/legacy/<channel>/<sha256>. Repeat attempts use the same object ID,
never overwrite, and require a signed download to match the original bytes. No
expiry is added to legacy recovered copies; do not set a purge policy until any
videos worth keeping have been recovered elsewhere.

Both jobs have read-only GitHub access. Apply leaves every original archive
and its diagnostics intact. Only archives older than three days are eligible.
GitHub retention still applies. A private recovery receipt alone does not
establish publication. Check the published upload separately before any cleanup.
