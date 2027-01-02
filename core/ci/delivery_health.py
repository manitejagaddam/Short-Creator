"""Evaluate delivery evidence and classify alerts without network or storage access."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from core.scheduling.dates import IST as IST

LONG_PRIORITY_KEY = "long-priority-v1"
SLOT_GRACE_MINUTES = 90
FAILED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure", "action_required"})
HARD_CONCLUSIONS = frozenset({"cancelled", "timed_out", "startup_failure", "action_required"})


@dataclass(frozen=True)
class ChannelSpec:
    slug: str
    workflow: str
    slots: tuple[tuple[str, str], ...]
    daily_quota: int
    upload_targets: frozenset[str]
    config_table: str


def _parse_ist_dt(raw: Any) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(IST)


def _evaluate_day(
    spec: ChannelSpec,
    day: dt.date,
    now_ist: dt.datetime,
    day_runs: list[dict[str, Any]],
    supa: dict[str, Any],
    *,
    history_complete: bool = True,
    oldest_seen_ts: str = "",
) -> tuple[dict[str, Any], list[str]]:
    day_iso = day.isoformat()
    is_today = day == now_ist.date()
    hhmm = now_ist.strftime("%H:%M")
    issues: list[str] = []

    past_0830 = (not is_today) or (hhmm >= "08:30")
    past_2100 = (not is_today) or (hhmm >= "21:00")
    past_2300 = (not is_today) or (hhmm >= "23:00")

    def _run_ts_key(run: dict[str, Any]) -> tuple[dt.datetime, int]:
        parsed = _parse_ist_dt(run.get("ts")) or dt.datetime.min.replace(tzinfo=IST)
        rid = str(run.get("id") or "")
        return (parsed, int(rid) if rid.isdigit() else 0)

    def latest_of(kind: str) -> dict[str, Any] | None:
        matching = [r for r in day_runs if r.get("kind") == kind]
        return max(matching, key=_run_ts_key) if matching else None

    latest_create = latest_of("create_scripts")
    latest_long = latest_of("long_step")
    latest_nightly = latest_of("nightly")
    latest_slot = latest_of("slot")

    if latest_create and latest_create["outcome"] in FAILED_CONCLUSIONS:
        issues.append(f"{day_iso}: create_scripts {latest_create['outcome']} ({latest_create['time_ist']})")
    elif past_0830 and latest_create is None:
        oldest = _parse_ist_dt(oldest_seen_ts)
        day_start = dt.datetime.combine(day, dt.time.min, tzinfo=IST)
        if not history_complete and (oldest is None or oldest > day_start):
            issues.append(f"{day_iso}: create_scripts history incomplete past 08:30 IST")
        else:
            issues.append(f"{day_iso}: no create_scripts run seen past 08:30 IST")

    if latest_long and latest_long["outcome"] in FAILED_CONCLUSIONS:
        issues.append(f"{day_iso}: long_step {latest_long['outcome']} ({latest_long['time_ist']})")
    elif (
        past_2300
        and supa["channel_supa_state"] == "ok"
        and (latest_long is None or latest_long["outcome"] != "success")
    ):
        lp_state = supa["long_priority_state"]
        lp_day = str((supa.get("long_priority") or {}).get("day") or "").strip()
        if lp_state == "missing":
            issues.append(f"{day_iso}: {LONG_PRIORITY_KEY} missing past 23:00 IST")
        elif lp_state == "ok" and (not lp_day or lp_day < day_iso):
            issues.append(
                f"{day_iso}: long_step not confirmed in {LONG_PRIORITY_KEY} past 23:00 IST (latest={lp_day or 'blank'})"
            )

    if latest_nightly and latest_nightly["outcome"] in FAILED_CONCLUSIONS:
        issues.append(f"{day_iso}: nightly {latest_nightly['outcome']} ({latest_nightly['time_ist']})")

    if latest_slot and latest_slot["outcome"] in FAILED_CONCLUSIONS:
        issues.append(f"{day_iso}: slot run {latest_slot['outcome']} ({latest_slot['time_ist']})")

    # Flag every cancelled/timed_out/startup_failure, receipt_missing, or unrecovered continue-on-error step failure.
    seen_run_flags: set[tuple[str, str]] = set()
    recovered_deferred: list[dict[str, str]] = []
    for run in day_runs:
        rid = str(run.get("id") or "")
        if run["outcome"] in HARD_CONCLUSIONS:
            key = (rid, run["outcome"])
            if key not in seen_run_flags:
                seen_run_flags.add(key)
                issues.append(
                    f"{day_iso}: {run['kind']} run {rid or '?'} {run['outcome']} ({run['time_ist']})"
                )
        if run.get("receipt_missing"):
            issues.append(f"{day_iso}: receipt_missing on run {rid or '?'} ({run['time_ist']})")
        run_key = _run_ts_key(run)
        run_kind = run.get("kind")
        for step_name in run.get("deferred_steps") or ():
            is_recovered = run_kind != "other" and any(
                other.get("kind") == run_kind
                and _run_ts_key(other) > run_key
                and other.get("outcome") == "success"
                and step_name not in (other.get("deferred_steps") or ())
                for other in day_runs
            )
            if is_recovered:
                recovered_deferred.append({"run_id": rid, "kind": str(run_kind), "step": step_name})
            else:
                issues.append(f"{day_iso}: continue-on-error step failed: {step_name} (run {rid or '?'})")

    # Readiness check (`ready_flag is not True`, including None!).
    ready_flag = supa["ready_days"].get(day_iso)
    if supa["supa_state"] == "ok" and past_2100 and ready_flag is not True:
        issues.append(f"{day_iso}: daily Shorts readiness is {ready_flag!r} (expected True) past 21:00 IST")

    # Dual-platform (YouTube AND Instagram) delivery check.
    # `counts` and `delivery.json[day]` are YT-only `receipts_today` values;
    # `published_slots` and `delivery.json["slots"][day]` are computed with `fully_delivered` (YT+IG).
    active_yt_map = supa.get("active_yt_counts") or {}
    yt_slots_map = supa.get("yt_slots") or {}
    yt_count = active_yt_map.get(day_iso)
    if yt_count is None:
        yt_count = supa["yt_counts"].get(day_iso)
    if yt_count is None:
        yt_count = supa["delivery_counts"].get(day_iso)
    pub_slots = set(str(s) for s in (supa["published_slots"].get(day_iso) or ()))
    deliv_slots = set(str(s) for s in (supa["delivery_slots"].get(day_iso) or ()))
    known_delivered = pub_slots | deliv_slots
    fully_delivered_slots = sorted(known_delivered)
    active_slot_ids = {s for s, _ in spec.slots}
    active_delivered = known_delivered & active_slot_ids
    extra_delivered = known_delivered - active_slot_ids

    due_slots: list[str] = []
    for slot_id, slot_hhmm in spec.slots:
        sh, sm = map(int, slot_hhmm.split(":"))
        grace_dt = dt.datetime(day.year, day.month, day.day, sh, sm, tzinfo=IST) + dt.timedelta(
            minutes=SLOT_GRACE_MINUTES
        )
        if (not is_today) or (now_ist >= grace_dt):
            due_slots.append(slot_id)
    due_count = min(len(due_slots), spec.daily_quota) if spec.daily_quota else len(due_slots)
    full_count = len(fully_delivered_slots)
    missing_slots = [s for s in due_slots if s not in pub_slots and s not in deliv_slots]

    requires_dual = "yt" in spec.upload_targets and "ig" in spec.upload_targets
    day_yt_slots_raw = yt_slots_map.get(day_iso)
    if isinstance(day_yt_slots_raw, list):
        active_yt_slots = {str(s) for s in day_yt_slots_raw} & active_slot_ids
        yt_exceeds_full = (not is_today) and requires_dual and bool(active_yt_slots - active_delivered)
        effective_yt_count = len(active_yt_slots)
    else:
        retired_only_surplus = (
            bool(extra_delivered) and not missing_slots and len(active_delivered) >= due_count
        )
        yt_exceeds_full = (
            (not is_today)
            and requires_dual
            and not retired_only_surplus
            and isinstance(yt_count, int)
            and yt_count > full_count
        )
        effective_yt_count = yt_count
    if supa["supa_state"] == "ok" or supa["delivery_state"] == "ok":
        if (
            due_count > 0 and (full_count < due_count or (due_count == len(due_slots) and missing_slots))
        ) or yt_exceeds_full:
            missing_desc = ",".join(missing_slots) or "none"
            if yt_exceeds_full or (
                requires_dual
                and isinstance(effective_yt_count, int)
                and effective_yt_count > full_count
                and not (bool(extra_delivered) and not missing_slots and len(active_delivered) >= due_count)
            ):
                issues.append(
                    f"{day_iso}: partial/YT-only receipt detected (yt_count={effective_yt_count}, "
                    f"yt+ig_delivered={full_count}/{spec.daily_quota}, missing_slots={missing_desc})"
                )
            else:
                issues.append(
                    f"{day_iso}: delivered {full_count}/{spec.daily_quota} YT+IG "
                    f"(expected >= {due_count} past grace window, missing_slots={missing_desc})"
                )

    report = {
        "date": day_iso,
        "ready": ready_flag,
        "yt_count": yt_count,
        "delivered_count": full_count,
        "expected_total": spec.daily_quota,
        "delivered_slots": fully_delivered_slots,
        "missing_slots": missing_slots,
        "complete": active_slot_ids <= active_delivered,
        "recovering_slots": [
            slot
            for slot, hhmm in spec.slots
            if is_today
            and slot not in known_delivered
            and hhmm <= now_ist.strftime("%H:%M")
            and slot not in due_slots
        ],
        "latest_create_scripts": latest_create["outcome"] if latest_create else "missing",
        "latest_create_time": latest_create["time_ist"] if latest_create else "",
        "latest_long_step": latest_long["outcome"] if latest_long else "missing",
        "latest_nightly": latest_nightly["outcome"] if latest_nightly else "missing",
        "latest_slot": latest_slot["outcome"] if latest_slot else "missing",
        "runs_count": len(day_runs),
        "recovered_deferred_steps": recovered_deferred,
    }
    return report, issues


def delivery_health(report):
    """Separate raw diagnostics from the delivery alert decision used by Actions."""
    days = report.get("days")
    if not days:
        return report
    today = report["target_date"]
    previous = report["previous_date"]
    current = days[today]
    prior = days[previous]
    recovering = current.get("recovering_slots", [])
    nonblocking_runs = {
        f"run={item['run_id']}/{item['attempt']} "
        for item in report.get("diagnostics_deferrals", [])
        if (item.get("date") == previous and prior.get("complete"))
        or (
            item.get("date") == today
            and item.get("kind") == "slot"
            and (current.get("complete") or (recovering and not current["missing_slots"]))
        )
    }
    observable = report.get("supa_state") == "ok" or report.get("delivery_state") == "ok"
    warnings, critical = [], []
    for issue in report.get("issues", []):
        if (
            issue.startswith(previous + ":")
            and prior.get("complete")
            and any(
                marker in issue
                for marker in (
                    " run ",
                    "receipt_missing",
                    "continue-on-error",
                    "create_scripts",
                    "long_step",
                    "nightly",
                )
            )
        ):
            warnings.append(issue)
        elif issue.startswith("diagnostics deferral:") and (
            "module=core.ci.long_script " in issue or any(key in issue for key in nonblocking_runs)
        ):
            warnings.append(issue)
        elif issue.startswith(today + ":") and (
            "nightly " in issue
            or "Prepare long script" in issue
            or (
                current.get("complete")
                and any(
                    k in issue
                    for k in (
                        "no create_scripts",
                        "create_scripts ",
                        "slot run",
                        "receipt_missing",
                        "long_step ",
                    )
                )
            )
        ):
            warnings.append(issue)
        elif (
            recovering
            and not current["missing_slots"]
            and issue.startswith(today + ":")
            and ("slot run" in issue or "receipt_missing" in issue)
        ):
            warnings.append(issue)
        else:
            critical.append(issue)
    if critical or (observable and any(day["missing_slots"] for day in days.values())):
        status = "unhealthy"
    elif not observable or report.get("degraded_reasons"):
        status = "degraded"
    elif recovering:
        status = "recovering"
    elif warnings:
        status = "warning"
    else:
        status = "healthy"
    return dict(
        report,
        status=status,
        healthy=status == "healthy",
        diagnostics_status=report["status"],
        warnings=warnings,
        critical_issues=critical,
        recovering_slots=recovering,
    )
