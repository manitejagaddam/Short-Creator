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
            self.assertNotIn("schedule", workflow["on"])
            worker = Path("core/ci/scheduler_worker/worker.js").read_text(encoding="utf8")
            self.assertEqual(len(REGULAR_SLOTS[channel]), count)
            from core.config import ChannelRegistry
            cfg_slots = ChannelRegistry.load(channel).slots
            slots = workflow["on"]["workflow_dispatch"]["inputs"]["slot"]["options"]
            for slot in REGULAR_SLOTS[channel]:
                self.assertIn(slot, slots)
                hh, mm = map(int, cfg_slots[slot].time_ist.split(":"))
                hour, minute = divmod(hh * 60 + mm - 330, 60)
                for fire in (hour, hour + 1):
                    self.assertIn(f'h: {fire}, m: {minute}, wf: "{channel}_pipeline.yml", '
                                  f'inputs: {{ action: "run_catchup", slot: "{slot}"', worker)

    @patch("core.ci.execution_plan.already_delivered")
    def test_scheduled_retry_stops_before_media_setup(self, delivered):
        env = dict(EVENT_NAME="schedule", INPUT_CHANNEL="zinker",
                   INPUT_ACTION="run_catchup", INPUT_SLOT="morning_0900")
        delivered.return_value = True
        self.assertEqual(plan(env), "skip")
        delivered.return_value = False
        self.assertEqual(plan(env), "media")

    @patch("core.ci.execution_plan.bonus_blocker")
    def test_bonus_checks_before_render_dependencies(self, blocker):
        env = dict(INPUT_CHANNEL="tiny_genius", INPUT_ACTION="nightly")
        blocker.return_value = "no long checkpoint"
        self.assertEqual(plan(env), "skip")
        blocker.assert_called_once_with("tiny_genius")
        blocker.return_value = ""
        self.assertEqual(plan(env), "media")
        blocker.reset_mock()
        self.assertEqual(plan(dict(env, INPUT_DRY_RUN="true")), "python")
        blocker.assert_not_called()

    def test_weekly_writers_do_not_overlap_retry_targets(self):
        folder = Path(".github/workflows")
        def workflow(name):
            return yaml.load((folder / f"{name}.yml").read_text(encoding="utf8"),
                             Loader=yaml.BaseLoader)

        originals = workflow("zinker_originals")
        self.assertNotIn("concurrency", originals)
        self.assertEqual(originals["jobs"]["originals"]["concurrency"]["group"],
                         workflow("zinker_pipeline")["concurrency"]["group"])
        weekly = workflow("weekly_sunday_analytics")
        self.assertNotIn("schedule", weekly["on"])
        for job in weekly["jobs"].values():
            self.assertNotIn("needs", job)
            channel = job["with"]["channel"]
            pipeline = workflow(channel + "_pipeline")
            self.assertEqual(job["concurrency"]["group"], pipeline["concurrency"]["group"])

    def test_local_action_contracts(self):
        folder = Path(".github")
        called = set()
        for path in (folder / "workflows").glob("*.yml"):
            text = path.read_text(encoding="utf8")
            config = yaml.load(text, Loader=yaml.BaseLoader)
            self.assertNotIn("actions/upload-artifact@", text)
            self.assertNotIn("actions/cache@", text)
            for job in config["jobs"].values():
                for step in job.get("steps", []):
                    target = step.get("uses", "")
                    if target.startswith("actions/checkout@"):
                        self.assertEqual(step["with"]["persist-credentials"], "false", path)
                    if not target.startswith("./.github/actions/"):
                        continue
                    action = Path(target) / "action.yml"
                    called.add(action)
                    spec = yaml.load(action.read_text(encoding="utf8"), Loader=yaml.BaseLoader)
                    self.assertEqual(spec["runs"]["using"], "composite")
                    for name, rule in spec.get("inputs", {}).items():
                        if rule.get("required") == "true":
                            self.assertIn(name, step.get("with", {}), path)
        self.assertEqual(called, set((folder / "actions").glob("*/action.yml")))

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

    def test_daily_watchdog_workflow_contract(self):
        path = Path(".github/workflows/daily_watchdog.yml")
        text = path.read_text(encoding="utf8")
        workflow = yaml.load(text, Loader=yaml.BaseLoader)
        self.assertEqual(
            workflow["permissions"],
            {"contents": "read", "actions": "read", "issues": "write"},
        )
        self.assertNotIn("actions/cache@", text)
        self.assertNotIn("upload-artifact@", text)
        checkouts = [
            step
            for job in workflow["jobs"].values()
            for step in job.get("steps", [])
            if step.get("uses", "").startswith("actions/checkout@")
        ]
        self.assertTrue(checkouts)
        for step in checkouts:
            self.assertEqual(step["with"]["persist-credentials"], "false")

    def test_setup_media_action_bounded_retries_and_skip_checks(self):
        path = Path(".github/actions/setup-media/action.yml")
        text = path.read_text(encoding="utf8")
        spec = yaml.load(text, Loader=yaml.BaseLoader)
        self.assertEqual(spec["runs"]["using"], "composite")
        self.assertIn("Acquire::Retries=3", text)
        self.assertIn("timeout 90", text)
        self.assertIn("timeout 120", text)
        self.assertIn("command -v ffmpeg", text)
        self.assertIn("fc-list", text)
        self.assertIn("executable_path", text)

    @patch("core.ci.execution_plan.due_status", return_value=10)
    @patch("core.ci.execution_plan.bonus_blocker")
    @patch("core.ci.execution_plan.already_delivered")
    def test_execution_plan_target_date_and_outcome_labels(
        self, delivered, blocker, due
    ):
        from tempfile import TemporaryDirectory
        from zoneinfo import ZoneInfo

        today_ist = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
        yesterday = (today_ist - dt.timedelta(days=1)).isoformat()

        with TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"

            # Late already delivered on explicit TARGET_DATE (not treated as targeted override)
            delivered.return_value = True
            env = dict(
                EVENT_NAME="schedule",
                INPUT_CHANNEL="zinker",
                INPUT_ACTION="run_catchup",
                INPUT_SLOT="morning_0900",
                TARGET_DATE=yesterday,
                GITHUB_STEP_SUMMARY=str(summary),
            )
            self.assertEqual(plan(env), "skip")
            delivered.assert_called_once_with(
                "zinker", "morning_0900", target_date=dt.date.fromisoformat(yesterday)
            )
            content = summary.read_text(encoding="utf8")
            self.assertIn("outcome=late_already_delivered", content)
            self.assertIn(f"target_date={yesterday}", content)

            # Bonus missed window
            blocker.return_value = "outside the 23:00–23:40 IST start window"
            env_bonus = dict(
                INPUT_CHANNEL="tiny_genius",
                INPUT_ACTION="nightly",
                TARGET_DATE=yesterday,
                GITHUB_STEP_SUMMARY=str(summary),
            )
            self.assertEqual(plan(env_bonus), "skip")
            self.assertIn("outcome=late_missed_window", summary.read_text(encoding="utf8"))

            # Bonus blocked by long checkpoint
            blocker.return_value = "no completed long-video checkpoint for this channel today"
            self.assertEqual(plan(env_bonus), "skip")
            self.assertIn("outcome=bonus_blocked_by_long", summary.read_text(encoding="utf8"))

            # Deferred to next slot (due_check rc == 10)
            env_due = dict(
                EVENT_NAME="schedule",
                INPUT_CHANNEL="zinker",
                INPUT_ACTION="run_catchup",
                TARGET_DATE=yesterday,
                GITHUB_STEP_SUMMARY=str(summary),
            )
            self.assertEqual(plan(env_due), "skip")
            due.assert_called_once_with(
                "zinker", target_date=dt.date.fromisoformat(yesterday)
            )
            self.assertIn("outcome=deferred_to_next_slot", summary.read_text(encoding="utf8"))

    def test_private_run_preserves_review_codes_redacts_secrets_and_writes_summary(self):
        import io
        from contextlib import redirect_stdout
        from tempfile import TemporaryDirectory
        from core.ci import private_run

        cases = [
            (
                "Keep the narrator outside the story. Retell first-person thoughts in third person.",
                "first_person_narrator",
            ),
            (
                "Retell the exchange indirectly in the narrator's voice. Remove quoted lines and labels.",
                "quoted_dialogue",
            ),
            (
                "Break long sentences into short spoken thoughts. Keep the cause and result clear.",
                "sentence_too_long",
            ),
            (
                "Trim to one connected 80-115 word story. Remove side plots and repeated reactions.",
                "word_count_over_limit",
            ),
            (
                "End on the funny discovery itself. Remove the lesson, audience reaction or request.",
                "moral_or_cta_ending",
            ),
        ]
        for msg, expected in cases:
            event = private_run.diagnostic(
                f"::warning::afternoon_1430 story unavailable ({msg})"
            )
            self.assertEqual(
                event, {"slot": "afternoon_1430", "reason": expected}
            )

        # Secret-like strings, URLs, and key=value payloads collapse safely to "validation".
        for secret in (
            "api_key=supersecretvalue1234567890",
            "Bearer sk-proj-abc123def456ghi789",
            "https://example.invalid/private?token=abc",
            "gsk_" + "a" * 28,
            "token=abcd1234",
        ):
            event = private_run.diagnostic(
                f"::warning::evening_2000 story unavailable ({secret})"
            )
            self.assertEqual(
                event, {"slot": "evening_2000", "reason": "validation"}
            )
            self.assertNotIn(secret, str(event))

        # Summary and annotations include rule code and omit raw secrets.
        events = [
            {
                "slot": "slot_2_1230",
                "date": "2026-12-23",
                "ids": "103,109,118",
                "selected": 109,
                "reason": "duplicate_slot_rows",
            },
            {"slot": "afternoon_1430", "reason": "first_person_narrator"},
            {"reason": "quota deferred"},
            {"reason": "quota deferred"},
            {"reason": "unfilled slots", "slots": ["afternoon_1430", "evening_2000"]},
        ]
        with TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            buf = io.StringIO()
            with (
                patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary)}),
                redirect_stdout(buf),
            ):
                private_run._emit_annotations("core.topics", 1, events)
                private_run._write_step_summary("core.topics", 1, events)
            out = buf.getvalue()
            md = summary.read_text(encoding="utf8")
            self.assertIn("reason=duplicate_slot_rows", out)
            self.assertIn("first_person_narrator", out)
            self.assertIn("`quota deferred` x2", md)
            self.assertIn("afternoon_1430, evening_2000", md)
            self.assertIn("duplicate_slot_rows", md)
            self.assertIn("first_person_narrator", md)

    def test_private_run_warning_exclusions_and_manga_diagnostics(self):
        from tempfile import TemporaryDirectory
        from core.ci import private_run

        long_fb = private_run.diagnostic(
            "::warning::long_illustrator_fallback act=2 reason=missing_json\n"
        )
        self.assertEqual(
            long_fb,
            {
                "warning": "long_illustrator_fallback",
                "act": 2,
                "reason": "missing_json",
            },
        )
        manga_defer = private_run.diagnostic(
            "::warning::manga_replenish_deferred reason=validation_failed\n"
        )
        self.assertEqual(
            manga_defer,
            {"warning": "manga_replenish_deferred", "reason": "validation_failed"},
        )
        # Reject malformed/secret-bearing manga_replenish_deferred reasons.
        self.assertIsNone(
            private_run.diagnostic(
                "::warning::manga_replenish_deferred reason=api_key=supersecret"
            )
        )
        self.assertIsNone(
            private_run.diagnostic(
                "::warning::manga_replenish_deferred reason=https://example.invalid/x"
            )
        )

        # Warnings never become primary failure; real reason/exception wins.
        self.assertEqual(
            private_run._primary_failure([long_fb, manga_defer, {"exception": "ValueError"}]),
            ("none", "ValueError"),
        )
        self.assertEqual(
            private_run._primary_failure(
                [long_fb, manga_defer, {"reason": "Insufficient grounded facts"}]
            ),
            ("none", "Insufficient grounded facts"),
        )
        grounded_msg = (
            "Insufficient grounded facts "
            "(sources=6, raw=5, bad_idx=1, mismatch=2, short=1, quotes=1, urls=1)"
        )
        self.assertEqual(
            private_run.diagnostic(f"ValueError: {grounded_msg}\n"),
            {"reason": grounded_msg},
        )
        self.assertEqual(
            private_run.diagnostic("ValueError: Insufficient grounded facts\n"),
            {"reason": "Insufficient grounded facts"},
        )
        for bad_grounded in (
            f"ValueError: {grounded_msg} https://example.invalid/leak",
            "ValueError: Insufficient grounded facts (sources=6, raw=5, bad_idx=1, mismatch=2, short=1, quotes=1, urls=1 api_key=secret)",
            "ValueError: Insufficient grounded facts (sources=abc, raw=5, bad_idx=1, mismatch=2, short=1, quotes=1, urls=1)",
        ):
            event = private_run.diagnostic(bad_grounded)
            self.assertEqual(event, {"reason": "Insufficient grounded facts"})
            for leaked in ("example.invalid", "secret", "abc"):
                self.assertNotIn(leaked, str(event))
        self.assertEqual(
            private_run._primary_failure([long_fb, manga_defer]),
            ("none", "nonzero_exit"),
        )

        # Safe Manga ValueError matchers capture structural details only.
        for line, expected in (
            ("ValueError: Repetition or length issue\n", "Repetition or length issue"),
            ("ValueError: Malformed manga script\n", "Malformed manga script"),
            ("ValueError: Duplicate manga line\n", "Duplicate manga line"),
            (
                "ValueError: Duplicate manga line (panel 2 and 5)\n",
                "Duplicate manga line (panel 2 and 5)",
            ),
            (
                "ValueError: Duplicate manga line: 7 unique lines\n",
                "Duplicate manga line: 7 unique lines",
            ),
            (
                "ValueError: Manga word count 56 outside 68-130 (target 85-110)\n",
                "Manga word count 56 outside 68-130 (target 85-110)",
            ),
            (
                "ValueError: Manga word count 160 outside 68-130 (target 85-110)\n",
                "Manga word count 160 outside 68-130 (target 85-110)",
            ),
            (
                "ValueError: Manga word count 62 outside 68..130\n",
                "Manga word count 62 outside 68..130",
            ),
            (
                "ValueError: Manga word count 145 too high (max 130)\n",
                "Manga word count 145 too high (max 130)",
            ),
        ):
            self.assertEqual(private_run.diagnostic(line), {"reason": expected})

        # Raw script text, URLs, and secrets are never captured from Manga ValueErrors.
        for line, expected in (
            (
                'ValueError: Duplicate manga line: "The boy hid the chalk."',
                "Duplicate manga line",
            ),
            (
                "ValueError: Duplicate manga line https://example.invalid/private?token=abc",
                "Duplicate manga line",
            ),
            (
                "ValueError: Manga word count 62 api_key=supersecretvalue123",
                "Manga word count",
            ),
            (
                "ValueError: Manga word count 62 (the secret robot laughed)",
                "Manga word count",
            ),
        ):
            event = private_run.diagnostic(line)
            self.assertEqual(event, {"reason": expected})
            for leaked in ("chalk", "example.invalid", "supersecret", "laughed"):
                self.assertNotIn(leaked, str(event))

        # Malformed manga script with extra trailing payload falls through safely.
        self.assertEqual(
            private_run.diagnostic(
                "ValueError: Malformed manga script: https://example.invalid/raw"
            ),
            {"exception": "ValueError"},
        )
        self.assertEqual(
            private_run.diagnostic(
                "ValueError: Repetition or length issue api_key=supersecret"
            ),
            {"exception": "ValueError"},
        )

        # Step summary renders both warnings cleanly as `- Warning:` lines.
        with TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary)}):
                private_run._write_step_summary(
                    "zinker.manga.pipeline",
                    1,
                    [long_fb, manga_defer, {"reason": "Repetition or length issue"}],
                )
            md = summary.read_text(encoding="utf8")
            self.assertIn(
                "- Primary failure: slot=`none`, reason=`Repetition or length issue`",
                md,
            )
            self.assertIn(
                "- Warning: `long_illustrator_fallback` act=`2` reason=`missing_json`",
                md,
            )
            self.assertIn(
                "- Warning: `manga_replenish_deferred` reason=`validation_failed`",
                md,
            )
            self.assertIn("- Reason: `Repetition or length issue`", md)

    def test_merge_compares_aware_datetimes_across_timezones(self):
        # 2026-12-25T10:00:00+05:30 is 04:30Z, older than 2026-12-25T09:00:00Z.
        ours = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "generated",
                    "title": "older-ist",
                    "updated_at": "2026-12-25T10:00:00+05:30",
                }
            ]
        }
        theirs = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "uploaded",
                    "title": "newer-utc",
                    "updated_at": "2026-12-25T09:00:00Z",
                }
            ]
        }
        merged_short = merge(ours, theirs, False)["episodes"][0]
        self.assertEqual(merged_short["title"], "newer-utc")
        self.assertEqual(merged_short["updated_at"], "2026-12-25T09:00:00Z")

        merged_long = merge(ours, theirs, True)["episodes"][0]
        self.assertEqual(merged_long["title"], "newer-utc")
        self.assertEqual(merged_long["updated_at"], "2026-12-25T09:00:00Z")

    def test_persist_state_merges_creator_daily_drafts_and_claims(self):
        import json
        from core.ci import persist_state

        def enc(doc):
            return json.dumps(doc).encode()

        base = {
            "date": "2026-12-25",
            "calls": 10,
            "selected": {"1": {"token": "1:0"}},
            "approved": {},
            "progress": {"2:0": {"draft": None}},
            "rejected": ["9:0"],
            "fifo": [{"id": "old-claimed"}],
        }
        local = {
            "date": "2026-12-25",
            "calls": 14,
            "selected": {"1": {"token": "1:0"}, "2": {"token": "2:0"}},
            "approved": {"2": {"ok": True}},
            "progress": {"2:0": {"draft": "local-draft"}, "3:0": {"draft": "new-draft"}},
            "rejected": ["9:0", "3:1"],
            "fifo": [{"id": "old-claimed"}, {"id": "local-reserve"}],
        }
        remote = {
            "date": "2026-12-25",
            "calls": 17,
            "selected": {"4": {"token": "4:0"}},  # removed "1" intentionally
            "approved": {"4": {"ok": True}},
            "progress": {"2:0": {"draft": None}, "4:0": {"draft": "remote-draft"}},
            "rejected": ["9:0", "4:1"],
            "fifo": [{"id": "remote-reserve"}],  # popped "old-claimed" intentionally
        }
        merged = json.loads(
            persist_state.reconcile(
                "tinygenius/data/creator_daily.json",
                enc(base),
                enc(local),
                enc(remote),
                None,
            )
        )
        self.assertEqual(merged["calls"], 21)
        self.assertNotIn("1", merged["selected"])
        self.assertEqual(set(merged["selected"]), {"2", "4"})
        self.assertEqual(set(merged["approved"]), {"2", "4"})
        self.assertEqual(merged["progress"]["2:0"]["draft"], "local-draft")
        self.assertEqual(merged["progress"]["3:0"]["draft"], "new-draft")
        self.assertEqual(merged["progress"]["4:0"]["draft"], "remote-draft")
        self.assertEqual(merged["rejected"], ["9:0", "4:1", "3:1"])
        self.assertEqual(
            [item["id"] for item in merged["fifo"]],
            ["remote-reserve", "local-reserve"],
        )

    @patch("core.ci.execution_plan.bonus_blocker", return_value="")
    def test_execution_plan_passes_target_date_to_bonus_blocker(self, blocker):
        env = dict(
            INPUT_CHANNEL="tiny_genius",
            INPUT_ACTION="nightly",
            INPUT_DATE="2026-12-24",
        )
        self.assertEqual(plan(env), "media")
        blocker.assert_called_once_with(
            "tiny_genius", target_date=dt.date(2026, 12, 24)
        )

    def test_already_delivered_ignores_overdue_prior_day_episode(self):
        import json
        from tempfile import TemporaryDirectory
        from core.ci import execution_plan

        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "tinygenius" / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "episodes_status.json").write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode_id": 10,
                                "slot": "evening_2000",
                                "scheduled_date": "2026-12-24",
                                "status": "uploaded",
                                "youtube_url": "https://youtu.be/yday",
                                "youtube_uploaded_at": "2026-12-24T21:00:00+05:30",
                                "last_uploaded_at": "2026-12-25T00:30:00+05:30",
                                "ig_media_id": "ig-10",
                            }
                        ]
                    }
                ),
                encoding="utf8",
            )
            with patch("pathlib.Path.read_text", return_value=(data_dir / "episodes_status.json").read_text(encoding="utf8")):
                self.assertFalse(
                    execution_plan.already_delivered(
                        "tiny_genius", "evening_2000", target_date=dt.date(2026, 12, 25)
                    )
                )

    def test_scheduled_prepare_script_batch_alternates_across_new_year(self):
        env = {"INPUT_CHANNEL": "tiny_genius"}
        dec31 = dt.date(2026, 12, 31)
        jan1 = dt.date(2027, 1, 1)
        self.assertNotEqual(
            bool(scheduled_calls("prepare_script_batch", env, dec31)),
            bool(scheduled_calls("prepare_script_batch", env, jan1)),
        )

    def test_due_check_quota_counting_and_missing_slot_horizon(self):
        import json
        from tempfile import TemporaryDirectory
        from zoneinfo import ZoneInfo
        from core.scripts import due_check

        ist = ZoneInfo("Asia/Kolkata")
        now = dt.datetime(2026, 12, 25, 9, 28, tzinfo=ist)
        state = {
            "episodes": [
                # IG-only episode must not count toward YT daily quota
                {
                    "episode_id": 1,
                    "scheduled_date": "2026-12-25",
                    "status": "uploaded",
                    "instagram_url": "https://instagram.com/reel/ig1/",
                    "last_uploaded_at": "2026-12-25T08:00:00+05:30",
                },
                # Duplicate youtube_url counts only once; youtube_uploaded_at wins over last_uploaded_at
                {
                    "episode_id": 2,
                    "scheduled_date": "2026-12-25",
                    "status": "uploaded",
                    "youtube_url": "https://youtu.be/same",
                    "youtube_uploaded_at": "2026-12-25T08:30:00+05:30",
                    "last_uploaded_at": "2026-12-25T08:40:00+05:30",
                },
                {
                    "episode_id": 3,
                    "scheduled_date": "2026-12-25",
                    "status": "uploaded",
                    "youtube_url": "https://youtu.be/same",
                    "youtube_uploaded_at": "2026-12-25T08:35:00+05:30",
                },
                # Uploaded yesterday on YT, retried IG today -> must not count today
                {
                    "episode_id": 4,
                    "scheduled_date": "2026-12-24",
                    "status": "uploaded",
                    "youtube_url": "https://youtu.be/old",
                    "youtube_uploaded_at": "2026-12-24T20:00:00+05:30",
                    "last_uploaded_at": "2026-12-25T01:00:00+05:30",
                },
            ]
        }
        self.assertEqual(
            due_check.uploads_done_today(
                state,
                now=now,
                launch_start=dt.date(2026, 12, 7),
                upload_targets=["yt", "ig"],
            ),
            1,
        )

        # Missing slot within 20-minute horizon (09:28 + 20m >= 09:30) triggers due=True.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "core" / "channels" / "tiny_genius"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "channel.yaml").write_text(
                yaml.safe_dump(
                    {
                        "timezone": "Asia/Kolkata",
                        "daily_quota": 4,
                        "upload_targets": ["yt", "ig"],
                        "paths": {"episodes_file": "tinygenius/data/episodes_status.json"},
                        "slots": {"slot_1_0730": {"time_ist": "09:30"}},
                        "extra": {"daily_topics": True},
                    }
                ),
                encoding="utf8",
            )
            ep_file = root / "tinygenius" / "data" / "episodes_status.json"
            ep_file.parent.mkdir(parents=True)
            ep_file.write_text(json.dumps({"episodes": []}), encoding="utf8")

            is_due, info = due_check.check(
                "tiny_genius", root, now_override="2026-12-25T09:28:00+05:30"
            )
            self.assertTrue(is_due)
            self.assertEqual(info["reason"], "missing_daily_topics")
            self.assertEqual(info["slots"], ["slot_1_0730"])

            # Outside 20-min horizon (09:05 + 20m < 09:30) is not due yet.
            is_due_early, _ = due_check.check(
                "tiny_genius", root, now_override="2026-12-25T09:05:00+05:30"
            )
            self.assertFalse(is_due_early)

            # Midnight wrap check: 23:50 + 20m covers a 23:55 slot.
            (cfg_dir / "channel.yaml").write_text(
                yaml.safe_dump(
                    {
                        "timezone": "Asia/Kolkata",
                        "daily_quota": 4,
                        "upload_targets": ["yt", "ig"],
                        "paths": {"episodes_file": "tinygenius/data/episodes_status.json"},
                        "slots": {"late_2355": {"time_ist": "23:55"}},
                        "extra": {"daily_topics": True},
                    }
                ),
                encoding="utf8",
            )
            is_due_midnight, info_midnight = due_check.check(
                "tiny_genius", root, now_override="2026-12-25T23:50:00+05:30"
            )
            self.assertTrue(is_due_midnight)
            self.assertEqual(info_midnight["slots"], ["late_2355"])

    def test_storage_upsert_config_preserves_slot_recommendations_and_weekly_report(self):
        from unittest.mock import Mock
        from core.config import ChannelRegistry
        from core.storage import ChannelSupabaseStore

        store = ChannelSupabaseStore(ChannelRegistry.load("tiny_genius"))
        get_resp = Mock(ok=True)
        get_resp.json.return_value = [{"config": {"existing_key": "keep"}}]
        post_resp = Mock(ok=True)
        post_resp.json.return_value = [{"id": "default"}]
        slot_recs = {"confidence": "high", "top_slots": []}
        weekly = {"totals_7d": {"views": 123}}

        with (
            patch.object(store, "auth_headers", return_value=({"apikey": "dummy"}, "secret")),
            patch("core.storage.store.requests.get", return_value=get_resp),
            patch("core.storage.store.requests.post", return_value=post_resp) as mock_post,
        ):
            ok = store.upsert_config(
                {"slot_recommendations": slot_recs, "weekly_report": weekly}
            )
        self.assertTrue(ok)
        merged_cfg = mock_post.call_args.kwargs["json"][0]["config"]
        self.assertEqual(merged_cfg["existing_key"], "keep")
        self.assertEqual(merged_cfg["slot_recommendations"], slot_recs)
        self.assertEqual(merged_cfg["weekly_report"], weekly)

    def test_execution_plan_direct_script_without_pythonpath(self):
        import os
        import subprocess
        import sys
        from tempfile import TemporaryDirectory

        repo_root = Path(__file__).resolve().parents[1]
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        with TemporaryDirectory() as tmp:
            gh_out = Path(tmp) / "gh_output.txt"
            gh_sum = Path(tmp) / "gh_summary.md"
            env.update(
                {
                    "EVENT_NAME": "workflow_dispatch",
                    "INPUT_CHANNEL": "tiny_genius",
                    "INPUT_ACTION": "run_catchup",
                    "INPUT_SLOT": "slot_4_1630",
                    "INPUT_DRY_RUN": "true",
                    "INPUT_FORCE": "false",
                    "INPUT_EP": "",
                    "INPUT_DATE": "2026-12-28",
                    "GITHUB_OUTPUT": str(gh_out),
                    "GITHUB_STEP_SUMMARY": str(gh_sum),
                }
            )
            res = subprocess.run(
                [sys.executable, "core/ci/execution_plan.py"],
                cwd=repo_root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)
            self.assertIn("mode=", gh_out.read_text(encoding="utf8"))
