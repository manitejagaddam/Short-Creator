"""Run five paired fixed-fixture Short and long renders. Requires psutil and FFmpeg."""

import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

import psutil


def measure(root, channel, kind):
    started = time.monotonic()
    env = dict(os.environ, PYTHONPATH=str(root), PYTHONHASHSEED="0", PYTHONUTF8="1")
    cmd = [sys.executable, str(root / "tests" / f"{kind}_render_smoke.py"), channel]
    child = subprocess.Popen(cmd, cwd=root, env=env, stdout=sys.stderr)
    cpu = {}
    peak = ffmpeg_peak = 0
    parent = psutil.Process(child.pid)
    while child.poll() is None:
        rss = ffmpeg = 0
        with parent.oneshot():
            try:
                processes = [parent, *parent.children(recursive=True)]
            except psutil.NoSuchProcess:
                break
        for process in processes:
            try:
                mem = process.memory_info().rss
                rss += mem
                if process.name().lower().startswith("ffmpeg"):
                    ffmpeg += mem
                usage = process.cpu_times()
                cpu[process.pid, process.create_time()] = usage.user + usage.system
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        peak = max(peak, rss)
        ffmpeg_peak = max(ffmpeg_peak, ffmpeg)
        time.sleep(0.05)
    if child.wait():
        raise RuntimeError(f"{channel} {kind} render failed")
    return dict(
        wall_s=round(time.monotonic() - started, 2),
        sampled_cpu_s=round(sum(cpu.values()), 2),
        peak_tree_mib=round(peak / 2**20, 1),
        peak_ffmpeg_mib=round(ffmpeg_peak / 2**20, 1),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=["tiny", "zinker"])
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Optional existing checkout with identical fixtures",
    )
    args = parser.parse_args()
    roots = {"current": Path(__file__).resolve().parents[1]}
    if args.baseline:
        roots["baseline"] = args.baseline.resolve()
    results = {}
    for pair in range(5):
        for kind in ("short", "long"):
            for name in list(roots)[:: (-1 if pair % 2 else 1)]:
                row = measure(roots[name], args.channel, kind)
                results.setdefault((kind, name), []).append(row)
                print(
                    json.dumps(
                        dict(
                            channel=args.channel,
                            pair=pair + 1,
                            kind=kind,
                            revision=name,
                            **row,
                        )
                    ),
                    flush=True,
                )
    for (kind, name), rows in results.items():
        print(
            json.dumps(
                dict(
                    channel=args.channel,
                    kind=kind,
                    revision=name,
                    medians={k: median(r[k] for r in rows) for k in rows[0]},
                )
            )
        )
