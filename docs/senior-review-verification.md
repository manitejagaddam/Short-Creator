# Senior engineering review follow-up

This follows the five release findings in [dev review.md](https://github.com/manitejagaddam/Short-Creator/blob/cc65a52cf3580e6c9b57a6d1883ce811902e260b/dev%20review.md).

## Operations

- Use `generate_poster` with an episode ID or matching filters. The preview reports the selected IDs. Only `generate_all_posters` permits an unfiltered GitHub request.
- The per-channel YouTube and Cloudflare ledgers retain their own day boundaries. New operation IDs distinguish independent writes from retries. Conflicting balances without a common opening balance stop persistence. The quota conflict artifact contains document fingerprints and numeric balances where readable. Reconcile the ledger before another live run.
- Upload intent and the minimal platform receipt are saved separately. GitHub jobs also journal them on the existing quota branch. A lost YouTube response can be recovered from a unique recent channel upload with the expected title, matching local render identity and a publication timestamp at or after the intent. The platform does not expose the original file hash through this lookup. An uncertain result or a pending Meta write requires platform review. Never force a retry to resolve uncertainty.
- Check **Uploads needing reconciliation** and the delivery receipts in the job summary. Inspect the platform first. If already published, restore the verified URL and ID to the correct episode and reconcile quota. Keep staged art until publication is confirmed.
- The analytics comparison used copies of the December 18 snapshots. Tiny Genius matched 23 YouTube IDs and two unique titles out of 30 rows. Two conflicting IDs and three unmatched rows remained. Zinker matched 34 IDs out of 35 rows and flagged one conflict. No snapshot or recommendation was overwritten.

## CI and render measurements

The Linux dependency set was resolved for CPython 3.12 and manylinux 2.28 x86-64. Regenerate with `uv pip compile requirements-ci.txt --python-version 3.12 --python-platform x86_64-manylinux_2_28 --no-annotate --no-header --output-file constraints-linux-py312.txt`. Review version changes and run Quality Checks before rollout.

With FFmpeg, ffprobe, the renderer dependencies and psutil installed, run `python tests/render_benchmark.py zinker` or use `tiny`. Add `--baseline PATH` for an existing checkout with identical fixtures. Each trial samples the Python process and descendants every 50 ms. Summed RSS can count shared pages multiple times. Short-lived processes can escape CPU sampling.

Five local Windows pairs on December 18, 2026 gave the following medians. These synthetic fixtures establish a local baseline only.

| Zinker fixture | Wall seconds | Sampled CPU seconds | Peak process tree MiB | Peak FFmpeg MiB |
| --- | ---: | ---: | ---: | ---: |
| 3-second Short | 4.81 | 17.61 | 787.2 | 677.8 |
| 12-second landscape and 2.5-second cutdown | 23.00 | 82.70 | 1650.2 | 1552.3 |

The benchmark includes process startup and fixture generation. It does not measure live generation or upload latency.
