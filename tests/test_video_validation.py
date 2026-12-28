"""Exercise both legacy publishing entry points without network calls."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.long_helpers import verify_16x9_video
from core.publishing.platforms import verify_video_specs
from core.publishing.video_validation import PROBE_TIMEOUT_SECONDS


def metadata(width=1080, height=1920, duration="30", video="h264", audio="aac"):
    return {
        "streams": [
            {"codec_type": "video", "codec_name": video, "width": width, "height": height},
            {"codec_type": "audio", "codec_name": audio},
        ],
        "format": {"duration": duration},
    }


class VideoValidation(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "video.mp4"
        self.path.touch()
        probe = patch("core.publishing.video_validation.subprocess.run")
        self.run = probe.start()
        self.addCleanup(probe.stop)
        self.run.return_value.returncode = 0

    def test_supported_formats_and_boundaries(self):
        for width, height, seconds, check in (
            (1080, 1920, 10, verify_video_specs),
            (1080, 1920, 60, verify_video_specs),
            (1280, 720, 120, verify_16x9_video),
            (1920, 1080, 600, verify_16x9_video),
        ):
            self.run.return_value.stdout = json.dumps(metadata(width, height, seconds))
            ok, why = check(self.path)
            self.assertTrue(ok, why)
            self.assertEqual(self.run.call_args.kwargs["timeout"], PROBE_TIMEOUT_SECONDS)

    def test_incompatible_media(self):
        for doc in (
            metadata(1920, 1080),
            metadata(audio="opus"),
            metadata(video="vp9"),
            metadata(duration="90"),
            {"streams": []},
        ):
            self.run.return_value.stdout = json.dumps(doc)
            self.assertFalse(verify_video_specs(self.path)[0])
        self.run.return_value.stdout = json.dumps(metadata(duration="180"))
        self.assertFalse(verify_16x9_video(self.path)[0])
        self.assertTrue(verify_video_specs(self.path, expected_size=None, duration_range=(1, 180))[0])

    def test_invalid_probe_data(self):
        for doc in (
            None,
            [],
            {"streams": [None]},
            metadata(width=None),
            metadata(duration="N/A"),
            metadata(duration="NaN"),
            metadata(duration="inf"),
        ):
            self.run.return_value.stdout = json.dumps(doc)
            self.assertFalse(verify_video_specs(self.path)[0])
        self.run.return_value.stdout = "{"
        self.assertIn("invalid JSON", verify_16x9_video(self.path)[1])

    def test_unavailable_or_hung_probe(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("ffprobe", 30)):
            self.run.side_effect = error
            for check in (verify_video_specs, verify_16x9_video):
                ok, why = check(self.path)
                self.assertFalse(ok)
                self.assertIn("ffprobe", why)
