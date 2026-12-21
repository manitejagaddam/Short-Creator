"""Choose dependencies before installing third-party packages."""

import os
import subprocess
import sys
import time


def due_status(channel):
    return subprocess.run(
        [sys.executable, "core/scripts/due_check.py", "--channel", channel], check=False
    ).returncode


def plan(env):
    action = env.get("INPUT_ACTION") or "run_catchup"
    if env.get("INPUT_DRY_RUN") == "true" or action == "dry_run":
        return "python"
    scheduled = (
        env.get("EVENT_NAME") == "schedule" or env.get("INPUT_DUE_GATE") == "true"
    )
    targeted = any(env.get("INPUT_" + key) for key in ("EP", "DAY", "DATE"))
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
