"""Exercise real upload guards against fake Meta clients without live credentials."""

from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from core.publishing.meta_reels import MetaReels, PublishResult


@patch.dict("os.environ", AI_QUOTA_STORE="local")
class MetaTests(TestCase):
    def setUp(self):
        self.runner = Mock()
        self.runner.cfg.slug = "zinker"
        self.runner.now.return_value = datetime(2027, 1, 2, tzinfo=timezone.utc)
        self.meta = self.runner.meta
        self.meta.check_instagram_config.return_value = {"ready_to_upload": True}
        self.meta.check_facebook_config.return_value = {"ready_to_upload": True}
        self.meta.check_ig_publishing_limit.return_value = {"ok": True, "remaining": 2}
        self.meta.upload_ig_reel.return_value = {"media_id": "media", "url": "ig-reel"}
        self.meta.upload_fb_reel.return_value = {"video_id": "video", "url": "fb-reel"}
        self.ep = {
            "episode_id": 42,
            "storage_video_url": "https://res.cloudinary.com/x/v.mp4",
        }
        self.reels = MetaReels(
            self.runner, self.ep, "morning", {}, Path("missing.mp4"), False, True
        )

    def test_comment_failures_preserve_both_receipts(self):
        self.meta.post_ig_comment.side_effect = TimeoutError
        self.meta.post_fb_comment.side_effect = TimeoutError
        self.assertTrue(self.reels.instagram("caption", None, queue_mode=None).uploaded)
        self.assertTrue(
            self.reels.facebook("title", "caption", scheduled=None).uploaded
        )
        self.assertEqual(self.ep["instagram_url"], "ig-reel")
        self.assertEqual(self.ep["facebook_url"], "fb-reel")
        self.meta.post_ig_comment.assert_called_once()
        self.meta.post_fb_comment.assert_called_once()
        self.runner._record_failure.assert_not_called()
        self.assertEqual(
            self.ep["upload_operations"]["instagram"]["status"], "confirmed"
        )

    def test_queue_and_quota_do_not_attempt_upload(self):
        self.assertEqual(
            self.reels.instagram("caption", None, queue_mode="queue"),
            PublishResult(True, False),
        )
        self.meta.check_instagram_config.assert_not_called()
        self.meta.check_ig_publishing_limit.return_value["remaining"] = 0
        self.assertEqual(
            self.reels.instagram("caption", None, queue_mode=None), PublishResult()
        )
        self.meta.upload_ig_reel.assert_not_called()

    def test_scheduled_facebook_has_no_immediate_comment(self):
        scheduled = self.runner.now().replace(hour=20)
        self.reels.facebook("title", "caption", scheduled=scheduled)
        self.assertEqual(self.ep["facebook_scheduled_at"], scheduled.isoformat())
        self.meta.post_fb_comment.assert_not_called()

    def test_pending_upload_is_not_repeated(self):
        self.meta.upload_ig_reel.side_effect = TimeoutError
        for _ in range(2):
            self.assertFalse(
                self.reels.instagram("caption", None, queue_mode=None).uploaded
            )
        self.meta.upload_ig_reel.assert_called_once()
        self.assertNotIn("instagram_url", self.ep)
