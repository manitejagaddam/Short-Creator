import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from core.analytics.collector import BaseAnalyticsCollector, _normalize_title_key
from core.ci import dispatch, poster, scheduled
from core.dashboard import BaseDashboardApp
from core.pipeline.upload_guard import guarded, UnresolvedUpload
from core.shared.quota_ledger import YouTubeQuotaLedger
from core.shared.spend import apply, reconcile_ledger


class ReviewTests(unittest.TestCase):
    def test_scope(self):
        rows = [dict(episode_id=i, scheduled_date="2026-12-18") for i in (3, 7)]
        self.assertEqual(poster.select(rows, {"INPUT_EP": "7"}), rows[1:])
        for env in (
            {},
            {"INPUT_EP": "8"},
            {"INPUT_EP": "7", "INPUT_DATE": "2026-12-17"},
        ):
            self.assertEqual(poster.select(rows, env), [])
        self.assertEqual(
            poster.select(rows, {"INPUT_ACTION": "generate_all_posters"}), rows
        )

    def test_ledger_union(self):
        for images in (0, 1):
            day = "2026-12-18"
            base = {"days": {day: {"used": 10, "calls": {}, "images": 0}}}
            left, right = copy.deepcopy(base), copy.deepcopy(base)
            apply(left["days"][day], 1, "test", 1, images, "a")
            apply(right["days"][day], 4, "test", 1, images, "b")
            right["days"]["2026-12-19"] = {"used": 1, "calls": {}}
            merged = reconcile_ledger(*map(json.dumps, (base, left, right)))
            days = json.loads(merged)["days"]
            self.assertEqual(days[day]["used"], 15)
            self.assertEqual(days[day]["images"], 2 * images)
            self.assertIn("2026-12-19", days)
            self.assertEqual(
                reconcile_ledger(json.dumps(base), json.dumps(left), merged), merged
            )
            left["days"][day]["used"] += 1
            with self.assertRaises(ValueError):
                reconcile_ledger(*map(json.dumps, (base, left, right)))
        with self.assertRaises(ValueError):
            reconcile_ledger(None, b"{", b"{}")

    @patch.dict(os.environ, AI_QUOTA_STORE="github")
    def test_upload_restart(self):
        for stage in ("receipt", "quota", "intent"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                db = {}

                def tx(change):
                    state = copy.deepcopy(db)
                    result, dirty = change(state)
                    if dirty:
                        db.update(copy.deepcopy(state))
                    return result

                runner = Mock()
                runner.cfg.slug = "zinker"
                runner.quota = YouTubeQuotaLedger(Path(tmp) / "ledger.json")
                uploader = Mock(return_value={"video_id": "abc1234"})
                ep = {"episode_id": 7}
                save = Mock(
                    side_effect=[OSError()]
                    if stage == "intent"
                    else [None, OSError()]
                    if stage == "receipt"
                    else None
                )
                charge = runner.quota.record
                with patch("core.pipeline.upload_guard.transaction", side_effect=tx):
                    with patch.object(
                        runner.quota,
                        "record",
                        side_effect=OSError() if stage == "quota" else charge,
                    ):
                        with self.assertRaises(OSError):
                            guarded(runner, ep, "youtube", save, uploader)(
                                video_url="render"
                            )
                    op = guarded(runner, {"episode_id": 7}, "youtube", Mock(), uploader)
                    if stage == "intent":
                        with self.assertRaises(UnresolvedUpload):
                            op(video_url="render")
                        uploader.assert_not_called()
                        continue
                    for _ in range(2):
                        self.assertEqual(op(video_url="render")["video_id"], "abc1234")
                    uploader.assert_called_once()
                    self.assertEqual(runner.quota._today()["calls"]["upload"], 1)

    @patch.dict(os.environ, AI_QUOTA_STORE="local")
    def test_lost_response_reconciles_without_reupload(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Mock()
            runner.cfg.slug = "tiny_genius"
            runner.now.return_value.isoformat.return_value = "2026-12-17T18:00:00+05:30"
            runner.quota = YouTubeQuotaLedger(Path(tmp) / "ledger.json")
            runner._find_existing_youtube_upload.return_value = dict(
                video_id="abcdefghi12", published_at="2026-12-17T12:31:00Z"
            )
            upload = Mock(side_effect=TimeoutError())
            wrapped = guarded(
                runner, {"episode_id": 12}, "youtube", Mock(), upload, long=True
            )
            with self.assertRaises(TimeoutError):
                wrapped(title="episode", video_url="render")
            with self.assertRaises(UnresolvedUpload):
                wrapped(title="episode", video_url="other")
            self.assertEqual(
                wrapped(title="episode", video_url="render")["video_id"], "abcdefghi12"
            )
            upload.assert_called_once()
            self.assertEqual(runner.quota._today()["calls"]["upload"], 1)

    def test_unicode_matching(self):
        self.assertNotEqual(_normalize_title_key("కల"), _normalize_title_key("కాల"))
        self.assertEqual(_normalize_title_key("⭐ ఏది ABC #Shorts"), "ఏది abc")
        episodes = [
            dict(
                episode_id=i,
                title="తెలుగు",
                youtube_url=f"https://youtu.be/abcdefghij{i}",
            )
            for i in (1, 2)
        ]
        episodes.append(
            dict(episode_id=3, title="మాట", youtube_url="https://youtu.be/abcdefghij3")
        )
        videos = [
            dict(title="తెలుగు"),
            dict(title="renamed", video_id="abcdefghij1"),
            dict(title="మాట", video_id="otherother1"),
        ]
        plugin = Mock()
        plugin.classify_episode_analytics.return_value = ("track", "hook")
        BaseAnalyticsCollector(Mock(), plugin, Mock()).match_and_aggregate(
            episodes, dict(videos=videos), {}, "now"
        )
        self.assertEqual(
            [v["match_status"] for v in videos],
            ["ambiguous", "video_id", "conflicting_id"],
        )
        self.assertEqual(videos[1]["episode_id"], 1)

    def test_dashboard_guards(self):
        app = Mock(host="localhost", port=8080, auth_token="secret")
        cls = BaseDashboardApp._make_handler_class(app)
        handler = object.__new__(cls)
        handler._send_json = Mock()
        handler.headers = {"Host": "localhost:8080", "Origin": "http://wrong.invalid"}
        self.assertFalse(handler._validate_request_origin())
        self.assertFalse(handler._require_dashboard_token())

    def test_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary"
            with (
                patch.dict(
                    os.environ, INPUT_CHANNEL="zinker", GITHUB_STEP_SUMMARY=str(path)
                ),
                patch.object(scheduled, "defer_long_prep", return_value=False),
                patch.object(
                    scheduled.subprocess, "run", return_value=Mock(returncode=2)
                ),
            ):
                dispatch.report("Short", "completed")
                with self.assertRaises(SystemExit):
                    scheduled.main("long_step")
                with patch.dict(
                    os.environ, INPUT_ACTION="token_health", INPUT_DRY_RUN="true"
                ):
                    dispatch.main()
                summary = path.read_text(encoding="utf8")
                for msg in (
                    "Short — completed",
                    "long_step — failed",
                    "0 operations executed",
                ):
                    self.assertIn(msg, summary)
