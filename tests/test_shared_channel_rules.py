"""Regression checks for shared logic with different channel defaults."""

import datetime as dt
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from core.scheduling.long_topics import active_cooldown_keys, resolve_logical_date
from core.shared.util import read_optional_json_object
from tinygenius import long_runner as tiny
from tinygenius.audio import mixing as tiny_mix
from zinker import long_runner as zinker
from zinker.audio import mixing as zinker_mix


class SharedChannelRules(unittest.TestCase):
    def test_channel_voice_levels_and_input_preservation(self):
        clip = np.full(240, 0.1, dtype=np.float32)
        for mixer, level in ((tiny_mix, 0.185), (zinker_mix, 0.180)):
            np.testing.assert_allclose(mixer._normalize_active_speech_rms(clip), level, atol=1e-6)
            silence = np.zeros_like(clip)
            np.testing.assert_array_equal(mixer._normalize_active_speech_rms(silence), silence)
        np.testing.assert_array_equal(clip, np.full_like(clip, 0.1))

    def test_channel_cooldown_defaults_and_rollover(self):
        for runner, reason in ((tiny, "generation_deferred"), (zinker, "deferred")):
            state = {}
            for title in ("Moon Tides", "moon-tides!"):
                record = runner._record_deferred_topic(
                    state, topic_key=title, target_date_iso="2026-12-31", reason_code=""
                )
            self.assertEqual(record["attempts"], 2)
            self.assertEqual(record["reason_code"], reason)
            self.assertEqual(active_cooldown_keys(state, "2026-12-31"), ["moon tides"])
            self.assertEqual(active_cooldown_keys(state, "2027-01-01"), [])

    def test_target_date_beats_machine_clock(self):
        runner = Mock()
        runner.now.return_value = dt.datetime(2027, 1, 1)
        with patch.dict(os.environ, TARGET_DATE="2026-12-31", INPUT_DATE="2027-01-01"):
            self.assertEqual(resolve_logical_date(runner), dt.date(2026, 12, 31))
        runner.now.assert_not_called()

    def test_optional_metadata_only_accepts_objects(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "example.json"
            self.assertEqual(read_optional_json_object(path), {})
            for data in (b"[]", b"{", b"null", b"\xff"):
                path.write_bytes(data)
                self.assertEqual(read_optional_json_object(path), {})
            path.write_text('{"id": 42}', encoding="utf8")
            self.assertEqual(read_optional_json_object(path), {"id": 42})
