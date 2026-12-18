"""Operation journal shared by the per-channel YouTube and Cloudflare ledgers."""

from datetime import date
import json
from uuid import uuid4


def apply(entry, units, label, calls=1, images=0, operation_id=None):
    key = operation_id or uuid4().hex
    event = [units, label, calls, images]
    events = entry.setdefault("operations", {})
    if key in events:
        if events[key] != event:
            raise ValueError("Conflicting quota operation")
        return
    entry["used"] += units
    if images:
        entry["images"] += images
    if label:
        count = entry["calls"].get(label, 0) + calls
        if count:
            entry["calls"][label] = count
        else:
            entry["calls"].pop(label, None)
    events[key] = event


def baseline(entry):
    used = entry["used"]
    images = entry.get("images", 0)
    calls = entry["calls"].copy()
    if any(type(n) is not int or n < 0 for n in (used, images, *calls.values())):
        raise ValueError("Invalid quota totals")
    for key, event in entry.get("operations", {}).items():
        units, label, count, delta = event
        if (
            not key
            or not isinstance(label, str)
            or any(type(n) is not int for n in (units, count, delta))
        ):
            raise ValueError("Invalid quota event")
        used -= units
        images -= delta
        if label:
            calls[label] = calls.get(label, 0) - count
    if min(used, images, *calls.values()) < 0:
        raise ValueError("Invalid opening balance")
    return used, images, {k: v for k, v in calls.items() if v}


def reconcile_ledger(base, ours, remote):
    def decode(raw):
        doc = json.loads(raw) if raw is not None else {"days": {}}
        for day, entry in doc["days"].items():
            date.fromisoformat(day)
            baseline(entry)
        return doc

    original, local, other = map(decode, (base, ours, remote))
    if remote is None and base is not None:
        raise ValueError("Remote quota ledger disappeared")
    if remote == base:
        return ours
    for day, left in local["days"].items():
        right = other["days"].get(day)
        old = original["days"].get(day)
        if left == old:
            continue
        if old is not None and right is None:
            raise ValueError("Changed quota day was removed remotely")
        if right is None or right == old:
            other["days"][day] = left
            continue
        if baseline(left) != baseline(right) or (
            old and baseline(left) != baseline(old)
        ):
            raise ValueError("Ambiguous same-day legacy quota changes")
        for key, event in (old or {}).get("operations", {}).items():
            if any(
                side.get("operations", {}).get(key) != event for side in (left, right)
            ):
                raise ValueError("Existing quota operation changed")
        for key, event in left.get("operations", {}).items():
            apply(right, *event, operation_id=key)
        baseline(right)
    return (json.dumps(other, sort_keys=True, indent=2) + "\n").encode()
