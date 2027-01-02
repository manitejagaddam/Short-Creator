import base64
import json
import unittest
from datetime import timedelta

from core.ci.runtime_snapshot import pack
from core.scheduling.active_days import attach_active_days, scheduled_status
from datetime import date
from unittest.mock import Mock, patch

from core.ci.scheduler_status import compute_minutes, summarize
from core.shared.publication_slots import REGULAR_SLOTS


class SchedulerStatus(unittest.TestCase):
    def test_older_and_partial_receipts_do_not_complete_today(self):
        day = date(2026, 12, 26)
        for channel, slots in REGULAR_SLOTS.items():
            rows = [
                dict(
                    slot=slot,
                    scheduled_date=str(day),
                    status="uploaded",
                    youtube_url="youtube",
                    ig_media_id="receipt",
                )
                for slot in slots
            ]
            self.assertTrue(summarize(channel, rows, day)["complete"])
            rows.append(dict(rows[0], scheduled_date="2026-12-25"))
            rows[0].pop("ig_media_id")
            self.assertFalse(summarize(channel, rows, day)["complete"])
            self.assertFalse(summarize(channel, rows, day)["scripts_ready"])

    @patch("core.ci.scheduler_status.time.time", return_value=161)
    def test_compute_rollover_and_duplicate_attempt(self, _):
        db = Mock()
        db.read.return_value = dict(month="2026-12", jobs={"1:1": 500}, rev="old")
        env = dict(COMPUTE_START="100", GITHUB_RUN_ID="2", GITHUB_RUN_ATTEMPT="1")
        self.assertEqual(compute_minutes(db, "2027-01", env), 2)
        db.read.return_value = db.set.call_args.args[1]
        self.assertEqual(compute_minutes(db, "2027-01", env), 2)
        env["GITHUB_RUN_ATTEMPT"] = "2"
        self.assertEqual(compute_minutes(db, "2027-01", env), 4)

    def test_index_matches_receipts_without_loading_the_archive(self):
        day = date(2026, 12, 31)
        for channel, slots in REGULAR_SLOTS.items():
            db = Mock(channel=channel, tracker="tracker.json")
            rows = [
                dict(
                    slot=slot,
                    scheduled_date=str(day),
                    status="uploaded",
                    youtube_url="secret_url",
                    ig_media_id="private_id",
                )
                for slot in slots
            ]
            rows[0].pop("ig_media_id")
            rows.append(dict(rows[-1], slot="bonus_2300"))
            rows.append(dict(rows[-1], scheduled_date="2025-05-01"))
            files = {
                db.tracker: base64.b64encode(
                    json.dumps({"episodes": rows}).encode()
                ).decode()
            }
            info = attach_active_days(
                {"sha256": "abc", "parts": {"tracker": {}}},
                channel,
                files,
                db.tracker,
                day,
            )
            for private in ("secret_url", "private_id", "2025-05-01"):
                self.assertNotIn(private, json.dumps(info))
            for offset in (-1, 0, 1):
                target = day + timedelta(days=offset)
                self.assertEqual(
                    scheduled_status(db, info, target), summarize(channel, rows, target)
                )
            db.blob.assert_not_called()
            self.assertFalse(scheduled_status(db, info, day)["complete"])
            self.assertTrue(scheduled_status(db, info, day)["bonus_allocated"])

    def test_invalid_or_expired_summary_falls_back_to_tracker(self):
        day = date(2026, 12, 31)
        db = Mock(channel="zinker", tracker="tracker.json")
        files = {db.tracker: base64.b64encode(b'{"episodes":[]}').decode()}
        db.blob.return_value = pack(files)
        info = attach_active_days(
            {"sha256": "abc", "parts": {"tracker": {}}},
            db.channel,
            files,
            db.tracker,
            day,
        )
        # A legacy head has no parts and must still work with an absent or stale summary.
        info.pop("parts")
        self.assertFalse(
            scheduled_status(db, info, day + timedelta(days=2))["complete"]
        )
        info["active"]["days"][str(day)]["complete"] = True
        self.assertFalse(scheduled_status(db, info, day)["complete"])
        self.assertFalse(scheduled_status(db, {}, day)["complete"])
        self.assertEqual(db.blob.call_count, 3)

    def test_stale_compute_cannot_roll_back_new_month(self):
        db = Mock()
        db.read.return_value = {"month": "2027-01", "jobs": {"1:1": 22}}
        with self.assertRaisesRegex(RuntimeError, "Stale"):
            compute_minutes(db, "2026-12", {})
        db.set.assert_not_called()
