# Zinker Originals

The noon English motion comic runs separately from the 09:00, 14:30 and 20:00 IST comedy slots. The Sunday job at 23:10 IST assembles closed weeks and the season finale. The two workflows share the Zinker concurrency group. Only the existing AI accounting mechanism writes usage counters to the shared quota branch. The Originals workflow uses temporary rendering space, no Actions cache, no artifact upload and no Git state writer. Existing non-manga channel jobs are unchanged.

## Storage

Use the Zinker server credentials and the private Supabase Storage bucket `zinker-originals`. The series prefix is `last-bench/s01`. The project must have space for both aspect ratios and the production assets. Monitor project storage and egress before enabling a season. A read failure or missing permissions stops work. There is no public bucket fallback.

* `season.json` holds the original cast, art direction and 90 ordered beats. `opening.json` contains 14 finished scripts. Future scripts fill a rolling 14-episode buffer under the shared spare-text allowance. The first three reference panels come from the pilot.
* Each `eNNN/` holds the scene images, narration, timings, vertical video and, after compilation, a playable landscape segment. Uploads use a private authenticated readback. Instagram receives a short-lived URL. Keep signed URLs and credentials out of logs.
* `progress.json` records aired episodes and the ordered landscape segment keys for each edition. FFmpeg concatenates them in temporary storage. Weekly and complete movies reuse the same bytes. No automatic deletion of source material.
* A create-only `intent.json` precedes publication, and `receipt.json` confirms platform identity. If the intent has no receipt, check the platform directly before any retry. Restore the verified video_id or media_id in the matching receipt. Clear an intent only after confirming that the platform did not receive it. Existing video receipts skip repeat uploads.

## Rollout

Run `python -m zinker.manga.pipeline check` or dispatch the Zinker Originals workflow in check mode to verify the private inventory. The workflow requires the Zinker secrets already configured in the channel. Publishing stays disabled until pilot review. The repository variable `ZINKER_ORIGINALS_ENABLED=true` enables both scheduled and manual publication on main. Remove the variable to pause. Manual daily mode is idempotent for the current IST day. Manual weekly mode catches up closed weeks. No additional timer polls for missing uploads.

## Comic pages

After publication the daily run builds an eight-panel colour spread and an English reading page from the same illustrations as the Short. The pilot preserves its original `storyboard.png`. Future episodes use `eNNN/grid.jpg`. Each episode stores `page.jpg` and a `comic.json` receipt with checksums. Page assembly runs after video work and retries missing receipts on the next run without invoking a writer or image provider.

`published/comic.json` orders the season and `partNN/comic.json` orders each closed week. Both point at the same private files. Export all published pages locally with `python -m zinker.manga.pages --export zinker/output/manga/last-bench.cbz`. Add `--clean` for the artwork-only edition. This creates a private preview without posting to a social platform.
