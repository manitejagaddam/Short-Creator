import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from core.ci import short_retention as retention
from core.ci.cloud_state import pack


class ShortRetentionTests(unittest.TestCase):
    def setUp(self):
        self.digest = "a" * 64
        self.ep = dict(
            episode_id=88,
            status="uploaded",
            series_key="science_mysteries",
            youtube_url="https://www.youtube.com/shorts/12345678901",
            instagram_url="https://www.instagram.com/reel/abc/",
            upload_operations={},
        )
        for platform in ("youtube", "instagram"):
            self.ep["upload_operations"][platform] = dict(
                key=f"tiny_genius:short:88:{platform}:{self.digest}",
                status="confirmed",
                receipt={"url": self.ep[platform + "_url"]},
            )
        self.db = Mock(channel="tiny_genius", tracker="episodes_status.json")
        self.pending = {self.digest: "science/ep_88_camera.mp4"}
        self.db.read.side_effect = lambda name, *args: (
            {"pending": self.pending, "rev": "v1"}
            if name == retention.INDEX
            else {"current": {}}
        )
        self.snapshot([self.ep])
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.manifest = Path(folder.name) / "manifest"

    def snapshot(self, rows, long=None):
        self.db.blob.return_value = pack(
            {
                name: base64.b64encode(json.dumps(obj).encode()).decode()
                for name, obj in (
                    (self.db.tracker, {"episodes": rows}),
                    ("long_episodes.json", long or {}),
                )
            }
        )

    def test_relay_retry_is_bound_to_episode_and_render(self):
        from core.pipeline.execution import ExecutionMixin

        runner = ExecutionMixin()
        runner.cfg = Mock(slug="tiny_genius")
        runner.meta = Mock()
        runner.meta.delete_cloudinary_cache.side_effect = [False, True]
        pid = "tiny_genius/episodes/ep_88"
        url = "https://res.cloudinary.com/demo/video/upload/v123/" + pid + ".mp4"
        self.ep.update(
            storage_video_url=url, cloudinary_public_id=pid, relay_sha256=self.digest
        )
        self.assertFalse(runner._retire_relay(self.ep))
        self.assertEqual(self.ep["relay_cleanup_pending"], url)
        self.assertFalse(runner._retire_relay(dict(self.ep, relay_sha256="b" * 64)))
        self.assertFalse(
            runner._retire_relay(dict(self.ep, cloudinary_public_id="different"))
        )
        self.assertTrue(runner._retire_relay(self.ep))
        self.assertNotIn("relay_cleanup_pending", self.ep)
        self.assertEqual(runner.meta.delete_cloudinary_cache.call_count, 2)

    def test_protect_partial_scheduled_chapters_and_mismatched_renders(self):
        self.assertEqual(retention.delivered(self.ep), self.digest)
        for update in (
            dict(status="generated"),
            dict(status="scheduled"),
            dict(instagram_url=""),
            dict(episode_id=89),
            dict(topic_reference={"chapter": {"arc": "sb10"}}),
            dict(compilation=True),
            dict(series_key="devotional_stories"),
            dict(series_cloudinary_url="protected"),
            dict(episode_id=0),
        ):
            self.assertIsNone(retention.delivered(dict(self.ep, **update)))
        self.ep["upload_operations"]["instagram"]["key"] = (
            "tiny_genius:short:88:instagram:" + "b" * 64
        )
        self.assertIsNone(retention.delivered(self.ep))

    @patch("core.ci.short_retention.destroy_recovery")
    def test_skip_shared_and_long_sources(self, destroy):
        self.snapshot([self.ep, dict(self.ep, episode_id=42)])
        retention.reconcile(self.db, self.manifest)
        self.snapshot([self.ep], {"video": self.digest})
        retention.reconcile(self.db, self.manifest)
        destroy.assert_not_called()

    @patch("core.ci.short_retention.destroy_recovery")
    def test_transient_failure_retries_without_adding_a_job(self, destroy):
        destroy.side_effect = [False, True]
        retention.reconcile(self.db, self.manifest)
        self.db.set.assert_not_called()
        retention.reconcile(self.db, self.manifest)
        destroy.assert_called_with(self.digest)
        self.db.set.assert_called_once_with(retention.INDEX, {"pending": {}}, "v1")

    @patch("core.ci.short_retention.destroy_recovery")
    def test_index_only_verified_channel_assets(self, destroy):
        self.db.read.side_effect = [None, {"current": {}}]
        self.snapshot([dict(self.ep, status="generated")])
        row = dict(
            status="verified",
            path=self.pending[self.digest],
            sha256=self.digest,
            public_id="shorts_recovery/tiny_genius/" + self.digest,
        )
        self.manifest.write_text(
            "\n".join(
                json.dumps(x)
                for x in (
                    row,
                    dict(row, status="failed", path="wrong"),
                    dict(row, public_id="other", path="wrong"),
                )
            )
        )
        retention.reconcile(self.db, self.manifest)
        self.db.set.assert_called_once_with(
            retention.INDEX, {"pending": self.pending}, None
        )
        destroy.assert_not_called()
