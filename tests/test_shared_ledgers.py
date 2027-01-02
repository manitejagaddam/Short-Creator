"""Concurrent access, restart safety and separate provider reset calendars."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from core.quota.youtube import YouTubeQuotaLedger
from core.shared.cloudflare_ledger import CloudflareNeuronLedger


class LedgerTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_separate_workers_leave_short_reserve(self):
        path = self.root / "images.json"
        workers = [CloudflareNeuronLedger(path, daily_limit=1000) for _ in range(12)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            accepted = list(
                pool.map(lambda w: w.reserve_image(reserve_images=1), workers)
            )
        self.assertEqual(sum(accepted), 4)
        self.assertEqual(CloudflareNeuronLedger(path).images_today(), 4)
        self.assertTrue(all(worker.remaining() == 200 for worker in workers))

    def test_stale_save_and_replay_do_not_lose_or_duplicate_spend(self):
        path = self.root / "youtube.json"
        a, b = YouTubeQuotaLedger(path), YouTubeQuotaLedger(path)
        a.record(50, "playlist", operation_id="first")
        b.record(50, "playlist", operation_id="second")
        a.save()
        a.record(50, "playlist", operation_id="first")
        self.assertEqual(YouTubeQuotaLedger(path).used(), 100)

    def test_unreadable_spend_is_never_reset(self):
        for provider in (YouTubeQuotaLedger, CloudflareNeuronLedger):
            path = self.root / provider.__name__
            ledger = provider(path)
            path.write_text("broken", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "unreadable"):
                ledger.save()
            self.assertEqual(path.read_text(), "broken")

    def test_utc_rollover_is_independent_of_pacific_midnight(self):
        clock = datetime(2027, 1, 2, 23, 59, tzinfo=timezone.utc)
        cf = CloudflareNeuronLedger(self.root / "cf", now_fn=lambda: clock)
        yt = YouTubeQuotaLedger(self.root / "yt", now_fn=lambda: clock)
        cf.record_image()
        yt.record(50, "playlist")
        clock = datetime(2027, 1, 3, 0, 1, tzinfo=timezone.utc)
        self.assertEqual((cf.used(), yt.used()), (0, 50))
        clock = clock.replace(hour=8)
        self.assertEqual(yt.used(), 0)
