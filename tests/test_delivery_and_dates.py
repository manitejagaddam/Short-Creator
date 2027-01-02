"""Offline regression tests for PR D: immutable target_date, unified delivery receipts, and workflow hardening (T10-T14)."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from core.ci import cloud_state, dispatch, execution_plan, long_priority, merge_state, nightly, scheduled
from core.ci.publication_status import (
    IST,
    parse_cron_last_fire,
    receipt_status,
    report,
    require_delivery,
    slot_already_delivered,
)
from core.config import ChannelConfig, ChannelPaths, ChannelRegistry, QuotaDef, SupabaseChannelSettings
from core.pipeline.episode_sync import NEVER_MERGE_FIELDS
from core.pipeline.recovery import RecoveryMixin
from core.pipeline.scheduling import SchedulingMixin


def _fake_cfg(slug="zinker", env_prefix="ZINKER_", env=None, daily_topics=True, slots=None):
    base = Path(".")
    paths = ChannelPaths(
        root=base,
        env_file=base / ".env",
        credentials_dir=base / "creds",
        data_dir=base / "data",
        output_dir=base / "out",
        logs_dir=base / "logs",
        episodes_file=base / "episodes.json",
        playlists_file=base / "playlists.json",
        content_brain_file=base / "brain.json",
        insights_history_file=base / "insights.json",
        token_health_file=base / "token.json",
        slot_recommendations_file=base / "recs.json",
        scripts_file=base / "scripts.json",
    )
    if slots is None:
        slots = {"evening_2000": SimpleNamespace(key="evening_2000", time_ist="20:00", cron_utc="30 14 * * *")}
    return ChannelConfig(
        slug=slug,
        display_name=slug,
        creative_plugin=slug,
        timezone="Asia/Kolkata",
        launch_start_date="2026-12-08",
        daily_quota=3,
        min_gap_minutes=120,
        slots=slots,
        upload_targets=("yt", "ig"),
        video_duration_range=(10.0, 90.0),
        youtube_channel_id="",
        youtube_category_id="24",
        made_for_kids=False,
        default_privacy="public",
        env_prefix=env_prefix,
        quotas=QuotaDef(),
        supabase=SupabaseChannelSettings(),
        paths=paths,
        env=dict(env or {}),
        extra={"daily_topics": daily_topics},
    )


class TestDeliveryAndDates(unittest.TestCase):
    # ------------------------------------------------------------------
    # T10: Cron-derived immutable target_date & max-lag guard
    # ------------------------------------------------------------------
    def test_t10_parse_cron_last_fire_cross_midnight(self):
        # Dec 26 00:54 IST (Dec 25 19:24 UTC) for TG slot_5_1900 retry (20:00 IST = 14:30 UTC)
        tg_now = dt.datetime(2026, 12, 26, 0, 54, tzinfo=IST)
        fire_utc, fire_ist_date, lag = parse_cron_last_fire("30 13,14 * * *", now=tg_now)
        self.assertEqual(fire_utc, dt.datetime(2026, 12, 25, 14, 30, tzinfo=dt.timezone.utc))
        self.assertEqual(fire_ist_date, dt.date(2026, 12, 25))
        self.assertEqual(lag, 294)

        # Dec 26 01:32 IST (Dec 25 20:02 UTC) for Zinker evening_2000 retry (21:00 IST = 15:30 UTC)
        zk_now = dt.datetime(2026, 12, 26, 1, 32, tzinfo=IST)
        _, fire_ist_date, lag = parse_cron_last_fire("30 14,15 * * *", now=zk_now)
        self.assertEqual(fire_ist_date, dt.date(2026, 12, 25))
        self.assertEqual(lag, 272)

        # Dec 26 03:09 IST for Zinker long_step (22:20 IST = 16:50 UTC)
        long_now = dt.datetime(2026, 12, 26, 3, 9, tzinfo=IST)
        _, fire_ist_date, lag = parse_cron_last_fire("50 16 * * *", now=long_now)
        self.assertEqual(fire_ist_date, dt.date(2026, 12, 25))
        self.assertEqual(lag, 289)

        # Unsupported/empty cron returns None cleanly
        self.assertIsNone(parse_cron_last_fire(""))
        self.assertIsNone(parse_cron_last_fire("*/5 17 * * *"))

        # Sunday weekly crons (dow 0 and 7 normalized to 0)
        wed_now = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.timezone.utc)
        for expr, expected_hm in (("0 0 * * 0", (0, 0)), ("55 15 * * 0", (15, 55)), ("40 17 * * 0", (17, 40)), ("40 17 * * 7", (17, 40))):
            fire, fire_date, lag = parse_cron_last_fire(expr, now=wed_now)
            self.assertEqual(fire, dt.datetime(2026, 12, 27, expected_hm[0], expected_hm[1], tzinfo=dt.timezone.utc))
            self.assertEqual(fire_date, fire.astimezone(IST).date())
            self.assertGreaterEqual(lag, 0)

    def test_t10_execution_plan_lag_guard_and_late_outcomes(self):
        def _frozen_dt_cls(target_now):
            class _FrozenDT(dt.datetime):
                @classmethod
                def now(cls, tz=None):
                    return target_now.astimezone(tz) if tz else target_now
            return _FrozenDT

        fake_now = dt.datetime(2026, 12, 26, 0, 54, tzinfo=IST)
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            env = {
                "EVENT_NAME": "schedule",
                "INPUT_CHANNEL": "tiny_genius",
                "INPUT_ACTION": "run_catchup",
                "INPUT_SLOT": "slot_5_1900",
                "INPUT_SCHEDULE": "30 13,14 * * *",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            frozen = _frozen_dt_cls(fake_now)
            with (
                patch.object(dt, "datetime", frozen),
                patch("core.ci.execution_plan.already_delivered", return_value=True) as delivered,
            ):
                self.assertEqual(execution_plan.plan(env), "skip")
                delivered.assert_called_once_with(
                    "tiny_genius", "slot_5_1900", target_date=dt.date(2026, 12, 25)
                )
            self.assertIn("outcome=late_already_delivered", summary.read_text(encoding="utf8"))

            summary2 = Path(tmp) / "summary2.md"
            env2 = dict(env, GITHUB_STEP_SUMMARY=str(summary2))
            with (
                patch.object(dt, "datetime", frozen),
                patch("core.ci.execution_plan.already_delivered", return_value=False),
            ):
                self.assertEqual(execution_plan.plan(env2), "skip")
            text2 = summary2.read_text(encoding="utf8")
            self.assertIn("outcome=late_missed_window", text2)
            self.assertIn("target_date=2026-12-25", text2)

            # Lagged long_step backup cron also skips with late_missed_window
            summary3 = Path(tmp) / "summary3.md"
            long_now = dt.datetime(2026, 12, 26, 3, 9, tzinfo=IST)
            env3 = {
                "EVENT_NAME": "schedule",
                "INPUT_CHANNEL": "zinker",
                "INPUT_ACTION": "long_step",
                "INPUT_SCHEDULE": "50 16 * * *",
                "GITHUB_STEP_SUMMARY": str(summary3),
            }
            with patch.object(dt, "datetime", _frozen_dt_cls(long_now)):
                self.assertEqual(execution_plan.plan(env3), "skip")
            self.assertIn("outcome=late_missed_window", summary3.read_text(encoding="utf8"))

            # Lagged create_scripts backup cron also skips with late_missed_window
            summary4 = Path(tmp) / "summary4.md"
            scripts_now = dt.datetime(2026, 12, 26, 14, 0, tzinfo=IST)
            env4 = {
                "EVENT_NAME": "schedule",
                "INPUT_CHANNEL": "tiny_genius",
                "INPUT_ACTION": "create_scripts",
                "INPUT_SCHEDULE": "17 0,2 * * *",
                "GITHUB_STEP_SUMMARY": str(summary4),
            }
            with patch.object(dt, "datetime", _frozen_dt_cls(scripts_now)):
                self.assertEqual(execution_plan.plan(env4), "skip")
            self.assertIn("outcome=late_missed_window", summary4.read_text(encoding="utf8"))

    def test_t10_long_priority_stamps_logical_target_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "AI_CHANNEL": "zinker",
                "INPUT_ACTION": "long_step",
                "GITHUB_ACTIONS": "true",
                "RUNNER_TEMP": tmp,
                "GITHUB_RUN_ID": "51851858649",
                "TARGET_DATE": "2026-12-25",
            }
            with patch.dict(os.environ, env, clear=False):
                long_priority.checkpoint({"status": "uploaded"})
            marker = json.loads((Path(tmp) / "long-priority.json").read_text(encoding="utf8"))
            self.assertEqual(marker["day"], "2026-12-25")
            self.assertEqual(marker["channel"], "zinker")

    def test_t10_dispatch_propagates_target_date(self):
        for action in ("publish_next", "nightly", "sunday_analytics", "prepare_script_batch", "trend_daily"):
            env = {"INPUT_CHANNEL": "zinker", "INPUT_ACTION": action, "TARGET_DATE": "2026-12-25"}
            call = dispatch.commands(env)[0]
            self.assertIn("--date", call, action)
            self.assertEqual(call[call.index("--date") + 1], "2026-12-25", action)

        call_fin = dispatch.commands(
            {"INPUT_CHANNEL": "tiny_genius", "INPUT_ACTION": "finish_long", "INPUT_EP": "4", "TARGET_DATE": "2026-12-25"}
        )[0]
        self.assertIn("--date", call_fin)
        self.assertEqual(call_fin[call_fin.index("--date") + 1], "2026-12-25")

        seen_env = []
        fake_runner = Mock()
        fake_cfg = _fake_cfg("tiny_genius", "")
        with (
            patch("core.runner.ChannelRegistry.load", return_value=fake_cfg),
            patch("core.runner.ChannelRegistry.load_all", return_value=[fake_cfg]),
            patch("core.runner._resolve_plugin_class", return_value=Mock()),
            patch("core.runner.BasePipelineRunner", return_value=fake_runner),
            patch(
                "tinygenius.long_runner.run_long_step",
                side_effect=lambda *a, **kw: seen_env.append(os.environ.get("TARGET_DATE")) or {"ok": True},
            ),
            patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("TARGET_DATE", None)
            dispatch.prepare_long_script("tiny_genius", target_date="2026-12-25")
            self.assertEqual(seen_env, ["2026-12-25"])
            self.assertNotIn("TARGET_DATE", os.environ)

    def test_t10_publish_counter_and_nightly_use_logical_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "zinker" / "data"
            data_dir.mkdir(parents=True)
            rows = [
                {
                    "episode_id": 1,
                    "slot": "evening_2000",
                    "scheduled_date": "2026-12-25",
                    "status": "uploaded",
                    "youtube_url": "https://youtu.be/ep1",
                    "youtube_uploaded_at": "2026-12-25T20:10:00+05:30",
                    "ig_media_id": "ig1",
                },
                {
                    # Prior-day row only touched on Dec 25 via last_uploaded_at must not fill Dec 25 slot
                    "episode_id": 2,
                    "slot": "morning_0900",
                    "scheduled_date": "2026-12-24",
                    "status": "uploaded",
                    "youtube_url": "https://youtu.be/ep2",
                    "youtube_uploaded_at": "2026-12-24T09:10:00+05:30",
                    "last_uploaded_at": "2026-12-25T01:00:00+05:30",
                    "ig_media_id": "ig2",
                },
            ]
            (data_dir / "stickman_episodes.json").write_text(json.dumps({"episodes": rows}), encoding="utf8")
            db = Mock(folder="zinker", channel="zinker", tracker="stickman_episodes.json")
            ledger = Mock()
            ledger.read.return_value = None
            ledger.set.return_value = "rev1"
            with (
                patch.object(cloud_state, "connection", return_value=ledger),
                patch("core.shared.ai_quota._shorts_ready_on", return_value=True),
            ):
                cloud_state.publish_counter(db, root, target_date="2026-12-25")
            payload = json.loads(db.object.call_args.args[1])
            self.assertEqual(payload["slots"]["2026-12-25"], ["evening_2000"])
            self.assertEqual(payload["slots"]["2026-12-24"], ["morning_0900"])

        # nightly.delivered uses optional=True and handles missing ready-v1-<channel>
        ledger_missing = Mock()
        ledger_missing.read.return_value = None
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"AI_QUOTA_STORE": "supabase", "AI_CHANNEL": "zinker"}),
            patch.object(cloud_state, "connection", return_value=ledger_missing),
        ):
            zk_path = Path(tmp) / "zinker" / "data" / "stickman_episodes.json"
            zk_path.parent.mkdir(parents=True)
            zk_path.write_text(json.dumps({"episodes": []}), encoding="utf8")
            self.assertFalse(nightly.delivered(dt.date(2026, 12, 25), Path(tmp)))
            ledger_missing.read.assert_called_once_with("ready-v1-tiny_genius", optional=True)

        # nightly.nightly rejects crossed-midnight logical target_date
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 26, 23, 5, tzinfo=IST)
        with patch.object(nightly, "publish") as pub:
            self.assertIn("Outside", nightly.nightly(runner, target_date="2026-12-25"))
            pub.assert_not_called()

    # ------------------------------------------------------------------
    # T11: Unified delivery predicate across gate, scheduler, verifier
    # ------------------------------------------------------------------
    def test_t11_unified_delivery_predicate_agrees_identically(self):
        target = dt.date(2026, 12, 25)
        prior_uploaded_today = [
            {
                "episode_id": 54,
                "slot": "evening_2000",
                "scheduled_date": "2026-12-24",
                "status": "uploaded",
                "youtube_url": "https://youtu.be/ep54",
                "youtube_uploaded_at": "2026-12-25T01:10:00+05:30",
                "last_uploaded_at": "2026-12-25T01:12:00+05:30",
                "ig_media_id": "ig54",
            }
        ]
        # All three agree: delivered on Dec 25!
        self.assertTrue(slot_already_delivered(prior_uploaded_today, target, "evening_2000"))
        require_delivery(prior_uploaded_today, target, "evening_2000")
        with patch("pathlib.Path.read_text", return_value=json.dumps({"episodes": prior_uploaded_today})):
            self.assertTrue(execution_plan.already_delivered("zinker", "evening_2000", target_date=target))

        # Prior-day row uploaded on Dec 24 (only last_uploaded_at touched Dec 25) -> ALL say NOT delivered for Dec 25
        prior_ig_retry = [
            {
                "episode_id": 55,
                "slot": "evening_2000",
                "scheduled_date": "2026-12-24",
                "status": "uploaded",
                "youtube_url": "https://youtu.be/ep55",
                "youtube_uploaded_at": "2026-12-24T20:10:00+05:30",
                "last_uploaded_at": "2026-12-25T00:30:00+05:30",
                "ig_media_id": "ig55",
            }
        ]
        self.assertFalse(slot_already_delivered(prior_ig_retry, target, "evening_2000"))
        with self.assertRaisesRegex(RuntimeError, "matched=False"):
            require_delivery(prior_ig_retry, target, "evening_2000")
        with patch("pathlib.Path.read_text", return_value=json.dumps({"episodes": prior_ig_retry})):
            self.assertFalse(execution_plan.already_delivered("zinker", "evening_2000", target_date=target))

        # Date-scoped Instagram receipt: stale ig_uploaded_at rejected
        stale_ig = {
            "episode_id": 56,
            "slot": "evening_2000",
            "scheduled_date": "2026-12-20",
            "status": "uploaded",
            "youtube_url": "https://youtu.be/ep56",
            "youtube_uploaded_at": "2026-12-25T02:00:00+05:30",
            "instagram_url": "https://instagram.com/reel/old56",
            "ig_uploaded_at": "2026-12-20T21:00:00+05:30",
        }
        st = receipt_status(stale_ig, target)
        self.assertTrue(st["youtube"])
        self.assertFalse(st["instagram"])
        self.assertFalse(st["delivered"])

        # report() matches [:10] and reads daily_quota from channel.yaml
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tg_dir = root / "tinygenius" / "data"
            tg_dir.mkdir(parents=True)
            (tg_dir / "episodes_status.json").write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode_id": 1,
                                "slot": "slot_1_0730",
                                "scheduled_date": "2026-12-25T09:30:00+05:30",
                                "status": "uploaded",
                                "youtube_url": "https://youtu.be/tg1",
                                "youtube_uploaded_at": "2026-12-25T09:35:00+05:30",
                            }
                        ]
                    }
                ),
                encoding="utf8",
            )
            text = report("tiny_genius", target, root=root)
            self.assertIn("1/4", text)
            self.assertIn("#1 missing instagram", text)

    # ------------------------------------------------------------------
    # T12: Overdue postponement safety & protected rows
    # ------------------------------------------------------------------
    def test_t12_overdue_postponement_no_collision_and_protects_locked(self):
        cfg = _fake_cfg("zinker", "ZINKER_", daily_topics=True)
        ep_54 = {
            "episode_id": 54,
            "slot": "evening_2000",
            "scheduled_date": "2026-12-24",
            "status": "pending",
        }
        ep_60 = {
            "episode_id": 60,
            "slot": "evening_2000",
            "scheduled_date": "2026-12-26",
            "status": "pending",
        }
        runner = Mock(cfg=cfg, _state_ref={"episodes": [ep_54, ep_60]})
        runner.now.return_value = dt.datetime(2026, 12, 25, 22, 0, tzinfo=IST)
        runner._episode_scheduled_date.side_effect = lambda ep, ls: ep["scheduled_date"]
        runner._has_curated_script.return_value = False
        launch = dt.date(2026, 12, 8)

        RecoveryMixin._postpone_episode(runner, ep_54, "Temporary error", launch)
        self.assertEqual(ep_54["scheduled_date"], "2026-12-24")
        self.assertEqual(ep_60["scheduled_date"], "2026-12-26")

        # Same-day unscripted row won't collide onto tomorrow's active row
        ep_today = {"episode_id": 59, "slot": "evening_2000", "scheduled_date": "2026-12-25", "status": "pending"}
        runner._state_ref = {"episodes": [ep_today, ep_60]}
        RecoveryMixin._postpone_episode(runner, ep_today, "No script", launch)
        self.assertEqual(ep_today["scheduled_date"], "2026-12-25")

        # Completed, scheduled, locked, or receipted rows are never modified
        for protected in (
            {"episode_id": 1, "slot": "evening_2000", "scheduled_date": "2026-12-24", "status": "uploaded"},
            {"episode_id": 2, "slot": "evening_2000", "scheduled_date": "2026-12-24", "status": "scheduled"},
            {"episode_id": 3, "slot": "evening_2000", "scheduled_date": "2026-12-24", "status": "pending", "creator_locked": True},
            {"episode_id": 4, "slot": "evening_2000", "scheduled_date": "2026-12-24", "status": "pending", "ig_media_id": "12345"},
        ):
            before = dict(protected)
            self.assertFalse(RecoveryMixin._postpone_episode(runner, protected, "Retry", launch))
            self.assertEqual(protected, before)

    # ------------------------------------------------------------------
    # T13: JSONL outcome, state_save_failed vs receipt_missing, workflow guards, insights gate
    # ------------------------------------------------------------------
    def test_t13_scheduling_emits_sanitized_jsonl_on_exit0(self):
        class _DummyRunner(SchedulingMixin):
            def __init__(self):
                self.cfg = _fake_cfg("zinker", "ZINKER_", daily_topics=False)
                self._min_gap_override = None
                self._last_upload_at = None

            def now(self):
                return dt.datetime(2026, 12, 25, 20, 10, tzinfo=IST)

            def load_episodes(self):
                return {"episodes": []}

            def _sync_episode_edits(self, state, dry_run=False):
                return None

            def _is_quota_blocked(self, ep):
                return False

            def _process_episodes_safely(self, state, selected, **kw):
                return 0, False

            def log_event(self, *a, **kw):
                return {}

            def flush_events(self):
                return 0

        buf = io.StringIO()
        with redirect_stdout(buf):
            summary = _DummyRunner().run_catchup(target_date="2026-12-25", slot="evening_2000")
        self.assertEqual(summary["matched"], 0)
        self.assertEqual(summary["skipped_reason"], "no_matching_episode")
        payload = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertEqual(payload["event"], "pipeline_outcome")
        self.assertEqual(payload["matched"], 0)
        self.assertEqual(payload["selected_ids"], [])
        self.assertEqual(payload["skipped_reason"], "no_matching_episode")
        self.assertEqual(payload["platforms"], {"youtube": False, "instagram": False, "facebook": False})

    def test_t13_verify_delivery_distinguishes_state_save_failed(self):
        db = Mock(channel="zinker", tracker="stickman_episodes.json")
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with (
                patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
                self.assertRaisesRegex(RuntimeError, "outcome=state_save_failed"),
            ):
                cloud_state.verify_delivery(
                    db, "evening_2000", "54", target_date="2026-12-25", persist_outcome="failure"
                )
            text = summary.read_text(encoding="utf8")
            self.assertIn("state_save_failed", text)
            self.assertNotIn("receipt_missing", text)
            db.read.assert_not_called()

    def test_t13_workflow_guards_and_scheduled_exit_semantics(self):
        wf = yaml.safe_load(Path(".github/workflows/_channel_pipeline.yml").read_text(encoding="utf8"))
        steps = {s.get("name"): s for s in wf["jobs"]["run-pipeline"]["steps"]}
        self.assertEqual(steps["Prepare devotional scripts ahead within spare quota"]["id"], "series_scripts")
        self.assertIn("steps.series_scripts.outcome == 'failure'", steps["Report deferred devotional script preparation"]["if"])
        self.assertIn("success()", steps["Assemble published devotional chapters after the regular long step"]["if"])
        self.assertNotIn("!cancelled()", steps["Assemble published devotional chapters after the regular long step"]["if"])
        self.assertIn("success()", steps["Evening analytics after the publishing step"]["if"])
        self.assertEqual(steps["Save private runtime even after partial execution"]["id"], "persist")
        verify_step = steps["Verify both platform receipts for the requested Short"]
        self.assertIn("publish_next", verify_step["if"])
        self.assertIn("inputs.action == 'run_slot' && (inputs.day == '' || inputs.date != '')", verify_step["if"])
        self.assertEqual(verify_step["env"]["PERSIST_OUTCOME"], "${{ steps.persist.outcome }}")

        for fname in ("tiny_genius_pipeline.yml", "zinker_pipeline.yml"):
            caller = yaml.safe_load((Path(".github/workflows") / fname).read_text(encoding="utf8"))
            job_with = next(iter(caller["jobs"].values()))["with"]
            self.assertNotIn("schedule", job_with)
            self.assertIn("inputs.target_date", job_with["target_date"])
            self.assertIn("inputs.due_gate", job_with["due_gate"])

        # scheduled.py exits 1 for any failed subprocess, not just long_step
        with (
            patch.object(scheduled, "scheduled_calls", return_value=[["-m", "fake"]]),
            patch.object(scheduled.subprocess, "run", return_value=SimpleNamespace(returncode=2)),
            patch.object(scheduled, "report"),
            self.assertRaises(SystemExit) as ctx,
        ):
            scheduled.main("trend_daily")
        self.assertEqual(ctx.exception.code, 1)

    def test_t13_zinker_runner_gates_sync_insights_on_matched(self):
        from zinker import runner as zk_runner

        for matched, expected_calls in ((0, 0), (1, 1)):
            fake_plugin = Mock()
            fake_runner = Mock()
            fake_runner.run_catchup.return_value = {"matched": matched, "modified": False}
            fake_cfg = _fake_cfg("zinker", "ZINKER_")
            with (
                patch.object(zk_runner, "_build_zinker_runner", return_value=(fake_cfg, fake_plugin, fake_runner)),
                patch("sys.argv", ["zinker.runner", "--catch-up", "--live"]),
            ):
                zk_runner.main()
            self.assertEqual(fake_plugin.sync_insights.call_count, expected_calls)

    # ------------------------------------------------------------------
    # T14: Channel isolation, locks, NEVER_MERGE_FIELDS, merge_state, validate_tracker
    # ------------------------------------------------------------------
    def test_t14_isolation_config_and_locks(self):
        cfg = _fake_cfg(
            "zinker",
            "ZINKER_",
            env={"GEMINI_API_KEY": "tg-secret-must-not-leak", "ZINKER_GROQ_API_KEY": "zk-groq-only"},
        )
        self.assertEqual(cfg.setting("GEMINI_API_KEY"), "")
        self.assertEqual(cfg.setting("GROQ_API_KEY"), "zk-groq-only")
        self.assertEqual(QuotaDef().cloudflare_neurons_per_image, 200)
        self.assertEqual(ChannelRegistry.load("tiny_genius").quotas.cloudflare_neurons_per_image, 200)
        self.assertEqual(ChannelRegistry.load("zinker").quotas.cloudflare_neurons_per_image, 200)

        for field in (
            "ig_media_id",
            "upload_operations",
            "attempts",
            "quarantined",
            "last_error",
            "postponed_reason",
            "creator_locked",
            "relay_sha256",
            "cloudinary_public_id",
        ):
            self.assertIn(field, NEVER_MERGE_FIELDS)

        ours = {"episodes": [{"episode_id": 1, "status": "generated", "updated_at": "2026-12-26T00:00:00Z"}]}
        theirs = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "uploaded",
                    "updated_at": "2026-12-25T23:00:00Z",
                    "youtube_scheduled_at": "2026-12-25T23:05:00Z",
                    "youtube_uploaded_at": "2026-12-25T23:01:00Z",
                    "cloudinary_public_id": "pipeline/zinker/abc",
                    "relay_sha256": "deadbeef",
                    "storage_video_url": "https://res.cloudinary.com/demo/video.mp4",
                }
            ]
        }
        merged = merge_state.merge(ours, theirs, False)["episodes"][0]
        self.assertEqual(merged["status"], "uploaded")
        self.assertEqual(merged["youtube_scheduled_at"], "2026-12-25T23:05:00Z")
        self.assertEqual(merged["youtube_uploaded_at"], "2026-12-25T23:01:00Z")
        self.assertEqual(merged["cloudinary_public_id"], "pipeline/zinker/abc")
        self.assertEqual(merged["relay_sha256"], "deadbeef")
        self.assertEqual(merged["storage_video_url"], "https://res.cloudinary.com/demo/video.mp4")

        # Uploaded winner without relay_cleanup_pending must NOT resurrect retired relay fields from loser
        uploaded_winner = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "uploaded",
                    "updated_at": "2026-12-26T00:00:00Z",
                    "youtube_url": "https://youtu.be/ep1",
                }
            ]
        }
        old_relay_loser = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "uploaded",
                    "updated_at": "2026-12-25T23:00:00Z",
                    "cloudinary_public_id": "pipeline/zinker/retired",
                    "relay_sha256": "oldsha",
                    "storage_video_url": "https://res.cloudinary.com/demo/retired.mp4",
                }
            ]
        }
        merged_uploaded = merge_state.merge(uploaded_winner, old_relay_loser, False)["episodes"][0]
        self.assertNotIn("cloudinary_public_id", merged_uploaded)
        self.assertNotIn("relay_sha256", merged_uploaded)
        self.assertNotIn("storage_video_url", merged_uploaded)

        # Uploaded winner WITH relay_cleanup_pending=True still backfills relay fields so cleanup can finish
        uploaded_pending = {
            "episodes": [
                {
                    "episode_id": 1,
                    "status": "uploaded",
                    "relay_cleanup_pending": True,
                    "updated_at": "2026-12-26T00:00:00Z",
                }
            ]
        }
        merged_pending = merge_state.merge(uploaded_pending, old_relay_loser, False)["episodes"][0]
        self.assertEqual(merged_pending["cloudinary_public_id"], "pipeline/zinker/retired")
        self.assertEqual(merged_pending["relay_sha256"], "oldsha")
        self.assertEqual(merged_pending["storage_video_url"], "https://res.cloudinary.com/demo/retired.mp4")

        # Two consecutive cloud_state.save() calls preserve baseline_duplicate_slots across saves
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "zinker" / "data"
            data_dir.mkdir(parents=True)
            for fname in ("scripts.json", "long_episodes.json", "playlists.json", "content_brain.json"):
                (data_dir / fname).write_text('{"episodes":[]}', encoding="utf8")
            tracker_path = data_dir / "stickman_episodes.json"
            tracker_path.write_text(
                json.dumps(
                    {
                        "episodes": [
                            {"episode_id": 1, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                            {"episode_id": 2, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                        ]
                    }
                ),
                encoding="utf8",
            )
            db = Mock(channel="zinker", folder="zinker", tracker="stickman_episodes.json")
            db.put_blob.side_effect = [
                {"keys": ["state/s1/0000.bin"], "sha256": "sha1"},
                {"keys": ["state/s2/0000.bin"], "sha256": "sha2"},
            ]
            db.set.side_effect = ["r2", "r3"]
            db.read.side_effect = [
                {"rev": "r2", "current": {"keys": ["state/s1/0000.bin"], "sha256": "sha1"}},
                {"rev": "r3", "current": {"keys": ["state/s2/0000.bin"], "sha256": "sha2"}},
            ]
            initial_marker = {
                "rev": "r1",
                "current": {"sha256": "old"},
                "baseline_duplicate_slots": {"stickman_episodes.json": [["2026-12-20", "evening_2000"]]},
            }
            with patch.object(cloud_state, "publish_counter"):
                after_save_1 = cloud_state.save(db, root, initial_marker)
                self.assertEqual(
                    after_save_1["baseline_duplicate_slots"]["stickman_episodes.json"],
                    [["2026-12-20", "evening_2000"]],
                )
                tracker_path.write_text(
                    json.dumps(
                        {
                            "episodes": [
                                {"episode_id": 1, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                                {"episode_id": 2, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                                {"episode_id": 3, "scheduled_date": "2026-12-26", "slot": "evening_2000"},
                                {"episode_id": 4, "scheduled_date": "2026-12-26", "slot": "evening_2000"},
                            ]
                        }
                    ),
                    encoding="utf8",
                )
                with self.assertRaisesRegex(ValueError, "2026-12-26"):
                    cloud_state.save(db, root, after_save_1)

        # validate_tracker warns on legacy duplicates, rejects only NEW duplicates on write
        tracker = {
            "episodes": [
                {"episode_id": 1, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                {"episode_id": 2, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
            ]
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            dupes = cloud_state.validate_tracker(tracker, "stickman_episodes.json")
        self.assertIn(("2026-12-20", "evening_2000"), dupes)
        self.assertIn("::warning::duplicate_slot_row", buf.getvalue())
        # Baseline duplicate allowed on write
        cloud_state.validate_tracker(
            tracker,
            "stickman_episodes.json",
            reject_duplicate_slots=True,
            existing_duplicate_slots=[("2026-12-20", "evening_2000")],
        )
        # Newly added duplicate rejected
        tracker["episodes"].extend(
            [
                {"episode_id": 3, "scheduled_date": "2026-12-26", "slot": "evening_2000"},
                {"episode_id": 4, "scheduled_date": "2026-12-26", "slot": "evening_2000"},
            ]
        )
        with self.assertRaisesRegex(ValueError, "2026-12-26"):
            cloud_state.validate_tracker(
                tracker,
                "stickman_episodes.json",
                reject_duplicate_slots=True,
                existing_duplicate_slots=[("2026-12-20", "evening_2000")],
            )

        # zinker_originals.yml: check job off write lock + no save; originals job keeps lock + guards save + constraints
        orig_wf = yaml.safe_load(Path(".github/workflows/zinker_originals.yml").read_text(encoding="utf8"))
        self.assertNotIn("concurrency", orig_wf["jobs"]["check"])
        check_runs = "\n".join(s.get("run", "") for s in orig_wf["jobs"]["check"]["steps"])
        self.assertNotIn("cloud_state save", check_runs)
        self.assertIn("-c constraints-linux-py312.txt", check_runs)
        self.assertIn("pip check", check_runs)

        orig_job = orig_wf["jobs"]["originals"]
        self.assertEqual(orig_job["concurrency"]["group"], "zinker-pipeline")
        orig_steps = {s.get("name", s.get("id", "")): s for s in orig_job["steps"]}
        self.assertIn("steps.credentials.outcome == 'success'", orig_steps["Save private runtime"]["if"])
        self.assertIn("-c constraints-linux-py312.txt", orig_steps["Install without an Actions cache"]["run"])
        self.assertIn("pip check", orig_steps["Install without an Actions cache"]["run"])


if __name__ == "__main__":
    unittest.main()
