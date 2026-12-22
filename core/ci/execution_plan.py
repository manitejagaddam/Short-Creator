"""Choose dependencies before installing third-party packages."""

import os
import subprocess
import sys
import time


def due_status(channel):
    return subprocess.run(
        [sys.executable, "core/scripts/due_check.py", "--channel", channel], check=False
    ).returncode


def already_delivered(channel, slot):
    """Skip the media toolchain when a primary or retry already has both receipts."""
    import json
    from datetime import datetime
    from pathlib import Path
    if __package__:
        from core.ci.cloud_state import CHANNELS
        from core.ci.publication_status import IST, fully_delivered
    else:  # CI bootstrap runs before PyYAML and media dependencies are installed.
        from cloud_state import CHANNELS
        from publication_status import IST, fully_delivered

    folder, _, tracker = CHANNELS[channel]
    path = Path(folder) / "data" / tracker
    today = datetime.now(IST).date()
    return any(row.get("slot") == slot and fully_delivered(row, today)
               for row in json.loads(path.read_text(encoding="utf8"))["episodes"])


def bonus_blocker(channel):
    from datetime import datetime
    if __package__:
        from core.ci.long_priority import IST, in_bonus_window, ready
    else:
        from long_priority import IST, in_bonus_window, ready

    now = datetime.now(IST)
    if not in_bonus_window(now):
        return "outside the 23:00–23:40 IST start window"
    if not ready(channel, now.date()):
        return "no completed long-video checkpoint for this channel today"
    return ""


def plan(env):
    action = env.get("INPUT_ACTION") or "run_catchup"
    if env.get("INPUT_DRY_RUN") == "true" or action == "dry_run":
        return "python"
    if action == "nightly":
        reason = bonus_blocker(env["INPUT_CHANNEL"])
        if reason:
            message = f"Bonus skipped — {reason}."
            print(message)
            if env.get("GITHUB_STEP_SUMMARY"):
                with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as summary:
                    print(message, file=summary)
            return "skip"
    scheduled = (
        env.get("EVENT_NAME") == "schedule" or env.get("INPUT_DUE_GATE") == "true"
    )
    targeted = any(env.get("INPUT_" + key) for key in ("EP", "DAY", "DATE"))
    if (action == "run_catchup" and env.get("EVENT_NAME") == "schedule"
            and not targeted and env.get("INPUT_FORCE") != "true"
            and env.get("INPUT_SLOT") not in (None, "", "all")
            and already_delivered(env["INPUT_CHANNEL"], env["INPUT_SLOT"])):
        return "skip"
    targeted = targeted or env.get("INPUT_SLOT") not in (None, "", "all")
    if (
        action == "run_catchup"
        and scheduled
        and not targeted
        and env.get("INPUT_FORCE") != "true"
    ):
        rc = due_status(env["INPUT_CHANNEL"])
        if rc == 10:
            return "long_only" if env.get("INPUT_AUTO_LONG") == "true" else "skip"
        if rc:
            print("::warning::Due check failed. Continuing with full catch-up.")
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
    mode = plan(os.environ)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"start={start}", file=out)
        print(f"mode={mode}", file=out)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(
            f"### {os.environ['INPUT_CHANNEL']} execution plan\n\nSelected **{mode}**.",
            file=summary,
        )
