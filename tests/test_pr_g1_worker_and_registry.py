"""Regression tests for PR G1: worker deploy workflow, registry derivations, watchdog glob, paired cron."""

from __future__ import annotations

import datetime as dt
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from core import topics
from core.ci import artifact_retention, execution_plan
from core.ci.publication_status import (
    IST,
    MAX_SCHEDULE_LAG_MINUTES,
    parse_cron_last_fire,
)
from core.config import (
    ChannelConfig,
    ChannelPaths,
    ChannelRegistry,
    QuotaDef,
    REPO_ROOT,
    SlotDef,
    SupabaseChannelSettings,
)
from core.runner import BasePipelineRunner
from core.scripts import scaffold_channel


def _fake_channel(
    slug: str,
    folder: str,
    *,
    plugin: str | None = None,
    extra: dict | None = None,
    data_dir: Path | None = None,
) -> ChannelConfig:
    root = (REPO_ROOT / folder).resolve()
    ddir = data_dir if data_dir is not None else root / "data"
    paths = ChannelPaths(
        root=root,
        env_file=root / ".env",
        credentials_dir=root / "credentials",
        data_dir=ddir,
        output_dir=root / "output",
        logs_dir=root / "logs",
        episodes_file=ddir / "episodes.json",
        playlists_file=ddir / "playlists.json",
        content_brain_file=ddir / "content_brain.json",
        insights_history_file=ddir / "insights_history.json",
        token_health_file=ddir / "token_health.json",
        slot_recommendations_file=ddir / "slot_recommendations.json",
        scripts_file=ddir / "scripts.json",
    )
    return ChannelConfig(
        slug=slug,
        display_name=slug.title(),
        creative_plugin=plugin or slug,
        timezone="Asia/Kolkata",
        launch_start_date="2026-12-20",
        daily_quota=1,
        min_gap_minutes=60,
        slots={"slot_a": SlotDef(key="slot_a", time_ist="10:00", cron_utc="30 4 * * *")},
        upload_targets=("yt", "ig"),
        video_duration_range=(15.0, 60.0),
        youtube_channel_id="",
        youtube_category_id="24",
        made_for_kids=False,
        default_privacy="public",
        env_prefix="FAKE_",
        quotas=QuotaDef(),
        supabase=SupabaseChannelSettings(bucket=f"{slug}-media"),
        paths=paths,
        env={},
        extra=dict(extra or {}),
    )


def _frozen_datetime(target_now: dt.datetime):
    class _FrozenDT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return target_now.astimezone(tz) if tz else target_now

    return _FrozenDT


