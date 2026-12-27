"""Small, snapshot-bound scheduler views. Full receipts stay in the tracker."""

import base64
import hashlib
import json
from datetime import datetime, timedelta

from core.ci.publication_status import IST, fully_delivered
from core.ci.runtime_snapshot import tracker_files
from core.scripts_store import has_prepared_script
from core.shared.publication_slots import REGULAR_SLOTS


def summarize(channel, rows, day):
    slots = set(REGULAR_SLOTS[channel])
    today = [row for row in rows if row.get("scheduled_date") == str(day)]
    delivered = {r.get("slot") for r in today if fully_delivered(r, day)}
    prepared = {r.get("slot") for r in today if has_prepared_script(r, channel)}
    return dict(
        day=str(day),
        delivered=sorted(slots & delivered),
        complete=slots <= delivered,
        scripts_ready=slots <= (prepared | delivered),
        bonus_allocated=any(r.get("slot") == "bonus_2300" for r in today),
    )


def _digest(channel, info, days):
    # Include the policy version so a future rule change can invalidate old views.
    payload = [1, channel, REGULAR_SLOTS[channel], info["sha256"], days]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _rows(files, tracker):
    return json.loads(base64.b64decode(files[tracker], validate=True))["episodes"]


def attach_active_days(info, channel, values, tracker, today=None):
    if not info.get("parts"):
        return info
    today = today or datetime.now(IST).date()
    rows = _rows(values, tracker)
    days = {}
    for offset in (-1, 0, 1):
        day = today + timedelta(days=offset)
        days[str(day)] = summarize(channel, rows, day)
    return dict(info, active={"days": days, "digest": _digest(channel, info, days)})


def scheduled_status(db, info, day):
    active = info.get("active")
    if isinstance(active, dict):
        days = active.get("days")
        if (
            isinstance(days, dict)
            and str(day) in days
            and active.get("digest") == _digest(db.channel, info, days)
        ):
            return dict(days[str(day)])
    # Old snapshots, elapsed windows and policy changes use verified tracker bytes.
    rows = _rows(tracker_files(db, info), db.tracker)
    return summarize(db.channel, rows, day)
