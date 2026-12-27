"""Offline restart contracts for pending Shorts, including a fresh runner."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import requests

from core.ci.cloud_media import media
from core.config import ChannelRegistry
from core.pipeline.execution import ExecutionMixin
from core.pipeline.scheduling import SchedulingMixin
from core.pipeline.recovery import RecoveryMixin
from core.pipeline.upload_guard import guarded, UnresolvedUpload
from core.shared.cloudinary_client import upload_instagram_reel, InstagramNotPublished
from core.shared.short_audio import AudioCheckpoint
from tinygenius import episode_generator as tg
from zinker.plugin import ZinkerPlugin


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ep = dict(episode_id=5, status="pending", slot="morning", tts_voice="v")
        self.story = [{"id": 1, "narration": "A hidden door opened."}]

    def test_content_identity_and_corruption(self):
        args = [self.root, "zinker", self.ep, self.story, {"speed": 1}]
        cache = AudioCheckpoint(*args)
        cache.save("mix", b"audio", {"words": []})
        self.assertEqual(AudioCheckpoint(*args).load("mix")[0], b"audio")
        self.assertIsNone(AudioCheckpoint(*args, force=True).load("mix"))
        for index, value in [(1, "tiny_genius"), (2, dict(self.ep, tts_voice="new")),
                             (2, dict(self.ep, episode_id=6)), (3, []), (4, {"speed": 2})]:
            changed = list(args)
            changed[index] = value
            self.assertIsNone(AudioCheckpoint(*changed).load("mix"))
        path = cache.path("mix")
        path.write_bytes(path.read_bytes()[:-1])
        self.assertIsNone(cache.load("mix"))
        cache.save("clip1", b"audio", {})
        self.assertFalse(path.exists())

    def test_private_supabase_roundtrip_and_cleanup(self):
        for channel, folder, work in [("tiny_genius", "tinygenius", "episodes/ep_5/scenes"),
                                      ("zinker", "zinker", "cache/ep_05")]:
            name = "episodes_status.json" if channel == "tiny_genius" else "stickman_episodes.json"
            db = Mock(channel=channel, folder=folder, tracker=name)
            items = {}
            def store(key, data):
                items[key] = data
                return dict(keys=[key], sha256=hashlib.sha256(data).hexdigest())
            db.put_blob.side_effect = store
            db.blob.side_effect = lambda ref: items[ref["keys"][0]]
            db.read.return_value = None
            db.set.return_value = "v1"
            for attempt in (1, 2):
                root = self.root / channel / str(attempt)
                base = root / folder
                tracker = base / "data" / db.tracker
                tracker.parent.mkdir(parents=True)
                tracker.write_text(json.dumps({"episodes": [self.ep]}))
                temp = root / "runner"
                temp.mkdir()
                media("scenes-restore", db, root, temp)
                cache = AudioCheckpoint(base / work, channel, self.ep, self.story)
                if attempt == 1:
                    cache.save("clip1", b"first", {})
                    cache.save("mix", b"complete", {"words": []})
                else:
                    self.assertEqual(cache.load("mix")[0], b"complete")
                    self.assertIsNone(cache.load("clip1"))
                    tracker.write_text(json.dumps({"episodes": [dict(self.ep, status="uploaded")]}))
                with patch("core.ci.cloud_media.archive") as cloudinary:
                    media("scenes-save", db, root, temp)
                    cloudinary.assert_not_called()
                db.read.return_value = db.set.call_args.args[1]
            self.assertEqual(db.read.return_value["files"], {})
            db.request.assert_called_once()
            self.assertEqual(db.request.call_args.args[0], "DELETE")

    def test_zinker_retry_does_not_call_tts_or_alignment(self):
        plugin = SimpleNamespace(cfg=Mock())
        wav = self.root / "mix.wav"
        wav.write_bytes(b"mixed audio")
        info = dict(mixed_wav_path=wav, total_duration=2, word_timings=[{"word":"hi"}],
                    scenes_timing=[{"id":1, "start":0, "end":2}])
        cache = AudioCheckpoint(self.root, "zinker", self.ep, self.story)
        with patch("zinker.plugin.synthesize_v2_audio", return_value=info) as synth:
            ZinkerPlugin._short_audio(plugin, self.ep, self.story, self.root, cache)
            restored = ZinkerPlugin._short_audio(plugin, self.ep, self.story, self.root, cache)
        synth.assert_called_once()
        self.assertEqual(restored["mixed_wav_path"].read_bytes(), b"mixed audio")
        self.assertEqual(restored["word_timings"], info["word_timings"])

    def test_tiny_retry_reuses_mix_and_alignment(self):
        cache = AudioCheckpoint(self.root, "tiny_genius", self.ep, self.story)
        words = [dict(word="Hi", start=0, end=1)]
        cache.save("mix", b"final", dict(words=words, bounds=[0,1], duration=1, style="tenglish",
                                        provider="edge_tts", voice="voice", preset="science"))
        with patch.object(tg, "_apply_voice_and_edge_tts") as synth, \
                patch.object(tg, "_build_kinetic_subtitles_from_words", return_value=([], [])) as cards:
            result = tg._short_soundtrack(self.ep, self.story, self.root, Mock(), None, cache)
        self.assertEqual(result[0].read_bytes(), b"final")
        self.assertEqual(cards.call_args.args[0], words)
        synth.assert_not_called()

    def test_tiny_scene_failure_only_retries_unfinished_voice(self):
        scenes = self.story + [dict(id=2, narration="It was a cupboard.")]
        cache = AudioCheckpoint(self.root, "tiny_genius", self.ep, scenes)
        provider = Mock(last_word_boundaries=[])
        provider.synthesize.side_effect = [SimpleNamespace(voice="v"), RuntimeError("offline"),
                                           SimpleNamespace(voice="v")]
        with patch.object(tg, "EdgeTTSProvider", return_value=provider), \
                patch.object(tg, "decode_to_mono_f32", return_value=np.ones(22050, dtype=np.float32)):
            args = (scenes, ["v", "v"], "te-IN", self.root)
            with self.assertRaisesRegex(RuntimeError, "offline"):
                tg._synthesize_edge_scenes(*args, cache=cache)
            retried = tg._synthesize_edge_scenes(*args, cache=cache)
            reused = tg._synthesize_edge_scenes(*args, cache=cache)
        self.assertEqual(provider.synthesize.call_count, 3)
        self.assertTrue(np.array_equal(retried[0], reused[0]))
        self.assertEqual(retried[1:], reused[1:])

    def test_parallel_zinker_art_failure_preserves_completed_audio(self):
        gate = Barrier(2, timeout=5)
        plugin = Mock()
        plugin.cfg.paths.output_dir = plugin.cfg.paths.logs_dir = plugin.cfg.paths.data_dir = self.root
        plugin.cfg.setting.return_value = "voice"
        plugin._resolve_output_mp4_path.return_value = self.root / "out.mp4"
        plugin._short_audio = ZinkerPlugin._short_audio.__get__(plugin)
        ep = dict(self.ep, topic_reference={"id": 1}, story_override={"scenes": self.story})
        def speak(ep, story, work_dir, **kw):
            gate.wait()
            path = work_dir / "mix.wav"
            path.write_bytes(b"audio")
            return dict(mixed_wav_path=path, total_duration=1, word_timings=[], scenes_timing=[])
        def draw(*args, **kwargs):
            gate.wait()
            raise RuntimeError("image unavailable")
        with patch("zinker.plugin.ensure_v2_dirs"), patch("zinker.plugin.CloudflareNeuronLedger"), \
                patch("zinker.plugin.V2_CACHE_DIR", self.root), \
                patch("zinker.plugin.synthesize_v2_audio", side_effect=speak) as synth, \
                patch("zinker.plugin.generate_scene_images", side_effect=draw) as images, \
                patch("zinker.plugin.render_v2_cinema_episode", return_value=self.root / "out.mp4") as render, \
                patch("zinker.plugin.generate_v2_story") as writer:
            with self.assertRaisesRegex(RuntimeError, "image unavailable"):
                ZinkerPlugin.generate_episode_media(plugin, ep)
            images.side_effect = None
            images.return_value = [self.root / "frame.png"]
            ZinkerPlugin.generate_episode_media(plugin, ep)
            writer.assert_not_called()
            synth.assert_called_once()
            render.assert_called_once()

    @patch.dict(os.environ, AI_QUOTA_STORE="local")
    def test_partial_youtube_receipt_publishes_only_missing_instagram(self):
        runner = Mock(cfg=ChannelRegistry.load("tiny_genius"), store=None, repo_root=self.root)
        runner._last_upload_at = runner._last_upload_ep_id = None
        runner._state_ref = {"episodes": []}
        runner._yt_reserve_units = 0
        runner._is_quota_blocked.side_effect = lambda ep: RecoveryMixin._is_quota_blocked(runner, ep)
        runner.now.return_value = datetime(2026, 12, 25, 10, tzinfo=timezone.utc)
        runner._launch_start_date.return_value = runner.now().date()
        runner._episode_scheduled_date.return_value = "2026-12-25"
        runner._effective_targets.return_value = {"yt", "ig"}
        runner._fb_upload_mode.return_value = "off"
        runner._short_gap_minutes.return_value = 0
        runner._slot_publish_datetime.return_value = runner.now()
        runner.plugin.resolve_media_path.return_value = self.root / "absent.mp4"
        runner.plugin.build_metadata.return_value = {"instagram_caption": "Test"}
        runner.plugin.prepare_cover_media.return_value = None
        runner.plugin.build_starter_comment.return_value = None
        runner.meta.check_instagram_config.return_value = {"ready_to_upload": True}
        runner.meta.check_ig_publishing_limit.return_value = {"ok": True, "remaining": 3}
        runner.meta.upload_ig_reel.return_value = {"media_id": "9876", "url": "https://instagram.com/reel/test/"}
        ep = dict(self.ep, scheduled_date="2026-12-25", visual_verified=True, cloudinary_public_id="verified",
                  youtube_url="https://www.youtube.com/shorts/delivered",
                  storage_video_url="https://res.cloudinary.com/cloud/video/upload/verified.mp4")
        with patch("requests.get") as download:
            ExecutionMixin.process_episode(runner, ep)
            download.assert_not_called()
        runner.plugin.generate_episode_media.assert_not_called()
        runner.yt.upload_short.assert_not_called()
        runner.meta.upload_ig_reel.assert_called_once()
        self.assertEqual(ep["ig_media_id"], "9876")
        self.assertEqual(ep["status"], "uploaded")

    def test_full_daily_quota_only_allows_missing_platform(self):
        runner = Mock()
        runner.cfg.slots = {"morning": {}}
        runner.cfg.slug = "tiny_genius"
        runner.cfg.daily_quota = 1
        runner.cfg.extra = {"daily_topics": True}
        today = datetime(2026, 12, 25, 13, tzinfo=timezone.utc)
        runner.now.return_value = today
        runner._launch_start_date.return_value = today.date()
        runner._resolve_target_date.return_value = (today.date(), False)
        runner._episode_scheduled_date.return_value = today.date().isoformat()
        runner._slot_publish_datetime.return_value = today
        runner._uploads_done_today.return_value = 1
        runner._effective_targets.return_value = {"yt", "ig"}
        runner._is_quota_blocked.side_effect = lambda ep: RecoveryMixin._is_quota_blocked(runner, ep)
        runner._process_episodes_safely.return_value = (1, False)
        partial = dict(self.ep, youtube_url="https://youtu.be/delivered", status="generated",
                       quota_blocked_until="2099-01-01T00:00:00Z")
        runner.load_episodes.return_value = {"episodes": [
            dict(self.ep, episode_id=4), partial,
            dict(partial, episode_id=6, ig_media_id="finished"),
        ]}
        SchedulingMixin.run_catchup(runner, dry_run=True, slot="all")
        selected = runner._process_episodes_safely.call_args.args[1]
        self.assertEqual(selected, [partial])

    def instagram(self):
        return upload_instagram_reel(ig_user_id="ig", access_token="private_token",
                                     video_path=None, caption="text", video_url="https://example.org/a.mp4")

    def test_ig_receipt_survives_failed_permalink(self):
        created = Mock(ok=True)
        created.json.return_value = {"id":"12345", "status_code":"FINISHED"}
        with patch("requests.post", return_value=created), \
                patch("requests.get", side_effect=[created, requests.Timeout()]):
            self.assertEqual(self.instagram()["media_id"], "12345")

    @patch.dict(os.environ, AI_QUOTA_STORE="supabase")
    def test_only_pre_publish_failure_can_retry(self):
        runner = Mock()
        runner.cfg.slug = "zinker"
        runner.now.return_value = datetime.now(timezone.utc)
        for prepublish in (True, False):
            state = {}
            def transaction(fn):
                value, _ = fn(state)
                return copy.deepcopy(value)
            first = Mock(ok=True)
            first.json.return_value = {"id":"abc", "status_code":"FINISHED"}
            with patch("core.pipeline.upload_guard.transaction", side_effect=transaction), \
                    patch("requests.post", side_effect=[requests.Timeout()] if prepublish else [first, requests.Timeout()]), \
                    patch("requests.get", return_value=first):
                invoke = guarded(runner, dict(self.ep), "instagram", Mock(), self.instagram)
                with self.assertRaises(InstagramNotPublished if prepublish else requests.Timeout):
                    invoke()
                upload = Mock(return_value={"media_id":"1234"})
                retry = guarded(runner, dict(self.ep), "instagram", Mock(), upload)
                if prepublish:
                    self.assertEqual(retry()["media_id"], "1234")
                    self.assertEqual(retry()["media_id"], "1234")
                    upload.assert_called_once()
                else:
                    with self.assertRaises(UnresolvedUpload):
                        retry()
                    upload.assert_not_called()
