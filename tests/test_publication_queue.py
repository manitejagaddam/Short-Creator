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
