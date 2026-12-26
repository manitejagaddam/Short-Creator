"""Unit tests for PR G2: Zinker immediate single-retry draft rotation and watchdog pagination note."""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.ci import watchdog
from core.ci.watchdog import IST, VERIFY_DELIVERY_STEP, load_channel_spec, run_probe
from core.shared.quota_ledger import YouTubeQuotaLedger
from zinker import long_episode as zk_le
from zinker import long_runner as zk_lr


def _make_zinker_runner(folder: Path, now: dt.datetime) -> SimpleNamespace:
    return SimpleNamespace(
        now=lambda: now,
        repo_root=folder,
        store=Mock(can_write=lambda: False),
        quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: now),
        log_event=Mock(),
        cfg=SimpleNamespace(
            slug="zinker",
            extra={"long_max_images_per_day": 12},
            paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
            quotas=SimpleNamespace(cloudflare_neurons_day=10000, cloudflare_neurons_per_image=200),
        ),
    )


def _valid_story(title: str = "Campus Queue Mixup") -> dict:
    scenes = [
        {
            "id": i,
            "narration": f"Line {i}",
            "image_prompt": "Wide widescreen 16:9 watercolour stickman frame at the college gate " * 2,
        }
        for i in range(1, 13)
    ]
    return {"title": title, "hook": "Wrong queue.", "scenes": scenes}


def _iso_utc(year: int, month: int, day: int, hour_ist: int, minute_ist: int = 0) -> str:
    local = dt.datetime(year, month, day, hour_ist, minute_ist, tzinfo=IST)
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_run(
    run_id: int,
    year: int,
    month: int,
    day: int,
    hour_ist: int,
    minute_ist: int = 0,
    *,
    title: str = "run_catchup",
    conclusion: str = "success",
) -> dict:
    return {
        "id": run_id,
        "event": "schedule",
        "created_at": _iso_utc(year, month, day, hour_ist, minute_ist),
        "status": "completed",
        "conclusion": conclusion,
        "display_title": title,
    }


def _watchdog_env() -> dict[str, str]:
    return {
        "GH_REPO": "manitejagaddam/tiny-genius-shorts",
        "ACCOUNTING_URL": "https://tg-project.supabase.co",
        "ACCOUNTING_KEY": "sb_secret_accounting_token_123456",
        "CHANNEL_SUPABASE_URL": "https://tg-project.supabase.co",
        "CHANNEL_SUPABASE_KEY": "sb_secret_channel_token_654321",
    }


def _base_watchdog_http(channel: str = "tiny_genius"):
    spec = load_channel_spec(channel)
    slot_ids = [s for s, _ in spec.slots]
    today = "2026-12-26"
    yesterday = "2026-12-25"

    def http_json(method, url, key, path, **kwargs):
        params = kwargs.get("params") or {}
        if path == "/rest/v1/studio_config" and params.get("id") == f"eq.ready-v1-{channel}":
            return [
                {
                    "config": {
                        "days": {today: True, yesterday: True},
                        "counts": {today: spec.daily_quota, yesterday: spec.daily_quota},
                        "published_slots": {today: slot_ids, yesterday: slot_ids},
                    }
                }
            ]
        if path.endswith("/delivery.json"):
            return {
                today: spec.daily_quota,
                yesterday: spec.daily_quota,
                "slots": {today: slot_ids, yesterday: slot_ids},
            }
        if path == f"/rest/v1/{spec.config_table}" and params.get("id") == "eq.long-priority-v1":
            return [{"config": {"channel": channel, "day": today, "run": "102"}}]
        if "/storage/v1/object/list/" in path:
            return []
        raise AssertionError(f"Unexpected HTTP {method} {url}{path} {params}")

    return http_json


