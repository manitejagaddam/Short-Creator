import datetime as dt
from types import SimpleNamespace
import unittest

from core import long_helpers as lh
from core.ci.dispatch import commands


class Recovery(unittest.TestCase):
    def test_release_only_after_three_distinct_regular_receipts(self):
        now = dt.datetime.fromisoformat("2026-12-21T18:00:00+05:30")
        rows = [
            dict(
                status="pending", scheduled_date="2026-12-20", script_override=[{}] * 7
            )
        ]
        runner = SimpleNamespace(
            now=lambda: now,
            cfg=SimpleNamespace(daily_quota=3, extra={}),
            load_episodes=lambda **kwargs: dict(episodes=rows),
        )
        for url in ("a", "b", "b"):
            rows.append(
                dict(
                    status="uploaded",
                    youtube_url=url,
                    youtube_uploaded_at=now.isoformat(),
                )
            )
        self.assertEqual(lh.estimate_unrendered_shorts_images(runner), 7)
        self.assertGreater(lh.estimate_due_shorts_yt_units(runner), 0)
        rows[-1].update(youtube_url="c", slot="bonus_2300")
        self.assertFalse(lh.regular_shorts_complete(runner, rows))
        rows[-1].update(slot="slot_2_1030")
        self.assertEqual(lh.estimate_due_shorts_yt_units(runner), 0)
        self.assertEqual(lh.estimate_unrendered_shorts_images(runner), 0)

    def test_manual_only_recovery(self):
        for channel in ("tiny_genius", "zinker"):
            env = dict(INPUT_CHANNEL=channel, INPUT_ACTION="publish_next")
            call = commands(env)[0]
            self.assertIn("--catch-up", call)
            self.assertNotIn("--force", call)
            self.assertIn("--include-future-today", call)
            regular = commands(dict(env, INPUT_ACTION="run_catchup"))[0]
            self.assertNotIn("--include-future-today", regular)
            self.assertNotIn("--min-gap-minutes", regular)

    def test_camera_language_only_in_visuals(self):
        from core.shared.web_search import is_unsafe_headline, is_unsafe_visual_prompt
        self.assertTrue(is_unsafe_headline("Wide shot"))
        self.assertFalse(is_unsafe_visual_prompt("Wide shot of a row of desks, book held in hand"))
        self.assertTrue(is_unsafe_visual_prompt("Wide shot of a gun"))
        self.assertTrue(is_unsafe_visual_prompt("Someone was shot"))

    def test_finish_long_is_targeted_and_never_forces_republication(self):
        from unittest.mock import patch
        ep = dict(episode_id=1, status="rendering_day_1", last_prep_utc_date="2026-12-21")
        env = dict(INPUT_CHANNEL="tiny_genius", INPUT_ACTION="finish_long", INPUT_EP="1", INPUT_FORCE="true")
        self.assertNotIn("--force", commands(env)[0])
        with self.assertRaises(ValueError):
            commands(dict(env, INPUT_EP=""))
        with patch.dict("os.environ", env):
            self.assertTrue(lh.can_prep_today(ep, "2026-12-21")[0])
            for changes in (dict(episode_id=2), dict(quarantined=True), dict(status="uploaded"), dict(youtube_url="saved")):
                self.assertFalse(lh.can_prep_today(dict(ep, **changes), "2026-12-21")[0])
        self.assertFalse(lh.can_prep_today(ep, "2026-12-21")[0])
