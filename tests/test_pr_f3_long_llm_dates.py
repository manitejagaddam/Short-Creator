"""Comprehensive offline tests for PR F3: drafting status, logical dates, checkpoints, web_search, Stage C, and llm_router."""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core import long_helpers as lh
from core import topics
from core.ci import merge_state
from core.long_episode_store import LongEpisodeStoreMixin
from core.shared import ai_quota, llm_router
from core.shared import web_search as ws
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.llm_router import LLMClient, LLMConfig
from core.shared.quota_ledger import YouTubeQuotaLedger
from tinygenius import long_episode as tg_le
from tinygenius import long_runner as tg_lr
from tinygenius import series_scripts as tg_ss
from zinker import long_episode as zk_le
from zinker import long_runner as zk_lr


def _make_resp(status_code: int, payload: dict, *, ok: bool | None = None, headers: dict | None = None):
    resp = Mock()
    resp.status_code = status_code
    resp.ok = (200 <= status_code < 300) if ok is None else ok
    resp.json.return_value = payload
    resp.text = json.dumps(payload)
    resp.headers = headers or {}
    resp.quota_deferred = False
    resp.quota_max_tokens_clamped = False
    return resp


class _DummyStore(LongEpisodeStoreMixin):
    def __init__(self, timezone: str = "Asia/Kolkata", slug: str = "tiny_genius", table: str = "episodes"):
        self.cfg = SimpleNamespace(
            slug=slug,
            display_name="Tiny Genius" if slug == "tiny_genius" else "Zinker",
            timezone=timezone,
            extra={},
            supabase=SimpleNamespace(episodes_table=table, long_episodes_table=""),
        )


