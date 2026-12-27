"""Check private state and emit boolean job outputs after serialized channel jobs."""
import math
import os
import time
from datetime import datetime, timezone

from pathlib import Path

from core.ci.cloud_state import STATE, connection
from core.scheduling.active_days import scheduled_status, summarize as summarize
from core.ci.long_priority import IST, ready


def compute_minutes(db, month, env):
    # Elapsed runner estimates only. GitHub billing also includes other jobs/repos.
    key = "compute-v1"
    for _ in range(3):
        previous = db.read(key, True) or {}
        if previous.get("month", "") > month:
            # A delayed pre-midnight attempt must not reset the new month.
            raise RuntimeError("Stale compute month")
        jobs = dict(previous["jobs"]) if previous.get("month") == month else {}
        if not env.get("COMPUTE_START"):
            return sum(jobs.values())
        attempt = env["GITHUB_RUN_ID"] + ":" + env["GITHUB_RUN_ATTEMPT"]
        jobs[attempt] = max(1, math.ceil((time.time() - int(env["COMPUTE_START"])) / 60))
        try:
            if db.set(key, dict(month=month, jobs=jobs), previous.get("rev")):
                return sum(jobs.values())
        except RuntimeError as exc:
            if "HTTP 409" not in str(exc):
                raise
    raise RuntimeError("Concurrent compute update")


def publish(channel):
    db = connection(channel)
    now = datetime.now(timezone.utc)
    day = now.astimezone(IST).date()
    month = now.strftime("%Y-%m")
    minutes = compute_minutes(db, month, os.environ)
    status = scheduled_status(db, db.read(STATE)["current"], day)
    status.update(long_done=ready(channel, day), month=month, minutes=minutes)
    return status


if __name__ == "__main__":
    status = publish(os.environ["AI_CHANNEL"])
    # Only boolean checks reach Actions. Keep the tracker and usage ledger private.
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf8") as output:
        for key, passed in {
            "scripts": status["scripts_ready"],
            "regular": status["complete"],
            "bonus": (status["complete"] and status["long_done"]
                      and not status["bonus_allocated"] and status["minutes"] < 750
                      and os.getenv("DEFER_BONUS_FORECAST") != "1"),
        }.items():
            if passed:
                print(f"{key}=true", file=output)
