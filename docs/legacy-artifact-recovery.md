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

Deletion is per archive and follows successful verification of every video in
that archive. Original GitHub workflow logs are not affected; bundled old
diagnostic files are removed along with a successfully migrated mixed ZIP. Standalone
logs and analytics, archives without MP4s, and the most recent 48 hours remain
untouched. If bundled diagnostic downloads are required, keep or download the
original ZIP before confirming Apply.

Initial dry-run candidates (verify current expiration, channel and byte size first):
Tiny Genius 16071223965, 16073621737, 16088336869. A dry run does not pause GitHub
artifact expiry. Stop if Cloudinary verification fails, and keep the source ZIP.
