import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.ci import nightly as n
from core.runner import ChannelRegistry


class NightlyTests(unittest.TestCase):
    def test_forecast_never_reserves_or_exceeds_free_limit(self):
        with TemporaryDirectory() as tmp:
            runner = Mock()
            runner.cfg.setting.return_value = "test-account"
            runner.cfg.paths.data_dir = Path(tmp)
            runner.cfg.quotas = ChannelRegistry.load("zinker").quotas
            runner.cfg.slug = "zinker"
            state = {}
            with patch.object(
                n.quota, "transaction", side_effect=lambda fn: fn(state)[0]
            ):
                self.assertTrue(n.budget(runner, 8))
                self.assertFalse(n.budget(runner, 42))
                self.assertEqual(state, {})

    def test_receipts_required_on_both_channels(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, name in enumerate(n.TRACKERS):
                path = root / name
                path.parent.mkdir(parents=True)
                rows = [
                    dict(youtube_url=str(k), youtube_uploaded_at="2026-12-18T12:00:00Z")
                    for k in range(4 if i==0 else 3)
                ]
                path.write_text(json.dumps(dict(episodes=rows)))
            day = dt.date(2026, 12, 18)
            self.assertTrue(n.delivered(day, root))
            rows[-1]["slot"] = n.SLOT
            path.write_text(json.dumps(dict(episodes=rows)))
            self.assertFalse(n.delivered(day, root))

    def test_ranked_bonus_keeps_six_and_does_not_repeat(self):
        for channel in ("tiny_genius", "zinker"):
            with self.subTest(channel=channel), TemporaryDirectory() as tmp:
                cfg = ChannelRegistry.load(channel)
                folder = Path(tmp)
                library = n.read(cfg.paths.data_dir / "reserve_library.json")
                path = folder / "reserve_library.json"
                path.write_text(json.dumps(library))
                journal = folder / "creator_daily.json"
                runner = Mock()
                runner.cfg = SimpleNamespace(
                    slug=channel,
                    paths=SimpleNamespace(
                        data_dir=folder, playlists_file=cfg.paths.playlists_file
                    ),
                    daily_quota=3,
                    launch_start_date=cfg.launch_start_date,
                    slots=cfg.slots,
                )
                runner.now.return_value = dt.datetime(2026, 12, 18, 23, 1)
                runner._last_upload_at = None
                rows = [dict(episode_id=1, title="unrelated", status="uploaded")]
                runner.load_episodes.return_value = dict(episodes=rows)
                runner._process_episodes_safely.side_effect = (
                    lambda state, selected, **kw: selected[0].update(
                        youtube_url="receipt"
                    )
                )
                with (
                    patch.object(n, "delivered", return_value=True),
                    patch.object(n, "budget") as budget,
                ):
                    budget.return_value = False
                    self.assertEqual(n.nightly(runner), "No spare quota")
                    self.assertEqual(len(n.read(journal)["fifo"]), 6)
                    budget.return_value = True
                    self.assertIn("uploaded", n.nightly(runner))
                    self.assertEqual(
                        rows[-1]["critic_score"],
                        max(r["data"]["meta"]["score"] for r in library[:7]),
                    )
                    self.assertEqual(n.nightly(runner), "Bonus already allocated")
                    runner._process_episodes_safely.assert_called_once()
                    fifo = n.read(journal)["fifo"]
                    self.assertEqual(len(fifo), 6)
                    self.assertNotIn(
                        rows[-1]["creator"]["reserve_id"], [r["id"] for r in fifo]
                    )
