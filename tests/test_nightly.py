import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from core.pipeline import bonus
import unittest
from unittest.mock import Mock, patch

from core.ci import nightly as n, long_priority
from core.runner import ChannelRegistry


class NightlyTests(unittest.TestCase):
    def test_long_capacity_uses_lower_balance_and_preserves_reserves(self):
        import hashlib
        import time

        quota = bonus.quota
        cfg = Mock(slug="tiny_genius")
        cfg.setting.return_value = "tiny"
        cfg.quotas.cloudflare_neurons_per_image = 200
        pool = "cloudflare:" + hashlib.sha256(b"tiny").hexdigest()[:20]
        event = dict(pool=pool, provider="cloudflare", channel=cfg.slug,
                     work="short", at=time.time(), units=9600, calls=48)
        state = {"events": [event]}
        ledger = Mock()
        ledger.remaining_images.return_value = 11
        with patch.dict("os.environ", AI_QUOTA_STORE="supabase"), patch.object(
            quota, "transaction", side_effect=lambda fn: fn(state)[0]
        ):
            self.assertEqual(quota.image_capacity(cfg, ledger), 2)
            self.assertEqual(quota.image_capacity(cfg, ledger, 1), 1)
            self.assertEqual(quota.image_capacity(cfg, ledger, 2), 0)
            ledger.remaining_images.return_value = 1
            self.assertEqual(quota.image_capacity(cfg, ledger), 1)
            self.assertEqual(state, {"events": [event]})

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

    def test_long_step_must_finish_before_bonus(self):
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 22, 23, 1)
        with (patch.object(n, "delivered", return_value=True),
              patch.object(n, "ready", return_value=False),
              patch.object(n, "publish") as publish):
            self.assertIn("long video", n.nightly(runner))
            publish.assert_not_called()
            runner.load_episodes.assert_not_called()

    def test_long_checkpoint_requires_complete_batch(self):
        for result in ({}, {"postponed": True}, {"action": "waiting_utc_reset"},
                       {"detail": "Image generation deferred"},
                       {"action": "prep_batch", "staged_images": 2, "planned_images": 8},
                       {"ok": False, "action": "render_and_publish"}):
            self.assertFalse(long_priority.completed(result))
        for result in ({"detail": "Batch checkpointed"}, {"status": "uploaded"},
                       {"action": "prep_batch", "staged_images": 8, "planned_images": 8},
                       {"action": "render_and_publish", "ok": True}):
            self.assertTrue(long_priority.completed(result))

    def test_checkpoint_scope_and_persistence(self):
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {
            "AI_CHANNEL": "zinker", "INPUT_ACTION": "long_step",
            "GITHUB_ACTIONS": "true", "RUNNER_TEMP": tmp, "GITHUB_RUN_ID": "12"
        }), patch.object(long_priority, "connection") as connect:
            db = connect.return_value
            db.read.return_value = None
            day = dt.datetime.now(long_priority.IST).date()
            long_priority.checkpoint({"status": "uploaded"})
            self.assertFalse(long_priority.ready("zinker", day))
            long_priority.confirm()
            db.read.return_value = db.set.call_args.args[1]
            self.assertTrue(long_priority.ready("zinker", day))
            self.assertFalse(long_priority.ready("tiny_genius", day))
            self.assertFalse(long_priority.ready("zinker", day + dt.timedelta(days=1)))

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
              patch.object(n, "ready", return_value=True),
              patch.object(bonus, "prepare", return_value=ep) as prepare,
              patch.object(bonus, "budget", return_value=False) as budget):
            self.assertEqual(n.nightly(runner), "No spare quota")
            prepare.assert_not_called()
            budget.return_value = True
            self.assertIn("uploaded", n.nightly(runner))
            self.assertEqual(n.nightly(runner), "Bonus already allocated")
            runner._process_episodes_safely.assert_called_once()
            prepare.assert_called_once()