class PrG1WorkflowTests(unittest.TestCase):
    def test_deploy_scheduler_worker_workflow_structure_and_secret_guard(self) -> None:
        wf_path = REPO_ROOT / ".github" / "workflows" / "deploy_scheduler_worker.yml"
        self.assertTrue(wf_path.is_file())
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        # PyYAML parses top-level "on:" as boolean True under YAML 1.1.
        triggers = data.get("on") if "on" in data else data[True]
        self.assertIn("workflow_dispatch", triggers)
        self.assertEqual(triggers["push"]["branches"], ["main"])
        self.assertEqual(triggers["push"]["paths"], ["core/ci/scheduler_worker/**"])

        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertEqual(
            data["concurrency"],
            {"group": "deploy-scheduler-worker", "cancel-in-progress": False},
        )

        steps = data["jobs"]["deploy"]["steps"]
        checkout = steps[0]
        self.assertEqual(checkout["uses"], "actions/checkout@v7")
        self.assertIs(checkout["with"]["persist-credentials"], False)

        setup_node = steps[1]
        self.assertTrue(setup_node["uses"].startswith("actions/setup-node@"))
        self.assertEqual(str(setup_node["with"]["node-version"]), "22")

        syntax = steps[2]
        self.assertEqual(syntax["run"].strip(), "node --check core/ci/scheduler_worker/worker.js")

        deploy = steps[3]
        self.assertEqual(deploy["working-directory"], "core/ci/scheduler_worker")
        self.assertEqual(
            deploy["env"],
            {
                "CLOUDFLARE_API_TOKEN": "${{ secrets.CLOUDFLARE_DEPLOY_TOKEN }}",
                "CLOUDFLARE_ACCOUNT_ID": "${{ secrets.CLOUDFLARE_ACCOUNT_ID }}",
            },
        )
        run_script = deploy["run"]
        self.assertIn('if [ -z "${CLOUDFLARE_API_TOKEN:-}" ]', run_script)
        self.assertIn('if [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]', run_script)
        self.assertIn("CLOUDFLARE_DEPLOY_TOKEN", run_script)
        self.assertIn("CLOUDFLARE_ACCOUNT_ID", run_script)
        self.assertIn("npx --yes wrangler@4 deploy", run_script)
        for line in run_script.splitlines():
            if "echo " in line:
                self.assertNotIn("$CLOUDFLARE_API_TOKEN", line)
                self.assertNotIn("$CLOUDFLARE_ACCOUNT_ID", line)
                self.assertNotIn("${CLOUDFLARE_", line)

        node_bin = shutil.which("node")
        if node_bin:
            proc = subprocess.run(
                [node_bin, "--check", "core/ci/scheduler_worker/worker.js"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_daily_watchdog_cleanup_uses_glob(self) -> None:
        wf_path = REPO_ROOT / ".github" / "workflows" / "daily_watchdog.yml"
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        cleanup = data["jobs"]["check-health"]["steps"][-1]
        self.assertEqual(cleanup["if"], "always()")
        self.assertEqual(cleanup["run"].strip(), 'rm -f "$RUNNER_TEMP"/watchdog_*.json')
        self.assertNotIn("watchdog_tiny_genius.json", cleanup["run"])
        self.assertNotIn("watchdog_zinker.json", cleanup["run"])


class PrG1RegistryTests(unittest.TestCase):
    def test_topics_slots_derived_dynamically_without_circular_imports(self) -> None:
        self.assertEqual(
            topics.SLOTS,
            {
                "tiny_genius": ("library", "inventions", "devotional", "daily"),
                "zinker": ("school", "friends", "everyday"),
            },
        )
        fake_override = _fake_channel(
            "science_snacks",
            "sciencesnacks",
            plugin="tiny_genius",
            extra={"topic_slots": ["science", "space"]},
        )
        fake_plugin_default = _fake_channel(
            "campus_gags",
            "campusgags",
            plugin="zinker",
        )
        try:
            with patch.object(
                ChannelRegistry,
                "load_all",
                return_value=[fake_override, fake_plugin_default],
            ):
                reloaded = importlib.reload(topics)
                self.assertEqual(
                    reloaded.SLOTS,
                    {
                        "science_snacks": ("science", "space"),
                        "campus_gags": ("school", "friends", "everyday"),
                    },
                )
        finally:
            importlib.reload(topics)

        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(REPO_ROOT)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import core.topics as t, core.config; assert set(t.SLOTS) == {'tiny_genius', 'zinker'}",
            ],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_artifact_retention_channel_dirs_dynamic_and_bootstrap_safe(self) -> None:
        self.assertEqual(
            artifact_retention.CHANNEL_DIRS,
            {"tiny_genius": "tinygenius", "zinker": "zinker"},
        )
        fake = _fake_channel("alpha_test", "alphatest")
        try:
            with patch.object(ChannelRegistry, "load_all", return_value=[fake]):
                reloaded = importlib.reload(artifact_retention)
                self.assertEqual(reloaded.CHANNEL_DIRS, {"alpha_test": "alphatest"})
        finally:
            importlib.reload(artifact_retention)

        boot_env = os.environ.copy()
        boot_env["PYTHONDONTWRITEBYTECODE"] = "1"
        boot_env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, 'core/ci'); "
                "from artifact_retention import CHANNEL_DIRS; "
                "assert CHANNEL_DIRS == {'tiny_genius': 'tinygenius', 'zinker': 'zinker'}",
            ],
            cwd=str(REPO_ROOT),
            env=boot_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def _run_preflight_for(self, cfg: ChannelConfig) -> dict:
        fake_lock = SimpleNamespace(
            check_env_collisions=lambda: {"isolated": True, "isolation_collisions": []},
            verify_meta_lock=lambda verify_live=False: {
                "ig_ready": True,
                "fb_ready": False,
                "hosting_mode": "cloudinary",
                "collision_blocked": False,
            },
        )
        fake_yt = SimpleNamespace(
            check_youtube_config=lambda verify_live=False: {
                "ready_to_upload": True,
                "expected_channel_id": "UC_TEST",
                "errors": [],
                "collision_blocked": False,
            }
        )
        fake_plugin = SimpleNamespace(preflight_checks=lambda results: None)
        runner = BasePipelineRunner(
            cfg,
            fake_plugin,
            yt=fake_yt,
            meta=SimpleNamespace(),
            store=None,
            lock=fake_lock,
        )
        with (
            patch.object(runner, "load_episodes", return_value={"episodes": [{"episode_id": 1}]}),
            patch("core.runner.shutil.which", return_value="ffmpeg"),
        ):
            return runner.run_preflight()

    def test_runner_preflight_long_catalog_capability(self) -> None:
        with TemporaryDirectory() as tmp:
            ddir = Path(tmp)
            # A long-enabled channel must have a valid catalog.
            tg_cfg = _fake_channel("tiny_genius", "tinygenius", extra={"long_episodes": True}, data_dir=ddir)
            rep_tg = self._run_preflight_for(tg_cfg)
            long_checks = [c for c in rep_tg["checks"] if c["name"] == "Long episodes catalog"]
            self.assertEqual(len(long_checks), 1)
            self.assertEqual(long_checks[0]["status"], "FAIL")

            # Registration alone does not imply long-form support.
            custom_cfg = _fake_channel("side_channel", "sidechannel", data_dir=ddir)
            with patch("core.runner.ChannelRegistry.load_all", return_value=[custom_cfg]):
                rep_custom = self._run_preflight_for(custom_cfg)
            self.assertFalse(any(c["name"] == "Long episodes catalog" for c in rep_custom["checks"]))

            # Registered channel with explicit extra.long_episodes=False skips check.
            disabled_cfg = _fake_channel(
                "zinker", "zinker", extra={"long_episodes": False}, data_dir=ddir
            )
            rep_disabled = self._run_preflight_for(disabled_cfg)
            self.assertFalse(any(c["name"] == "Long episodes catalog" for c in rep_disabled["checks"]))

            # Valid long_episodes.json on unregistered channel triggers and PASSes check.
            (ddir / "long_episodes.json").write_text(json.dumps({"episodes": []}), encoding="utf-8")
            rep_with_file = self._run_preflight_for(custom_cfg)
            file_checks = [c for c in rep_with_file["checks"] if c["name"] == "Long episodes catalog"]
            self.assertEqual(len(file_checks), 1)
            self.assertEqual(file_checks[0]["status"], "PASS")

    def test_scaffold_channel_uses_registry_plugins(self) -> None:
        self.assertEqual(scaffold_channel._supported_plugins(), ("tiny_genius", "zinker"))
        with self.assertRaises(ValueError):
            scaffold_channel.scaffold_channel(
                slug="bad_plugin_ch", name="Bad", plugin="nonexistent"
            )

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmpl_dir = root / "core" / "channels" / "_template"
            tmpl_dir.mkdir(parents=True)
            shutil.copy2(
                REPO_ROOT / "core" / "channels" / "_template" / "channel.yaml",
                tmpl_dir / "channel.yaml",
            )
            created = scaffold_channel.scaffold_channel(
                slug="science_snacks",
                name="Science Snacks",
                plugin="tiny_genius",
                repo_root=root,
            )
            self.assertTrue(created["ok"])
            with self.assertRaises(FileExistsError):
                scaffold_channel.scaffold_channel(
                    slug="science_snacks",
                    name="Science Snacks",
                    plugin="tiny_genius",
                    repo_root=root,
                )

            fake_alpha = _fake_channel("alpha_ch", "alphach", plugin="alpha_plugin")
            with patch.object(ChannelRegistry, "load_all", return_value=[fake_alpha]):
                self.assertEqual(scaffold_channel._supported_plugins(), ("alpha_plugin",))
                with self.assertRaises(ValueError):
                    scaffold_channel.scaffold_channel(
                        slug="another_ch",
                        name="Another",
                        plugin="tiny_genius",
                        repo_root=root,
                    )
                res_alpha = scaffold_channel.scaffold_channel(
                    slug="alpha_clone",
                    name="Alpha Clone",
                    plugin="alpha_plugin",
                    repo_root=root,
                )
                self.assertEqual(res_alpha["creative_plugin"], "alpha_plugin")


