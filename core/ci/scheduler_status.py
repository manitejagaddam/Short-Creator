"""Check private state and emit boolean job outputs after serialized channel jobs."""
import base64
import json
import math
import os
import time
from datetime import datetime, timezone

from pathlib import Path

from core.ci.cloud_state import STATE, connection
from core.ci.runtime_snapshot import tracker_files
from core.ci.long_priority import IST, ready
from core.ci.publication_status import fully_delivered
from core.scripts_store import has_prepared_script
from core.shared.publication_slots import REGULAR_SLOTS


def summarize(channel, rows, day):
    slots = set(REGULAR_SLOTS[channel])
    today = [row for row in rows if row.get("scheduled_date") == str(day)]
    delivered = {r.get("slot") for r in today if fully_delivered(r, day)}
    prepared = {r.get("slot") for r in today if has_prepared_script(r, channel)}
    return dict(day=str(day), delivered=sorted(slots & delivered),
                complete=slots <= delivered, scripts_ready=slots <= (prepared | delivered),
                bonus_allocated=any(r.get("slot") == "bonus_2300" for r in today))


def compute_minutes(db, month, env):
    # Elapsed runner estimates only. GitHub billing also includes other jobs/repos.
    key = "compute-v1"
    for _ in range(3):
        previous = db.read(key, True) or {}
        jobs = previous["jobs"] if previous.get("month") == month else {}
        if not env.get("COMPUTE_START"):
            return sum(jobs.values())
        attempt = env["GITHUB_RUN_ID"] + ":" + env["GITHUB_RUN_ATTEMPT"]
        jobs[attempt] = max(1, math.ceil((time.time() - int(env["COMPUTE_START"])) / 60))
        if db.set(key, dict(month=month, jobs=jobs), previous.get("rev")):
            return sum(jobs.values())
    raise RuntimeError("Concurrent compute update")


def publish(channel):
    db = connection(channel)
    now = datetime.now(timezone.utc)
    day = now.astimezone(IST).date()
    month = now.strftime("%Y-%m")
    minutes = compute_minutes(db, month, os.environ)
    files = tracker_files(db, db.read(STATE)["current"])
    rows = json.loads(base64.b64decode(files[db.tracker]))["episodes"]
    status = summarize(channel, rows, day)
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
                      and not status["bonus_allocated"] and status["minutes"] < 750),
        }.items():
            if passed:
                print(f"{key}=true", file=output)