class TestZinkerImmediateDraftRotation(unittest.TestCase):
    def test_ttl_expired_quarantines_cools_down_and_rotates_once_to_new_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            data_path.write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode_id": 1,
                                "status": "drafting",
                                "title": "Expired Campus Story",
                                "topic_reference": {"title": "Expired Campus Story"},
                                "draft_created_at": (now - dt.timedelta(hours=50)).isoformat(),
                                "draft_story_bible": {"title": "Expired Campus Story"},
                                "draft_acts": {"act1": {"scenes": []}},
                                "draft_attempts": 1,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            runner = _make_zinker_runner(folder, now)
            seen_history_titles: list[str] = []

            def fake_long_topic(category, history, day):
                seen_history_titles.extend(str(h.get("title") or "") for h in history if isinstance(h, dict))
                return {"title": "Fresh Canteen Mixup", "score": 9.1, "url": "https://example.org/canteen"}

            prep_result = {
                "channel": "zinker",
                "mode": "long_prep",
                "ok": True,
                "episode_id": 2,
                "status": "rendering_day_1",
                "staged_images": 4,
            }
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                patch("core.topics.long_topic", side_effect=fake_long_topic) as topic_mock,
                patch.object(zk_lr, "generate_long_story", return_value=_valid_story("Fresh Canteen Mixup")) as gen_mock,
                patch.object(zk_lr, "_prep_one_batch", return_value=dict(prep_result)) as prep_mock,
                patch.object(zk_lr, "gather_long_episode_context", return_value={"recommended_hook_framework": "rule_of_three_twist", "daily_context_block": ""}),
            ):
                res = zk_lr.run_long_prep(runner, allow_network=False)

            self.assertEqual(res["episode_id"], 2)
            self.assertEqual(res["rotated_from_episode_id"], 1)
            self.assertEqual(res["rotated_reason"], "draft_ttl_expired")
            topic_mock.assert_called_once()
            gen_mock.assert_called_once()
            prep_mock.assert_called_once()
            self.assertEqual(prep_mock.call_args.args[3]["episode_id"], 2)
            self.assertIn("expired campus story", seen_history_titles)

            saved = json.loads(data_path.read_text(encoding="utf-8"))
            ep1 = saved["episodes"][0]
            ep2 = saved["episodes"][1]
            self.assertTrue(ep1["quarantined"])
            self.assertEqual(ep1["draft_reason_code"], "draft_ttl_expired")
            self.assertNotIn("draft_story_bible", ep1)
            self.assertNotIn("draft_acts", ep1)
            self.assertEqual(ep2["episode_id"], 2)
            self.assertEqual(ep2["status"], "script_ready")
            self.assertEqual(saved["deferred_topics"][0]["topic_key"], "expired campus story")
            self.assertEqual(saved["deferred_topics"][0]["target_date"], "2026-12-26")
            self.assertEqual(saved["deferred_topics"][0]["reason_code"], "draft_ttl_expired")

    def test_retry_cap_quarantines_and_rotates_once_to_existing_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            data_path.write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode_id": 1,
                                "status": "drafting",
                                "title": "Capped Hostel Story",
                                "topic_reference": {"title": "Capped Hostel Story"},
                                "draft_created_at": (now - dt.timedelta(hours=2)).isoformat(),
                                "draft_story_bible": {"title": "Capped Hostel Story"},
                                "draft_acts": {"act1": {"scenes": []}},
                                "draft_attempts": 3,
                            },
                            {
                                "episode_id": 2,
                                "status": "script_ready",
                                "title": "Ready Bus Story",
                                "story_override": _valid_story("Ready Bus Story"),
                                "scenes_total": 12,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            runner = _make_zinker_runner(folder, now)
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                patch.object(zk_lr, "_create_long_episode_entry") as create_mock,
                patch.object(
                    zk_lr,
                    "_prep_one_batch",
                    return_value={"channel": "zinker", "mode": "long_prep", "ok": True, "episode_id": 2},
                ) as prep_mock,
            ):
                res = zk_lr.run_long_prep(runner, allow_network=False)

            create_mock.assert_not_called()
            prep_mock.assert_called_once()
            self.assertEqual(prep_mock.call_args.args[3]["episode_id"], 2)
            self.assertEqual(res["rotated_from_episode_id"], 1)
            self.assertEqual(res["rotated_reason"], "draft_retry_cap")

            saved = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["episodes"][0]["quarantined"])
            self.assertEqual(saved["episodes"][0]["draft_reason_code"], "draft_retry_cap")
            self.assertEqual(saved["deferred_topics"][0]["topic_key"], "capped hostel story")
            self.assertEqual(saved["deferred_topics"][0]["reason_code"], "draft_retry_cap")

    def test_no_loop_when_second_candidate_also_fails_quarantine(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            data_path.write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode_id": 1,
                                "status": "drafting",
                                "title": "Expired First",
                                "topic_reference": {"title": "Expired First"},
                                "draft_created_at": (now - dt.timedelta(hours=50)).isoformat(),
                                "draft_attempts": 1,
                            },
                            {
                                "episode_id": 2,
                                "status": "drafting",
                                "title": "Capped Second",
                                "topic_reference": {"title": "Capped Second"},
                                "draft_created_at": (now - dt.timedelta(hours=2)).isoformat(),
                                "draft_attempts": 3,
                            },
                            {
                                "episode_id": 3,
                                "status": "script_ready",
                                "title": "Third Untouched",
                                "story_override": _valid_story("Third Untouched"),
                                "scenes_total": 12,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            runner = _make_zinker_runner(folder, now)
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                patch.object(zk_lr, "_create_long_episode_entry") as create_mock,
                patch.object(
                    zk_lr,
                    "gather_long_episode_context",
                    return_value={"recommended_hook_framework": "rule_of_three_twist", "daily_context_block": ""},
                ),
                patch.object(zk_le, "_resolve_llm_client", return_value=object()),
                patch.object(zk_le, "_client_can_call_llm", return_value=True),
            ):
                with self.assertRaisesRegex(zk_le.ZinkerScriptPostponeError, "draft_retry_cap"):
                    zk_lr.run_long_prep(runner, allow_network=False)

            create_mock.assert_not_called()
            saved = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["episodes"][0]["quarantined"])
            self.assertTrue(saved["episodes"][1]["quarantined"])
            self.assertFalse(saved["episodes"][2].get("quarantined"))
            self.assertEqual(saved["episodes"][2]["status"], "script_ready")
            self.assertEqual(
                [r["topic_key"] for r in saved["deferred_topics"]],
                ["expired first", "capped second"],
            )

    def test_protected_statuses_never_touched_on_rotation_or_explicit_ep_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            runner = _make_zinker_runner(folder, now)

            for protected in ("uploaded", "scheduled", "generated"):
                with self.subTest(protected=protected):
                    data_path.write_text(
                        json.dumps(
                            {
                                "episodes": [
                                    {
                                        "episode_id": 1,
                                        "status": protected,
                                        "title": f"Keep {protected}",
                                    },
                                    {
                                        "episode_id": 2,
                                        "status": "drafting",
                                        "title": "Expired Draft",
                                        "topic_reference": {"title": "Expired Draft"},
                                        "draft_created_at": (now - dt.timedelta(hours=50)).isoformat(),
                                        "draft_attempts": 1,
                                    },
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                    # Explicit ep_id targeting a protected episode must not touch it or create a new episode.
                    with patch.object(zk_lr, "_create_long_episode_entry") as create_mock:
                        out = zk_lr.run_long_prep(runner, ep_id=1, allow_network=False)
                    self.assertEqual(out["action"], "already_completed")
                    self.assertEqual(out["status"], protected)
                    create_mock.assert_not_called()

                    # Rotating from expired ep 2 must skip protected ep 1 and create ep 3 instead.
                    with (
                        patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                        patch("core.topics.long_topic", return_value={"title": "Brand New", "score": 8.5}),
                        patch.object(zk_lr, "generate_long_story", return_value=_valid_story("Brand New")),
                        patch.object(
                            zk_lr,
                            "_prep_one_batch",
                            return_value={"channel": "zinker", "mode": "long_prep", "ok": True, "episode_id": 3},
                        ) as prep_mock,
                        patch.object(
                            zk_lr,
                            "gather_long_episode_context",
                            return_value={"recommended_hook_framework": "rule_of_three_twist", "daily_context_block": ""},
                        ),
                    ):
                        res = zk_lr.run_long_prep(runner, allow_network=False)

                    self.assertEqual(res["rotated_from_episode_id"], 2)
                    self.assertEqual(prep_mock.call_args.args[3]["episode_id"], 3)
                    saved = json.loads(data_path.read_text(encoding="utf-8"))
                    self.assertEqual(saved["episodes"][0]["status"], protected)
                    self.assertFalse(saved["episodes"][0].get("quarantined"))


class TestWatchdogPaginationIncompleteNote(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 26, 20, 0, tzinfo=IST)

    def test_pagination_cap_before_day_start_reports_history_incomplete(self):
        # Page cap stops at 2026-12-25 18:00 IST: Dec 25 did NOT reach 00:00 IST (incomplete),
        # while Dec 26 DID reach 00:00 IST (accurate "no create_scripts run seen").
        page_runs = [
            _make_run(101, 2026, 12, 26, 19, 0, title="run_catchup"),
            _make_run(102, 2026, 12, 25, 18, 0, title="run_catchup"),
        ]

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": page_runs}
            if "/jobs" in path:
                return {"jobs": [{"steps": [{"name": VERIFY_DELIVERY_STEP, "conclusion": "success"}]}]}
            return {"jobs": []}

        with (
            patch.object(watchdog, "MAX_RUN_PAGES", 1),
            patch.object(watchdog, "RUNS_PER_PAGE", 2),
        ):
            res = run_probe(
                "tiny_genius",
                env=_watchdog_env(),
                now_ist=self.NOW,
                gh_json=gh_json,
                http_json=_base_watchdog_http("tiny_genius"),
            )

        self.assertFalse(res["history_complete"])
        self.assertIn("2026-12-25: create_scripts history incomplete past 08:30 IST", res["issues"])
        self.assertNotIn("2026-12-25: no create_scripts run seen past 08:30 IST", res["issues"])
        self.assertIn("2026-12-26: no create_scripts run seen past 08:30 IST", res["issues"])

    def test_short_page_means_complete_history_and_reports_no_run_seen(self):
        # Mirrors live run 51958031948: API returned fewer runs than RUNS_PER_PAGE.
        runs = [
            _make_run(101, 2026, 12, 26, 19, 0, title="run_catchup"),
            _make_run(102, 2026, 12, 25, 20, 0, title="run_catchup"),
        ]

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": runs}
            if "/jobs" in path:
                return {"jobs": [{"steps": [{"name": VERIFY_DELIVERY_STEP, "conclusion": "success"}]}]}
            return {"jobs": []}

        res = run_probe(
            "tiny_genius",
            env=_watchdog_env(),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=_base_watchdog_http("tiny_genius"),
        )

        self.assertTrue(res["history_complete"])
        self.assertEqual(res["pages_fetched"], 1)
        self.assertIn("2026-12-25: no create_scripts run seen past 08:30 IST", res["issues"])
        self.assertNotIn("2026-12-25: create_scripts history incomplete past 08:30 IST", res["issues"])


if __name__ == "__main__":
    unittest.main()
