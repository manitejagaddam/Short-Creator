import datetime as dt
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from core.shared.publication_slots import REGULAR_SLOTS
from core.ci.dispatch import commands
from core.ci.execution_plan import plan
from core.ci.merge_state import merge
from core.ci.scheduled import scheduled_calls


class WorkflowContracts(unittest.TestCase):
    def test_regular_and_bonus_schedules(self):
        for channel, count in (("tiny_genius", 4), ("zinker", 3)):
            path = Path(f".github/workflows/{channel}_pipeline.yml")
            workflow = yaml.load(path.read_text(encoding="utf8"), Loader=yaml.BaseLoader)
            cron = {entry["cron"] for entry in workflow["on"]["schedule"]}
            route = next(iter(workflow["jobs"].values()))["with"]
            self.assertEqual(len(cron), count + 3)
            for when, action in (("15 0", "create_scripts"), ("50 16", "long_step"),
                                 ("30 17", "nightly")):
                schedule = when + " * * *"
                self.assertIn(schedule, cron)
                self.assertIn(f"'{schedule}' && '{action}'", route["action"])
            slots = workflow["on"]["workflow_dispatch"]["inputs"]["slot"]["options"]
            for slot in REGULAR_SLOTS[channel]:
                self.assertIn(slot, slots)
                hh, mm = int(slot[-4:-2]), int(slot[-2:])
                hour, minute = divmod(hh * 60 + mm - 330, 60)
                schedule = f"{minute} {hour},{hour+1} * * *"
                self.assertIn(schedule, cron)
                self.assertIn(f"'{schedule}' && '{slot}'", route["slot"])

    @patch("core.ci.execution_plan.already_delivered")
    def test_scheduled_retry_stops_before_media_setup(self, delivered):
        env = dict(EVENT_NAME="schedule", INPUT_CHANNEL="zinker",
                   INPUT_ACTION="run_catchup", INPUT_SLOT="morning_0900")
        delivered.return_value = True
        self.assertEqual(plan(env), "skip")
        delivered.return_value = False
        self.assertEqual(plan(env), "media")

    def test_every_dispatch_choice(self):
        for channel in ("tiny_genius", "zinker"):
            path = Path(f".github/workflows/{channel}_pipeline.yml")
            workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
            inputs = workflow["on"]["workflow_dispatch"]["inputs"]
            for action in inputs["action"]["options"]:
                for dry in ("true", "false"):
                    with self.subTest(channel=channel, action=action, dry=dry):
                        args = dict(
                            INPUT_CHANNEL=channel,
                            INPUT_ACTION=action,
                            INPUT_EP="7",
                            INPUT_DRY_RUN=dry,
                        )
                        calls = commands(args)
                        self.assertTrue(calls)
                        if dry == "true" or action == "dry_run":
                            for argv in calls:
                                self.assertNotIn("--live", argv)
                                self.assertNotIn("--persist", argv)
                                self.assertTrue(
                                    "--dry-run" in argv
                                    or "--long-status" in argv
                                    or "--preview" in argv
                                    or "--recommend" in argv
                                )
                        if action == "regenerate_ep":
                            self.assertIn("--force", calls[0])

    def test_ist_schedule(self):
        env = {
            "INPUT_CHANNEL": "tiny_genius",
            "TREND_DAYS_IST": "0, 2",
            "INPUT_BATCH_SIZE": "3",
        }
        monday = dt.date(2026, 1, 5)
        tuesday = monday + dt.timedelta(days=1)
        self.assertTrue(scheduled_calls("trend_daily", env, monday))
        self.assertFalse(scheduled_calls("trend_daily", env, tuesday))
        self.assertFalse(scheduled_calls("prepare_script_batch", env, monday))
        self.assertEqual(
            scheduled_calls("prepare_script_batch", env, tuesday)[0][-2:],
            ["--batch-size", "3"],
        )
        self.assertEqual(len(scheduled_calls("insights", env, tuesday)), 2)
        self.assertIn("--long-step", scheduled_calls("long_step", env, tuesday)[0])

    def test_zinker_prep(self):
        (call,) = commands(
            dict(
                INPUT_CHANNEL="zinker",
                INPUT_ACTION="long_prep",
                INPUT_EP="21",
                INPUT_FORCE="true",
            )
        )
        self.assertEqual(call[call.index("--ep") + 1], "21")
        self.assertIn("--force", call)

    def test_reject_bad_dispatch(self):
        for action in ("regenerate_ep", "unknown"):
            with self.assertRaises(ValueError):
                commands(dict(INPUT_CHANNEL="zinker", INPUT_ACTION=action))

    @patch("core.ci.execution_plan.due_status", return_value=10)
    def test_gate(self, due):
        args = dict(INPUT_CHANNEL="zinker", EVENT_NAME="schedule")
        self.assertEqual(plan(args), "skip")
        self.assertEqual(plan(dict(args, INPUT_AUTO_LONG="true")), "long_only")
        self.assertEqual(plan(dict(args, EVENT_NAME="workflow_dispatch")), "media")
        self.assertEqual(plan(dict(args, INPUT_FORCE="true")), "media")
        self.assertEqual(plan(dict(args, INPUT_ACTION="sunday_analytics")), "python")
        self.assertEqual(plan(dict(args, INPUT_DRY_RUN="true")), "python")
        due.return_value = 1
        with patch("builtins.print") as warn:
            self.assertEqual(plan(args), "media")
            warn.assert_called_once()

    def test_merge_retains_progress(self):
        ours = {
            "episodes": [
                dict(
                    episode_id=1,
                    status="script_ready",
                    rendered_scene_ids=[2],
                    updated_at="2026-12-15",
                )
            ]
        }
        theirs = {
            "episodes": [
                dict(
                    episode_id=1,
                    status="uploaded",
                    youtube_url="saved",
                    rendered_scene_ids=[1],
                )
            ]
        }
        result = merge(ours, theirs, True)
        self.assertEqual(result, merge(result, theirs, True))
        episode = result["episodes"][0]
        self.assertEqual(episode["youtube_url"], "saved")
        self.assertEqual(episode["status"], "uploaded")
        self.assertEqual(set(episode["rendered_scene_ids"]), {1, 2})
