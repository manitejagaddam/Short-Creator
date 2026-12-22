import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from core.pipeline import bonus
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
                bonus.quota, "transaction", side_effect=lambda fn: fn(state)[0]
            ):
                self.assertTrue(bonus.budget(runner, 8))
                self.assertFalse(bonus.budget(runner, 42))
                self.assertEqual(state, {})

    def test_receipts_required_on_both_channels(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, name in enumerate(n.TRACKERS):
                path = root / name
                path.parent.mkdir(parents=True)
                rows = [
                    dict(status="uploaded", instagram_url="ig", slot=n.REGULAR_SLOTS["tiny_genius" if i == 0 else "zinker"][k], youtube_url=str(k), youtube_uploaded_at="2026-12-18T12:00:00Z")
                    for k in range(4 if i==0 else 3)
                ]
                path.write_text(json.dumps(dict(episodes=rows)))
            day = dt.date(2026, 12, 18)
            self.assertTrue(n.delivered(day, root))
            rows[-1]["slot"] = bonus.SLOT
            path.write_text(json.dumps(dict(episodes=rows)))
            self.assertFalse(n.delivered(day, root))

    def test_bonus_requires_quota_and_runs_once(self):
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 18, 23, 1)
        runner._last_upload_at = None
        runner.load_episodes.return_value = dict(episodes=[])
        ep = dict(slot=bonus.SLOT, episode_id=1, scheduled_date="2026-12-18",
                  script_override=[{}] * 8)
        runner._process_episodes_safely.side_effect = (
            lambda state, selected, **kw: selected[0].update(
                youtube_url="receipt", instagram_url="ig"))
        with (patch.object(n, "delivered", return_value=True),
              patch.object(bonus, "prepare", return_value=ep) as prepare,
              patch.object(bonus, "budget", return_value=False) as budget):
            self.assertEqual(n.nightly(runner), "No spare quota")
            prepare.assert_not_called()
            budget.return_value = True
            self.assertIn("uploaded", n.nightly(runner))
            self.assertEqual(n.nightly(runner), "Bonus already allocated")
            runner._process_episodes_safely.assert_called_once()
            prepare.assert_called_once()
