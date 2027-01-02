"""One bounded, private, shared monthly performance ledger for both channels."""

import calendar
from copy import deepcopy
from collections import Counter, defaultdict
from datetime import datetime, timezone
import math
import os
import re
import time

from core.monitoring.events import COUNTERS, PROVIDERS, spool
from core.monitoring.stages import STAGES

LEDGER = "performance-v1"
BUDGET = 1850
ACTIONS = {
    "create_scripts",
    "run_slot",
    "run_catchup",
    "long_step",
    "nightly",
    "manga",
    "weekly",
    "dry_run",
    "insights",
    "render_only",
    "sunday_analytics",
    "publish_next",
    "regenerate_ep",
}


def aggregate(lines):
    totals = Counter()
    episodes = defaultdict(Counter)
    reservations = {}
    settled = {}
    refunds = set()
    allowed = COUNTERS | {"stage_" + stage for stage in STAGES}
    for line in lines:
        fields = line.split()
        if len(fields) != 4:
            continue
        eid, name, raw, ticket = fields
        if not re.fullmatch("[0-9]{1,18}", eid) or not re.fullmatch("[0-9]{1,14}", raw):
            continue
        amount = int(raw)
        if name in allowed:
            totals[name] += amount
            if eid != "0":
                episodes[eid][name] += amount
        elif re.fullmatch("[0-9a-f]{32}", ticket):
            if name in PROVIDERS:
                reservations[ticket] = (name, amount, eid)
            elif name == "settled":
                settled[ticket] = amount
            elif name == "refund":
                refunds.add(ticket)
    for ticket, (provider, estimate, eid) in reservations.items():
        if ticket in refunds:
            continue
        charges = Counter({provider + "_calls": 1})
        if provider == "cloudflare":
            charges["estimated_neurons"] = estimate
        elif ticket in settled:
            charges[provider + "_tokens"] = settled[ticket]
        else:
            charges[provider + "_estimated_tokens"] = estimate
        totals.update(charges)
        if eid != "0":
            episodes[eid].update(charges)
    return dict(totals=totals, episodes=dict(list(episodes.items())[:32]))


def forecast(state, today):
    # Ignore partial first and current UTC days when projecting the remaining days.
    first = int(state["first_day"])
    end = calendar.monthrange(today.year, today.month)[1]
    samples = []
    for day in range(today.day - 1, max(first, today.day - 8), -1):
        if str(day) not in state["days"]:
            break
        samples.append(state["days"][str(day)]["minutes"])
    if len(samples) < 3:
        return None
    pace = sum(samples) / len(samples)
    current = state["days"].get(str(today.day), {}).get("minutes", 0)
    return math.ceil(
        state["minutes"] + max(0, pace - current) + pace * (end - today.day)
    )


def merge(prior, today, key, report):
    month = today.strftime("%Y-%m")
    if prior.get("month", "") > month:
        return None
    if prior.get("month") != month:
        prior = dict(
            month=month, first_day=today.day, seen={}, days={}, recent={}, minutes=0
        )
    if key in prior["seen"]:
        return None
    state = deepcopy({k: v for k, v in prior.items() if k != "rev"})
    state["seen"][key] = True
    state["minutes"] += report["minutes"]
    day = state["days"].setdefault(str(today.day), {"minutes": 0, "channels": {}})
    day["minutes"] += report["minutes"]
    channel = day["channels"].setdefault(report["channel"], {})
    counts = Counter(channel)
    counts.update(report["totals"])
    if report.get("source") != "compute-v1":
        counts["instrumented_jobs"] += 1
    counts.update(jobs=1, failed_jobs=int(report["failed"]), minutes=report["minutes"])
    day["channels"][report["channel"]] = counts
    state["recent"][key] = report
    if len(state["recent"]) > 24:
        oldest = min(state["recent"], key=lambda k: (state["recent"][k]["end"], k))
        del state["recent"][oldest]
    state["projected_minutes"] = forecast(state, today)
    return state


def persist(db, report, key, today):
    for attempt in range(4):
        prior = db.read(LEDGER, True) or {}
        state = merge(prior, today, key, report)
        if state is None:
            return prior
        try:
            if db.set(LEDGER, state, prior.get("rev")):
                return state
        except RuntimeError as exc:
            if "HTTP 409" not in str(exc):
                raise
        time.sleep(0.15 * (attempt + 1))
    raise RuntimeError("Concurrent performance updates")


def finish():
    from core.ci.cloud_state import connection

    path = spool()
    if path is None:
        return
    try:
        now = datetime.now(timezone.utc)
        channel = os.environ["AI_CHANNEL"]
        if channel not in ("tiny_genius", "zinker"):
            return
        key = os.environ["GITHUB_RUN_ID"] + ":" + os.environ["GITHUB_RUN_ATTEMPT"]
        if not re.fullmatch(r"[0-9]+:[0-9]+", key):
            return
        action = os.getenv("METRICS_ACTION")
        # Both jobs of the weekly workflow share one GitHub run and attempt.
        if action == "sunday_analytics":
            key += ":" + channel
        report = aggregate(
            path.read_text(encoding="ascii", errors="replace").splitlines()
            if path.exists()
            else ()
        )
        seconds = max(0, int(now.timestamp()) - int(os.environ["COMPUTE_START"]))
        report.update(
            channel=channel,
            action=action if action in ACTIONS else "other",
            seconds=seconds,
            minutes=max(1, math.ceil(seconds / 60)),
            end=int(now.timestamp()),
            failed=os.getenv("METRICS_RESULT") != "success",
        )
        state = persist(connection("tiny_genius", True), report, key, now.date())
        projection = state.get("projected_minutes")
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(
                os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8"
            ) as stream:
                print("### Publishing runtime estimate (both channels)", file=stream)
                print(
                    f"Month to date {state['minutes']} min. Forecast "
                    + (
                        f"{projection} min."
                        if projection is not None
                        else "pending three full UTC days."
                    )
                    + " Excludes CI, other repositories and unmeasured jobs.",
                    file=stream,
                )
        if (
            projection is not None
            and projection + 21 > BUDGET
            and os.getenv("GITHUB_ENV")
        ):
            with open(os.environ["GITHUB_ENV"], "a", encoding="utf8") as stream:
                print("DEFER_BONUS_FORECAST=1", file=stream)
    finally:
        path.unlink(missing_ok=True)
        if os.getenv("GITHUB_ENV"):
            with open(os.environ["GITHUB_ENV"], "a", encoding="utf8") as stream:
                print("PIPELINE_METRICS_DONE=1", file=stream)


if __name__ == "__main__":
    try:
        finish()
    except Exception as exc:
        print("::warning::Performance metrics unavailable", type(exc).__name__)
