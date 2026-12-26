"""Optional operations around the scheduled catch-up, evaluated in IST."""

import datetime as dt
import os
import subprocess
import sys
from zoneinfo import ZoneInfo

from core.ci.dispatch import (
    _effective_target_date,
    commands,
    defer_long_prep,
    prepare_long_script,
    report,
)


def scheduled_calls(action, env, today):
    channel = env["INPUT_CHANNEL"]
    if action == "trend_daily":
        allowed = env.get("TREND_DAYS_IST", "").strip()
        if allowed and str(today.weekday()) not in {
            item.strip() for item in allowed.split(",")
        }:
            return []
    if action == "prepare_script_batch" and today.toordinal() % 2:
        return []
    if action == "insights":
        return [
            ["-m", "core.runner", "--channel", channel, "--sync-insights"],
            [
                "core/scripts/slot_optimizer.py",
                "--recommend",
                "--channel",
                channel,
                "--persist",
            ],
        ]
    return commands(
        {
            "INPUT_CHANNEL": channel,
            "INPUT_ACTION": action,
            "INPUT_BATCH_SIZE": env.get("INPUT_BATCH_SIZE"),
            "TARGET_DATE": env.get("TARGET_DATE", ""),
            "INPUT_DATE": env.get("INPUT_DATE", ""),
            "INPUT_SCHEDULE": env.get("INPUT_SCHEDULE", ""),
        }
    )


def main(action):
    calls = scheduled_calls(
        action, os.environ, dt.datetime.now(ZoneInfo("Asia/Kolkata"))
    )
    if not calls:
        report(action, "skipped")
        return
    failed = False
    for call in calls:
        # Dormant path while auto_long_cycle is false in both pipeline workflows;
        # kept aligned with core.ci.dispatch.main().
        if defer_long_prep(call):
            channel = os.environ.get("INPUT_CHANNEL", "")
            slot = os.environ.get("INPUT_SLOT", "")
            target_date = _effective_target_date(os.environ)
            report(
                action,
                "deferred_to_next_slot",
                "reason=shorts_reserve",
                channel=channel,
                slot=slot,
                target_date=target_date,
            )
            if "--long-step" in call and not os.getenv("INPUT_EP") and "--force" not in call:
                try:
                    prepare_long_script(channel, target_date=target_date)
                    report(
                        "Long script checkpoint",
                        "executed",
                        channel=channel,
                        slot=slot,
                        target_date=target_date,
                    )
                except Exception as exc:
                    failed = True
                    report(
                        action,
                        "failed",
                        type(exc).__name__,
                        channel=channel,
                        slot=slot,
                        target_date=target_date,
                    )
            continue
        result = subprocess.run([sys.executable, *call], check=False)
        if result.returncode:
            failed = True
            report(action, "failed", f"exit={result.returncode}")
        elif action != "long_step":
            report(action, "completed")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
