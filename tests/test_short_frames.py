"""Offline checks for the shared Shorts renderer and safe timing summaries."""
from collections import Counter
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from core.shared.short_frames import PreparedOverlay, TransitionPreview, short_encoder
from core.shared.stage_timing import collect_timings, summarize_timings
from core.shared.video_effects import draw_living_motion_overlays
from tinygenius.render_video import overlay_mascot, overlay_rgba_card, overlay_watermark
from tinygenius.render_video import mascot_position, resize_mascot
from zinker import cinema_renderer as cinema


class ShortFrameTests(unittest.TestCase):
    def test_static_tiles_match_original_including_clipping_and_motion(self):
        rng = np.random.default_rng(4)
        image = rng.integers(256, size=(85, 127, 4), dtype=np.uint8)
        card = PreparedOverlay(image)
        logo = PreparedOverlay(image, bgra=True, opacity=.88)
        resized = resize_mascot(image)
        mascot = PreparedOverlay(resized, bgra=True)
        for t in (0, .35, 1.2):
            frame = rng.integers(256, size=(1920, 1080, 3), dtype=np.uint8)
            expected = frame.copy()
            overlay_rgba_card(expected, image, -22, 1880)
            overlay_watermark(expected, image)
            overlay_mascot(expected, image, t)
            card.draw(frame, -22, 1880)
            logo.draw(frame, 48, 72)
            mascot.draw(frame, *mascot_position(resized, t))
            self.assertTrue(np.array_equal(frame, expected))

    def test_transition_caches_only_the_incoming_static_pose(self):
        cache = TransitionPreview()
        render = Mock(side_effect=lambda p: object())
        start = cache.sample(1, 0, render, 0)
        self.assertIs(start, cache.sample(1, 0, render, 0))
        self.assertIsNot(start, cache.sample(1, .2, render, .2))
        self.assertIsNot(start, cache.sample(2, 0, render, 0))
        self.assertEqual(render.call_count, 3)

    def test_in_place_effect_matches_copy_path(self):
        for style in ("tiny_genius", "zinker"):
            frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
            args = dict(scene_id=2, scene_age=.4, series_key="science", style=style)
            expected = draw_living_motion_overlays(frame, 3.5, **args)
            self.assertFalse(frame.any())
            actual = draw_living_motion_overlays(frame, 3.5, in_place=True, **args)
            self.assertIs(actual, frame)
            self.assertTrue(np.array_equal(actual, expected))

    def test_first_frame_active_caption_reaches_qa(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cinema, "FPS", 1), \
                patch.object(cinema.subprocess, "Popen") as popen, \
                patch.object(cinema, "verify_cinema_frame_qa", return_value={"passed": True}) as qa:
            root = Path(folder)
            wav = root / "voice.wav"
            wav.touch()
            scene = root / "frame.png"
            cv2.imwrite(str(scene), np.zeros((192, 108, 3), dtype=np.uint8))
            popen.return_value.__enter__.return_value.wait.return_value = 0
            audio = dict(wav_path=wav, total_duration=1.0,
                         word_timings=[dict(word="hello", start=0, end=.8, scene_id=1)])
            cinema.render_v2_cinema_episode({}, {"scenes": [{"id": 1, "narration": "hello"}]},
                                            [scene], audio, root / "output.mp4")
            self.assertIsInstance(qa.call_args.kwargs["caption_card"], np.ndarray)

    def test_ffmpeg_contract(self):
        for normalize in (True, False):
            args = short_encoder(1080, 1920, 30, "voice.wav", "result.mp4", normalize=normalize)
            self.assertEqual(args[args.index("-crf")+1], "21")
            self.assertEqual(args[args.index("-preset")+1], "medium")
            self.assertEqual("-af" in args, normalize)
            self.assertIn("1080x1920", args)
            self.assertIn("+faststart", args)

    def test_private_timing_summary_accepts_only_stage_names_and_numbers(self):
        totals = Counter()
        lines = ["short_stage images 50\n", "short_stage images 150\n",
                 "short_stage secret 12\n", "short_stage render 10 private\n"]
        self.assertEqual(list(collect_timings(lines, totals)), lines[2:])
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / "summary"
            with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(summary)):
                summarize_timings(totals)
            text = summary.read_text(encoding="utf8")
            self.assertIn("images 0.200 s", text)
            self.assertNotIn("secret", text)
            self.assertNotIn("private", text)
