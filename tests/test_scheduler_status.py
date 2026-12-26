import unittest
from datetime import date
from unittest.mock import Mock, patch

from core.ci.scheduler_status import compute_minutes, summarize
from core.shared.publication_slots import REGULAR_SLOTS


class SchedulerStatus(unittest.TestCase):
    def test_older_and_partial_receipts_do_not_complete_today(self):
        day = date(2026, 12, 26)
        for channel, slots in REGULAR_SLOTS.items():
            rows = [dict(slot=slot, scheduled_date=str(day), status="uploaded",
                         youtube_url="youtube", ig_media_id="receipt") for slot in slots]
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
