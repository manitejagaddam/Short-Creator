import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from core.ci.artifact_retention import receipt_file, record_published_video, stage_fallback_videos


class ArtifactRetentionTests(unittest.TestCase):
    def test_receipts_do_not_carry_over_to_retries(self):
        with TemporaryDirectory() as work, patch.dict(os.environ, {
            "RUNNER_TEMP": work, "GITHUB_ACTIONS": "true",
            "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
        }):
            root = Path(work) / "output"
            root.mkdir()
            video = root / "episode.mp4"
            video.write_bytes(b"original")
            record_published_video(video)
            self.assertTrue(receipt_file().is_file())
            os.environ["GITHUB_RUN_ATTEMPT"] = "2"
            self.assertEqual(stage_fallback_videos(root, Path(work) / "retry", receipt_file()), 1)

    def test_only_exact_published_bytes_are_skipped(self):
        with TemporaryDirectory() as work:
            base = Path(work)
            root = base / "output"
            root.mkdir()
            published = root / "published.mp4"
            replaced = root / "replaced.mp4"
            unverified = root / "long-or-render-only.mp4"
            for video in (published, replaced, unverified):
                video.write_bytes(b"original")
            receipts = base / "receipts.jsonl"
            with patch("core.ci.artifact_retention.receipt_file", return_value=receipts):
                record_published_video(published)
                record_published_video(replaced)
            with receipts.open("a", encoding="utf-8") as stream:
                stream.write("partial record\n")
            replaced.write_bytes(b"changed")
            staged = base / "videos"
            self.assertEqual(stage_fallback_videos(root, staged, receipts), 2)
            self.assertFalse((staged / published.name).exists())
            self.assertEqual((staged / replaced.name).read_bytes(), b"changed")
            self.assertTrue((staged / unverified.name).is_file())
            self.assertTrue(published.is_file())

    def test_missing_receipt_and_cross_volume_link_keep_the_video(self):
        with TemporaryDirectory() as work:
            base = Path(work)
            root = base / "output"
            (root / "nested").mkdir(parents=True)
            (root / "nested" / "fallback.mp4").write_bytes(b"fallback")
            with patch("core.ci.artifact_retention.os.link", side_effect=OSError):
                self.assertEqual(stage_fallback_videos(root, base / "videos", None), 1)
            self.assertEqual((base / "videos" / "nested" / "fallback.mp4").read_bytes(), b"fallback")


if __name__ == "__main__":
    unittest.main()
