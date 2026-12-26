"""Release spare channel quota only after a successful long-video checkpoint."""

import json
import os
from pathlib import Path

if __package__:
    from core.ci.cloud_state import connection
    from core.ci.publication_status import IST, resolve_target_date
else:  # execution_plan.py runs before the application dependencies are installed.
    from cloud_state import connection
    from publication_status import IST, resolve_target_date

KEY = "long-priority-v1"
__all__ = ["IST", "KEY", "checkpoint", "completed", "confirm", "in_bonus_window", "ready"]


def completed(result):
    if (result.get("error") or result.get("ok") is False or result.get("postponed")
            or result.get("deferred") or result.get("dry_run")):
        return False
    action = result.get("action")
    if action == "prep_batch":
        return 0 < result.get("staged_images", 0) == result.get("planned_images")
    if action in {"publish", "render_and_publish"}:
        return result.get("ok") is True
    return (result.get("status") == "uploaded" or action == "waiting_schedule"
            or result.get("detail") == "Batch checkpointed")


def checkpoint(result, target_date=None):
    if os.getenv("INPUT_ACTION") != "long_step" or not os.getenv("GITHUB_ACTIONS"):
        return
    if not completed(result):
        return
    logical_day = resolve_target_date(target_date).isoformat()
    marker = dict(channel=os.environ["AI_CHANNEL"], day=logical_day,
                  run=os.environ["GITHUB_RUN_ID"])
    (Path(os.environ["RUNNER_TEMP"]) / "long-priority.json").write_text(json.dumps(marker))


def confirm():
    # Only called after the workflow has successfully saved state and recovered media.
    path = Path(os.environ["RUNNER_TEMP"]) / "long-priority.json"
    if not path.exists():
        print("Long video incomplete. Bonus remains blocked.")
        return
    marker = json.loads(path.read_text())
    channel = os.environ["AI_CHANNEL"]
    if marker["run"] != os.environ["GITHUB_RUN_ID"] or marker["channel"] != channel:
        raise RuntimeError("Unexpected long checkpoint")
    db = connection(channel)
    previous = db.read(KEY, True) or {}
    if not db.set(KEY, marker, previous.get("rev")):
        raise RuntimeError("Concurrent long checkpoint")
    print("Long step saved. Bonus may check remaining quota.")


def in_bonus_window(now):
    return now.hour == 23 and now.minute < 40


def ready(channel, day):
    marker = connection(channel).read(KEY, True) or {}
    return marker.get("channel") == channel and marker.get("day") == str(day)


if __name__ == "__main__":
    confirm()