class TestDraftingStatusAndMerge(unittest.TestCase):
    def test_tg_repair_short_ending_before_illustration(self):
        from tinygenius.long_episode import _ending_instruction, _ending_word_defect

        def words(n):
            return [{"narration": "word " * n}]

        prior = words(91) + words(93)
        self.assertIn("166 to 616", _ending_instruction(prior))
        self.assertIn("60 characters", _ending_instruction(prior))
        self.assertIn("166 to 616", _ending_word_defect(prior, words(84)))
        self.assertFalse(_ending_word_defect(prior, words(166)))
        self.assertFalse(_ending_word_defect(prior, words(616)))
        self.assertTrue(_ending_word_defect(prior, words(617)))

    def test_drafting_first_class_in_long_helpers_and_catalog(self):
        self.assertIn("drafting", lh.LONG_BASE_STATUSES)
        self.assertTrue(lh.is_valid_long_status("drafting"))
        self.assertTrue(lh.is_valid_long_status("DRAFTING"))
        self.assertEqual(lh.normalize_long_status("drafting"), "drafting")
        self.assertEqual(lh.normalize_long_status(" DRAFTING "), "drafting")
        self.assertLess(lh._status_rank("drafting"), lh._status_rank("script_ready"))

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "long_episodes.json"
            # drafting without scheduled_date key or with empty/null scheduled_date passes
            p.write_text(
                json.dumps({
                    "episodes": [
                        {"episode_id": 1, "status": "drafting", "title": "No Date Key"},
                        {"episode_id": 2, "status": "drafting", "title": "Empty Date", "scheduled_date": ""},
                        {"episode_id": 3, "status": "drafting", "title": "Null Date", "scheduled_date": None},
                    ]
                }),
                encoding="utf-8",
            )
            ok, msg = lh.validate_long_catalog(p)
            self.assertTrue(ok, msg)

            # non-drafting without scheduled_date fails cleanly (no KeyError crash)
            p.write_text(
                json.dumps({
                    "episodes": [
                        {"episode_id": 1, "status": "script_ready", "title": "Missing Date"},
                    ]
                }),
                encoding="utf-8",
            )
            ok2, msg2 = lh.validate_long_catalog(p)
            self.assertFalse(ok2)
            self.assertIn("Missing scheduled_date", msg2)

    def test_sanitize_long_episode_preserves_drafting_and_uses_target_date_or_tz(self):
        store = _DummyStore(timezone="Asia/Kolkata")
        with patch.dict("os.environ", {"TARGET_DATE": "2026-12-25"}, clear=False):
            row = store.sanitize_long_episode({"episode_id": 10, "status": "drafting", "title": "Draft"})
        self.assertEqual(row["status"], "drafting")
        self.assertEqual(row["scheduled_date"], "2026-12-25")

        # Incomplete episode with draft markers must not be coerced to script_ready
        with patch.dict("os.environ", {"TARGET_DATE": "2026-12-24"}, clear=False):
            row2 = store.sanitize_long_episode({
                "episode_id": 11,
                "status": "script_ready",
                "title": "Incomplete",
                "draft_created_at": "2026-12-24T01:00:00+00:00",
                "story_override": None,
            })
        self.assertEqual(row2["status"], "drafting")
        self.assertEqual(row2["scheduled_date"], "2026-12-24")

        # Without TARGET_DATE/INPUT_DATE, uses channel timezone rather than naive dt.date.today()
        fake_now = dt.datetime(2026, 12, 26, 0, 15, tzinfo=dt.timezone.utc)
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("core.long_episode_store.channel_now", return_value=fake_now) as tz_mock,
        ):
            row3 = store.sanitize_long_episode({"episode_id": 12, "status": "drafting", "title": "TZ"})
        tz_mock.assert_called_once_with("Asia/Kolkata")
        self.assertEqual(row3["scheduled_date"], "2026-12-26")

    def test_merge_state_stale_script_ready_never_clobbers_newer_drafting(self):
        self.assertLess(merge_state._long_status_rank("drafting"), merge_state._long_status_rank("script_ready"))

        # Newer drafting vs older script_ready WITH story -> drafting preserved
        ours = {
            "episodes": [{
                "episode_id": 5,
                "status": "drafting",
                "updated_at": "2026-12-26T12:00:00+00:00",
                "title": "Draft",
            }]
        }
        theirs_stale_with_story = {
            "episodes": [{
                "episode_id": 5,
                "status": "script_ready",
                "updated_at": "2026-12-26T09:00:00+00:00",
                "title": "Old",
                "story_override": {"scenes": [{"id": 1}]},
            }]
        }
        merged = merge_state.merge(ours, theirs_stale_with_story, is_long=True)
        self.assertEqual(merged["episodes"][0]["status"], "drafting")

        # Equal-ts drafting vs script_ready lacking story_override/script_override -> drafting preserved
        theirs_empty_sr = {
            "episodes": [{
                "episode_id": 5,
                "status": "script_ready",
                "updated_at": "2026-12-26T12:00:00+00:00",
                "title": "Empty SR",
            }]
        }
        merged_eq = merge_state.merge(ours, theirs_empty_sr, is_long=True)
        self.assertEqual(merged_eq["episodes"][0]["status"], "drafting")

        # Newer incomplete script_ready (no story) vs older drafting -> drafting preserved
        ours_old_draft = {
            "episodes": [{
                "episode_id": 6,
                "status": "drafting",
                "updated_at": "2026-12-26T08:00:00+00:00",
                "title": "Draft",
            }]
        }
        theirs_new_empty_sr = {
            "episodes": [{
                "episode_id": 6,
                "status": "script_ready",
                "updated_at": "2026-12-26T12:00:00+00:00",
                "title": "Empty SR",
            }]
        }
        merged_empty = merge_state.merge(ours_old_draft, theirs_new_empty_sr, is_long=True)
        self.assertEqual(merged_empty["episodes"][0]["status"], "drafting")

        # Newer complete script_ready (with story) beats older drafting
        theirs_new_real_sr = {
            "episodes": [{
                "episode_id": 6,
                "status": "script_ready",
                "updated_at": "2026-12-26T12:00:00+00:00",
                "title": "Complete SR",
                "story_override": {"scenes": [{"id": 1}]},
            }]
        }
        merged_real = merge_state.merge(ours_old_draft, theirs_new_real_sr, is_long=True)
        self.assertEqual(merged_real["episodes"][0]["status"], "script_ready")


