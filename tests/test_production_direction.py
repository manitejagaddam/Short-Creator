"""Offline contracts for consistent episode narration and camera movement."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from core.audio.resilience import retry_voice
from core.audio.voices import ENGLISH, PITCH, RATE, TELUGU, speaker_gender


class ProductionDirection(TestCase):
    def test_voice_pair_and_environment(self):
        from tinygenius.tts_providers import EdgeTTSProvider
        from zinker.audio_engine import _resolve_edge_voice

        with patch.dict("os.environ", EDGE_TTS_VOICE="en-US-GuyNeural", EDGE_TTS_RATE="+30%"):
            for role, te, en in [("male", "Mohan", "Prabhat"), ("female", "Shruti", "Neerja")]:
                voice = EdgeTTSProvider(voice=TELUGU.voice(role), lang="te-IN", rate=RATE, pitch=PITCH)
                self.assertEqual((voice.voice, voice.rate, voice.pitch), (f"te-IN-{te}Neural", "+0%", "+0Hz"))
                self.assertEqual(_resolve_edge_voice(role), (f"en-IN-{en}Neural", "+0%", "+0Hz"))

    def test_legacy_cast_cannot_switch_long_narrator(self):
        scene = {"speaker": "MainDoodle"}
        self.assertEqual(speaker_gender(scene, "female", long_form=True), "female")
        self.assertEqual(speaker_gender(scene, "female", long_form=False), "male")

    def test_tiny_acts_keep_serial_voice(self):
        from tinygenius import episode_generator as generator

        ep = {"title": "Krishna and Radha", "topic_reference": {"chapter": {"deity": "Krishna"}}}
        with patch.object(generator, "_synthesize_edge_scenes") as synth:
            synth.return_value = (np.zeros(2), [], [TELUGU.male], [0, 1])
            for act in range(1, 4):
                generator._apply_voice_and_edge_tts(ep, [{"act": act, "speaker": "female"}], Path("."))
                self.assertEqual(synth.call_args.args[1:3], ([TELUGU.male], "te-IN"))
            ep["voice_gender"] = "female"
            with self.assertRaisesRegex(ValueError, "Unexpected narrator"):
                generator._apply_voice_and_edge_tts(ep, [{}], Path("."))

    @patch("core.audio.resilience.time.sleep")
    def test_transient_failure_does_not_change_narrator(self, sleep):
        synth = Mock(side_effect=RuntimeError("offline"))
        with self.assertRaises(RuntimeError):
            retry_voice(synth, ENGLISH.female, lock_voice=True)
        self.assertEqual([c.args[0] for c in synth.call_args_list], [ENGLISH.female] * 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [5, 15])

    def test_landscape_motion_fills_frame(self):
        from tinygenius.long_renderer import _frames
        from zinker.long_renderer import _sample_landscape_frame

        still = np.full((192, 336, 3), 160, np.uint8)
        still[:, 80:100] = 220
        with patch("cv2.imread", return_value=still):
            start, end = _frames(Path("test.png"), 2)
        self.assertFalse(np.array_equal(start, end))
        for frame in (start, end, _sample_landscape_frame(still, "push_in", 0.5, 8)):
            self.assertEqual(frame.shape, (1080, 1920, 3))
            self.assertGreater(frame.min(), 0)

    def test_legacy_long_draft_preserves_female_narrator_without_interruptions(self):
        from tempfile import TemporaryDirectory
        from zinker import audio_engine as audio

        scenes = [
            dict(id=i, narration="She opened the box.", speaker="MainDoodle",
                 music_mood="record_stop", sfx="slam") for i in (1, 2)
        ]
        clip = (0.12 * np.sin(0.04 * np.arange(audio.SAMPLE_RATE))).astype(np.float32)
        with (
            TemporaryDirectory() as folder,
            patch.object(audio, "_synthesize_scene_voice", return_value="mock") as synth,
            patch.object(audio, "_decode_to_mono_f32", return_value=clip),
            patch.object(audio, "_run_faster_whisper_on_voice", return_value=[]),
            patch.object(audio, "_place_scene_sfx") as effect,
            patch.object(audio, "_sfx_record_scratch") as scratch,
        ):
            mix = audio.synthesize_v2_audio(
                dict(episode_id=1, is_long_episode=True, voice_gender="female"),
                {"scenes": scenes}, folder,
            )
        self.assertEqual([call.kwargs["speaker"] for call in synth.call_args_list], ["female"] * 2)
        self.assertEqual((mix["hook"], mix["stinger"]), ("none", "none"))
        self.assertTrue(all(sc["sfx"] == "none" for sc in mix["scenes_timing"]))
        effect.assert_not_called()
        scratch.assert_not_called()
