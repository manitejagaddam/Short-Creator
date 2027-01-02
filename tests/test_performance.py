import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from core.monitoring.history import backfill, reconcile, summary
from core.monitoring.events import episode_scope, record, spool, transfer
from core.monitoring.performance import aggregate, finish, merge, persist
from core.monitoring.stages import episode_stage, timed
from core.shared import ai_quota


def report(channel="tiny_genius", minutes=5):
    return dict(
        channel=channel,
        minutes=minutes,
        end=100,
        failed=False,
        totals={"estimated_neurons": 200},
    )


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(
            os.environ,
            RUNNER_TEMP=root.name,
            GITHUB_ACTIONS="true",
            GITHUB_RUN_ID="12",
            GITHUB_RUN_ATTEMPT="1",
            COMPUTE_START="100",
            METRICS_ACTION="run_slot",
            METRICS_RESULT="success",
            AI_CHANNEL="tiny_genius",
            SHORT_STAGE_TIMING="1",
            GITHUB_STEP_SUMMARY=str(Path(root.name) / "summary"),
            GITHUB_ENV=str(Path(root.name) / "env"),
        )
        env.start()
        self.addCleanup(env.stop)

    def test_episode_scope_and_private_fields(self):
        with (
            self.assertRaises(ValueError),
            episode_scope({"episode_id": 7, "attempts": 1}),
        ):
            with timed("voice"):
                raise ValueError("private narration")
        record("private prompt", 55)
        transfer(
            Mock(
                request=Mock(headers={"Content-Length": "345"}),
                headers={"Content-Length": "789"},
                status_code=500,
            ),
            storage=True,
        )
        rows = spool().read_text().splitlines()
        result = aggregate(rows + ["7 private_url 88 -", "1 stage_secret 2 -", "bad"])
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["episodes"]["7"]["episode_retries"], 1)
        self.assertEqual(result["episodes"]["7"]["episode_failures"], 1)
        self.assertIn("stage_voice", result["episodes"]["7"])
        self.assertEqual(result["totals"]["storage_in"], 789)
        self.assertEqual(result["totals"]["storage_out"], 345)
        self.assertEqual(result["totals"]["http_failures"], 1)

    @patch("core.shared.ai_quota.transaction")
    def test_actual_replaces_estimate_and_refund_excluded(self, transaction):
        transaction.return_value = True
        for key, provider in zip("abcd", ("groq", "gemini", "cloudflare", "groq")):
            record(provider, 200, key * 32)
        ai_quota.settle("a" * 32, {"usage": {"total_tokens": 34}})
        ai_quota.settle("a" * 32, {"usage": {"total_tokens": 34}})
        ai_quota.refund("d" * 32)
        data = aggregate(spool().read_text().splitlines())
        self.assertEqual(
            data["totals"],
            {
                "groq_calls": 1,
                "groq_tokens": 34,
                "gemini_calls": 1,
                "gemini_estimated_tokens": 200,
                "cloudflare_calls": 1,
                "estimated_neurons": 200,
            },
        )
        self.assertNotIn("a" * 32, json.dumps(data))

    def test_persistence_retries_conflicts_and_deduplicates(self):
        day = date(2026, 12, 31)
        other = merge({}, day, "1:1", report())
        db = Mock()
        db.read.side_effect = [None, dict(other, rev="r1"), dict(other, rev="r2")]
        db.set.side_effect = [RuntimeError("HTTP 409"), None, "r3"]
        with patch("core.monitoring.performance.time.sleep"):
            state = persist(db, report("zinker"), "2:1", day)
        self.assertEqual(state["minutes"], 10)
        self.assertEqual(
            set(state["days"]["31"]["channels"]), {"tiny_genius", "zinker"}
        )
        self.assertIsNone(merge(state, day, "2:1", report()))
        state = merge(state, day, "2:2", report())
        self.assertEqual(state["minutes"], 15)
        state = merge(state, date(2027, 1, 1), "3:1", report())
        self.assertEqual(state["minutes"], 5)
        self.assertIsNone(merge(state, day, "4:1", report()))

    def test_full_days_only_and_bounded_details(self):
        state = {}
        for day in range(1, 6):
            state = merge(state, date(2027, 1, day), str(day), report(minutes=60))
            if day < 5:
                self.assertIsNone(state["projected_minutes"])
        self.assertEqual(state["projected_minutes"], 1860)
        for i in range(40):
            state = merge(state, date(2027, 1, 5), "job" + str(i), report())
        self.assertEqual(len(state["recent"]), 24)
        self.assertEqual(state["minutes"], 500)
        state = merge(state, date(2027, 1, 8), "gap", report())
        self.assertIsNone(state["projected_minutes"])

    @patch("core.ci.cloud_state.connection")
    def test_aggregate_cleanup_and_bonus_only_signal(self, connection):
        record("media_out", 123)
        with patch(
            "core.monitoring.performance.persist",
            return_value={"minutes": 720, "projected_minutes": 1845},
        ) as save:
            finish()
        self.assertFalse(spool().exists())
        self.assertEqual(save.call_args.args[1]["totals"]["media_out"], 123)
        self.assertIn(
            "DEFER_BONUS_FORECAST=1",
            Path(os.environ["GITHUB_ENV"]).read_text().splitlines(),
        )
        self.assertNotIn(
            "media_out", Path(os.environ["GITHUB_STEP_SUMMARY"]).read_text()
        )

    def test_long_episode_attribution_and_scope_reset(self):
        @episode_stage("long_art")
        def render(ep):
            record("media_out", 30)
            return True

        self.assertTrue(render(ep={"episode_id": 13}))
        record("media_out", 11)
        result = aggregate(spool().read_text().splitlines())
        self.assertEqual(result["episodes"]["13"]["media_out"], 30)
        self.assertIn("stage_long_art", result["episodes"]["13"])
        self.assertEqual(result["totals"]["media_out"], 41)

    def test_disabled_outside_actions(self):
        with patch.dict(os.environ, GITHUB_ACTIONS="false"):
            with episode_scope({"episode_id": 99}):
                record("media_out", 12)
            finish()
        self.assertFalse(spool().exists())

    def test_usage_stays_with_reserving_episode_after_async_settlement(self):
        ticket = "a" * 32
        with episode_scope({"episode_id": 42}):
            record("groq", 300, ticket)
            record("cloudflare", 200, "b" * 32)
        record("settled", 71, ticket)
        result = aggregate(spool().read_text().splitlines())
        self.assertEqual(result["episodes"]["42"]["groq_tokens"], 71)
        self.assertEqual(result["episodes"]["42"]["estimated_neurons"], 200)
        self.assertNotIn("groq_estimated_tokens", result["totals"])

    def test_forecast_resumes_three_days_after_gap(self):
        state = {}
        for day in (1, 3, 4, 5, 6):
            state = merge(state, date(2027, 1, day), str(day), report(minutes=60))
        self.assertEqual(state["projected_minutes"], 1800)

    def test_history_only_counts_matching_main_attempts(self):
        today = date(2027, 1, 6)
        timers = {
            "tiny_genius": dict(
                month="2027-01", jobs={"10:1": 4, "11:1": 3, "12:1": 3, "13:1": 7}
            ),
            "zinker": dict(month="2027-01", jobs={"13:1": 7}),
        }
        run = dict(
            headBranch="main",
            status="completed",
            databaseId=10,
            attempt=1,
            updatedAt="2027-01-05T12:00:00Z",
            conclusion="failure",
            workflowName="Tiny Genius",
            displayTitle="private title",
        )
        runs = [
            run,
            run,
            dict(run, databaseId=11, attempt=2),
            dict(run, databaseId=12, headBranch="pr"),
            dict(run, databaseId=13),
        ]
        state = backfill({}, timers, runs, today)
        self.assertEqual(state["minutes"], 4)
        self.assertEqual(
            state["days"]["5"]["channels"]["tiny_genius"]["failed_jobs"], 1
        )
        self.assertNotIn("private title", json.dumps(state))
        self.assertIs(backfill(state, timers, runs, today), state)
        detailed = merge(state, today, "20:1", report())
        public = summary(detailed)
        self.assertNotIn("10:1", json.dumps(public))
        self.assertEqual(public["channels"]["tiny_genius"]["jobs"], 2)
        self.assertEqual(public["channels"]["tiny_genius"]["instrumented_jobs"], 1)
        db = Mock()
        db.read.return_value = None
        reconcile(db, timers, runs, today)
        db.set.assert_not_called()
        db.set.return_value = None
        with self.assertRaisesRegex(RuntimeError, "Concurrent"):
            reconcile(db, timers, runs, today, apply=True)

    @patch("core.ci.cloud_state.connection")
    def test_shared_analytics_run_counts_both_channels_once(self, connection):
        db = connection.return_value
        state = {}
        db.read.side_effect = lambda *args: state.copy()

        def save(name, data, rev):
            state.update(data)
            return "saved"

        db.set.side_effect = save
        for channel in ("tiny_genius", "zinker", "tiny_genius"):
            with patch.dict(
                os.environ, AI_CHANNEL=channel, METRICS_ACTION="sunday_analytics"
            ):
                finish()
        self.assertEqual(len(state["seen"]), 2)
        self.assertEqual(set(summary(state)["channels"]), {"tiny_genius", "zinker"})
        self.assertEqual(db.set.call_count, 2)
        today = date.fromisoformat(state["month"] + "-01")
        timers = {"zinker": {"month": state["month"], "jobs": {"12:1": 4}}}
        run = dict(
            headBranch="main",
            status="completed",
            databaseId=12,
            attempt=1,
            updatedAt=str(today) + "T12:00:00Z",
            conclusion="success",
            workflowName="Weekly Channel Report",
            displayTitle="zinker / " + str(today),
        )
        self.assertIs(backfill(state, timers, [run], today), state)
