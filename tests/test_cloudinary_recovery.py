import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from core.ci import cloudinary_recovery as recovery


class CloudinaryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name).resolve() / "output"
        self.output.mkdir()
        self.video = self.output / "unpublished.mp4"
        self.video.write_bytes(b"render-bytes")
        self.digest = hashlib.sha256(b"render-bytes").hexdigest()
        self.cfg = {"cloud_name": "fake", "api_key": "fake-key", "api_secret": "secret-for-test"}
        self.session = Mock()
        self.manifest = self.output.parent / "recovery.jsonl"

    def receipt(self, channel="tiny_genius", **changes):
        return {
            "type": "authenticated",
            "resource_type": "video",
            "public_id": f"shorts_recovery/{channel}/{self.digest}",
            "asset_id": "fake-asset",
            "bytes": len(b"render-bytes"),
            "context": {"custom": {"sha256": self.digest}},
            **changes,
        }

    def test_new_asset_uses_authenticated_no_overwrite_upload(self):
        with patch.object(recovery, "request_json", return_value=self.receipt()) as api:
            saved = recovery.archive_video(self.session, self.cfg, "tiny_genius", self.video, self.digest)
        self.assertEqual(saved["sha256"], self.digest)
        data = api.call_args.kwargs["data"]
        self.assertTrue(api.call_args.args[2].endswith("/fake/video/upload"))
        self.assertEqual(data["type"], "authenticated")
        self.assertEqual(data["overwrite"], "false")
        self.assertEqual(data["context"], f"sha256={self.digest}")
        self.assertIn("signature", data)
        self.assertNotIn("api_secret", data)
        self.assertNotIn("secure_url", saved)

    def test_existing_receipt_is_verified_against_correct_channel_and_hash(self):
        with patch.object(
            recovery, "request_json", side_effect=[{"existing": True}, self.receipt("zinker")],
        ) as api:
            saved = recovery.archive_video(self.session, self.cfg, "zinker", self.video, self.digest)
        self.assertIn("/resources/video/authenticated/shorts_recovery%2Fzinker%2F", api.call_args.args[2])
        self.assertIn("/zinker/", saved["public_id"])
        with patch.object(
            recovery, "request_json", side_effect=[{"existing": True}, self.receipt(context={})],
        ):
            with self.assertRaises(recovery.RecoveryError):
                recovery.archive_video(self.session, self.cfg, "tiny_genius", self.video, self.digest)

    def test_large_upload_uses_ordered_ranges_and_requires_final_receipt(self):
        with patch.object(recovery, "CHUNK_SIZE", 5), patch.object(
            recovery, "request_json", side_effect=[{"done": False}, {"done": False}, self.receipt()],
        ) as api:
            saved = recovery.archive_video(self.session, self.cfg, "tiny_genius", self.video, self.digest)
        headers = [call.kwargs["headers"] for call in api.call_args_list]
        self.assertEqual([h["Content-Range"] for h in headers], ["bytes 0-4/12", "bytes 5-9/12", "bytes 10-11/12"])
        self.assertEqual(len({h["X-Unique-Upload-Id"] for h in headers}), 1)
        self.assertEqual(saved["bytes"], 12)

    def test_retry_network_failure_without_logging_provider_body(self):
        unavailable, ok = Mock(status_code=503), Mock(status_code=200)
        ok.json.return_value = self.receipt()
        self.session.request.side_effect = [requests.Timeout("provider detail"), unavailable, ok]
        with patch.object(recovery.time, "sleep"):
            verified = recovery.request_json(self.session, "GET", "https://api.cloudinary.com/example")
        self.assertEqual(self.session.request.call_count, 3)
        self.assertEqual(verified, self.receipt())

    def test_publish_receipt_excludes_only_confirmed_file_and_failures_are_reported(self):
        published = self.output / "published.mp4"
        published.write_bytes(b"published")
        published_list = self.output.parent / "published.jsonl"
        published_list.write_text(
            json.dumps([str(published), hashlib.sha256(b"published").hexdigest()]) + "\n",
            encoding="utf-8",
        )
        with patch.object(
            recovery, "archive_video", side_effect=recovery.RecoveryError("Cloudinary rejected recovery (HTTP 413)."),
        ) as upload:
            saved, failed = recovery.archive_pending(
                self.output, published_list, self.manifest, "tiny_genius", "cloudinary://test:secret@fake",
            )
        self.assertEqual((saved, failed), (0, 1))
        self.assertEqual(upload.call_count, 1)
        record = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(record["path"], self.video.name)
        self.assertEqual(record["status"], "not_archived")
        self.assertTrue(self.video.is_file())

    def test_exact_duplicate_reuses_recovery_asset(self):
        (self.output / "second-copy.mp4").write_bytes(self.video.read_bytes())
        receipt = {"asset_id": "test", "sha256": self.digest}
        with patch.object(recovery, "verify_download"), patch.object(recovery, "archive_video", return_value=receipt) as upload:
            saved, failed = recovery.archive_pending(
                self.output, None, self.manifest, "zinker", "cloudinary://test:secret@fake",
            )
        self.assertEqual((saved, failed), (2, 0))
        self.assertEqual(upload.call_count, 1)
        self.assertEqual(len(self.manifest.read_text(encoding="utf-8").splitlines()), 2)

    def test_plan_size_guard_makes_no_network_request(self):
        with patch.dict(os.environ, {"SHORTS_RECOVERY_MAX_BYTES": "10"}):
            with self.assertRaisesRegex(recovery.RecoveryError, "over the configured 10-byte"):
                recovery.archive_video(self.session, self.cfg, "tiny_genius", self.video, self.digest)
        self.session.request.assert_not_called()

    def test_corrupt_download_remains_in_fallback(self):
        from core.ci.artifact_retention import unpublished_videos
        receipts = self.output.parent / "receipts"
        with patch.object(recovery, "archive_video", return_value={}), patch.object(recovery.requests, "Session") as client:
            response = client.return_value.__enter__.return_value.get.return_value.__enter__.return_value
            response.status_code = 200
            for data, expected in [(b"x" * self.video.stat().st_size, 1), (self.video.read_bytes(), 0)]:
                response.iter_content.return_value = [data]
                recovery.archive_pending(self.output, receipts, self.manifest, "zinker", "cloudinary://key:test@fake")
                self.assertEqual(len(list(unpublished_videos(self.output, receipts))), expected)

    def test_no_pending_no_requests_and_low_credit_routes_to_github(self):
        with patch.dict(os.environ, {"RUNNER_TEMP": self.tmp.name}), patch.object(
            recovery.sys, "argv", ["recovery", "zinker"]
        ), patch.object(recovery, "unpublished_videos", side_effect=[[], [self.video]]), patch.object(
            recovery, "cloud_budget", return_value=0
        ) as quota, patch.object(recovery, "archive_pending") as archive:
            recovery.main()
            quota.assert_not_called()
            with self.assertRaises(SystemExit):
                recovery.main()
            archive.assert_not_called()
