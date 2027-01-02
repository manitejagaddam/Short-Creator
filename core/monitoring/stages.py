"""Opt-in timing for the private Actions runner. Emit no arguments or content."""

from contextlib import contextmanager
from functools import wraps
from inspect import signature
import os
import re
import sys
from time import perf_counter

from core.monitoring.events import record, episode_scope

STAGES = (
    "story",
    "images",
    "voice",
    "alignment",
    "subtitles",
    "render",
    "encoder_wait",
    "cloudinary",
    "youtube",
    "instagram",
    "facebook",
    "long_story",
    "long_art",
    "long_render",
    "long_publish",
    "manga_daily",
    "manga_weekly",
)
_MARKER = re.compile(r"^short_stage (" + "|".join(STAGES) + r") (\d{1,9})$")


@contextmanager
def timed(stage, *, prior=0.0):
    if os.getenv("SHORT_STAGE_TIMING") != "1":
        yield
        return
    start = perf_counter()
    try:
        yield
    except BaseException:
        record("stage_failures")
        raise
    finally:
        if stage in STAGES:
            elapsed = round(1000 * (prior + perf_counter() - start))
            record("stage_" + stage, elapsed)
            print(f"short_stage {stage} {elapsed}", file=sys.stderr, flush=True)


def episode_stage(stage):
    """Time a long-video stage and attribute it to its episode when available."""

    def decorate(fn):
        params = signature(fn)

        @wraps(fn)
        def wrapped(*args, **kwargs):
            if os.getenv("SHORT_STAGE_TIMING") != "1":
                return fn(*args, **kwargs)
            bound = params.bind(*args, **kwargs).arguments
            ep = bound.get("ep") or {"episode_id": bound.get("episode_id")}
            with episode_scope(ep or {}, duration=False), timed(stage):
                return fn(*args, **kwargs)

        return wrapped

    return decorate


def collect_timings(lines, totals):
    for line in lines:
        match = _MARKER.fullmatch(line.rstrip("\r\n"))
        if match:
            totals[match[1]] += int(match[2])
        else:
            yield line


def summarize_timings(totals):
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path or not totals:
        return
    try:
        with open(path, "a", encoding="utf8") as stream:
            print("### Pipeline timings\n", file=stream)
            print(
                "Elapsed seconds by stage. Parallel and nested stages overlap. "
                "Encoder wait includes pipe writes and final drain.\n",
                file=stream,
            )
            for stage in STAGES:
                if stage in totals:
                    print(f"- {stage} {totals[stage] / 1000:.3f} s", file=stream)
    except OSError:
        print("::warning::Stage timings unavailable")
