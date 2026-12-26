"""Optional operations around the scheduled catch-up, evaluated in IST."""

import datetime as dt
import os
import subprocess
import sys
from zoneinfo import ZoneInfo

from core.ci.dispatch import commands, defer_long_prep, report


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
        if defer_long_prep(call):
            report(action, "deferred", "Shorts reserve")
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
