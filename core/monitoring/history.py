"""Join existing channel timers to completed GitHub attempts without re-running jobs."""

from datetime import datetime, timezone
import re

from core.monitoring.performance import ACTIONS, LEDGER, forecast, merge


def backfill(prior, timers, runs, today):
    month = today.strftime("%Y-%m")
    if prior and prior.get("month") != month:
        raise ValueError("Performance month mismatch")
    state = prior
    for run in sorted(runs, key=lambda r: r["updatedAt"]):
        if run["headBranch"] != "main" or run["status"] != "completed":
            continue
        key = f"{run['databaseId']}:{run['attempt']}"
        if not re.fullmatch("[0-9]+:[0-9]+", key) or key in state.get("seen", {}):
            continue
        end = datetime.fromisoformat(
            run["updatedAt"].replace("Z", "+00:00")
        ).astimezone(timezone.utc)
        if end.strftime("%Y-%m") != month or end.date() > today:
            continue
        matches = [
            name
            for name, timer in timers.items()
            if timer.get("month") == month and key in timer["jobs"]
        ]
        if len(matches) != 1:
            continue
        channel = matches[0]
        if f"{key}:{channel}" in state.get("seen", {}):
            # Weekly analytics runs can include both channels in one GitHub attempt.
            continue
        minutes = timers[channel]["jobs"][key]
        if type(minutes) is not int or minutes <= 0:
            continue
        action = run["displayTitle"].split(" / ", 1)[0]
        if "Originals (Manga)" in run["workflowName"]:
            action = "manga"
        report = dict(
            channel=channel,
            action=action if action in ACTIONS else "other",
            end=int(end.timestamp()),
            minutes=minutes,
            failed=run["conclusion"] != "success",
            source="compute-v1",
            totals={},
            episodes={},
        )
        state = merge(state, end.date(), key, report)
        state["first_day"] = min(state["first_day"], end.day)
    if state is not prior:
        state["projected_minutes"] = forecast(state, today)
    return state


def reconcile(db, timers, runs, today, *, apply=False):
    """One revision-guarded write. A concurrent live update wins."""
    prior = db.read(LEDGER, True) or {}
    state = backfill(prior, timers, runs, today)
    if apply and state is not prior:
        revision = db.set(LEDGER, state, prior.get("rev"))
        if not revision:
            raise RuntimeError("Concurrent performance update")
        saved = db.read(LEDGER)
        if saved != dict(state, rev=revision):
            raise RuntimeError("Performance readback mismatch")
    return state


def summary(state):
    """Return aggregate numbers only, excluding episode records and run identifiers."""
    result = {
        "month": state.get("month"),
        "minutes": state.get("minutes", 0),
        "projected_minutes": state.get("projected_minutes"),
        "channels": {},
    }
    for day in state.get("days", {}).values():
        for channel, counters in day["channels"].items():
            if channel not in ("tiny_genius", "zinker"):
                continue
            target = result["channels"].setdefault(channel, {})
            for key, value in counters.items():
                if type(value) is int:
                    target[key] = target.get(key, 0) + value
    return result


if __name__ == "__main__":
    import json
    from core.ci.cloud_state import connection

    ledger = connection("tiny_genius", True).read(LEDGER, True) or {}
    print(json.dumps(summary(ledger), indent=2, sort_keys=True))