class TestUnifiedLogicalDates(unittest.TestCase):
    def test_tg_long_runner_uses_target_date_across_next_job_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            data_path.write_text(
                json.dumps({
                    "episodes": [
                        {
                            "episode_id": 1,
                            "status": "video_ready",
                            "title": "Future Ready",
                            "scheduled_date": "2026-12-26",
                            "scenes_done": 12,
                            "scenes_total": 12,
                        },
                        {
                            "episode_id": 2,
                            "status": "rendering_day_1",
                            "title": "Active Prep",
                            "scheduled_date": "2026-12-28",
                            "scenes_done": 6,
                            "scenes_total": 12,
                        },
                    ]
                }),
                encoding="utf-8",
            )
            wall_now = dt.datetime(2026, 12, 26, 1, 0, tzinfo=dt.timezone.utc)
            ledger = CloudflareNeuronLedger(folder / "cf.json", neurons_per_image=200, now_fn=lambda: wall_now)
            runner = SimpleNamespace(
                now=lambda: wall_now,
                load_episodes=lambda **kw: {"episodes": [
                    {"episode_id": 1, "status": "generated", "scheduled_date": "2026-12-25", "slot": "s1"}
                ]},
                _uploads_done_today=lambda _: 4,
                _yt_upload_need_units=lambda: 1605,
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: wall_now),
                plugin=SimpleNamespace(get_cloudflare_ledger=lambda: ledger),
                store=Mock(can_write=lambda: False),
                redact=lambda s: s,
                cfg=SimpleNamespace(
                    slug="tiny_genius",
                    extra={"long_max_images_per_day": 8},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    get_llm_config=lambda: object(),
                ),
            )
            seen_today = {}
            orig_next = lh.next_long_job

            def spy_next(eps, today):
                seen_today["next"] = today
                return orig_next(eps, today)

            # With TARGET_DATE=2026-12-25, ep 1 (2026-12-26) is NOT due, so ep 2 is selected!
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-25"}),
                patch.object(lh, "next_long_job", side_effect=spy_next),
                patch.object(lh, "regular_shorts_complete", return_value=False),
            ):
                res = tg_lr.run_long_step(runner, dry_run=True, mode="step")
            self.assertEqual(seen_today["next"], "2026-12-25")
            self.assertEqual(res["status"], "rendering_day_1")
            self.assertTrue(res["drain"])

    def test_zinker_long_runner_honors_target_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            data_path.write_text(
                json.dumps({
                    "episodes": [{
                        "episode_id": 3,
                        "status": "video_ready",
                        "title": "Tomorrow Special",
                        "scheduled_date": "2026-12-26",
                        "scenes_total": 24,
                        "scenes_done": 24,
                    }]
                }),
                encoding="utf-8",
            )
            wall_now = dt.datetime(2026, 12, 26, 1, 0, tzinfo=dt.timezone.utc)
            runner = SimpleNamespace(
                now=lambda: wall_now,
                store=Mock(can_write=lambda: False),
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: wall_now),
                cfg=SimpleNamespace(
                    slug="zinker",
                    upload_targets=("yt",),
                    extra={"long_max_images_per_day": 12},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    quotas=SimpleNamespace(cloudflare_neurons_day=10000, cloudflare_neurons_per_image=200),
                ),
            )
            with patch.dict("os.environ", {"TARGET_DATE": "2026-12-25"}):
                pub = zk_lr.run_long_publish(runner, dry_run=True)
                step = zk_lr.run_long_step(runner, dry_run=True)
            self.assertEqual(pub["matched"], 0)
            self.assertEqual(step["action"], "waiting_schedule")

    def test_topics_cli_date_env_and_evergreen_educational_safety(self):
        # Evergreen fallback allows benign educational phrase ("Kurukshetra War") when educational=True
        fake_knowledge = {
            "epic_card": {
                "subject": "Kurukshetra War",
                "categories": ["devotional"],
                "excerpt": "The Kurukshetra War is an ancient epic conflict described in tradition.",
                "url": "https://example.org/kurukshetra",
            }
        }
        with (
            patch("core.topics.source_rows", return_value=[]),
            patch("script_creator.config.knowledge", return_value=fake_knowledge),
        ):
            edu_out = topics.fetch("devotional", set(), dt.date(2026, 12, 25), educational=True)
            non_edu_out = topics.fetch("devotional", set(), dt.date(2026, 12, 25), educational=False)
        self.assertEqual(len(edu_out), 1)
        self.assertEqual(edu_out[0]["title"], "Kurukshetra War")
        self.assertEqual(non_edu_out, [])

        # prepare() honors TARGET_DATE and explicit target_date consistently
        seen_days = []
        wall_now = dt.datetime(2026, 12, 26, 1, 0, tzinfo=dt.timezone.utc)
        cfg = SimpleNamespace(
            slug="zinker",
            creative_plugin="zinker.plugin:ZinkerPlugin",
            slots={"slot_1": SimpleNamespace(time_ist="09:00")},
            paths=SimpleNamespace(data_dir=Path(tempfile.gettempdir()) / "nonexistent_f3_topics"),
            launch_date="2026-12-20",
            extra={},
        )
        runner = SimpleNamespace(now=lambda: wall_now, cfg=cfg)
        state = {"episodes": []}

        def fake_fetch(category, used, day):
            seen_days.append(day)
            return []

        with (
            patch.dict("os.environ", {"TARGET_DATE": "2026-12-24"}),
            patch("core.topics.fetch", side_effect=fake_fetch),
            patch("core.topics.resolve_launch_start_date", return_value=dt.date(2026, 12, 20)),
            redirect_stdout(io.StringIO()),
        ):
            topics.prepare(runner, state, live=False)
            topics.prepare(runner, state, live=False, target_date="2026-12-23")
        self.assertEqual(seen_days, [dt.date(2026, 12, 24), dt.date(2026, 12, 23)])

        # CLI --date forwards to prepare(..., target_date="2026-12-22")
        fake_runner = Mock()
        fake_runner.load_episodes.return_value = {"episodes": []}
        with (
            patch.object(sys, "argv", ["topics.py", "--channel", "zinker", "--dry-run", "--date", "2026-12-22"]),
            patch("core.runner.ChannelRegistry.load", return_value=cfg),
            patch("core.runner.ChannelRegistry.load_all", return_value={}),
            patch("core.runner._resolve_plugin_class", return_value=lambda c: Mock()),
            patch("core.runner.BasePipelineRunner", return_value=fake_runner),
            patch("core.topics.prepare", return_value=[]) as prep_mock,
        ):
            topics.main()
        self.assertEqual(prep_mock.call_args.kwargs["target_date"], "2026-12-22")

    def test_series_scripts_honors_target_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            ep_file = Path(tmp) / "episodes.json"
            ep_file.write_text('{"episodes":[]}', encoding="utf-8")
            fake_cfg = SimpleNamespace(
                paths=SimpleNamespace(episodes_file=ep_file),
                get_llm_config=lambda: LLMConfig(),
            )
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-23"}),
                patch("core.runner.ChannelRegistry.load", return_value=fake_cfg),
                patch.object(tg_ss, "prepare_ahead") as pa_mock,
            ):
                tg_ss.main()
            self.assertEqual(pa_mock.call_args.args[2], dt.date(2026, 12, 23))


