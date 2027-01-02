"""Offline mocked tests for persistence hardening and cloud GC."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import os
import unittest
from unittest.mock import Mock, patch

import requests

from core.ci import cloud_gc, cloud_state
from core.config import ChannelRegistry
from core.shared import ai_quota
from core.shared.supabase_rest import paginated_get, request_with_retry
from core.storage import ChannelSupabaseStore


def _make_response(status_code: int, payload=None, headers: dict[str, str] | None = None) -> Mock:
    resp = Mock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = dict(headers or {})
    resp.text = "" if payload is None else json.dumps(payload)
    resp.json.return_value = payload
    return resp


class RequestWithRetryTests(unittest.TestCase):
    def test_retries_get_503_then_200(self):
        session = Mock()
        session.request.side_effect = [
            _make_response(503, {"error": "unavailable"}),
            _make_response(200, [{"ok": True}]),
        ]
        with patch("core.shared.supabase_rest.time.sleep") as sleep:
            resp = request_with_retry(
                "GET",
                "https://example.invalid/rest/v1/episodes",
                session=session,
                retries=3,
                backoff=0.25,
                timeout=10,
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(session.request.call_count, 2)
        sleep.assert_called_once_with(0.25)

    def test_never_retries_400_on_get(self):
        session = Mock()
        session.request.return_value = _make_response(400, {"message": "bad request"})
        with patch("core.shared.supabase_rest.time.sleep") as sleep:
            resp = request_with_retry(
                "GET",
                "https://example.invalid/rest/v1/episodes",
                session=session,
                retries=3,
                backoff=0.5,
            )
        self.assertEqual(resp.status_code, 400)
        session.request.assert_called_once()
        sleep.assert_not_called()

    def test_never_retries_non_idempotent_post_by_default(self):
        session = Mock()
        session.request.return_value = _make_response(503)
        with patch("core.shared.supabase_rest.time.sleep") as sleep:
            resp = request_with_retry(
                "POST",
                "https://example.invalid/rest/v1/episodes",
                session=session,
                retries=3,
                backoff=0.5,
                json=[{"episode_id": 1}],
            )
        self.assertEqual(resp.status_code, 503)
        session.request.assert_called_once()
        sleep.assert_not_called()

        session.reset_mock()
        session.request.side_effect = requests.ConnectionError("boom")
        with self.assertRaises(requests.ConnectionError):
            request_with_retry(
                "POST",
                "https://example.invalid/rest/v1/episodes",
                session=session,
                retries=3,
            )
        session.request.assert_called_once()

    def test_retries_idempotent_post_on_transient_error_and_exception(self):
        session = Mock()
        session.request.side_effect = [
            requests.Timeout("slow"),
            _make_response(429),
            _make_response(201, []),
        ]
        with patch("core.shared.supabase_rest.time.sleep") as sleep:
            resp = request_with_retry(
                "POST",
                "https://example.invalid/rest/v1/episodes",
                session=session,
                retries=3,
                backoff=0.5,
                idempotent=True,
                json=[{"episode_id": 1}],
            )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(session.request.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [0.5, 1.0])


class PaginatedGetTests(unittest.TestCase):
    def test_fetches_multiple_pages_with_range_headers(self):
        session = Mock()
        page1 = [{"episode_id": i} for i in range(1, 4)]
        page2 = [{"episode_id": i} for i in range(4, 7)]
        page3 = [{"episode_id": 7}]
        session.request.side_effect = [
            _make_response(206, page1, {"Content-Range": "0-2/7"}),
            _make_response(206, page2, {"Content-Range": "3-5/7"}),
            _make_response(200, page3, {"Content-Range": "6-6/7"}),
        ]
        headers = {"apikey": "test"}
        rows = paginated_get(
            "https://example.invalid/rest/v1/episodes",
            headers=headers,
            params={"select": "episode_id"},
            page_size=3,
            session=session,
        )
        self.assertEqual([r["episode_id"] for r in rows], [1, 2, 3, 4, 5, 6, 7])
        ranges = [c.kwargs["headers"]["Range"] for c in session.request.call_args_list]
        self.assertEqual(ranges, ["0-2", "3-5", "6-8"])
        self.assertNotIn("Range", headers)

    def test_handles_exact_multiple_with_416(self):
        session = Mock()
        session.request.side_effect = [
            _make_response(206, [{"episode_id": 1}, {"episode_id": 2}]),
            _make_response(416, None, {"Content-Range": "*/2"}),
        ]
        rows = paginated_get(
            "https://example.invalid/rest/v1/episodes",
            headers={"apikey": "test"},
            page_size=2,
            session=session,
        )
        self.assertEqual(len(rows), 2)


class ReconcileEpisodesTests(unittest.TestCase):
    def _store(self) -> ChannelSupabaseStore:
        store = ChannelSupabaseStore(ChannelRegistry.load("tiny_genius"))
        store.auth_headers = Mock(side_effect=lambda extra=None: ({"apikey": "k", **(extra or {})}, "secret_key"))
        return store

    @patch("core.storage.store.requests.delete")
    @patch("core.storage.store.paginated_get")
    def test_dry_run_reports_orphans_without_deleting(self, mock_get, mock_del):
        store = self._store()
        mock_get.return_value = [
            {"episode_id": 1, "status": "uploaded", "youtube_url": "https://youtu.be/aaa", "instagram_url": None, "facebook_url": None},
            {"episode_id": 2, "status": "pending", "youtube_url": "", "instagram_url": "", "facebook_url": ""},
            {"episode_id": 3, "status": "generated", "youtube_url": None, "instagram_url": None, "facebook_url": None},
            {"episode_id": 4, "status": "pending", "youtube_url": "https://youtu.be/bbb", "instagram_url": None, "facebook_url": None},
            {"episode_id": 5, "status": "pending", "youtube_url": None, "instagram_url": None, "facebook_url": None},
        ]
        res = store.reconcile_episodes({1}, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["orphan_ids"], [2, 3, 4, 5])
        self.assertEqual(res["deletable_ids"], [2, 5])
        self.assertEqual(res["protected_ids"], [3, 4])
        self.assertEqual(res["deleted"], 0)
        mock_del.assert_not_called()

    @patch("core.storage.store.requests.delete")
    @patch("core.storage.store.paginated_get")
    def test_apply_deletes_only_pending_without_urls(self, mock_get, mock_del):
        store = self._store()
        mock_get.return_value = [
            {"episode_id": 1, "status": "uploaded", "youtube_url": "https://youtu.be/1", "instagram_url": None, "facebook_url": None},
            {"episode_id": 2, "status": "generated", "youtube_url": None, "instagram_url": None, "facebook_url": None},
            {"episode_id": 3, "status": "pending", "youtube_url": None, "instagram_url": "https://ig/1", "facebook_url": None},
            {"episode_id": 4, "status": "pending", "youtube_url": None, "instagram_url": None, "facebook_url": "https://fb/1"},
            {"episode_id": 5, "status": "pending", "youtube_url": "", "instagram_url": None, "facebook_url": ""},
        ]
        mock_del.return_value = _make_response(200, [{"episode_id": 5}])
        res = store.reconcile_episodes({1}, dry_run=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["deletable_ids"], [5])
        self.assertEqual(res["protected_ids"], [2, 3, 4])
        self.assertEqual(res["deleted_ids"], [5])
        self.assertEqual(res["deleted"], 1)
        mock_del.assert_called_once()
        params = mock_del.call_args.kwargs["params"]
        self.assertEqual(params["episode_id"], "in.(5)")
        self.assertEqual(params["status"], "eq.pending")
        self.assertIn("youtube_url.is.null", params["and"])

    @patch("core.storage.store.requests.delete")
    @patch("core.storage.store.paginated_get")
    def test_refuses_empty_valid_ids(self, mock_get, mock_del):
        store = self._store()
        res = store.reconcile_episodes(set(), dry_run=False)
        self.assertFalse(res["ok"])
        self.assertTrue(res["refused"])
        self.assertEqual(res["reason"], "empty_valid_ids")
        mock_get.assert_not_called()
        mock_del.assert_not_called()

    @patch("core.storage.store.requests.delete")
    @patch("core.storage.store.paginated_get")
    def test_refuses_bulk_delete_over_50_percent_without_flag(self, mock_get, mock_del):
        store = self._store()
        mock_get.return_value = [
            {"episode_id": 1, "status": "uploaded", "youtube_url": "https://youtu.be/1", "instagram_url": None, "facebook_url": None},
            {"episode_id": 2, "status": "pending", "youtube_url": None, "instagram_url": None, "facebook_url": None},
            {"episode_id": 3, "status": "pending", "youtube_url": None, "instagram_url": None, "facebook_url": None},
        ]
        res = store.reconcile_episodes({1}, dry_run=False)
        self.assertFalse(res["ok"])
        self.assertTrue(res["refused"])
        self.assertEqual(res["reason"], "bulk_delete_refused")
        self.assertTrue(res["would_exceed_bulk_limit"])
        mock_del.assert_not_called()

        mock_del.return_value = _make_response(200, [{"episode_id": 2}, {"episode_id": 3}])
        allowed = store.reconcile_episodes({1}, dry_run=False, allow_bulk=True)
        self.assertTrue(allowed["ok"])
        self.assertEqual(allowed["deleted"], 2)


class PublishCounterCasRetryTests(unittest.TestCase):
    def _run_publish_counter(self, ledger: Mock):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "zinker" / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "stickman_episodes.json").write_text(json.dumps({"episodes": []}), encoding="utf8")
            db = Mock(channel="zinker", folder="zinker", tracker="stickman_episodes.json")
            with (
                patch.object(cloud_state, "connection", return_value=ledger),
                patch.object(cloud_state.time, "sleep") as sleep,
                patch("core.shared.ai_quota._shorts_ready_on", return_value=True),
            ):
                cloud_state.publish_counter(db, root)
            return sleep

    def test_retries_cas_conflict_and_http_409(self):
        ledger = Mock()
        ledger.read.side_effect = [None, {"rev": "r1"}, {"rev": "r2"}]
        ledger.set.side_effect = [
            RuntimeError("Cloud state POST failed: HTTP 409"),
            None,
            "r3",
        ]
        sleep = self._run_publish_counter(ledger)
        self.assertEqual(ledger.read.call_count, 3)
        self.assertEqual(ledger.set.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_exhausts_after_five_attempts(self):
        ledger = Mock()
        ledger.read.return_value = {"rev": "stale"}
        ledger.set.return_value = None
        with self.assertRaisesRegex(RuntimeError, "Concurrent readiness update"):
            self._run_publish_counter(ledger)
        self.assertEqual(ledger.set.call_count, 5)

    def test_non_409_error_fails_immediately(self):
        ledger = Mock()
        ledger.read.return_value = {"rev": "r1"}
        ledger.set.side_effect = RuntimeError("Cloud state PATCH failed: HTTP 500")
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self._run_publish_counter(ledger)
        self.assertEqual(ledger.set.call_count, 1)


class AiQuotaOpeningCleanupTests(unittest.TestCase):
    def test_admit_drops_stale_opening_on_admit_and_reject(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc).timestamp()
        row = {
            "id": "t1",
            "provider": "cloudflare",
            "pool": "cloudflare:abc",
            "model": "@cf/black-forest-labs/flux-2-klein-4b",
            "channel": "tiny_genius",
            "work": "short",
            "units": 200,
            "calls": 1,
        }
        state = {"opening": {"utc_day": "2026-12-17", "neurons": 9500}, "events": []}
        result, dirty = ai_quota.admit(state, row, ai_quota.limits("cloudflare", row["model"]), now)
        self.assertEqual(result[0], "ok")
        self.assertTrue(dirty)
        self.assertNotIn("opening", state)

        # Even on a denied call, stale opening is dropped and marked dirty once.
        rejected_state = {
            "opening": {"utc_day": "2026-12-17", "neurons": 9500},
            "events": [{**row, "id": "old", "at": now - 10, "blocked_until": now + 60}],
        }
        result2, dirty2 = ai_quota.admit(
            rejected_state, row, ai_quota.limits("cloudflare", row["model"]), now
        )
        self.assertEqual(result2[0], "cooldown")
        self.assertTrue(dirty2)
        self.assertNotIn("opening", rejected_state)

        # Same-day opening is preserved.
        fresh_state = {"opening": {"utc_day": "2026-12-23", "neurons": 9900}, "events": []}
        result3, dirty3 = ai_quota.admit(
            fresh_state, row, ai_quota.limits("cloudflare", row["model"]), now
        )
        self.assertEqual(result3[0], "daily units")
        self.assertFalse(dirty3)
        self.assertIn("opening", fresh_state)


class CloudGcTests(unittest.TestCase):
    def _iso(self, dt: datetime) -> str:
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def test_selects_only_orphaned_old_blobs_and_expired_artifacts(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        cur = "state/" + ("a" * 32) + "/0000.bin"
        prev = "state/" + ("b" * 32) + "/0000.bin"
        recent = "state/" + ("c" * 32) + "/0000.bin"
        orphan_old = "state/" + ("d" * 32) + "/0000.bin"
        unknown_ts = "state/" + ("e" * 32) + "/0000.bin"
        non_blob = "state/keep_me.json"
        head = {"current": {"keys": [cur]}, "previous": {"keys": [prev]}}

        state_objs = [
            {"key": cur, "updated_at": self._iso(now - timedelta(days=90)), "size": 10},
            {"key": prev, "updated_at": self._iso(now - timedelta(days=90)), "size": 10},
            {"key": recent, "updated_at": self._iso(now - timedelta(hours=12)), "size": 20},
            {"key": orphan_old, "updated_at": self._iso(now - timedelta(hours=36)), "size": 30},
            {"key": unknown_ts, "updated_at": None, "created_at": None, "size": 40},
            {"key": non_blob, "updated_at": self._iso(now - timedelta(days=90)), "size": 50},
        ]
        diag_objs = [
            {"key": "diagnostics/1/1/mod.json", "updated_at": self._iso(now - timedelta(days=31)), "size": 100},
            {"key": "diagnostics/2/1/mod.json", "updated_at": self._iso(now - timedelta(days=5)), "size": 200},
        ]
        art_objs = [
            {"key": "artwork/1/1.json", "updated_at": self._iso(now - timedelta(days=45)), "size": 300},
            {"key": "artwork/2/1.json", "updated_at": self._iso(now - timedelta(days=29)), "size": 400},
        ]
        targets, sections = cloud_gc.select_gc_targets(
            head,
            state_objs,
            diag_objs,
            art_objs,
            now=now,
            min_age_hours=24,
            retention_days=30,
        )
        self.assertEqual(
            targets,
            sorted([orphan_old, "diagnostics/1/1/mod.json", "artwork/1/1.json"]),
        )
        self.assertEqual(sections["state"]["protected_count"], 2)
        self.assertEqual(sections["state"]["kept_recent_count"], 1)
        self.assertEqual(sections["state"]["kept_unknown_ts_count"], 1)

    def test_refuses_state_gc_when_current_pointer_missing(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        orphan = "state/" + ("d" * 32) + "/0000.bin"
        targets, sections = cloud_gc.select_gc_targets(
            {},
            [{"key": orphan, "updated_at": self._iso(now - timedelta(days=10)), "size": 5}],
            [],
            [],
            now=now,
        )
        self.assertEqual(targets, [])
        self.assertEqual(sections["state"]["refused_reason"], "missing_current_pointer")

    def test_run_gc_dry_run_vs_apply_and_sync_drift(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        cur = "state/" + ("a" * 32) + "/0000.bin"
        orphan = "state/" + ("d" * 32) + "/0000.bin"
        tracker = {
            "episodes": [
                {"episode_id": 1, "status": "uploaded", "youtube_url": "https://youtu.be/SECRET_YT"},
                {"episode_id": 2, "status": "pending"},
            ]
        }
        packed = cloud_state.pack({"episodes_status.json": base64.b64encode(json.dumps(tracker).encode()).decode()})
        db = Mock(
            channel="tiny_genius",
            tracker="episodes_status.json",
            url="https://secret-proj.supabase.co",
        )
        db.http = Mock(headers={"apikey": "SECRET_KEY_123"})
        db.read.return_value = {"current": {"keys": [cur]}}
        db.blob.return_value = packed

        def fake_list(_db, prefix):
            if prefix == "state/":
                return [
                    {"key": cur, "updated_at": self._iso(now - timedelta(days=40)), "size": 10},
                    {"key": orphan, "updated_at": self._iso(now - timedelta(days=5)), "size": 25},
                ]
            return []

        with patch("core.ci.cloud_gc.paginated_get") as mock_pg:
            mock_pg.return_value = [
                {"episode_id": 1, "status": "uploaded"},
                {"episode_id": 2, "status": "generated"},
                {"episode_id": 99, "status": "pending"},
            ]
            dry = cloud_gc.run_gc(
                db,
                apply=False,
                check_sync_flag=True,
                now=now,
                list_fn=fake_list,
            )
            db.request.assert_not_called()
            self.assertEqual(dry["mode"], "dry-run")
            self.assertEqual(dry["deleted_count"], 0)
            self.assertFalse(dry["sync"]["in_sync"])
            self.assertEqual(dry["sync"]["orphan_db_ids"], [99])
            self.assertEqual(
                dry["sync"]["status_mismatches"],
                [{"episode_id": 2, "snapshot_status": "pending", "db_status": "generated"}],
            )
            rendered = json.dumps(dry) + "\n" + cloud_gc.format_summary_text(dry)
            self.assertNotIn("SECRET_KEY_123", rendered)
            self.assertNotIn("secret-proj.supabase.co", rendered)
            self.assertNotIn("SECRET_YT", rendered)

            applied = cloud_gc.run_gc(
                db,
                apply=True,
                check_sync_flag=False,
                now=now,
                list_fn=fake_list,
            )
            self.assertEqual(applied["deleted_count"], 1)
            db.request.assert_called_once_with(
                "DELETE",
                "/storage/v1/object/" + cloud_state.BUCKET,
                json={"prefixes": [orphan]},
            )

    def test_main_exits_nonzero_on_sync_drift_and_isolates_channel_env(self):
        with (
            patch.dict(
                os.environ,
                {
                    "STATE_SUPABASE_URL": "https://zk-only.example.invalid",
                    "STATE_SUPABASE_SECRET_KEY": "zk-secret-token",
                    "QUOTA_SUPABASE_URL": "https://tg-quota.example.invalid",
                    "QUOTA_SUPABASE_SECRET_KEY": "tg-quota-secret",
                },
                clear=True,
            ),
            patch("core.ci.cloud_gc.run_gc") as mock_run,
            patch("builtins.print") as mock_print,
        ):
            mock_run.return_value = {
                "channel": "zinker",
                "mode": "dry-run",
                "candidate_count": 0,
                "deleted_count": 0,
                "failed_chunks": 0,
                "state": {"total_objects": 0, "selected_count": 0, "selected_bytes": 0, "selected_keys": []},
                "diagnostics": {"total_objects": 0, "selected_count": 0, "selected_bytes": 0, "selected_keys": []},
                "artwork": {"total_objects": 0, "selected_count": 0, "selected_bytes": 0, "selected_keys": []},
                "sync": {
                    "table": "zinker_episodes",
                    "snapshot_count": 1,
                    "db_count": 2,
                    "orphan_db_count": 1,
                    "orphan_db_ids": [99],
                    "missing_db_count": 0,
                    "missing_db_ids": [],
                    "status_mismatch_count": 0,
                    "status_mismatches": [],
                    "in_sync": False,
                },
            }
            rc = cloud_gc.main(["--channel", "zinker", "--check-sync"])
            self.assertEqual(rc, 1)
            used_db = mock_run.call_args.args[0]
            self.assertEqual(used_db.channel, "zinker")
            self.assertEqual(used_db.url, "https://zk-only.example.invalid")
            out = "\n".join(str(c.args[0]) for c in mock_print.call_args_list)
            self.assertNotIn("zk-secret-token", out)
            self.assertNotIn("tg-quota-secret", out)
            self.assertNotIn("zk-only.example.invalid", out)


if __name__ == "__main__":
    unittest.main()
