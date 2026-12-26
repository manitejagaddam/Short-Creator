"""Verify all channel-registry consumers stay synced dynamically with ChannelRegistry."""

from __future__ import annotations

import datetime as dt
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from core.ci import cloud_state, dispatch, nightly, persist_state
from core.config import (
    ChannelConfig,
    ChannelPaths,
    ChannelRegistry,
    QuotaDef,
    REPO_ROOT,
    SlotDef,
    SupabaseChannelSettings,
)
from core.shared import ai_quota, publication_slots, quota_store


def _make_fake_channel(slug: str, folder: str, tracker: str, config_table: str, bucket: str, slot_key: str, action: str) -> ChannelConfig:
    root = (REPO_ROOT / folder).resolve()
    data_dir = root / "data"
    paths = ChannelPaths(
        root=root,
        env_file=root / ".env",
        credentials_dir=root / "credentials",
        data_dir=data_dir,
        output_dir=root / "output",
        logs_dir=root / "logs",
        episodes_file=data_dir / tracker,
        playlists_file=data_dir / "playlists.json",
        content_brain_file=data_dir / "content_brain.json",
        insights_history_file=data_dir / "insights_history.json",
        token_health_file=data_dir / "token_health.json",
        slot_recommendations_file=data_dir / "slot_recommendations.json",
        scripts_file=data_dir / "scripts.json",
    )
    return ChannelConfig(
        slug=slug,
        display_name=slug.title(),
        creative_plugin=slug,
        timezone="Asia/Kolkata",
        launch_start_date="2026-12-20",
        daily_quota=1,
        min_gap_minutes=60,
        slots={slot_key: SlotDef(key=slot_key, time_ist="10:00", cron_utc="30 4 * * *")},
        upload_targets=("yt", "ig"),
        video_duration_range=(15.0, 60.0),
        youtube_channel_id="",
        youtube_category_id="24",
        made_for_kids=False,
        default_privacy="public",
        env_prefix="FAKE_",
        quotas=QuotaDef(),
        supabase=SupabaseChannelSettings(
            bucket=bucket,
            episodes_table=f"{slug}_episodes",
            config_table=config_table,
        ),
        paths=paths,
        env={},
        extra={"dispatch_actions": [action]},
    )


class ChannelRegistrySyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.configs = ChannelRegistry.load_all()
        self.by_slug = {cfg.slug: cfg for cfg in self.configs}

    def test_manifests_keep_isolated_buckets_tables_and_quotas(self) -> None:
        self.assertEqual([cfg.slug for cfg in self.configs], ["tiny_genius", "zinker"])
        self.assertEqual(len({cfg.paths.root for cfg in self.configs}), len(self.configs))
        self.assertEqual(len({cfg.supabase.bucket for cfg in self.configs}), len(self.configs))
        self.assertEqual(len({cfg.supabase.config_table for cfg in self.configs}), len(self.configs))
        self.assertEqual(len({cfg.supabase.episodes_table for cfg in self.configs}), len(self.configs))
        self.assertEqual(self.by_slug["tiny_genius"].daily_quota, 4)
        self.assertEqual(self.by_slug["zinker"].daily_quota, 3)
        self.assertEqual(self.by_slug["tiny_genius"].supabase.bucket, "studio-media")
        self.assertEqual(self.by_slug["zinker"].supabase.bucket, "zinker-media")
        self.assertEqual(self.by_slug["tiny_genius"].supabase.episodes_table, "episodes")
        self.assertEqual(self.by_slug["zinker"].supabase.episodes_table, "zinker_episodes")
        # Shared private snapshot bucket stays distinct from per-channel media buckets.
        self.assertEqual(cloud_state.BUCKET, "pipeline-private")
        self.assertNotIn(cloud_state.BUCKET, {cfg.supabase.bucket for cfg in self.configs})

    def test_all_six_modules_match_channel_registry(self) -> None:
        expected_cloud = {
            cfg.slug: (
                cfg.paths.root.relative_to(REPO_ROOT).as_posix(),
                cfg.supabase.config_table,
                cfg.paths.episodes_file.name,
            )
            for cfg in self.configs
        }
        self.assertEqual(cloud_state.CHANNELS, expected_cloud)

        expected_dispatch = {
            cfg.slug: set(cfg.extra.get("dispatch_actions") or ())
            for cfg in self.configs
        }
        self.assertEqual(dispatch.CHANNEL_ONLY, expected_dispatch)
        with self.assertRaises(ValueError):
            dispatch.commands({"INPUT_CHANNEL": "unknown_channel", "INPUT_ACTION": "run_catchup"})

        expected_slots = {cfg.slug: tuple(cfg.slots) for cfg in self.configs}
        self.assertEqual(publication_slots.REGULAR_SLOTS, expected_slots)
        for cfg in self.configs:
            self.assertEqual(len(publication_slots.REGULAR_SLOTS[cfg.slug]), cfg.daily_quota)

        self.assertEqual(ai_quota.CHANNELS, tuple(cfg.slug for cfg in self.configs))

        expected_trackers = tuple(
            cfg.paths.episodes_file.relative_to(REPO_ROOT).as_posix()
            for cfg in self.configs
        )
        self.assertEqual(nightly.TRACKERS, expected_trackers)

        # persist_state.publish resolves channel root dynamically and rejects cross-channel or unknown slugs.
        with self.assertRaises(FileNotFoundError):
            persist_state.publish("main", ["tinygenius/data/scripts.json"], "msg", "nonexistent_channel")
        with self.assertRaises(ValueError):
            persist_state.publish("main", ["zinker/data/scripts.json"], "msg", "tiny_genius")
        with self.assertRaises(ValueError):
            persist_state.publish("main", ["tinygenius/data/scripts.json"], "msg", "zinker")

    def test_modules_follow_dynamic_registry_changes(self) -> None:
        fake = _make_fake_channel(
            slug="alpha_test",
            folder="alphatest",
            tracker="alpha_episodes.json",
            config_table="alpha_config",
            bucket="alpha-media",
            slot_key="morning_1000",
            action="alpha_only_action",
        )
        try:
            with patch.object(ChannelRegistry, "load_all", return_value=[fake]):
                self.assertEqual(
                    cloud_state._load_channels(),
                    {"alpha_test": ("alphatest", "alpha_config", "alpha_episodes.json")},
                )
                self.assertEqual(
                    dispatch._load_channel_only(),
                    {"alpha_test": {"alpha_only_action"}},
                )
                self.assertEqual(ai_quota.CHANNELS, ("alpha_test",))
                reloaded_slots = importlib.reload(publication_slots)
                self.assertEqual(reloaded_slots.REGULAR_SLOTS, {"alpha_test": ("morning_1000",)})
                with TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    tracker_path = root / "alphatest" / "data" / "alpha_episodes.json"
                    tracker_path.parent.mkdir(parents=True)
                    day = dt.date(2026, 12, 25)
                    tracker_path.write_text(
                        json.dumps(
                            {
                                "episodes": [
                                    {
                                        "episode_id": 1,
                                        "slot": "morning_1000",
                                        "scheduled_date": day.isoformat(),
                                        "status": "uploaded",
                                        "youtube_url": "https://youtu.be/alpha1",
                                        "youtube_uploaded_at": "2026-12-25T10:05:00+05:30",
                                        "ig_media_id": "ig-alpha-1",
                                    }
                                ]
                            }
                        ),
                        encoding="utf8",
                    )
                    with patch.object(quota_store, "ROOT", root), patch.dict(os.environ, {"AI_QUOTA_STORE": "sqlite"}):
                        self.assertTrue(ai_quota._shorts_ready_on(day.isoformat()))
                        self.assertTrue(nightly.delivered(day, root))
        finally:
            # Restore module state from the real YAML manifests after unpatching load_all.
            importlib.reload(publication_slots)

        with patch.object(ChannelRegistry, "load", return_value=fake) as load_mock:
            with patch.object(persist_state, "git"):
                with self.assertRaises(ValueError):
                    persist_state.publish("main", ["tinygenius/data/scripts.json"], "msg", "alpha_test")
            load_mock.assert_called_once_with("alpha_test")

    def test_import_orders_and_bootstrap_cli(self) -> None:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(REPO_ROOT)
        for snippet in (
            "import core.shared.ai_quota as q; assert q.CHANNELS == ('tiny_genius', 'zinker')",
            "import core.shared.llm_router, core.shared.ai_quota as q; assert len(q.CHANNELS) == 2",
            "import core.config, core.shared.ai_quota as q; assert len(q.CHANNELS) == 2",
        ):
            res = subprocess.run(
                [sys.executable, "-c", snippet],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"{snippet}\n{res.stderr}")

        cli = subprocess.run(
            [sys.executable, "core/ci/cloud_state.py", "--help"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertIn("tiny_genius", cli.stdout)
        self.assertIn("zinker", cli.stdout)

        # Simulate execution_plan.py bootstrap import without package context.
        boot_env = os.environ.copy()
        boot_env["PYTHONDONTWRITEBYTECODE"] = "1"
        boot_env.pop("PYTHONPATH", None)
        boot = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, 'core/ci'); from cloud_state import CHANNELS; assert set(CHANNELS) == {'tiny_genius', 'zinker'}"],
            cwd=str(REPO_ROOT),
            env=boot_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(boot.returncode, 0, boot.stderr)

    def test_channel_pipeline_bootstrap_installs_pyyaml(self) -> None:
        wf = yaml.safe_load(Path(".github/workflows/_channel_pipeline.yml").read_text(encoding="utf8"))
        steps = {s.get("id"): s for s in wf["jobs"]["run-pipeline"]["steps"]}
        self.assertIn("PyYAML", steps["runtime"]["run"])


if __name__ == "__main__":
    unittest.main()