class TestDraftQuarantineAndReplayFix(unittest.TestCase):
    def test_tg_cross_day_draft_attempts_ttl_quarantine_and_no_double_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            data_path.write_text(
                json.dumps({
                    "episodes": [{
                        "episode_id": 4,
                        "status": "drafting",
                        "title": "Stuck Moon",
                        "topic_reference": {"title": "Stuck Moon"},
                        "draft_created_at": (now - dt.timedelta(hours=5)).isoformat(),
                        "draft_attempts": 2,
                        "draft_attempts_date": "2026-12-25",
                        "acts": {"1": {"scenes": []}},
                    }]
                }),
                encoding="utf-8",
            )
            ledger = CloudflareNeuronLedger(folder / "cf.json", neurons_per_image=200, now_fn=lambda: now)
            store = Mock(can_write=lambda: False)
            runner = SimpleNamespace(
                now=lambda: now,
                load_episodes=lambda **kw: {"episodes": []},
                _uploads_done_today=lambda _: 0,
                _yt_upload_need_units=lambda: 1605,
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: now),
                plugin=SimpleNamespace(get_cloudflare_ledger=lambda: ledger),
                store=store,
                redact=lambda s: s,
                cfg=SimpleNamespace(
                    slug="tiny_genius",
                    extra={"long_max_images_per_day": 8},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    get_llm_config=lambda: object(),
                ),
            )
            # Fail once on next day (2026-12-26) -> cross-day total becomes 3 -> quarantined + rotated!
            deferred_draft = {
                "episode_id": 4,
                "status": "drafting",
                "title": "Stuck Moon",
                "topic_reference": {"title": "Stuck Moon"},
                "draft_created_at": (now - dt.timedelta(hours=5)).isoformat(),
                "acts": {"1": {"scenes": []}},
            }
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                patch(
                    "tinygenius.long_runner.generate_long_episode",
                    side_effect=tg_le.LongDraftDeferred(
                        "missing JSON (act_2_story:truncated)",
                        draft=deferred_draft,
                        reason_code="missing_json_act_2_story:truncated",
                        has_verified_facts=True,
                        topic_title="Stuck Moon",
                    ),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "act_2_story"):
                    tg_lr.run_long_step(runner, dry_run=False, mode="script")

            saved = json.loads(data_path.read_text(encoding="utf-8"))
            ep4 = saved["episodes"][0]
            self.assertEqual(ep4["draft_attempts"], 3)
            self.assertTrue(ep4["quarantined"])
            self.assertNotIn("acts", ep4)
            self.assertEqual(saved["deferred_topics"][0]["topic_key"], "stuck moon")
            self.assertEqual(saved["deferred_topics"][0]["target_date"], "2026-12-26")

            # 48h TTL expiry also quarantines and rotates without calling generate_long_episode
            data_path.write_text(
                json.dumps({
                    "episodes": [{
                        "episode_id": 5,
                        "status": "drafting",
                        "title": "Expired Topic",
                        "topic_reference": {"title": "Expired Topic"},
                        "draft_created_at": (now - dt.timedelta(hours=50)).isoformat(),
                        "draft_attempts": 1,
                        "acts": {"1": {"scenes": []}},
                    }]
                }),
                encoding="utf-8",
            )
            with patch("tinygenius.long_runner.generate_long_episode") as gen_mock:
                res = tg_lr.run_long_step(runner, dry_run=False, mode="script")
            gen_mock.assert_not_called()
            self.assertEqual(res["deferred"], "draft_ttl_expired")
            self.assertTrue(res["quarantined"])
            saved_exp = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertTrue(saved_exp["episodes"][0]["quarantined"])
            self.assertEqual(saved_exp["deferred_topics"][0]["topic_key"], "expired topic")

        # generate_long_episode must NOT invoke on_checkpoint redundantly right before raising LongDraftDeferred
        checkpoints = []
        client = Mock()
        client.last_json_error.return_value = "truncated"
        outline = {
            "title": "Moon Q?",
            "chapters": ["A", "B", "C"],
            "queries": ["Moon sunlight reflection", "Earth natural satellite"],
        }
        rows = [
            {"title": f"M{i}", "body": f"Distinct moon evidence quote number {i} about orbits.", "href": f"https://s{i}.example/m"}
            for i in range(4)
        ]
        facts = {"facts": [{"source": i, "claim": r["body"], "quote": r["body"]} for i, r in enumerate(rows)]}
        client.generate_json.side_effect = [
            (outline, "offline"),
            (facts, "offline"),
            (None, "none"),
            (None, "none"),
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=rows):
            with self.assertRaises(tg_le.LongDraftDeferred):
                tg_le.generate_long_episode(
                    client,
                    1,
                    [],
                    [],
                    on_checkpoint=lambda d: checkpoints.append(d["last_stage"]),
                    now=dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc),
                )
        self.assertEqual(checkpoints, ["verify_facts"])

    def test_zinker_clears_draft_acts_on_critic_or_name_leak_and_quarantines_after_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            data_path.write_text('{"episodes":[]}', encoding="utf-8")
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            runner = SimpleNamespace(
                now=lambda: now,
                store=Mock(can_write=lambda: False),
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: now),
                cfg=SimpleNamespace(
                    slug="zinker",
                    extra={"long_max_images_per_day": 12},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    quotas=SimpleNamespace(cloudflare_neurons_day=10000, cloudflare_neurons_per_image=200),
                ),
            )
            fake_scenes = [
                {"id": i, "narration": f"Line {i}", "image_prompt": "Wide stickman frame " * 5}
                for i in range(1, 9)
            ]
            for reason in ("long_critic_gate_failed", "long_name_leak_blocked"):
                ep = {
                    "episode_id": 7,
                    "title": "Bad Acts",
                    "status": "drafting",
                    "draft_created_at": now.isoformat(),
                    "draft_story_bible": {"title": "Bad Acts", "hook": "H"},
                    "draft_acts": {
                        "act1": {"scenes": fake_scenes, "raw": {}},
                        "act2": {"scenes": fake_scenes, "raw": {}},
                        "act3": {"scenes": fake_scenes, "raw": {}},
                    },
                    "draft_attempts": 1,
                    "draft_attempts_date": "2026-12-25",
                }
                state = {"episodes": [ep]}
                norm_story = {"title": "Bad Acts", "hook": "H", "scenes": fake_scenes}
                critic_patch = (
                    patch.object(zk_le, "score_long_script", return_value={
                        "passed": False,
                        "overall_score": 40,
                        "min_pass_score": 85,
                        "hygiene_score": 80.0,
                        "findings": ["weak punch"],
                    })
                    if reason == "long_critic_gate_failed"
                    else patch.object(zk_le, "score_long_script", return_value={
                        "passed": True,
                        "overall_score": 95,
                        "min_pass_score": 85,
                        "hygiene_score": 100.0,
                        "findings": [],
                    })
                )
                nameless_patch = (
                    patch.object(zk_le, "_assert_story_nameless", side_effect=ValueError("name leak"))
                    if reason == "long_name_leak_blocked"
                    else patch.object(zk_le, "_assert_story_nameless", return_value=None)
                )
                fake_client = Mock(generate_json=Mock(return_value=(None, "none")))
                with (
                    patch.dict("os.environ", {"TARGET_DATE": "2026-12-26"}),
                    patch.object(zk_le, "_resolve_llm_client", return_value=fake_client),
                    patch.object(zk_le, "_client_can_call_llm", return_value=True),
                    patch.object(zk_le, "_normalize_long_story", return_value=norm_story),
                    critic_patch,
                    nameless_patch,
                ):
                    with self.assertRaisesRegex(zk_le.ZinkerScriptPostponeError, reason):
                        zk_lr._generate_story_with_checkpoint(runner, state, data_path, ep, {})
                self.assertEqual(ep["draft_acts"], {})
                self.assertEqual(ep["draft_attempts"], 2)
                self.assertEqual(ep["draft_last_stage"], "story_bible")

            # 3rd failure re-expands fresh acts (never replays broken acts), then quarantines & rotates via deferred_topics
            fake_client3 = Mock(generate_json=Mock(return_value=(None, "none")))
            with (
                patch.dict("os.environ", {"TARGET_DATE": "2026-12-27"}),
                patch.object(zk_le, "_resolve_llm_client", return_value=fake_client3),
                patch.object(zk_le, "_client_can_call_llm", return_value=True),
                patch.object(zk_le, "_expand_act_scenes", return_value=(fake_scenes, {})) as expand_mock,
                patch.object(zk_le, "_normalize_long_story", return_value={"title": "Bad Acts", "hook": "H", "scenes": fake_scenes}),
                patch.object(zk_le, "score_long_script", return_value={
                    "passed": False,
                    "overall_score": 40,
                    "min_pass_score": 85,
                    "hygiene_score": 80.0,
                    "findings": ["weak punch"],
                }),
            ):
                with self.assertRaisesRegex(zk_le.ZinkerScriptPostponeError, "long_critic_gate_failed"):
                    zk_lr._generate_story_with_checkpoint(runner, state, data_path, ep, {})
            self.assertEqual(expand_mock.call_count, 3)
            self.assertTrue(ep["quarantined"])
            self.assertEqual(ep["draft_attempts"], 3)
            self.assertEqual(state["deferred_topics"][0]["topic_key"], "bad acts")
            self.assertEqual(state["deferred_topics"][0]["target_date"], "2026-12-27")


