"""Exercise priority, scheduling and review without calling providers."""

import datetime as dt
import unittest
from unittest.mock import Mock
from core import long_helpers as lh
from core.pipeline.scheduling import SchedulingMixin
from script_creator.agents.script_critic import review
from script_creator.config import TINY
from script_creator.validators.visual import camera_language
from script_creator.agents.web_researcher import safe
from zinker.long_runner import DEFAULT_MAX_IMAGES_PER_DAY


class PublicationQueue(unittest.TestCase):
    def test_image_failure_stays_due_and_reuses_script_on_targeted_retry(self):
        from core.config import ChannelRegistry
        from core.pipeline.recovery import RecoveryMixin, restore_visual_retry

        today = dt.date(2026, 12, 22)
        cfg = ChannelRegistry.load("tiny_genius")
        launch = dt.date.fromisoformat(cfg.launch_start_date)
        slot = "slot_5_1900"
        reason = "Could not generate real AI/fetched image for scene(s) [3, 6]/8"
        scenes = [{"id": i} for i in range(1, 9)]
        row = dict(episode_id=170, status="pending", slot=slot, publish_time_ist="19:00",
                   scheduled_date="2026-12-23", postponed_reason=reason, script_override=scenes,
                   updated_at="2026-12-22T19:03:24+05:30")
        self.assertFalse(restore_visual_retry(cfg, [row], "all", today, launch))
        occupied = dict(row, scheduled_date=today.isoformat(), episode_id=171)
        self.assertFalse(restore_visual_retry(cfg, [row, occupied], slot, today, launch))
        self.assertFalse(restore_visual_retry(cfg, [dict(row, youtube_url="sent")], slot, today, launch))
        self.assertTrue(restore_visual_retry(cfg, [row], slot, today, launch))
        self.assertEqual(row["scheduled_date"], today.isoformat())
        self.assertIs(row["script_override"], scenes)
        runner = Mock(cfg=cfg)
        runner.now.return_value = dt.datetime.fromisoformat("2026-12-22T20:04:00+05:30")
        runner._episode_scheduled_date.return_value = today.isoformat()
        runner._has_curated_script.return_value = True
        RecoveryMixin._postpone_episode(runner, row, reason, launch)
        self.assertEqual(row["scheduled_date"], today.isoformat())
        self.assertFalse(restore_visual_retry(cfg, [row], slot, today, launch))

    def test_fixed_daily_schedule_preserves_manual_edits(self):
        from core.config import ChannelRegistry
        from core.analytics.slot_optimizer import SlotOptimizer
        from core.pipeline.scheduling import restore_dispatch_times

        for channel, slot, start, shifted in (
            ("tiny_genius", "slot_1_0730", "09:30", "11:30"),
            ("zinker", "afternoon_1430", "14:30", "16:30"),
        ):
            cfg = ChannelRegistry.load(channel)
            row = dict(episode_id=48, status="pending", slot=slot, scheduled_date="2026-12-22",
                       publish_time_ist=shifted, slot_time_adjusted_from=start,
                       slot_time_adjusted_reason=f"Sunday SlotOptimizer shifted {slot} {start} -> {shifted} IST")
            others = [dict(row, **changes) for changes in (
                dict(publish_time_ist="17:12"), dict(status="uploaded"), dict(youtube_url="receipt"),
                dict(slot_time_adjusted_reason="manual"), dict(scheduled_date="2026-12-21"))]
            self.assertEqual(restore_dispatch_times(cfg, [row, *others], "2026-12-22"), [48])
            self.assertEqual(row["publish_time_ist"], start)
            self.assertEqual(others[0]["publish_time_ist"], "17:12")
            self.assertEqual(restore_dispatch_times(cfg, [row], "2026-12-22"), [])
            report = SlotOptimizer([cfg]).apply_slot_adjustments(cfg, {"sample_count": 30}, episodes=[row])
            self.assertEqual(report["skipped_reason"], "fixed_dispatch_schedule")
            self.assertEqual(row["publish_time_ist"], start)

    def test_channel_reach_toggles_languages_captions_and_rebalanced_slot(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.config import ChannelRegistry
        from core.shared import youtube_core

        tg = ChannelRegistry.load("tiny_genius")
        zk = ChannelRegistry.load("zinker")
        self.assertEqual(tg.extra["youtube_default_language"], "te")
        self.assertEqual(tg.extra["youtube_default_audio_language"], "te")
        self.assertTrue(tg.extra["upload_yt_captions"])
        self.assertEqual(tg.slots["slot_1_0730"].time_ist, "09:30")
        self.assertEqual(tg.slots["slot_1_0730"].cron_utc, "0 4 * * *")

        self.assertEqual(zk.extra["youtube_default_language"], "en-IN")
        self.assertEqual(zk.extra["youtube_default_audio_language"], "en-IN")
        self.assertTrue(zk.extra["upload_yt_captions"])

        captured = {}
        init_resp = Mock(ok=True, headers={"Location": "https://upload.example/1"})
        put_resp = Mock(ok=True)
        put_resp.json.return_value = {"id": "abc123"}

        def fake_post(url, **kwargs):
            captured["metadata"] = kwargs.get("json")
            return init_resp

        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "v.mp4"
            mp4.write_bytes(b"mp4")
            with patch.object(youtube_core.requests, "post", side_effect=fake_post), \
                 patch.object(youtube_core.requests, "put", return_value=put_resp):
                youtube_core.upload_short_video(
                    video_path=mp4,
                    access_token="tok",
                    title="Test Title",
                    description="Desc #shorts",
                    default_language="te",
                    default_audio_language="te",
                )
        self.assertEqual(captured["metadata"]["snippet"]["defaultLanguage"], "te")
        self.assertEqual(captured["metadata"]["snippet"]["defaultAudioLanguage"], "te")

    def test_late_spacing_only_for_due_primary_slots(self):
        runner = Mock(_min_gap_override=None)
        runner.cfg.slots = {"primary": {}}
        runner.cfg.extra = {"script_creator": True}
        runner._effective_min_gap_minutes.return_value = 120
        now = dt.datetime.fromisoformat("2026-12-17T21:30:00+05:30")
        runner._slot_publish_datetime.return_value = now - dt.timedelta(hours=2)
        ep = dict(slot="primary", scheduled_date="2026-12-17")
        gap = SchedulingMixin._short_gap_minutes
        self.assertEqual(gap(runner, ep, now), 15)
        self.assertEqual(gap(runner, dict(ep, slot="other"), now), 120)
        self.assertEqual(gap(runner, ep, now.replace(hour=20)), 120)

    def test_late_morning_receipt_does_not_displace_lunch(self):
        now = dt.datetime.fromisoformat("2026-12-22T12:30:00+05:30")
        prev = dict(slot="morning", scheduled_date="2026-12-22", episode_id=168, youtube_url="receipt")
        ep = dict(slot="lunch", scheduled_date=prev["scheduled_date"])
        runner = Mock(_min_gap_override=None, _state_ref={"episodes": [prev]},
                      _last_upload_ep_id=168, _last_upload_at=now - dt.timedelta(minutes=24))
        runner.cfg.slots = {"morning": {}, "lunch": {}}
        runner.cfg.extra = {"daily_topics": True}
        runner._effective_min_gap_minutes.return_value = 100
        runner._slot_publish_datetime.side_effect = lambda day, slot, row: now if slot == "lunch" else now.replace(hour=7)
        gap = SchedulingMixin._short_gap_minutes
        self.assertEqual(gap(runner, ep, now), 15)
        self.assertEqual(gap(runner, ep, now - dt.timedelta(minutes=1)), 100)
        runner._last_upload_at = now.replace(hour=7)
        self.assertEqual(gap(runner, ep, now), 100)

    def test_saved_backup_requires_exact_content_and_complete_art(self):
        from unittest.mock import patch
        from script_creator.reserve import saved_score
        from script_creator.state import fingerprint

        scene = dict(narration="Why does it glow?", visual_prompt="Close shot of the moon")
        ep = dict(episode_id=1, critic_score=94, script_override=[scene] * 8)
        with patch("script_creator.config.knowledge", return_value={TINY: {"1": fingerprint(ep)}}):
            self.assertEqual(saved_score(ep, TINY), 94)
            self.assertEqual(saved_score(dict(ep, title="Edited"), TINY), 0)
            self.assertEqual(saved_score(dict(ep, critic_score=40), TINY), 0)

    def test_youtube_target_excludes_social_only_and_duplicates(self):
        from core.ci.publication_status import receipts_today

        r = Mock()
        r.now.return_value = dt.datetime.fromisoformat("2026-12-17T19:00:00+05:30")
        r._effective_targets.return_value = {"yt", "ig"}
        stamp = r.now().isoformat()
        social = dict(instagram_url="ig", last_uploaded_at=stamp, status="generated")
        posted = dict(
            social, youtube_url="yt", youtube_uploaded_at=stamp, status="uploaded"
        )
        earlier = dict(
            posted, youtube_url="old", youtube_uploaded_at="2026-12-16T12:00:00+05:30"
        )
        episodes = [social, posted, earlier, posted.copy()]
        self.assertEqual(SchedulingMixin._uploads_done_today(r, episodes), 1)
        self.assertEqual(receipts_today(episodes, r.now().date()), 1)

    def test_due_slot_and_score_order(self):
        runner = Mock()
        runner.cfg.slots = {"primary": {}}
        runner._episode_scheduled_date.side_effect = lambda ep, start: ep[
            "scheduled_date"
        ]
        runner._slot_publish_datetime.side_effect = lambda date, slot, ep: date
        runner._has_curated_script.side_effect = lambda ep: bool(ep.get("creator"))
        day = "2026-12-17"
        base = dict(episode_id=1, status="pending", scheduled_date=day, slot="primary")
        rows = [
            base,
            dict(base, episode_id=2, creator=dict(score=76)),
            dict(base, episode_id=3, creator=dict(score=87)),
            dict(base, episode_id=4, status="generated", slot="backlog"),
            dict(base, episode_id=5, status="generated"),
        ]
        ranked = sorted(
            rows, key=lambda e: SchedulingMixin._short_priority(runner, e, None, day)
        )
        self.assertEqual([e["episode_id"] for e in ranked], [5, 3, 2, 4, 1])

    def test_ready_long_beats_in_progress_and_future(self):
        day = "2026-12-17"
        ready = dict(status="video_ready", scheduled_date=day)
        partial = dict(status="rendering_day_1", scenes_done=10)
        rows = [
            dict(status="script_ready"),
            dict(ready, scheduled_date="2026-12-20"),
            partial,
            dict(ready, quarantined=True),
            ready,
        ]
        self.assertIs(lh.next_long_job(rows, day), ready)
        self.assertIs(lh.next_long_job(rows[:-1], day), partial)
        self.assertIsNone(lh.next_long_job([dict(ready, status="uploaded")], day))

    def test_two_or_three_days_between_uploads(self):
        previous = dt.date(2026, 12, 17)
        past = [
            dict(
                status="uploaded",
                last_uploaded_at=previous.isoformat(),
                scheduled_date="2026-12-11",
            )
        ]
        for n, free, cap in [
            (20, 7, 8),
            (36, 12, 8),
            (24, 0, DEFAULT_MAX_IMAGES_PER_DAY),
            (44, 0, DEFAULT_MAX_IMAGES_PER_DAY),
        ]:
            days = lh.compute_prep_plan(n, cap, free)["prep_days_needed"]
            self.assertIn(days, (2, 3))
            date = lh.long_publish_date(past, previous + dt.timedelta(days=1), days)
            self.assertEqual(date, (previous + dt.timedelta(days=days)).isoformat())
        self.assertEqual(lh.long_publish_date(past, previous, 1), "2026-12-19")
        self.assertEqual(lh.long_publish_date([], previous, 2), "2026-12-19")
        self.assertEqual(lh.long_publish_date([], previous, 4), "2026-12-20")

    def test_camera_terms_preserve_real_safety_filter(self):
        self.assertTrue(
            safe(
                camera_language(
                    "Wide panoramic crane shot with golden beams shooting from the sun"
                )
            )
        )
        self.assertFalse(safe(camera_language("A person shooting from the window")))

    def test_unverified_figure_never_enters_priority_queue(self):
        ask = Mock()
        result = review(
            ask,
            TINY,
            dict(scenes=[dict(narration="The moon reflects 12%")]),
            [dict(sources=[dict(quote="Moonlight is reflected sunlight.")])],
        )
        self.assertEqual(result["score"], 0)
        ask.assert_not_called()

    def test_duplicate_guard_sets_youtube_uploaded_at_and_actual_quota_only(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.config import ChannelRegistry
        from core.pipeline.execution import ExecutionMixin
        from core.shared.quota_ledger import COST_TABLE, YouTubeQuotaLedger

        cfg = ChannelRegistry.load("tiny_genius")
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "ep.mp4"
            video.write_bytes(b"0" * 2048)
            cap = Path(td) / "cap.srt"
            cap.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            ledger = YouTubeQuotaLedger(Path(td) / "quota.json", 10000)

            def _make_runner():
                r = Mock(cfg=cfg, quota=ledger, store=None, repo_root=Path(td))
                r._state_ref = {"episodes": []}
                r._last_upload_at = None
                r._last_upload_ep_id = None
                r._yt_reserve_units = 0
                r.now.return_value = dt.datetime.fromisoformat("2026-12-25T10:00:00+05:30")
                r._launch_start_date.return_value = dt.date(2026, 12, 7)
                r._episode_scheduled_date.return_value = "2026-12-25"
                r._effective_targets.return_value = {"yt"}
                r._fb_upload_mode.return_value = "ig_crosspost"
                r._is_quota_blocked.return_value = False
                r._yt_upload_need_units.return_value = 50
                r._short_gap_minutes.return_value = 0
                r._slot_publish_datetime.return_value = r.now.return_value
                r._get_logger.return_value = Mock()
                r.verify_video_specs.return_value = (True, "ok")
                r.plugin.resolve_media_path.return_value = video
                r.plugin.build_metadata.return_value = {"youtube_title": "Dup Test"}
                r.plugin.prepare_cover_media.return_value = None
                r.plugin.resolve_caption_srt.return_value = (cap, "te", "Telugu")
                r.plugin.build_starter_comment.return_value = None
                r.meta.upload_cloudinary_cache.return_value = None
                return r

            # Case 1: duplicate-title guard records dup published_at as youtube_uploaded_at
            r_dup = _make_runner()
            r_dup._find_existing_youtube_upload.return_value = {
                "video_id": "dupvid123",
                "title": "Dup Test",
                "published_at": "2026-12-24T08:00:00Z",
            }
            ep_dup = dict(
                episode_id=1,
                slot="slot_1_0730",
                status="generated",
                title="Dup Test",
                visual_verified=True,
            )
            ExecutionMixin.process_episode(r_dup, ep_dup)
            self.assertEqual(ep_dup["youtube_url"], "https://www.youtube.com/shorts/dupvid123")
            self.assertEqual(ep_dup["youtube_uploaded_at"], "2026-12-24T08:00:00Z")
            self.assertEqual(ledger.used(), 0)

            # Case 2: playlist uses on_quota callback; caption returning None charges 0
            r_up = _make_runner()
            r_up._find_existing_youtube_upload.return_value = None
            r_up.yt.check_youtube_config.return_value = {"ready_to_upload": True, "collision_blocked": False}
            r_up.yt.upload_short.return_value = {
                "video_id": "newvid123",
                "url": "https://www.youtube.com/shorts/newvid123",
            }

            def _fake_pl(ep, video_id=None, on_quota=None):
                self.assertIsNotNone(on_quota)
                on_quota(COST_TABLE["list"], "list")
                on_quota(COST_TABLE["playlist_insert"], "playlist_insert")
                return "PL_EXIST"

            r_up.yt.ensure_playlist_and_add.side_effect = _fake_pl
            r_up.yt.upload_caption.return_value = None
            ep_up = dict(
                episode_id=2,
                slot="slot_1_0730",
                status="generated",
                title="New Test",
                dedicated_playlist="Tech",
                visual_verified=True,
            )
            with patch("core.pipeline.upload_guard.guarded", side_effect=lambda _s, _e, _p, _c, fn, **kw: fn):
                ExecutionMixin.process_episode(r_up, ep_up)
            self.assertEqual(ledger.used(), COST_TABLE["list"] + COST_TABLE["playlist_insert"])
            r_up.yt.upload_caption.return_value = {"caption_id": "c1"}
            ep_up2 = dict(
                episode_id=3,
                slot="slot_1_0730",
                status="generated",
                title="New Test 2",
                visual_verified=True,
            )
            with patch("core.pipeline.upload_guard.guarded", side_effect=lambda _s, _e, _p, _c, fn, **kw: fn):
                ExecutionMixin.process_episode(r_up, ep_up2)
            self.assertEqual(
                ledger.used(),
                2 * (COST_TABLE["list"] + COST_TABLE["playlist_insert"]) + COST_TABLE["caption"],
            )

    def test_uploaders_playlist_404_recovery_caption_missing_and_ig_preset_url(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.config import ChannelRegistry
        from core.shared.quota_ledger import COST_TABLE
        from core.uploaders import MetaChannelUploader, YouTubeChannelUploader

        cfg = ChannelRegistry.load("tiny_genius")
        yt = YouTubeChannelUploader(cfg, lock=Mock())
        charges = []
        ep = {"youtube_playlist_id": "PL_DELETED", "playlist_name": "Series A"}
        with (
            patch.object(yt, "_assert_lock_and_token", return_value="tok") as auth_mock,
            patch(
                "core.uploaders.list_playlist_videos",
                side_effect=[RuntimeError("YouTube playlistItems.list failed (404): playlistNotFound"), {}],
            ),
            patch("core.uploaders.list_my_playlists", return_value={"Series A": "PL_NEW"}),
            patch("core.uploaders.add_video_to_playlist") as add_mock,
        ):
            pl_id = yt.ensure_playlist_and_add(
                ep,
                video_id="vid123",
                on_quota=lambda u, lbl: charges.append((u, lbl)),
            )
            self.assertEqual(pl_id, "PL_NEW")
            self.assertEqual(ep["youtube_playlist_id"], "PL_NEW")
            add_mock.assert_called_once()
            self.assertEqual(
                charges,
                [
                    (COST_TABLE["list"], "list"),
                    (COST_TABLE["list"], "list"),
                    (COST_TABLE["list"], "list"),
                    (COST_TABLE["playlist_insert"], "playlist_insert"),
                ],
            )
            # Missing caption returns None without refreshing OAuth token
            auth_mock.reset_mock()
            with tempfile.TemporaryDirectory() as td:
                self.assertIsNone(yt.upload_caption("vid123", Path(td) / "missing.srt"))
            auth_mock.assert_not_called()

        meta = MetaChannelUploader(cfg, lock=Mock())
        with patch.object(
            meta,
            "check_instagram_config",
            return_value={
                "collision_blocked": False,
                "has_ig_user_id": False,
                "has_meta_access_token": True,
                "ready_to_upload": False,
                "errors": ["Missing IG_USER_ID"],
            },
        ):
            with self.assertRaises(RuntimeError):
                meta.upload_ig_reel(None, "cap", video_url="https://res.cloudinary.com/demo/v.mp4")

        with (
            patch.object(
                meta,
                "check_instagram_config",
                return_value={
                    "collision_blocked": False,
                    "has_ig_user_id": True,
                    "has_meta_access_token": True,
                    "ready_to_upload": False,
                    "errors": ["Missing CLOUDINARY_URL or PUBLIC_MEDIA_BASE_URL"],
                },
            ),
            patch("core.uploaders.upload_instagram_reel", return_value={"media_id": "m1"}) as ig_mock,
        ):
            res = meta.upload_ig_reel(None, "cap", video_url="https://res.cloudinary.com/demo/v.mp4")
            self.assertEqual(res["media_id"], "m1")
            ig_mock.assert_called_once()

    def test_sunday_analytics_records_engagement_and_video_update_quota(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.config import ChannelRegistry
        from core.pipeline.orchestration import OrchestrationMixin
        from core.shared.quota_ledger import COST_TABLE, YouTubeQuotaLedger

        cfg = ChannelRegistry.load("tiny_genius")
        with tempfile.TemporaryDirectory() as td:
            ledger = YouTubeQuotaLedger(Path(td) / "quota.json", 10000)
            runner = Mock(cfg=cfg, quota=ledger, store=None, lock=None, repo_root=Path(td))
            runner.redact.side_effect = lambda s: s
            runner.load_episodes.return_value = {"episodes": []}
            runner.plugin.sync_insights.return_value = {"ok": True}
            runner.plugin.apply_sunday_decisions.return_value = {}

            eng_mock = Mock()
            eng_mock.sync_engagement.return_value = {
                "ok": True,
                "youtube_comments_count": 2,
                "yt_list_calls": 1,
                "comment_replies": {"attempted_count": 2, "replied_count": 1},
            }
            eng_mock.refresh_low_view_titles.return_value = {"updated_count": 2}
            opt_mock = Mock()
            opt_mock.recommend.return_value = {"channels": {"tiny_genius": {}}}
            opt_mock.apply_slot_adjustments.return_value = {"applied": False}
            rep_mock = Mock()
            rep_mock.generate.return_value = {"platforms": {"totals_7d": {}}, "persisted": {}}

            with (
                patch("core.engagement.ChannelEngagementManager", return_value=eng_mock),
                patch("core.telemetry.SlotOptimizer", return_value=opt_mock),
                patch("core.telemetry.SundayAnalyticsReporter", return_value=rep_mock),
            ):
                OrchestrationMixin.run_sunday_analytics(runner, dry_run=False)

            expected = COST_TABLE["list"] + 2 * COST_TABLE["comment"] + 2 * COST_TABLE["video_update"]
            self.assertEqual(ledger.used(), expected)

    def test_bonus_continues_on_collision_resumes_incomplete_and_honors_launch_override(self):
        from dataclasses import replace
        from unittest.mock import patch
        from core.config import ChannelRegistry
        from core.pipeline import bonus

        base_cfg = ChannelRegistry.load("tiny_genius")
        cfg = replace(base_cfg, env={k: v for k, v in base_cfg.env.items() if k != "LAUNCH_START_DATE"})
        now = dt.datetime(2026, 12, 25, 23, 5, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
        runner = Mock(cfg=cfg)
        runner.now.return_value = now
        runner._last_upload_at = None

        # Collision on first category continues to second category and honors state launch_start_date
        call_idx = {"n": 0}

        def _fake_story(_cfg, original, _topic, _client):
            call_idx["n"] += 1
            return dict(original, title="Existing" if call_idx["n"] == 1 else "Fresh Unique")

        with (
            patch.object(bonus.topics, "fetch", return_value=[{"title": "T", "score": 10}]),
            patch.object(bonus.topics, "LLMClient", return_value=Mock()),
            patch.object(bonus.topics, "write_story", side_effect=_fake_story),
        ):
            ep = bonus.prepare(
                runner,
                [{"episode_id": 1, "title": "Existing"}],
                now,
                state={"launch_start_date": "2026-12-20"},
            )
        self.assertIsNotNone(ep)
        self.assertEqual(ep["title"], "Fresh Unique")
        self.assertEqual(ep["day"], 6)

        # Resume incomplete today bonus_2300 row instead of returning "Bonus already allocated"
        incomplete = dict(
            episode_id=50,
            slot=bonus.SLOT,
            scheduled_date=now.date().isoformat(),
            status="generated",
            storage_video_url="https://res.cloudinary.com/demo/bonus50.mp4",
            youtube_url="https://www.youtube.com/shorts/yt50",
            script_override=[{}] * 8,
        )
        state = {"episodes": [incomplete]}
        runner._process_episodes_safely.side_effect = (
            lambda _st, sel, **kw: sel[0].update(instagram_url="https://instagram.com/reel/50/")
        )
        result = bonus.publish(runner, state, now)
        self.assertEqual(result, "Bonus 50 uploaded")
        self.assertEqual(len(state["episodes"]), 1)
        runner._process_episodes_safely.assert_called_once()

        # Generated row missing both storage_video_url and local video requires render budget
        no_media = dict(
            episode_id=51,
            slot=bonus.SLOT,
            scheduled_date=now.date().isoformat(),
            status="generated",
            youtube_url="https://www.youtube.com/shorts/yt51",
            script_override=[{}] * 8,
        )
        with patch.object(bonus, "budget", return_value=False) as budget_mock:
            self.assertEqual(bonus.publish(runner, {"episodes": [no_media]}, now), "No spare quota")
            budget_mock.assert_called_once_with(runner, 8)

        # Generated row with an existing local video skips render budget
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            local_mp4 = Path(td) / "bonus52.mp4"
            local_mp4.write_bytes(b"mp4")
            local_row = dict(
                episode_id=52,
                slot=bonus.SLOT,
                scheduled_date=now.date().isoformat(),
                status="generated",
                video_path=str(local_mp4),
                youtube_url="https://www.youtube.com/shorts/yt52",
                script_override=[{}] * 8,
            )
            with patch.object(bonus, "budget", return_value=False) as budget_mock:
                self.assertEqual(bonus.publish(runner, {"episodes": [local_row]}, now), "Bonus 52 uploaded")
                budget_mock.assert_not_called()

        # Pending row still requires render budget even if storage_video_url is present
        pending_row = dict(
            no_media,
            episode_id=53,
            status="pending",
            storage_video_url="https://res.cloudinary.com/demo/bonus53.mp4",
        )
        with patch.object(bonus, "budget", return_value=False) as budget_mock:
            self.assertEqual(bonus.publish(runner, {"episodes": [pending_row]}, now), "No spare quota")
            budget_mock.assert_called_once_with(runner, 8)

    def test_analytics_collector_fb_video_insights_crosspost_and_observe_guard(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.analytics.collector import BaseAnalyticsCollector
        from core.config import ChannelRegistry

        cfg = ChannelRegistry.load("tiny_genius")
        plugin = Mock()
        plugin.classify_episode_analytics.return_value = ("space", "curiosity")
        collector = BaseAnalyticsCollector(cfg, plugin, store=Mock())

        # Crosspost match by caption + timestamp (without facebook_url), plus ambiguous & out-of-window rejection
        episodes = [
            {
                "episode_id": 10,
                "title": "Moon shadow",
                "instagram_url": "https://www.instagram.com/reel/abc/",
                "ig_media_id": "ig10",
                "last_uploaded_at": "2026-12-24T10:00:00+05:30",
            },
            {
                "episode_id": 11,
                "title": "Duplicate caption",
                "instagram_url": "https://www.instagram.com/reel/d1/",
                "ig_media_id": "ig11",
                "last_uploaded_at": "2026-12-24T10:00:00+05:30",
            },
            {
                "episode_id": 12,
                "title": "Duplicate caption",
                "instagram_url": "https://www.instagram.com/reel/d2/",
                "ig_media_id": "ig12",
                "last_uploaded_at": "2026-12-24T11:00:00+05:30",
            },
        ]
        meta_data = {
            "ig_media": [
                {
                    "media_id": "ig10",
                    "permalink": "https://www.instagram.com/reel/abc/",
                    "caption": "Why does the moon glow bright at night in winter skies?",
                    "timestamp": "2026-12-24T04:30:00Z",
                    "views": 100,
                    "likes": 5,
                    "comments": 1,
                },
                {
                    "media_id": "ig11",
                    "permalink": "https://www.instagram.com/reel/d1/",
                    "caption": "Exact repeated reel caption for two episodes today",
                    "timestamp": "2026-12-24T04:30:00Z",
                    "views": 50,
                },
                {
                    "media_id": "ig12",
                    "permalink": "https://www.instagram.com/reel/d2/",
                    "caption": "Exact repeated reel caption for two episodes today",
                    "timestamp": "2026-12-24T05:30:00Z",
                    "views": 50,
                },
            ],
            "fb_videos": [
                {
                    "video_id": "fb10",
                    "description": "Why does the moon glow bright at night in winter skies?",
                    "created_time": "2026-12-24T04:40:00Z",
                    "views": 250,
                    "likes": 10,
                    "comments": 2,
                },
                {
                    "video_id": "fb_old",
                    "description": "Why does the moon glow bright at night in winter skies?",
                    "created_time": "2026-12-28T04:40:00Z",
                    "views": 40,
                },
                {
                    "video_id": "fb_amb",
                    "description": "Exact repeated reel caption for two episodes today",
                    "created_time": "2026-12-24T06:00:00Z",
                    "views": 30,
                },
            ],
        }
        agg = collector.match_and_aggregate(episodes, {"videos": []}, meta_data, fetched_at="2026-12-25T10:00:00+05:30")
        self.assertEqual([v["match_status"] for v in meta_data["fb_videos"]], ["ig_crosspost_caption", "unmatched", "ambiguous"])
        self.assertEqual(meta_data["fb_videos"][0]["episode_id"], 10)
        self.assertTrue(any(r["episode_id"] == 10 and r["platform"] == "facebook" and r["views"] == 250 for r in agg["rows"]))

        # FB video_insights query + graceful 403 fallback
        env_vals = {"META_ACCESS_TOKEN": "tok_secret_123", "FB_PAGE_ID": "page1", "IG_USER_ID": ""}
        collector.cfg = Mock(slug="tiny_genius", env={}, timezone="Asia/Kolkata")
        collector.cfg.setting.side_effect = lambda k, d="": env_vals.get(k, d)

        def _fake_get(url, params=None, timeout=None):
            if url.endswith("/page1"):
                return Mock(ok=True, json=lambda: {"access_token": "page_tok_secret_456"})
            if url.endswith("/page1/videos"):
                return Mock(
                    ok=True,
                    json=lambda: {
                        "data": [
                            {"id": "v1", "description": "Reel 1", "views": 0, "created_time": "2026-12-24T04:40:00Z"},
                            {"id": "v2", "description": "Reel 2", "views": 7, "created_time": "2026-12-24T05:40:00Z"},
                        ]
                    },
                )
            if url.endswith("/v1/video_insights"):
                return Mock(
                    ok=True,
                    status_code=200,
                    json=lambda: {"data": [{"name": "fb_reels_total_plays", "values": [{"value": 345}]}]},
                )
            if url.endswith("/v2/video_insights"):
                return Mock(ok=False, status_code=403, text="denied")
            return Mock(ok=False, status_code=404, text="")

        with (
            patch("core.analytics.collector.requests.get", side_effect=_fake_get),
            patch("core.shared.cloudinary_client.fetch_fb_page_insights", return_value={"ok": False}),
        ):
            meta_out = collector.collect_meta_stats()
        self.assertEqual([v["views"] for v in meta_out["fb_videos"]], [345, 7])
        self.assertNotIn("page_tok_secret_456", str(meta_out))

        # observe() failure does not abort collect() or skip record_run
        from dataclasses import replace

        with tempfile.TemporaryDirectory() as td:
            base_c2_cfg = ChannelRegistry.load("tiny_genius")
            ep_file = Path(td) / "episodes.json"
            ep_file.write_text('{"episodes": []}', encoding="utf-8")
            hist_file = Path(td) / "insights_history.json"
            c2_cfg = replace(
                base_c2_cfg,
                paths=replace(base_c2_cfg.paths, episodes_file=ep_file, insights_history_file=hist_file),
            )
            c2_store = Mock()
            c2_store.can_write.return_value = True
            c2_store.upsert_analytics.return_value = {"ok": True, "upserted": 0}
            c2 = BaseAnalyticsCollector(c2_cfg, plugin, store=c2_store)
            with (
                patch.object(c2, "collect_youtube_stats", return_value={"ok": True, "videos": [], "comments": [], "errors": [], "notes": []}),
                patch.object(c2, "collect_meta_stats", return_value={"ok": False, "ig_ok": False, "fb_ok": False, "ig_media": [], "fb_videos": [], "comments": [], "errors": []}),
                patch("script_creator.metrics.observe", side_effect=RuntimeError("boom")),
            ):
                res = c2.collect(dry_run=False, sync_supabase=True)
            self.assertEqual(res["channel"], "tiny_genius")
            c2_store.record_run.assert_called_once()

    def test_slot_optimizer_weekly_report_and_engagement_fixes(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.analytics.slot_optimizer import SlotOptimizer
        from core.analytics.weekly_report import SundayAnalyticsReporter
        from core.config import ChannelRegistry
        from core.engagement import ChannelEngagementManager

        cfg = ChannelRegistry.load("tiny_genius")
        opt = SlotOptimizer([cfg])
        store_mock = Mock(configured=True)
        store_mock.auth_headers.return_value = ({"apikey": "k"}, "secret_key")
        store_mock.supabase_config.url = "https://supa.example"
        with (
            patch("core.analytics.slot_optimizer.ChannelSupabaseStore", return_value=store_mock),
            patch(
                "core.analytics.slot_optimizer.paginated_get",
                return_value=[{"episode_id": 1, "platform": "youtube", "views": 100}],
            ) as pg_mock,
        ):
            rows = opt._fetch_channel_analytics(cfg)
        self.assertEqual(len(rows), 1)
        pg_mock.assert_called_once()

        from dataclasses import replace

        with tempfile.TemporaryDirectory() as td:
            ep_file = Path(td) / "eps.json"
            ep_file.write_text('{"episodes":[{"episode_id":1,"slot":"slot_1_0730","scheduled_date":"2026-12-24"}]}', encoding="utf-8")
            ins_file = Path(td) / "ins.json"
            ins_file.write_text(
                '{"instagram":{"media":[{"media_id":"m1","episode_id":1,"views":420,"plays":0,"reach":150,"timestamp":"2026-12-24T04:00:00Z"}]}}',
                encoding="utf-8",
            )
            pl_file = Path(td) / "pl.json"
            pl_file.write_text('{"playlists":[]}', encoding="utf-8")
            hist_eng = Path(td) / "eng_ins.json"
            hist_eng.write_text('{"youtube":{"videos":[{"video_id":"vid123","views":2}]}}', encoding="utf-8")
            tmp_cfg = replace(
                cfg,
                paths=replace(
                    cfg.paths,
                    episodes_file=ep_file,
                    insights_history_file=ins_file,
                    playlists_file=pl_file,
                ),
            )
            with patch.object(opt, "_fetch_channel_analytics", return_value=[]):
                analysis = opt.analyze_channel(tmp_cfg)
            slot_row = next(s for s in analysis["slot_rankings"] if s["slot"] == "slot_1_0730")
            self.assertEqual(slot_row["views"], 420)

            rep = SundayAnalyticsReporter(tmp_cfg, Mock(), store=Mock())
            guidance = rep._build_pause_simplicity_guidance({"instagram": {}, "youtube": {}})
            self.assertIn("Telugu", guidance["readability_level"])
            self.assertNotIn("English", guidance["readability_level"])
            priorities = rep._build_action_priorities(
                {"instagram": {}, "youtube": {}, "totals_7d": {"shares": 0, "saved": 0}},
                ([{"key": "t1"}], [{"key": "t2"}]),
                ([{"key": "h1"}], [{"key": "h2"}]),
                {},
                {},
                {},
            )
            self.assertTrue(any("spoken Telugu" in p for p in priorities))

            eng_cfg = replace(
                cfg,
                paths=replace(cfg.paths, insights_history_file=hist_eng),
            )
            plugin_mock = Mock()
            long_title = "<Shocking> " + "word " * 25
            plugin_mock.build_metadata.return_value = {"youtube_title": long_title}
            yt_mock = Mock()
            eng = ChannelEngagementManager(eng_cfg, plugin_mock, lock=Mock(), yt=yt_mock, meta=Mock())
            res = eng.refresh_low_view_titles(
                [{"episode_id": 9, "youtube_url": "https://www.youtube.com/shorts/vid123", "last_uploaded_at": "2026-12-01T00:00:00Z"}],
                dry_run=True,
            )
            new_title = res["candidates"][0]["new_title"]
            self.assertNotIn("<", new_title)
            self.assertNotIn(">", new_title)
            self.assertLessEqual(len(new_title), 100)
            self.assertFalse(new_title.endswith("wor"))
