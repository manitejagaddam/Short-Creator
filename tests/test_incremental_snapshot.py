"""Offline checks for incremental private state and relational sync."""

import base64
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from core.ci import cloud_state as state
from core.ci.runtime_snapshot import stage_snapshot, tracker_files
from core.config import ChannelRegistry
from core.storage import ChannelSupabaseStore


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = state.Cloud("zinker", "https://example.invalid", "test")
        self.tracker = self.db.tracker
        self.objects = {}

        def storage(key, data=None):
            if data is None:
                return self.objects[key]
            self.objects[key] = data

        self.db.object = Mock(side_effect=storage)
        self.values = {
            self.tracker: base64.b64encode(
                b'{"episodes":[{"youtube_url":"receipt"}]}'
            ).decode(),
            "scripts.json": "A" * 70000,
            "long_episodes.json": "e30=",
        }

    def stage(self, prior):
        return stage_snapshot(self.db, self.values, self.tracker, prior)

    def test_legacy_noop_and_compatible_partial_reads(self):
        old = self.db.put_blob("state/old", state.pack(self.values))
        self.assertEqual(self.stage(old), old)
        self.assertEqual(tracker_files(self.db, old), self.values)
        self.values["scripts.json"] += "AAAA"
        head = self.stage(old)
        self.assertEqual(state.unpack(self.db.blob(head)), self.values)
        self.db.object.reset_mock()
        self.assertEqual(
            tracker_files(self.db, head), {self.tracker: self.values[self.tracker]}
        )
        self.db.object.assert_called_once_with(head["keys"][0])
        self.assertEqual(self.stage(head), head)
        self.assertEqual(len(self.objects), 4)

    def test_corrupt_partial_and_full_reads_fail(self):
        head = self.stage({})
        self.objects[head["keys"][0]] = b"broken"
        with self.assertRaisesRegex(RuntimeError, "Corrupt"):
            tracker_files(self.db, head)
        with self.assertRaisesRegex(RuntimeError, "Corrupt"):
            self.db.blob(head)
        head["keys"].reverse()
        with self.assertRaisesRegex(RuntimeError, "Inconsistent"):
            tracker_files(self.db, head)

    def test_shared_members_survive_rotation_and_conflict(self):
        first = self.stage({})
        self.values[self.tracker] = base64.b64encode(
            b'{"episodes":[{"youtube_url":"updated"}]}'
        ).decode()
        second = self.stage(first)
        self.assertEqual(first["keys"][1:], second["keys"][1:])
        self.values["long_episodes.json"] += "AAAA"
        prior = dict(rev="v2", current=second, previous=first)
        db = self.db
        db.request = Mock()
        db.set = Mock(return_value=None)
        db.read = Mock(side_effect=lambda name: db.set.call_args.args[1])
        with (
            patch.object(state, "files", return_value=self.values),
            patch.object(state, "publish_counter"),
        ):
            with self.assertRaisesRegex(RuntimeError, "conflict"):
                state.save(db, Path.cwd(), prior)
            db.request.assert_not_called()
            db.set.return_value = "v3"
            saved = state.save(db, Path.cwd(), prior)
        self.assertEqual(
            db.request.call_args.kwargs["json"]["prefixes"], first["keys"][:1]
        )
        self.assertEqual(state.unpack(db.blob(saved["current"])), self.values)
        self.assertIn("active", saved["current"])
        self.assertEqual(saved["previous"], second)
        self.assertEqual(
            state.unpack(db.blob(second))[self.tracker], self.values[self.tracker]
        )


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.store = ChannelSupabaseStore(ChannelRegistry.load("tiny_genius"))
        self.store.auth_headers = Mock(return_value=({}, "test"))
        self.store.sanitize_episode = dict
        self.rows = [{"episode_id": n} for n in range(25)]

    @patch("core.storage.store.requests.post")
    @patch("core.storage.store.requests.get")
    def test_identical_config_skips_write(self, get, post):
        get.return_value.json.return_value = [{"config": {}}]
        self.assertTrue(self.store.upsert_config({}))
        get.return_value.json.return_value = post.call_args.kwargs["json"]
        post.reset_mock()
        self.assertTrue(self.store.upsert_config({}))
        post.assert_not_called()

    @patch("core.storage.store.log_http_failure")
    @patch("core.storage.store.requests.post")
    def test_outage_stops_batch(self, post, log):
        post.return_value = Mock(ok=False, status_code=429)
        self.assertFalse(self.store.upsert_episodes(self.rows))
        post.assert_called_once()

    @patch("core.storage.store.log_http_failure")
    @patch("core.storage.store.requests.post")
    def test_one_bad_row_keeps_good_rows_batched(self, post, log):
        synced = []

        def response(url, **kwargs):
            ids = [row["episode_id"] for row in kwargs["json"]]
            if 12 in ids:
                return Mock(ok=False, status_code=409)
            synced.extend(ids)
            return Mock(ok=True)

        post.side_effect = response
        self.assertFalse(self.store.upsert_episodes(self.rows))
        self.assertEqual(synced, [n for n in range(25) if n != 12])
        self.assertLess(post.call_count, 12)

    @patch("core.storage.store.requests.post")
    def test_zinker_legacy_slot_retry_preserves_input(self, post):
        store = ChannelSupabaseStore(ChannelRegistry.load("zinker"))
        store.auth_headers = self.store.auth_headers
        store.sanitize_episode = dict
        post.side_effect = [
            Mock(ok=False, status_code=400, text="23514 zinker_episodes_slot_check"),
            Mock(ok=True),
        ]
        row = {"episode_id": 7, "slot": "new_slot", "publish_time_ist": "09:30"}
        self.assertTrue(store.upsert_episodes([row]))
        self.assertEqual(post.call_args.kwargs["json"][0]["slot"], "morning_0900")
        self.assertEqual(row["slot"], "new_slot")