class TestWebSearchAndSourceGate(unittest.TestCase):
    def test_pick_meta_priority_and_library_ratelimit_classification(self):
        c = ws._make_search_meta("library", "http_challenge", 0, 5)
        e = ws._make_search_meta("html", "exception", 0, 5)
        t = ws._make_search_meta("library", "timeout", 0, 5)
        h = ws._make_search_meta("html", "http_error", 0, 5)
        r = ws._make_search_meta("library", "ok_rows", 2, 5)
        em = ws._make_search_meta("html", "ok_empty", 0, 5)
        self.assertEqual(ws._pick_meta(c, e)["status"], "http_challenge")
        self.assertEqual(ws._pick_meta(t, h)["status"], "timeout")
        self.assertEqual(ws._pick_meta(r, em)["status"], "ok_rows")

        fake_mod = types.ModuleType("ddgs")

        class _RateLimitError(Exception):
            pass

        class _FakeDDGS:
            def __init__(self, timeout=12):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def text(self, *args, **kwargs):
                raise _RateLimitError("202 Ratelimit triggered")

        fake_mod.DDGS = _FakeDDGS
        with patch.dict(sys.modules, {"ddgs": fake_mod}):
            rows = ws._via_library("moon", region="in-en", timelimit=None, max_results=3, safesearch="on")
        self.assertEqual(rows, [])
        self.assertEqual(ws.get_last_search_meta()["status"], "http_challenge")

    def test_real_drop_counts_manual_html_fallthrough_shingle_threshold_and_public_suffixes(self):
        # Foreign public suffixes separated correctly
        self.assertEqual(tg_le._normalize_host("https://www.moe.gov.sg/a"), "moe.gov.sg")
        self.assertEqual(tg_le._normalize_host("https://www.moh.gov.sg/b"), "moh.gov.sg")
        self.assertEqual(tg_le._normalize_host("https://weather.gc.ca/a"), "weather.gc.ca")
        self.assertEqual(tg_le._normalize_host("https://science.gc.ca/b"), "science.gc.ca")
        self.assertEqual(tg_le._normalize_host("https://a.com.sg/x"), "a.com.sg")
        self.assertEqual(tg_le._normalize_host("https://a.or.id/x"), "a.or.id")
        self.assertEqual(tg_le._normalize_host("https://www.dost.gov.ph/x"), "dost.gov.ph")

        # Short encyclopedic lead (<8 shingles) NOT falsely dropped as syndicated duplicate
        lead1 = "The Moon orbits Earth every month and reflects light."  # 9 words -> 5 shingles
        lead2 = "The Moon orbits Earth every month during lunar cycles."  # 9 words -> 5 shingles (4 overlap!)
        seen = [(tg_le._normalized_alnum(lead1), tg_le._body_shingles(tg_le._normalized_alnum(lead1)))]
        self.assertFalse(tg_le._is_syndicated_duplicate(lead2, seen))

        # Unfiltered library rows tally drops accurately AND fall through manually to HTML when usable < 1
        lib_rows = [
            {"title": "Insecure", "body": "Plain http link.", "href": "http://example.org/a"},
            {"title": "Empty", "body": "", "href": "https://example.org/b"},
            {"title": "Unsafe", "body": "Violent protest clash news.", "href": "https://example.org/c"},
        ]

        def fake_ddg(*args, **kwargs):
            self.assertIsNone(kwargs.get("accept_fn"))
            ws._set_last_search_meta(ws._make_search_meta("library", "ok_rows", 3, 5))
            return lib_rows

        def fake_html(*args, **kwargs):
            ws._set_last_search_meta(ws._make_search_meta("html", "ok_rows", 1, 7))
            return [{"title": "NASA", "body": "Moonlight is reflected sunlight from our star.", "href": "https://nasa.gov/m"}]

        with (
            patch("tinygenius.long_episode.ddg_text", side_effect=fake_ddg),
            patch.object(ws, "_via_html", side_effect=fake_html) as html_mock,
        ):
            with self.assertRaises(ValueError) as ctx:
                tg_le.verify_facts({"queries": ["Moon sunlight reflection"]}, Mock(), category="science")
        html_mock.assert_called_once()
        msg = str(ctx.exception)
        self.assertIn("drop_non_https=1", msg)
        self.assertIn("drop_no_body=1", msg)
        self.assertIn("drop_unsafe=1", msg)
        self.assertIn("accepted=1", msg)


