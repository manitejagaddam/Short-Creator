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

    def test_checkpoint_advances_only_after_verified_save(self):
        db = Mock(channel="zinker")
        old = {"rev": "start", "current": {"sha256": "old"}}
        db.put_blob.return_value = {"keys": ["state/test/0000.bin"], "sha256": "next"}
        db.set.return_value = "next"
        db.read.return_value = {"current": db.put_blob.return_value, "rev": "next"}
        with (
            patch.object(state, "files", return_value={"scripts.json": "e30="}),
            patch.object(state, "publish_counter"),
        ):
            saved = state.save(db, Path.cwd(), old)
            self.assertEqual(saved["rev"], "next")
            self.assertEqual(db.set.call_args.args[-1], "start")
            db.set.return_value = None
            with self.assertRaisesRegex(RuntimeError, "conflict"):
                state.save(db, Path.cwd(), old)

    def test_long_art_uses_cloudinary_references(self):
        from core import long_helpers as helpers

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            png = root / "scene_001.png"
            png.write_bytes(b"x" * 5000)
            store = Mock()
            store.cfg.slug = "zinker"
            store.can_write.return_value = False
            public_id = "pipeline/zinker/" + "f" * 64
            with patch(
                "core.shared.private_media.archive",
                return_value={"public_id": public_id},
            ):
                refs = helpers.upload_staged_pngs_to_supabase(store, 1, {1: png})
            self.assertEqual(refs, {png.name: "cloudinary://" + public_id})
            with patch(
                "core.shared.private_media.download", return_value=png.read_bytes()
            ):
                n = helpers.restore_staged_pngs_from_supabase(
                    {"staged_scenes_urls": refs}, root / "restored", store
                )
            self.assertEqual(n, 1)
            self.assertEqual(
                (root / "restored" / png.name).read_bytes(), png.read_bytes()
            )

    def test_delivery_is_for_this_slot_and_both_platforms(self):
        import datetime
        from core.ci.publication_status import require_delivery

        day = datetime.date(2026, 12, 22)
        row = dict(
            slot="morning",
            episode_id=2,
            status="uploaded",
            youtube_url="watch/1",
            youtube_uploaded_at="2026-12-22T03:10:00Z",
        )
        with self.assertRaises(RuntimeError):
            require_delivery([row], day, "morning")
        row["ig_media_id"] = "ig1"
        require_delivery([row], day, "morning", "2")
        for slot, ep in (("evening", ""), ("morning", "1")):
            with self.assertRaises(RuntimeError):
                require_delivery([row], day, slot, ep)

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

    def test_resolve_target_date_precedence_and_midnight_crossing(self):
        import datetime as dt
        from core.ci.publication_status import IST, require_delivery, resolve_target_date

        fixed_now = dt.datetime(2026, 12, 23, 0, 15, tzinfo=IST)
        with patch.dict(
            "os.environ",
            {"TARGET_DATE": "2026-12-21", "INPUT_DATE": "2026-12-20"},
            clear=False,
        ):
            self.assertEqual(
                resolve_target_date("2026-12-22", now=fixed_now),
                dt.date(2026, 12, 22),
            )
            self.assertEqual(
                resolve_target_date(now=fixed_now),
                dt.date(2026, 12, 21),
            )
        with patch.dict(
            "os.environ",
            {"TARGET_DATE": "", "INPUT_DATE": "2026-12-20"},
            clear=False,
        ):
            self.assertEqual(
                resolve_target_date(now=fixed_now),
                dt.date(2026, 12, 20),
            )
        with patch.dict(
            "os.environ",
            {"TARGET_DATE": "", "INPUT_DATE": ""},
            clear=False,
        ):
            self.assertEqual(
                resolve_target_date(now=fixed_now),
                dt.date(2026, 12, 23),
            )
        with self.assertRaises(ValueError):
            resolve_target_date("2026/12/22")

        # Midnight-crossing check: Dec 22 slot uploaded at 2026-12-22T18:20:00Z (23:50 IST Dec 22)
        row = dict(
            slot="evening_2000",
            episode_id=42,
            scheduled_date="2026-12-22",
            status="uploaded",
            youtube_url="https://youtu.be/secret-id-42",
            youtube_uploaded_at="2026-12-22T18:20:00Z",
            ig_media_id="ig-secret-42",
        )
        require_delivery([row], dt.date(2026, 12, 22), "evening_2000", "42")
        with self.assertRaisesRegex(RuntimeError, r"youtube"):
            require_delivery([row], dt.date(2026, 12, 23), "evening_2000", "42")

    def test_require_delivery_reports_missing_platforms_without_leaking_secrets(self):
        import datetime as dt
        from core.ci.publication_status import require_delivery

        day = dt.date(2026, 12, 22)
        secret_yt = "https://youtu.be/LEAK_YT_TOKEN_999"
        secret_ig = "https://instagram.com/reel/LEAK_IG_TOKEN_888"
        secret_fb = "https://facebook.com/reel/LEAK_FB_TOKEN_777"

        cases = [
            (
                dict(
                    slot="morning",
                    episode_id=7,
                    scheduled_date="2026-12-22",
                    status="uploaded",
                    instagram_url=secret_ig,
                    facebook_url=secret_fb,
                ),
                ("youtube", "instagram", "facebook"),
                "Missing platform receipt(s): youtube ",
            ),
            (
                dict(
                    slot="morning",
                    episode_id=7,
                    scheduled_date="2026-12-22",
                    status="uploaded",
                    youtube_url=secret_yt,
                    youtube_uploaded_at="2026-12-22T03:10:00Z",
                    facebook_url=secret_fb,
                ),
                ("youtube", "instagram", "facebook"),
                "Missing platform receipt(s): instagram ",
            ),
            (
                dict(
                    slot="morning",
                    episode_id=7,
                    scheduled_date="2026-12-22",
                    status="uploaded",
                    youtube_url=secret_yt,
                    youtube_uploaded_at="2026-12-22T03:10:00Z",
                    instagram_url=secret_ig,
                ),
                ("youtube", "instagram", "facebook"),
                "Missing platform receipt(s): facebook ",
            ),
        ]
        for row, req, expected_prefix in cases:
            with self.assertRaises(RuntimeError) as ctx:
                require_delivery(
                    [row], day, "morning", "7", required_platforms=req
                )
            msg = str(ctx.exception)
            self.assertIn(expected_prefix, msg)
            self.assertIn("outcome=receipt_missing", msg)
            for secret in (secret_yt, secret_ig, secret_fb):
                self.assertNotIn(secret, msg)

    def test_require_delivery_ignores_stale_historical_row_when_none_on_target_date(self):
        import datetime as dt
        from core.ci.publication_status import require_delivery

        stale_ep = dict(
            episode_id=2,
            slot="evening_2000",
            scheduled_date="2026-12-08",
            status="uploaded",
            youtube_url="https://youtu.be/old",
            instagram_url="https://instagram.com/reel/old",
            youtube_uploaded_at=None,
        )
        with self.assertRaises(RuntimeError) as ctx:
            require_delivery([stale_ep], dt.date(2026, 12, 25), "evening_2000")
        msg = str(ctx.exception)
        self.assertIn("episode_id=none", msg)
        self.assertIn("matched=False", msg)
        self.assertNotIn("episode_id=2", msg)

        # Overdue episode that DID upload YouTube today without IG is still reported.
        overdue_partial = dict(
            episode_id=54,
            slot="evening_2000",
            scheduled_date="2026-12-24",
            status="uploaded",
            youtube_url="https://youtu.be/today",
            youtube_uploaded_at="2026-12-25T01:40:00+05:30",
        )
        with self.assertRaises(RuntimeError) as ctx2:
            require_delivery([stale_ep, overdue_partial], dt.date(2026, 12, 25), "evening_2000")
        msg2 = str(ctx2.exception)
        self.assertIn("episode_id=54", msg2)
        self.assertIn("Missing platform receipt(s): instagram ", msg2)
