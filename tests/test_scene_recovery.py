import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.ci.scene_recovery import snapshot


class RecoveryTests(unittest.TestCase):
    def test_morning_long_text_has_separate_scope(self):
        from core.shared.ai_quota import workload, context

        @workload("long")
        def scoped(**kwargs):
            return context()[1]

        self.assertEqual(scoped(mode="script"), "long_script")
        self.assertEqual(scoped(script_only=True), "long_script")
        self.assertEqual(scoped(mode="step"), "long")

    def test_production_slots_and_upload_bucket(self):
        from core.config import ChannelRegistry
        from core.shared.quota_ledger import COST_TABLE, YouTubeQuotaLedger
        from script_creator.runner import slots
        from unittest.mock import patch

        with patch("core.config._load_channel_env", return_value={}):
            for channel, count in (("tiny_genius", 4), ("zinker", 3)):
                cfg = ChannelRegistry.load(channel)
                rows = list(slots(cfg, [], "2026-12-18"))
                self.assertEqual(len({r["slot"] for r in rows}), count)
        with TemporaryDirectory() as tmp:
            ledger = YouTubeQuotaLedger(Path(tmp) / "yt.json")
            for _ in range(6):
                ledger.record(COST_TABLE["upload"], "upload")
                ledger.record(157, "optional")
            self.assertEqual(ledger.used(), 942)
            self.assertTrue(ledger.can_upload())
            for _ in range(94):
                ledger.record(COST_TABLE["upload"], "upload")
            self.assertFalse(ledger.can_upload())

    def test_resume_only_pending_creator_scenes(self):
        for channel, folder, state, work in (
            ("tiny_genius", "tinygenius", "episodes_status", "episodes/ep_1/scenes"),
            ("zinker", "zinker", "stickman_episodes", "cache/ep_01"),
        ):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                base = root / folder
                (base / "data").mkdir(parents=True)
                file = base / "data" / (state + ".json")
                ep = dict(episode_id=1, creator={"selected": True}, status="pending")
                file.write_text(json.dumps(dict(episodes=[ep])))
                scenes = base / work
                scenes.mkdir(parents=True)
                (scenes / "scene.png").write_bytes(b"image")
                (scenes / "private.env").write_bytes(b"ignored")
                args = (channel, root, root / "temp")
                self.assertTrue(snapshot(*args, False))
                scenes.rename(base / "old")
                snapshot(*args, True)
                self.assertEqual((scenes / "scene.png").read_bytes(), b"image")
                self.assertFalse((scenes / "private.env").exists())
                self.assertFalse(snapshot(*args, False))
                ep["status"] = "uploaded"
                file.write_text(json.dumps(dict(episodes=[ep])))
                (scenes / "scene.png").write_bytes(b"published")
                self.assertFalse(snapshot(*args, False))