class TestStageCAndLLMRouter(unittest.TestCase):
    def setUp(self):
        llm_router.reset_circuit_breakers()
        self.addCleanup(llm_router.reset_circuit_breakers)

    def test_zinker_stage_c_skips_groq_when_input_plus_2500_exceeds_tpm(self):
        client = LLMClient(
            LLMConfig(
                groq_api_key="gsk_test_key",
                groq_model="openai/gpt-oss-120b",
                gemini_api_key="gem_test_key",
                gemini_model="gemini-3.5-flash-lite",
                gemini_cascade=("gemini-3.5-flash-lite",),
            )
        )
        # Build minimal candidate failing critic score so Stage C executes 1 rewrite
        scenes = [
            {
                "id": i,
                "act": 1,
                "name": f"Beat {i}",
                "narration": "The student waited near the gate and watched the rain fall slowly.",
                "image_prompt": "Wide widescreen 16:9 watercolour stickman frame showing the student holding a blue umbrella at the college gate.",
                "duration_sec": 8.0,
            }
            for i in range(1, 25)
        ]
        candidate = {"title": "Gate Mixup", "hook": "Rain arrived.", "scenes": scenes}
        called_urls = []

        def fake_post(url, **kwargs):
            called_urls.append(url)
            return _make_resp(200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}]
            })

        with (
            patch.object(zk_le, "_normalize_long_story", return_value=candidate),
            patch.object(zk_le, "score_long_script", return_value={
                "passed": False,
                "overall_score": 50,
                "min_pass_score": 85,
                "hygiene_score": 80.0,
                "findings": ["Too short"],
            }),
            patch.object(ai_quota, "tokens", return_value=6000),
            patch.object(ai_quota, "limits", return_value=SimpleNamespace(tpm=8000)),
            patch.object(ai_quota, "post", side_effect=fake_post),
        ):
            with self.assertRaisesRegex(zk_le.ZinkerScriptPostponeError, "long_critic_gate_failed"):
                zk_le.generate_long_story(
                    {"episode_id": 1, "title": "Gate Mixup", "story_override": candidate},
                    {"rubric": {"max_regen_attempts": 1}},
                    llm_client=client,
                )
        self.assertTrue(called_urls)
        self.assertTrue(all("api.groq.com" not in u for u in called_urls))
        self.assertTrue(any("generativelanguage.googleapis.com" in u for u in called_urls))

    def test_m2_m11_and_low_case_8_in_llm_router(self):
        # M11: non-empty prefix MUST NOT fall back to unprefixed keys
        cfg = LLMConfig.from_mapping(
            {
                "GROQ_API_KEY": "unpref_groq",
                "GEMINI_API_KEY": "unpref_gem",
                "GROQ_TEXT_MODEL": "unpref-model",
                "ZINKER_GEMINI_API_KEY": "pref_gem",
            },
            prefix="ZINKER_",
        )
        self.assertEqual(cfg.groq_api_key, "")
        self.assertEqual(cfg.gemini_api_key, "pref_gem")
        self.assertEqual(cfg.groq_model, llm_router.DEFAULT_GROQ_MODEL)

        # M2: Gemini MAX_TOKENS emits 0 warnings in generate_text, 0 in mid-cascade success, 1 on final failure
        gem_client = LLMClient(
            LLMConfig(
                gemini_api_key="gem_m2",
                gemini_model="gemini-3.5-flash-lite",
                gemini_cascade=("gemini-3.5-flash-lite", "gemini-3.6-flash"),
            )
        )
        trunc = _make_resp(200, {
            "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": '{"a": 1'}]}}]
        })
        ok = _make_resp(200, {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"a": 1}'}]}}]
        })

        buf_text = io.StringIO()
        with patch.object(ai_quota, "post", side_effect=[trunc, ok]), redirect_stdout(buf_text):
            txt, origin = gem_client.generate_text("hello", max_tokens=1000)
        self.assertEqual(txt, '{"a": 1}')
        self.assertEqual(origin, "gemini:gemini-3.6-flash")
        self.assertNotIn("::warning::llm_json_fail", buf_text.getvalue())

        buf_mid = io.StringIO()
        with patch.object(ai_quota, "post", side_effect=[trunc, ok]), redirect_stdout(buf_mid):
            parsed, origin = gem_client.generate_json("hello", expect_type=dict, max_tokens=1000)
        self.assertEqual(parsed, {"a": 1})
        self.assertEqual(origin, "gemini:gemini-3.6-flash")
        self.assertNotIn("::warning::llm_json_fail", buf_mid.getvalue())

        buf_fail = io.StringIO()
        with patch.object(ai_quota, "post", side_effect=[trunc, trunc]), redirect_stdout(buf_fail):
            parsed_f, origin_f = gem_client.generate_json("hello", expect_type=dict, max_tokens=1000)
        self.assertIsNone(parsed_f)
        self.assertEqual(origin_f, "none")
        self.assertEqual(buf_fail.getvalue().count("::warning::llm_json_fail"), 1)
        self.assertIn("provider=gemini reason=truncated", buf_fail.getvalue())

        # LOW Case 8: Groq finish_reason=length retry hitting quota_deferred preserves 'truncated'
        groq_client = LLMClient(
            LLMConfig(
                groq_api_key="gsk_case8",
                groq_model="openai/gpt-oss-120b",
                gemini_api_key="",
                groq_min_interval_sec=0.0,
            )
        )
        groq_len = _make_resp(200, {
            "choices": [{"message": {"content": '{"partial": '}, "finish_reason": "length"}]
        })
        groq_deferred = Mock(quota_deferred=True, status_code=403, ok=False)
        with patch.object(ai_quota, "post", side_effect=[groq_len, groq_deferred]):
            parsed_g, origin_g = groq_client.generate_json("hello", expect_type=dict, max_tokens=1000)
        self.assertIsNone(parsed_g)
        self.assertEqual(origin_g, "none")
        self.assertTrue(groq_client.last_groq_truncated())
        self.assertEqual(groq_client._tls.last_groq_error, "truncated")
        self.assertEqual(groq_client.last_json_error(), "truncated")


if __name__ == "__main__":
    unittest.main()