class PrG1PairedCronTests(unittest.TestCase):
    def test_paired_retry_fire_passes_and_stale_lag_skips(self) -> None:
        self.assertEqual(MAX_SCHEDULE_LAG_MINUTES, 180)
        for cron, retry_now, expected_retry, boundary_now, stale_now, action, slot in (
            (
                "30 13,14 * * *",
                dt.datetime(2026, 12, 25, 14, 31, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 14, 30, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 17, 30, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 17, 31, tzinfo=dt.timezone.utc),
                "run_catchup",
                "slot_5_1900",
            ),
            (
                "17 0,2 * * *",
                dt.datetime(2026, 12, 25, 2, 18, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 2, 17, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 5, 17, tzinfo=dt.timezone.utc),
                dt.datetime(2026, 12, 25, 5, 18, tzinfo=dt.timezone.utc),
                "create_scripts",
                "all",
            ),
        ):
            fire_utc, fire_ist_date, lag = parse_cron_last_fire(cron, now=retry_now)
            self.assertEqual(fire_utc, expected_retry, cron)
            self.assertEqual(fire_ist_date, dt.date(2026, 12, 25), cron)
            self.assertEqual(lag, 1, cron)

            _, _, boundary_lag = parse_cron_last_fire(cron, now=boundary_now)
            self.assertEqual(boundary_lag, 180, cron)

            stale_fire, _, stale_lag = parse_cron_last_fire(cron, now=stale_now)
            self.assertEqual(stale_fire, expected_retry, cron)
            self.assertEqual(stale_lag, 181, cron)

            env = {
                "EVENT_NAME": "schedule",
                "INPUT_CHANNEL": "tiny_genius",
                "INPUT_ACTION": action,
                "INPUT_SLOT": slot,
                "INPUT_SCHEDULE": cron,
            }
            with (
                patch("datetime.datetime", _frozen_datetime(retry_now.astimezone(IST))),
                patch("core.ci.execution_plan.already_delivered", return_value=False),
                patch(
                    "core.ci.publication_status.parse_cron_last_fire",
                    wraps=lambda expr, _now=retry_now, **kw: parse_cron_last_fire(expr, now=_now, **kw),
                ),
            ):
                mode_ok = execution_plan.plan(dict(env))
            self.assertNotEqual(mode_ok, "skip", f"{cron} false-skipped at retry+1m")

            with (
                patch("datetime.datetime", _frozen_datetime(stale_now.astimezone(IST))),
                patch("core.ci.execution_plan.already_delivered", return_value=False),
                patch(
                    "core.ci.publication_status.parse_cron_last_fire",
                    wraps=lambda expr, _now=stale_now, **kw: parse_cron_last_fire(expr, now=_now, **kw),
                ),
            ):
                mode_stale = execution_plan.plan(dict(env))
            self.assertEqual(mode_stale, "skip", f"{cron} failed to skip at lag=181m")

        # Skew remains clamped to 120s so 14:27 UTC stays on primary 13:30 UTC (lag=57m).
        early_check = dt.datetime(2026, 12, 25, 14, 27, tzinfo=dt.timezone.utc)
        fire_utc, _, lag = parse_cron_last_fire("30 13,14 * * *", now=early_check, skew_seconds=3600)
        self.assertEqual(fire_utc, dt.datetime(2026, 12, 25, 13, 30, tzinfo=dt.timezone.utc))
        self.assertEqual(lag, 57)


if __name__ == "__main__":
    unittest.main()
