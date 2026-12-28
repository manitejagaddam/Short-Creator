"""Best-effort numeric events shared by subprocesses within one Actions job."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import os
import re
from time import perf_counter

_episode = ContextVar("monitored_episode", default=0)
PROVIDERS = {"groq", "gemini", "cloudflare"}
COUNTERS = {
    "rest_in",
    "rest_out",
    "storage_in",
    "storage_out",
    "media_in",
    "media_out",
    "http_failures",
    "http_retries",
    "image_cache_hits",
    "mix_cache_hits",
    "voice_cache_hits",
    "episode_retries",
    "episode_failures",
    "episode_ms",
    "ai_failures",
    "failed_steps",
    "quota_denied",
    "stage_failures",
    "speech_retries",
    "speech_failures",
}


def spool():
    if os.getenv("PIPELINE_METRICS_DONE") == "1":
        return None
    root = os.getenv("RUNNER_TEMP")
    if root and os.getenv("COMPUTE_START") and os.getenv("GITHUB_ACTIONS") == "true":
        return Path(root) / "pipeline-measurements.tsv"
    return None


def record(name, value=1, ticket=""):
    try:
        path = spool()
        if path is None:
            return
        if ticket and not re.fullmatch("[0-9a-f]{32}", ticket):
            return
        if name not in COUNTERS | PROVIDERS | {
            "settled",
            "refund",
        } and not name.startswith("stage_"):
            return
        line = f"{_episode.get()} {name} {int(value)} {ticket or '-'}\n"
        with path.open("ab") as stream:
            stream.write(line.encode("ascii"))
    except Exception:
        pass  # Measurements must never change a reservation or publication outcome.


@contextmanager
def episode_scope(ep, *, duration=True):
    if spool() is None:
        yield
        return
    eid = str(ep.get("episode_id", ""))
    token = _episode.set(int(eid) if re.fullmatch(r"[0-9]{1,18}", eid) else 0)
    start = perf_counter()
    try:
        if duration and (ep.get("attempts") or ep.get("last_error")):
            record("episode_retries")
        yield
    except BaseException:
        record("episode_failures")
        raise
    else:
        if duration and ep.get("last_error"):
            record("episode_failures")
    finally:
        if duration:
            record("episode_ms", round(1000 * (perf_counter() - start)))
        _episode.reset(token)


def transfer(response, storage=False):
    """HTTP payload lengths only. Never inspect body contents or log URLs."""
    if spool() is None:
        return
    try:
        prefix = "storage" if storage else "rest"
        record(prefix + "_out", response.request.headers.get("Content-Length", 0))
        record(
            prefix + "_in",
            response.headers.get("Content-Length") or len(response.content),
        )
        if response.status_code >= 400:
            record("http_failures")
    except Exception:
        pass
