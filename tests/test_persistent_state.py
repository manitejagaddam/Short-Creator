"""Persistence across separate pipeline invocations, without network access."""

import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from core.ci import cloud_state
from core.config import ChannelRegistry
from core.runner import BasePipelineRunner
from core.storage import ChannelSupabaseStore


class PersistentStateTests(unittest.TestCase):
    def runner(self, path):
        runner = object.__new__(BasePipelineRunner)
        runner.cfg = Mock()
        runner.cfg.paths.episodes_file = path
        runner._state_lock = threading.Lock()
        runner._loaded_episode_snapshots = {}
        runner._synced_config_sig = None
        runner.store = Mock()
        runner.store.sanitize_episode.side_effect = dict
        runner._warn = Mock()
        return runner

    @patch("core.runner.hydrate_episodes_from_scripts_file")
    @patch("core.runner.sync_scripts_file")
    def test_restart_retries_rows_from_latest_tracker(self, sync, hydrate):
        for checkpoint in (True, False):
            with self.subTest(checkpoint=checkpoint), TemporaryDirectory() as temp:
                path = Path(temp) / "episodes.json"
                first = self.runner(path)
                first.store.upsert_episodes.return_value = False
                state = {"episodes": [{"episode_id": 42, "title": "Initial"}]}
                first.save_episodes(state, sync_supabase=not checkpoint)
                second = self.runner(path)
                state = second.load_episodes()
                self.assertEqual(state["_pending_episode_sync"], [42])
                second.save_episodes(state)
                second.store.upsert_episodes.assert_called_once_with(state["episodes"])
                self.assertNotIn("_pending_episode_sync", json.loads(path.read_text()))
                third = self.runner(path)
                third.save_episodes(third.load_episodes())
                third.store.upsert_episodes.assert_not_called()

    def test_malformed_studio_field_preserves_receipt(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "episodes.json"
            runner = self.runner(path)
            runner.store.sanitize_episode.side_effect = ValueError("invalid field")
            state = {"episodes": [{"episode_id": 42, "youtube_url": "saved"}]}
            with self.assertRaises(ValueError):
                runner.save_episodes(state)
            self.assertEqual(json.loads(path.read_text()), state)
            runner.store.upsert_episodes.assert_not_called()

    @patch("core.storage.store.requests.post")
    @patch("core.storage.store.requests.get")
    def test_failed_config_read_does_not_replace_settings(self, get, post):
        store = ChannelSupabaseStore(ChannelRegistry.load("tiny_genius"))
        store.auth_headers = Mock(
            return_value=({"Prefer": "resolution=merge-duplicates"}, None)
        )
        malformed = Mock(ok=True)
        malformed.json.return_value = [{"config": None}]
        invalid = Mock(ok=True)
        invalid.json.return_value = {}
        get.side_effect = [TimeoutError(), malformed, invalid]
        for _ in range(3):
            self.assertFalse(store.upsert_config({}))
        post.assert_not_called()

    def test_missing_required_file_preserves_existing_data(self):
        db = Mock(
            folder="tinygenius", channel="tiny_genius", tracker="episodes_status.json"
        )
        db.read.return_value = {"current": {}}
        db.blob.return_value = cloud_state.pack(
            {"scripts.json": base64.b64encode(b"[]").decode()}
        )
        with TemporaryDirectory() as t:
            root = Path(t)
            path = root / db.folder / "data" / "scripts.json"
            path.parent.mkdir(parents=True)
            path.write_bytes(b'[{"episode_id":1}]')
            with self.assertRaisesRegex(RuntimeError, "Incomplete snapshot"):
                cloud_state.restore(db, root, root)
            self.assertEqual(path.read_bytes(), b'[{"episode_id":1}]')

    def test_duplicate_or_invalid_ids_cannot_become_a_snapshot(self):
        for ids in ((1, "01"), (0,), (None,), (True,)):
            with self.assertRaises(ValueError):
                cloud_state.validate_tracker(
                    {"episodes": [{"episode_id": i} for i in ids]}, "episodes"
                )

    def test_incomplete_restore_never_overwrites_first_file(self):
        db = Mock(
            folder="tinygenius", channel="tiny_genius", tracker="episodes_status.json"
        )
        db.read.return_value = {"current": {}}
        db.blob.return_value = cloud_state.pack(
            {
                "content_brain.json": base64.b64encode(b"{}").decode(),
                db.tracker: base64.b64encode(b'{"episodes":null}').decode(),
            }
        )
        with TemporaryDirectory() as t:
            root = Path(t)
            with self.assertRaises(ValueError):
                cloud_state.restore(db, root, root)
            self.assertFalse((root / db.folder).exists())
