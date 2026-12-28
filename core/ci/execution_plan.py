"""Choose dependencies before installing third-party packages."""

import os
from pathlib import Path
import subprocess
import sys
import time

if not __package__:
    _repo_root = str(Path(__file__).resolve().parents[2])
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)


def _status_helpers():
    if __package__:
        from core.ci.publication_status import (
            IST,
            MAX_SCHEDULE_LAG_MINUTES,
            parse_cron_last_fire,
            resolve_target_date,
        )
    else:  # CI bootstrap runs before PyYAML and media dependencies are installed.
        from publication_status import (
            IST,
            MAX_SCHEDULE_LAG_MINUTES,
            parse_cron_last_fire,
            resolve_target_date,
        )
    return IST, MAX_SCHEDULE_LAG_MINUTES, parse_cron_last_fire, resolve_target_date


def _append_summary(message, env=None):
    source = env if env is not None else os.environ
    summary_path = source.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf8") as summary:
            print(message, file=summary)


def _emit_outcome(
    outcome,
    channel,
    *,
    mode="",
    slot="",
    target_date="",
    reason="",
    env=None,
):
    parts = [f"outcome={outcome}", f"channel={channel}"]
    if mode:
        parts.append(f"mode={mode}")
    if slot:
        parts.append(f"slot={slot}")
    if target_date:
        parts.append(f"target_date={target_date}")
    if reason:
        parts.append(f"reason={reason}")
    message = " ".join(parts)
    print(message)
    _append_summary(f"- execution_plan — {message}", env)


def _env_target_context(env):
    """Return `(logical_date, has_explicit_date, schedule_derived, lag_minutes)`."""
    _, _, parse_cron_last_fire, resolve_target_date = _status_helpers()
    explicit = (env.get("TARGET_DATE") or env.get("INPUT_DATE") or "").strip()
    if explicit:
        return resolve_target_date(explicit), True, False, 0
    schedule = (env.get("INPUT_SCHEDULE") or "").strip()
    if schedule:
        derived = parse_cron_last_fire(schedule)
        if derived is not None:
            return derived[1], False, True, derived[2]
    return resolve_target_date(None), False, False, 0


def _env_target_date(env):
    logical_date, has_explicit, _, _ = _env_target_context(env)
    return logical_date, has_explicit


def due_status(channel, target_date=None):
    from datetime import datetime

    cmd = [sys.executable, "core/scripts/due_check.py", "--channel", channel]
    if target_date is not None:
        IST, _, _, resolve_target_date = _status_helpers()
        logical = resolve_target_date(target_date)
        if logical != datetime.now(IST).date():
            cmd.extend(["--now", f"{logical.isoformat()}T23:59:59+05:30"])
    return subprocess.run(cmd, check=False).returncode


def already_delivered(channel, slot, target_date=None):
    """Skip the media toolchain when a primary or retry already has both receipts."""
    import json
    from pathlib import Path
    if __package__:
        from core.ci.cloud_state import CHANNELS
        from core.ci.publication_status import (
            resolve_target_date,
            slot_already_delivered,
        )
    else:  # CI bootstrap runs before PyYAML and media dependencies are installed.
        from cloud_state import CHANNELS
        from publication_status import resolve_target_date, slot_already_delivered

    folder, _, tracker = CHANNELS[channel]
    path = Path(folder) / "data" / tracker
    logical_date = resolve_target_date(target_date)
    rows = json.loads(path.read_text(encoding="utf8"))["episodes"]
    return slot_already_delivered(rows, logical_date, slot)


def bonus_blocker(channel, target_date=None):
    from datetime import datetime
    if __package__:
        from core.ci.long_priority import IST, in_bonus_window, ready
        from core.ci.publication_status import resolve_target_date
    else:
        from long_priority import IST, in_bonus_window, ready
        from publication_status import resolve_target_date

    now = datetime.now(IST)
    if not in_bonus_window(now):
        return "outside the 23:00–23:40 IST start window"
    logical_date = resolve_target_date(target_date, now=now)
    if not ready(channel, logical_date):
        return "no completed long-video checkpoint for this channel today"
    return ""


