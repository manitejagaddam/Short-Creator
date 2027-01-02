import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch, call

from core.audio.resilience import decode_speech, retry_voice
from core.ci.private_run import diagnostic
from zinker.manga import season, voice
from zinker.manga.pipeline import upload_once


class Resilience(unittest.TestCase):
    @patch("core.audio.resilience.time.sleep")
    def test_disconnect_restarts_and_preserves_language(self, sleep):
        synth = Mock(
            side_effect=[ConnectionError(), TimeoutError(), ValueError(), "valid"]
        )
        self.assertEqual(retry_voice(synth, "te-IN-ShrutiNeural"), "valid")
        self.assertEqual(sleep.call_args_list, [call(5), call(15)])
        self.assertEqual(
            synth.call_args_list,
            [call("te-IN-ShrutiNeural")] * 3 + [call("te-IN-MohanNeural")],
        )

    @patch("core.audio.resilience.time.sleep")
    def test_gemini_only_after_edge_exhaustion(self, sleep):
        synth = Mock(side_effect=ConnectionError())
        fallback = Mock(return_value="voice")
        self.assertEqual(
            retry_voice(synth, "en-IN-PrabhatNeural", fallback=fallback), "voice"
        )
        self.assertEqual(synth.call_count, 4)
        fallback.assert_called_once_with()

    def test_corrupt_checkpoint_replaces_only_damaged_line(self):
        vault = Mock()
        vault.get.side_effect = [b"broken", b"ok"]
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                voice, "decode_speech", side_effect=[ValueError(), b"one", b"two"]
            ),
            patch.object(voice, "validate_track"),
            patch(
                "zinker.audio_engine._synthesize_gemini_tts",
                side_effect=lambda text, path, *args, **kwargs: path.write_bytes(
                    b"repaired"
                ),
            ) as synth,
            patch.object(voice.subprocess, "run"),
        ):
            voice.gemini_lines(["one", "two"], vault, "test/", Mock(), tmp)
            synth.assert_called_once()
            vault.put.assert_called_once()
            self.assertEqual(vault.put.call_args.args[1], b"repaired")

    @patch("core.audio.resilience.subprocess.run")
    def test_invalid_audio(self, run):
        for data in (b"", b"short", b"silent"):
            run.return_value.stdout = (
                bytes(48000) if data == b"silent" else bytes([20]) * 200
            )
            with self.assertRaises(ValueError):
                decode_speech(data, "A short test")
        run.return_value.stdout = bytes([20]) * 48000
        for times in ([], [0, 0], [0, 7], [0, float("nan")]):
            with self.assertRaises(ValueError):
                voice.validate_track(b"voice", times, ["one", "two"])

    def test_safe_diagnostics(self):
        result = diagnostic("manga_stage_failed audio ConnectionClosedBeforeAudio")
        self.assertEqual(result["reason"], "manga_audio_failed")
        self.assertEqual(result["exception"], "ConnectionClosedBeforeAudio")

    def test_resume_audio_and_render_without_redrawing(self):
        files = {f"e007/p{i}.jpg": b"panel" for i in range(8)}
        files.update({f"e001/p{i}.png": b"ref" for i in (1, 4, 7)})
        vault = Mock()
        vault.get.side_effect = files.get
        vault.read.side_effect = files.get

        def put(k, v, **kw):
            files[k] = v

        vault.put.side_effect = put
        with (
            TemporaryDirectory() as tmp,
            patch.object(season, "illustrate") as art,
            patch.object(
                season,
                "voice",
                side_effect=[ConnectionError(), (b"track", list(range(8)))],
            ) as synth,
            patch.object(season, "validate_track"),
            patch.object(
                season, "render", side_effect=RuntimeError("encoder")
            ) as render,
        ):
            args = (vault, Mock(), {}, 7, dict(lines=["hello"] * 8), Path(tmp))
            with self.assertRaises(ConnectionError):
                season.materialize(*args)
            self.assertEqual(files["recovery.json"]["stage"], "audio")
            with self.assertRaises(RuntimeError):
                season.materialize(*args)
            self.assertEqual(files["recovery.json"]["stage"], "render")
            render.side_effect = lambda *args: args[-1].write_bytes(b"movie")
            self.assertEqual(season.materialize(*args).read_bytes(), b"movie")
            self.assertEqual(synth.call_count, 2)
            art.assert_not_called()

    def test_unknown_upload_never_reposted(self):
        vault = Mock()
        vault.read.return_value = None
        vault.get.return_value = b"intent"
        api = Mock()
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed upload"):
            upload_once(vault, "e007/youtube", api, title="example")
        api.assert_not_called()
