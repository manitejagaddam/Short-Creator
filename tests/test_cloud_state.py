import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from core.ci import cloud_state as state
from core.ci.cloud_media import media


class PrivateStorageTests(unittest.TestCase):
    def test_snapshot_roundtrip_and_corruption(self):
        db = state.Cloud("zinker", "https://example.invalid", "dummy")
        with TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "zinker/data"
            folder.mkdir(parents=True)
            for name in (
                db.tracker,
                "content_brain.json",
                "scripts.json",
                "long_episodes.json",
                "playlists.json",
            ):
                (folder / name).write_bytes(b'{"episodes":[]}')

            payload = state.pack(state.files(root, db.channel))
            db.object = Mock(return_value=payload)
            db.read = Mock(
                return_value={
                    "current": {
                        "keys": ["part"],
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }
                }
            )
            state.restore(db, root / "copy", root)
            self.assertEqual(
                state.files(root, db.channel), state.files(root / "copy", db.channel)
            )
            db.object.return_value = b"bad data"
            with self.assertRaises(RuntimeError):
                state.restore(db, root / "missing", root)
            self.assertFalse((root / "missing").exists())

    def test_reject_path_traversal(self):
        db = Mock(folder="zinker")
        db.read.return_value = {"current": {}}
        db.blob.return_value = state.pack(
            {"../outside.json": base64.b64encode(b"{}").decode()}
        )
        with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            state.restore(db, Path(tmp), Path(tmp))

    def test_lost_update_retries_from_latest(self):
        db = Mock()
        db.read.side_effect = [
            {"rev": "a", "state": {"n": 1}},
            {"rev": "b", "state": {"n": 2}},
        ]
        db.set.side_effect = [None, "c"]

        def increment(data):
            data["n"] += 1
            return data["n"], True

        with patch.object(state.time, "sleep"):
            self.assertEqual(state.transact(increment, db), 3)
        db.set.assert_called_with(state.QUOTA, {"state": {"n": 3}}, "b")

    def test_recover_unpublished_video(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "zinker/output"
            out.mkdir(parents=True)
            (out / "clip.mp4").write_bytes(b"movie")
            db = Mock(folder="zinker")
            with self.assertRaisesRegex(RuntimeError, "Unverified Cloudinary"):
                media("recover", db, root, root)
            db.put_blob.assert_not_called()

    def test_artwork_keeps_only_references_in_supabase(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "zinker/output"
            out.mkdir(parents=True)
            (out / "poster.png").write_bytes(b"private-image")
            (out / "manga").mkdir()
            (out / "manga/panel.png").write_bytes(b"panel")
            db = Mock(folder="zinker", channel="zinker")
            with patch(
                "core.ci.cloud_media.archive", return_value={"public_id": "test"}
            ) as upload:
                media("recover", db, root, root)
            upload.assert_called_once_with("zinker", out / "poster.png")
            self.assertEqual(
                json.loads(db.object.call_args.args[1]),
                {"output/poster.png": {"public_id": "test"}},
            )
            db.put_blob.assert_not_called()

    def test_diagnostics_omit_untrusted_output(self):
        from core.ci.private_run import diagnostic

        self.assertIsNone(diagnostic("script: secret text"))
        self.assertEqual(
            diagnostic("ValueError: sensitive info"), {"exception": "ValueError"}
        )

    def test_no_persistence_in_github(self):
        for path in Path(".github").rglob("*.yml"):
            data = path.read_text(encoding="utf8")
            for forbidden in (
                "actions/upload-artifact",
                "actions/cache/save",
                "actions/cache@",
                "AI_QUOTA_STORE: github",
                "contents: write",
            ):
                self.assertNotIn(forbidden, data, str(path))