def plan(env):
    from datetime import datetime

    IST, MAX_SCHEDULE_LAG_MINUTES, _, _ = _status_helpers()
    action = env.get("INPUT_ACTION") or "run_catchup"
    channel = env["INPUT_CHANNEL"]
    slot = env.get("INPUT_SLOT") or ""
    logical_date, has_explicit_date, schedule_derived, lag_minutes = _env_target_context(env)
    logical_iso = logical_date.isoformat()
    today_ist = datetime.now(IST).date()
    use_target_date = has_explicit_date or schedule_derived

    if env.get("INPUT_DRY_RUN") == "true" or action == "dry_run":
        return "python"
    if action == "nightly":
        if schedule_derived and (logical_date < today_ist or lag_minutes > MAX_SCHEDULE_LAG_MINUTES):
            reason = (
                f"schedule_lag_{lag_minutes}m_crossed_midnight"
                if logical_date < today_ist
                else f"schedule_lag_{lag_minutes}m"
            )
            _emit_outcome(
                "late_missed_window",
                channel,
                mode="skip",
                slot=slot or "bonus_2300",
                target_date=logical_iso,
                reason=reason,
                env=env,
            )
            return "skip"
        reason = (
            bonus_blocker(channel, target_date=logical_date)
            if use_target_date
            else bonus_blocker(channel)
        )
        if reason:
            outcome = (
                "late_missed_window"
                if "23:00" in reason or "window" in reason.lower()
                else "bonus_blocked_by_long"
            )
            _emit_outcome(
                outcome,
                channel,
                mode="skip",
                slot=slot or "bonus_2300",
                target_date=logical_iso,
                reason=reason,
                env=env,
            )
            return "skip"
    scheduled = (
        env.get("EVENT_NAME") == "schedule" or env.get("INPUT_DUE_GATE") == "true"
    )
    targeted = any(env.get("INPUT_" + key) for key in ("EP", "DAY", "DATE"))
    if (
        schedule_derived
        and env.get("EVENT_NAME") == "schedule"
        and env.get("INPUT_FORCE") != "true"
        and action in ("create_scripts", "long_step")
        and (logical_date < today_ist or lag_minutes > MAX_SCHEDULE_LAG_MINUTES)
    ):
        reason = (
            f"schedule_lag_{lag_minutes}m_crossed_midnight"
            if logical_date < today_ist
            else f"schedule_lag_{lag_minutes}m"
        )
        _emit_outcome(
            "late_missed_window",
            channel,
            mode="skip",
            slot=slot or "all",
            target_date=logical_iso,
            reason=reason,
            env=env,
        )
        return "skip"
    if (action == "run_catchup" and scheduled
            and not targeted and env.get("INPUT_FORCE") != "true"
            and slot not in ("", "all")):
        delivered = (
            already_delivered(channel, slot, target_date=logical_date)
            if use_target_date
            else already_delivered(channel, slot)
        )
        if delivered:
            outcome = "late_already_delivered" if logical_date < today_ist else "already_delivered"
            _emit_outcome(
                outcome,
                channel,
                mode="skip",
                slot=slot,
                target_date=logical_iso,
                env=env,
            )
            return "skip"
        if schedule_derived and (logical_date < today_ist or lag_minutes > MAX_SCHEDULE_LAG_MINUTES):
            reason = (
                f"schedule_lag_{lag_minutes}m_crossed_midnight"
                if logical_date < today_ist
                else f"schedule_lag_{lag_minutes}m"
            )
            _emit_outcome(
                "late_missed_window",
                channel,
                mode="skip",
                slot=slot,
                target_date=logical_iso,
                reason=reason,
                env=env,
            )
            return "skip"
    targeted = targeted or slot not in ("", "all")
    if (
        action == "run_catchup"
        and scheduled
        and not targeted
        and env.get("INPUT_FORCE") != "true"
    ):
        rc = (
            due_status(channel, target_date=logical_date)
            if use_target_date
            else due_status(channel)
        )
        if rc == 10:
            mode = "long_only" if env.get("INPUT_AUTO_LONG") == "true" else "skip"
            _emit_outcome(
                "deferred_to_next_slot",
                channel,
                mode=mode,
                slot=slot or "all",
                target_date=logical_iso,
                reason="no_due_shorts_long_only" if mode == "long_only" else "no_due_shorts",
                env=env,
            )
            return mode
        if rc:
            warning = (
                "::warning::Due check failed. Continuing with full catch-up. "
                f"outcome=executed channel={channel} target_date={logical_iso}"
            )
            print(warning)
            _append_summary(f"- execution_plan — {warning}", env)
    if action in {
        "run_catchup",
        "nightly",
        "publish_next",
        "run_slot",
        "schedule_days",
        "render_only",
        "generate_poster",
        "generate_all_posters",
        "regenerate_ep",
        "long_step",
        "finish_long",
        "long_prep",
        "long_publish",
        "preflight",
    }:
        return "media"
    return "python"


if __name__ == "__main__":
    start = int(time.time())
    logical_date, _ = _env_target_date(os.environ)
    logical_iso = logical_date.isoformat()
    mode = plan(os.environ)
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as out:
            print(f"start={start}", file=out)
            print(f"mode={mode}", file=out)
            print(f"target_date={logical_iso}", file=out)
    _append_summary(
        f"### {os.environ['INPUT_CHANNEL']} execution plan\n\n"
        f"Selected **{mode}** (target_date={logical_iso})."
    )
