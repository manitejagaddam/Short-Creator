"""Offline integration checks. Only a disposable local Git remote is used."""

import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core.ci import persist_state, prepare_environment
from core.ci.dispatch import CHANNEL_ONLY, COMMON, commands
from core.runner import BasePipelineRunner, build_arg_parser
from core.telemetry import SlotOptimizer, SundayAnalyticsReporter, TokenHealthMonitor
from tinygenius import daily_runner
from tinygenius.long_renderer import _overlay, _prepare_overlay
from zinker import runner


class IntegrationTests(unittest.TestCase):
    def test_stale_journal_cannot_replace_selection_or_fifo(self):
        def encode(value):
            return json.dumps(value).encode()

        committed = dict(date="2026-12-17", calls=48, selected={"15": {"score": 77.5}}, fifo=[{"id": "held"}])
        stale = dict(date="2026-12-17", calls=31, selected={}, fifo=[])
        merged = persist_state.reconcile(
            "tinygenius/data/creator_daily.json", encode(dict(stale, calls=24)),
            encode(stale), encode(committed), None,
        )
        self.assertEqual(json.loads(merged), dict(committed, calls=55))
        tomorrow = encode(dict(stale, date="2026-12-18", calls=1))
        self.assertEqual(persist_state.reconcile(
            "zinker/data/creator_daily.json", None, encode(stale), tomorrow, None,
        ), tomorrow)

    def test_cli_parity(self):
        parsers = {
            "core.runner": build_arg_parser(),
            "tinygenius.daily_runner": daily_runner.build_arg_parser(),
            "zinker.runner": runner.build_arg_parser(),
        }
        for channel, extra in CHANNEL_ONLY.items():
            for action in COMMON | extra:
                for dry in ("true", "false"):
                    with self.subTest(channel=channel, action=action, dry=dry):
                        calls = commands(
                            {
                                "INPUT_CHANNEL": channel,
                                "INPUT_ACTION": action,
                                "INPUT_DRY_RUN": dry,
                                "INPUT_EP": "7",
                                "INPUT_FORCE": "true",
                            }
                        )
                        for call in calls:
                            if call[0] == "-m" and call[1] in parsers:
                                parsers[call[1]].parse_args(call[2:])

    def test_imports(self):
        for cls in (TokenHealthMonitor, SlotOptimizer, SundayAnalyticsReporter):
            self.assertTrue(cls.__module__.startswith("core.analytics."))
        self.assertTrue(BasePipelineRunner._is_transient_error("timeout"))
        self.assertFalse(BasePipelineRunner._is_transient_error("invalid format"))

    def test_credentials(self):
        for channel, prefix in (("tinygenius", ""), ("zinker", "ZINKER_")):
            with (
                tempfile.TemporaryDirectory() as tmp,
                contextlib.chdir(tmp),
                patch.dict(
                    os.environ,
                    {
                        "CFG_ENV_PREFIX": prefix,
                        "CFG_CREDS_DIR": f"{channel}/credentials",
                        "CFG_ENV_FILE": f"{channel}/test.env",
                        "YOUTUBE_TOKEN_JSON": "{}",
                    },
                    clear=True,
                ),
            ):
                prepare_environment.main()
                settings = Path(channel, "test.env").read_text().splitlines()
                self.assertIn(prefix + "FREE_TIER_ONLY=true", settings)
                locale, voice = ("en-IN", "Prabhat") if prefix else ("te-IN", "Shruti")
                self.assertIn(prefix + "TTS_PROVIDER=edge_tts", settings)
                self.assertIn(prefix + "EDGE_TTS_LANG=" + locale, settings)
                self.assertIn(prefix + f"EDGE_TTS_VOICE={locale}-{voice}Neural", settings)
                self.assertFalse(any("GEMINI_TTS" in line for line in settings))
                self.assertTrue(all(line.startswith(prefix) for line in settings))
                self.assertEqual(
                    Path(channel, "credentials/youtube_token.json").read_text(), "{}"
                )

    def test_overlay_pixel_parity(self):
        rng = np.random.default_rng(5)
        frame = rng.integers(256, size=(32, 32, 3), dtype=np.uint8)
        card = rng.integers(256, size=(32, 32, 4), dtype=np.uint8)
        alpha = card[:, :, 3:4].astype(np.float32) / 255
        expected = (frame * (1 - alpha) + card[:, :, :3] * alpha).astype(np.uint8)
        _overlay(frame, _prepare_overlay(card), 16, 16)
        np.testing.assert_array_equal(frame, expected)

    def test_retry_after_concurrent_update(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            git = persist_state.git
            git("init", "-q", "-b", "main")
            git("init", "-q", "--bare", "-b", "main", "remote.git")
            git("remote", "add", "origin", str(Path("remote.git").resolve()))
            path = Path("zinker/data/long_episodes.json")
            path.parent.mkdir(parents=True)

            def write(status, **fields):
                path.write_text(
                    json.dumps(
                        {"episodes": [{"episode_id": 1, "status": status, **fields}]}
                    )
                )

            write("script_ready")
            git("add", str(path))
            git(
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "fixture",
            )
            before = git("rev-parse", "HEAD")
            git("push", "-q", "origin", "HEAD:main")

            def save():
                persist_state.publish("main", [str(path)], "test", "zinker")

            write("uploaded", youtube_url="saved")
            save()
            write("video_ready", rendered_scene_ids=[1])
            attempts = []

            def flaky(*args, **kwargs):
                if args[0] == "push":
                    attempts.append(1)
                    if len(attempts) == 1:
                        raise subprocess.CalledProcessError(1, ["git", "push"])
                return git(*args, **kwargs)

            with (
                patch.object(persist_state, "git", side_effect=flaky),
                patch("core.ci.persist_state.time.sleep"),
                patch("builtins.print"),
            ):
                save()
            self.assertEqual(len(attempts), 2)
            result = json.loads(
                git("--git-dir=remote.git", "show", "main:" + path.as_posix())
            )["episodes"][0]
            self.assertEqual(result["status"], "uploaded")
            self.assertEqual(result["youtube_url"], "saved")
            self.assertEqual(result["rendered_scene_ids"], [1])
            self.assertEqual(before, git("rev-parse", "HEAD"))
            self.assertFalse(git("diff", "--cached", "--name-only"))
            with self.assertRaises(ValueError):
                persist_state.publish("main", [str(path)], "test", "tiny_genius")
