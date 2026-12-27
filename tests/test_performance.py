import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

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
