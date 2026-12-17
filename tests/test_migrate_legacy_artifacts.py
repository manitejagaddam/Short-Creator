import hashlib
import io
import contextlib
import stat
import unittest
from datetime import datetime, timezone
from zipfile import ZipFile, ZipInfo

from core.ci.migrate_legacy_artifacts import Hold, cloud_credentials, migrate, select, usage_budget

def archive(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zipped:
        for name, data in files:
            zipped.writestr(name, data)
    return buf.getvalue()

APPROVED = {hashlib.sha256(b"a").hexdigest(), hashlib.sha256(b"b").hexdigest()}

class LegacyMigrationTest(unittest.TestCase):
    def test_only_after_all_verified(self):
        data = archive([("output/a.mp4", b"a"), ("output/b.mp4", b"b"),
                        ("logs/state.json", b"{}")])
        committed = []
        def upload(key, content, sha):
            committed.append((key, content, sha))
            return True
        result, size = migrate(data, "zinker", 3, upload, lambda i: committed.append(i), 2, APPROVED)
        self.assertEqual((result, size), ("deleted migrated mixed archive", 2))
        self.assertEqual(committed[-1], 3)
        self.assertTrue(all(item[0].startswith("shorts-recovery/legacy/zinker/")
                            for item in committed[:-1]))

    def test_upload_failure_keeps_source(self):
        data = archive([("a.mp4", b"a"), ("b.mp4", b"b")])
        deleted = []
        with self.assertRaises(Hold):
            migrate(data, "tiny-genius", 5, lambda _, x, __: x == b"a", deleted.append, 2, APPROVED)
        self.assertEqual(deleted, [])

    def test_unapproved_member_holds_entire_zip_before_writes(self):
        data = archive([("a.mp4", b"a"), ("b.mp4", b"b")])
        calls = []
        with self.assertRaisesRegex(Hold, "not every video hash"):
            migrate(data, "tiny-genius", 5, lambda *x: calls.append(x), calls.append, 2,
                    {hashlib.sha256(b"a").hexdigest()})
        self.assertEqual(calls, [])

    def test_candidate_paths_are_logged_as_safe_json(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            migrate(archive([("out/\nerror.mp4", b"a")]), "zinker", 3,
                    None, lambda i: None, 80)
        output = buffer.getvalue()
        self.assertEqual(len(output.splitlines()), 1)
        self.assertTrue(output.startswith("3: candidate "))
        self.assertIn('"path": "out/\\nerror.mp4"', output)

    def test_unknown_files_and_traversal_hold_before_uploading(self):
        for name in ("../video.mp4", "unclassified.bin", "/a.mp4", "c:\\video.mp4"):
            with self.subTest(name=name):
                data = archive([("a.mp4", b"a"), (name, b"b")])
                calls = []
                with self.assertRaises(Hold):
                    migrate(data, "tiny-genius", 5, lambda *x: calls.append(x), calls.append, 2)
                self.assertEqual(calls, [])

    def test_symlink_member_is_rejected(self):
        info = ZipInfo("output/a.mp4")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(Hold):
            migrate(archive([(info, b"target")]), "zinker", 3, None, lambda i: None, 80)

    def test_dry_run_and_log_only_leave_artifacts(self):
        deleted = []
        self.assertEqual(migrate(archive([("out/a.mp4", b"a")]), "zinker", 3,
                                 None, deleted.append, 80)[0], "would copy videos; source unchanged")
        self.assertEqual(migrate(archive([("logs/a.log", b"a")]), "zinker", 3,
                                 lambda *x: False, deleted.append, 80)[0], "kept log-only archive")
        self.assertEqual(deleted, [])

    def test_selected_name_and_age(self):
        now = datetime(2026, 12, 17, tzinfo=timezone.utc)
        base = {"id": 7, "name": "tiny-genius-run-37", "created_at": "2026-12-13T00:00:00Z",
                "expired": False, "size_in_bytes": 1000}
        self.assertEqual(select(base, 7, now), "tiny-genius")
        for override in ({"name": "zinker-logs-99-1"}, {"name": "zinker-sunday-analytics-run-9"},
                         {"created_at": "2026-12-16T00:00:00Z"}, {"id": 2}, {"expired": True}):
            with self.subTest(override=override), self.assertRaises(Hold):
                select(base | override, 7, now)

    def test_quota_card_and_reserve(self):
        self.assertEqual(usage_budget({"credits": {"usage": 24, "limit": 25}}), (0, 24, 25))
        self.assertEqual(usage_budget({"credits": {"usage": 22, "limit": 25}}),
                         (437500000, 22, 25))
        for credits in ({}, {"usage": 22, "limit": None}, {"usage": float("nan"), "limit": 25}):
            with self.assertRaises(Hold):
                usage_budget({"credits": credits})

    def test_invalid_account_rejected(self):
        self.assertEqual(cloud_credentials("cloudinary://key:secret@foo")["cloud_name"], "foo")
        for url in ("", "https://key:secret@foo", "cloudinary://key:secret@foo?x=1"):
            with self.assertRaises(Hold):
                cloud_credentials(url)

if __name__ == "__main__":
    unittest.main()
