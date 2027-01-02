from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from core.publishing.youtube_options import plan_options, record_extras
from core.quota.youtube import YouTubeQuotaLedger


class YouTubeOptionsTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runner = Mock()
        self.runner.cfg.extra = {}
        self.runner._yt_upload_need_units.return_value = 5
        self.runner._yt_reserve_units = 100
        self.runner.quota = YouTubeQuotaLedger(
            Path(temp.name) / "quota.json", daily_limit=206
        )
        self.runner.plugin.build_starter_comment.return_value = "What happens next?"
        self.ep = {"episode_id": 1}

    def test_optional_calls_respect_cumulative_budget(self):
        plan = plan_options(
            self.runner,
            self.ep,
            {},
            Path("cover.png"),
            (Path("s.srt"), "en", "English"),
            kids=False,
        )
        self.assertTrue(plan.playlist)
        self.assertIsNotNone(plan.thumbnail)
        self.assertIsNone(plan.comment)
        self.assertIsNone(plan.caption)
        self.assertEqual(self.runner.quota.used(), 0)

    def test_children_skip_comment_generation(self):
        plan = plan_options(self.runner, self.ep, {}, None, None, kids=True)
        self.assertIsNone(plan.comment)
        self.runner.plugin.build_starter_comment.assert_not_called()

    def test_comment_builder_error_does_not_block_video(self):
        self.runner.plugin.build_starter_comment.side_effect = ValueError
        plan = plan_options(self.runner, self.ep, {}, None, None, kids=False)
        self.assertTrue(plan.playlist)
        self.assertIsNone(plan.comment)

    def test_confirmed_receipt_replay_charged_once(self):
        quota = self.runner.quota
        receipt = dict(
            operation_id="abc",
            quota_day=quota.date_key(),
            thumbnail_attempted=True,
            comment_id="id",
        )
        record_extras(quota, receipt)
        record_extras(quota, receipt)
        self.assertEqual(quota.used(), 100)
