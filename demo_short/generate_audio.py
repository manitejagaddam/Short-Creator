"""Generate cheerful TTS voiceover, background marimba/flute music, and scene SFX.

Outputs:
  - demo_short/assets/audio/scene_1.mp3 .. scene_7.mp3
  - demo_short/assets/audio/full_audio.wav (44.1 kHz stereo)
  - demo_short/assets/audio/timeline.json (exact scene and subtitle timings)
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import wave
from pathlib import Path
from typing import Any

import edge_tts
import numpy as np

BASE_DIR = Path(__file__).resolve().parent
AUDIO_DIR = BASE_DIR / "assets" / "audio"
SAMPLE_RATE = 44100
VOICE = "en-IN-NeerjaExpressiveNeural"

# Exact narration & subtitle chunks from demo_short_script.md
SCENES: list[dict[str, Any]] = [
    {
        "id": 1,
        "title": "Hook",
        "narration": "Wait! Did you know India invented the most powerful NOTHING in the universe?",
        "subtitles": [
            {"text": "WAIT!", "highlights": ["WAIT!"], "weight": 1.4},
            {"text": "Did you know INDIA invented", "highlights": ["INDIA"], "weight": 3.0},
            {"text": "the most powerful NOTHING?!", "highlights": ["NOTHING?!"], "weight": 3.2},
        ],
        "pad_after": 0.40,
    },
    {
        "id": 2,
        "title": "The Problem Before Zero",
        "narration": "Long ago, people had one, two, and nine, but no number for empty! Big numbers were super tricky.",
        "subtitles": [
            {"text": "Long ago, people had 1, 2, 9...", "highlights": ["1, 2, 9..."], "weight": 3.2},
            {"text": "but NO number for EMPTY!", "highlights": ["NO", "EMPTY!"], "weight": 2.9},
            {"text": "Big numbers were SUPER tricky!", "highlights": ["SUPER"], "weight": 2.9},
        ],
        "pad_after": 0.45,
    },
    {
        "id": 3,
        "title": "Shunya Dot",
        "narration": "Then, clever thinkers in ancient India drew a tiny dot called Shunya, meaning empty, on birch bark!",
        "subtitles": [
            {"text": "Clever thinkers in ANCIENT INDIA", "highlights": ["ANCIENT INDIA"], "weight": 3.2},
            {"text": "drew a tiny dot called SHUNYA...", "highlights": ["SHUNYA..."], "weight": 3.3},
            {"text": 'meaning "empty," on birch bark!', "highlights": ['"empty,"'], "weight": 2.9},
        ],
        "pad_after": 0.45,
    },
    {
        "id": 4,
        "title": "Aryabhata & Brahmagupta",
        "narration": "Scholars Aryabhata and Brahmagupta turned that little dot into hero number Zero, with real math rules!",
        "subtitles": [
            {"text": "Aryabhata & Brahmagupta", "highlights": ["Aryabhata", "Brahmagupta"], "weight": 3.2},
            {"text": "turned that dot into HERO ZERO,", "highlights": ["HERO ZERO,"], "weight": 3.3},
            {"text": "with real math rules!", "highlights": ["real math rules!"], "weight": 2.6},
        ],
        "pad_after": 0.45,
    },
    {
        "id": 5,
        "title": "Multiplying Superpower",
        "narration": "Zero looks like nothing, yet beside a one, boom! It makes ten, one hundred, or one thousand!",
        "subtitles": [
            {"text": "Zero looks like nothing...", "highlights": ["nothing..."], "weight": 2.4},
            {"text": "Beside a 1... BOOM!", "highlights": ["1...", "BOOM!"], "weight": 2.6},
            {"text": "10... 100... or ONE THOUSAND!", "highlights": ["10...", "100...", "ONE THOUSAND!"], "weight": 3.4},
        ],
        "pad_after": 0.45,
    },
    {
        "id": 6,
        "title": "Modern World",
        "narration": "Without India's Zero, we wouldn't have space rockets, computers, or your favorite video games!",
        "subtitles": [
            {"text": "Without India's ZERO...", "highlights": ["ZERO..."], "weight": 2.5},
            {"text": "no space ROCKETS, computers,", "highlights": ["ROCKETS,"], "weight": 3.0},
            {"text": "or VIDEO GAMES!", "highlights": ["VIDEO GAMES!"], "weight": 2.4},
        ],
        "pad_after": 0.45,
    },
    {
        "id": 7,
        "title": "Fun Outro",
        "narration": "How many zeros would YOU put after a one? Shout your answer below!",
        "subtitles": [
            {"text": "How many ZEROS", "highlights": ["ZEROS"], "weight": 2.2},
            {"text": "after a ONE?!", "highlights": ["ONE?!"], "weight": 2.0},
            {"text": "Comment your answer!", "highlights": ["Comment"], "weight": 2.4},
        ],
        "pad_after": 1.15,
    },
]


def probe_duration(path: Path) -> float:
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(res.stdout.strip())


def decode_to_mono_f32(path: Path) -> np.ndarray:
    res = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def trim_silence(samples: np.ndarray, threshold: float = 0.008) -> np.ndarray:
    idx = np.where(np.abs(samples) > threshold)[0]
    if len(idx) == 0:
        return samples
    start = max(0, int(idx[0]) - int(0.04 * SAMPLE_RATE))
    end = min(len(samples), int(idx[-1]) + int(0.08 * SAMPLE_RATE))
    return samples[start:end]


async def synthesize_scenes(rate: str = "+2%") -> None:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for scene in SCENES:
        out_mp3 = AUDIO_DIR / f"scene_{scene['id']}.mp3"
        comm = edge_tts.Communicate(
            scene["narration"],
            VOICE,
            rate=rate,
            pitch="+4Hz",
        )
        await comm.save(str(out_mp3))


def marimba_note(freq: float, dur: float, amp: float = 0.25) -> np.ndarray:
    t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
    env = np.exp(-t * 9.0) * (1.0 - np.exp(-t * 180.0))
    wave_sig = (
        0.75 * np.sin(2 * np.pi * freq * t)
        + 0.20 * np.sin(2 * np.pi * freq * 4.0 * t) * np.exp(-t * 18.0)
        + 0.08 * np.sin(2 * np.pi * freq * 2.0 * t)
    )
    return (amp * env * wave_sig).astype(np.float32)


def flute_note(freq: float, dur: float, amp: float = 0.10) -> np.ndarray:
    t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
    attack = np.minimum(1.0, t / 0.08)
    release = np.minimum(1.0, (dur - t) / 0.12)
    vib = 1.0 + 0.004 * np.sin(2 * np.pi * 5.2 * t)
    phase = 2 * np.pi * freq * np.cumsum(vib) / SAMPLE_RATE
    sig = 0.85 * np.sin(phase) + 0.15 * np.sin(2 * phase)
    return (amp * attack * release * sig).astype(np.float32)


def chime_sparkle(base_freq: float = 880.0, dur: float = 0.9, amp: float = 0.18) -> np.ndarray:
    notes = [base_freq, base_freq * 1.25, base_freq * 1.5, base_freq * 2.0]
    out = np.zeros(int(SAMPLE_RATE * dur), dtype=np.float32)
    for idx, f in enumerate(notes):
        offset = int(idx * 0.075 * SAMPLE_RATE)
        n_dur = max(0.25, dur - idx * 0.075)
        t = np.linspace(0, n_dur, int(SAMPLE_RATE * n_dur), endpoint=False)
        env = np.exp(-t * 6.5) * (1.0 - np.exp(-t * 220.0))
        tone = amp * env * (0.8 * np.sin(2 * np.pi * f * t) + 0.2 * np.sin(2 * np.pi * f * 2.0 * t))
        end = min(len(out), offset + len(tone))
        out[offset:end] += tone[: end - offset]
    return out


def pop_sound(freq_start: float = 380.0, freq_end: float = 780.0, dur: float = 0.16, amp: float = 0.22) -> np.ndarray:
    t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
    freqs = np.linspace(freq_start, freq_end, len(t))
    phase = 2 * np.pi * np.cumsum(freqs) / SAMPLE_RATE
    env = np.exp(-t * 24.0) * (1.0 - np.exp(-t * 300.0))
    return (amp * env * np.sin(phase)).astype(np.float32)


def boing_sound(dur: float = 0.45, amp: float = 0.16) -> np.ndarray:
    t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
    freqs = 260.0 + 180.0 * np.sin(2 * np.pi * 8.0 * t) * np.exp(-t * 4.0)
    phase = 2 * np.pi * np.cumsum(freqs) / SAMPLE_RATE
    env = np.exp(-t * 5.0) * (1.0 - np.exp(-t * 160.0))
    return (amp * env * np.sin(phase)).astype(np.float32)


def whoosh_sound(dur: float = 0.55, amp: float = 0.12) -> np.ndarray:
    rng = np.random.default_rng(42)
    n = int(SAMPLE_RATE * dur)
    noise = rng.normal(0, 1, n).astype(np.float32)
    # Simple moving-average smoothing envelope for soft airy whoosh
    kernel = np.ones(45, dtype=np.float32) / 45.0
    smooth = np.convolve(noise, kernel, mode="same")
    t = np.linspace(0, dur, n, endpoint=False)
    env = np.sin(np.pi * t / dur) ** 1.6
    return (amp * env * smooth * 3.0).astype(np.float32)


def retro_bleep_bloop(amp: float = 0.12) -> np.ndarray:
    freqs = [523.25, 659.25, 783.99, 1046.50]
    parts = []
    for f in freqs:
        d = 0.085
        t = np.linspace(0, d, int(SAMPLE_RATE * d), endpoint=False)
        env = np.exp(-t * 14.0) * (1.0 - np.exp(-t * 300.0))
        # Soft square-like chiptune tone
        sq = np.tanh(2.5 * np.sin(2 * np.pi * f * t))
        parts.append((amp * env * sq).astype(np.float32))
    return np.concatenate(parts)


def add_stereo(buf: np.ndarray, mono: np.ndarray, start_sec: float, pan: float = 0.0) -> None:
    idx = int(start_sec * SAMPLE_RATE)
    if idx >= buf.shape[0] or idx < 0:
        return
    n = min(len(mono), buf.shape[0] - idx)
    left_gain = np.sqrt(0.5 * (1.0 - pan))
    right_gain = np.sqrt(0.5 * (1.0 + pan))
    buf[idx : idx + n, 0] += mono[:n] * left_gain
    buf[idx : idx + n, 1] += mono[:n] * right_gain


def build_background_music(total_dur: float) -> np.ndarray:
    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    music = np.zeros((n_samples, 2), dtype=np.float32)

    # Playful C-major pentatonic / cheerful Indian-inspired bright progression (C - G - Am - F)
    chords = [
        [261.63, 329.63, 392.00, 523.25],  # C
        [196.00, 293.66, 392.00, 493.88],  # G
        [220.00, 329.63, 440.00, 523.25],  # Am
        [174.61, 261.63, 349.23, 440.00],  # F
    ]
    melody_notes = [523.25, 587.33, 659.25, 783.99, 659.25, 587.33, 523.25, 440.00]
    step = 0.375  # 160 BPM eighth-note sparkle feel
    t_cur = 0.0
    i = 0
    while t_cur < total_dur - 0.5:
        chord = chords[(i // 4) % len(chords)]
        # Marimba arpeggio
        note_freq = chord[i % len(chord)]
        add_stereo(music, marimba_note(note_freq, 0.45, amp=0.095), t_cur, pan=-0.18 if i % 2 == 0 else 0.18)
        # Gentle bass pulse on beat 0 & 2
        if i % 2 == 0:
            add_stereo(music, marimba_note(chord[0] * 0.5, 0.5, amp=0.075), t_cur, pan=0.0)
        # Soft bansuri-style flute phrase every 4 steps
        if i % 4 == 0:
            f_note = melody_notes[(i // 4) % len(melody_notes)]
            add_stereo(music, flute_note(f_note, 0.85, amp=0.048), t_cur, pan=0.10)
        t_cur += step
        i += 1

    # Gentle fade in and fade out
    fade_in = min(n_samples, int(0.6 * SAMPLE_RATE))
    fade_out = min(n_samples, int(1.5 * SAMPLE_RATE))
    music[:fade_in] *= np.linspace(0.0, 1.0, fade_in)[:, None]
    music[-fade_out:] *= np.linspace(1.0, 0.0, fade_out)[:, None]
    return music


def add_scene_sfx(sfx_buf: np.ndarray, scene_id: int, start: float, dur: float) -> None:
    if scene_id == 1:
        add_stereo(sfx_buf, pop_sound(320, 820, 0.16, 0.22), start + 0.02)
        add_stereo(sfx_buf, chime_sparkle(784.0, 0.9, 0.15), start + 0.15, pan=0.15)
        add_stereo(sfx_buf, chime_sparkle(1046.5, 0.8, 0.12), start + dur * 0.55, pan=-0.15)
    elif scene_id == 2:
        for k, f in enumerate([523.25, 587.33, 659.25]):
            add_stereo(sfx_buf, marimba_note(f, 0.25, 0.16), start + 0.5 + k * 0.28, pan=-0.2 + k * 0.2)
        add_stereo(sfx_buf, boing_sound(0.45, 0.14), start + dur * 0.52, pan=0.1)
    elif scene_id == 3:
        add_stereo(sfx_buf, whoosh_sound(0.40, 0.10), start + 0.4, pan=-0.1)
        add_stereo(sfx_buf, chime_sparkle(987.77, 0.85, 0.16), start + dur * 0.48, pan=0.12)
    elif scene_id == 4:
        add_stereo(sfx_buf, chime_sparkle(659.25, 1.0, 0.15), start + 0.3, pan=-0.15)
        # Superhero ta-da triad
        for k, f in enumerate([523.25, 659.25, 783.99, 1046.5]):
            add_stereo(sfx_buf, marimba_note(f, 0.5, 0.15), start + dur * 0.56 + k * 0.08, pan=0.1)
    elif scene_id == 5:
        add_stereo(sfx_buf, pop_sound(220, 960, 0.22, 0.26), start + dur * 0.40)
        add_stereo(sfx_buf, whoosh_sound(0.45, 0.11), start + dur * 0.42)
        for k, f in enumerate([523.25, 659.25, 783.99, 1046.5, 1318.5]):
            add_stereo(sfx_buf, marimba_note(f, 0.30, 0.14), start + dur * 0.58 + k * 0.11, pan=(k - 2) * 0.15)
    elif scene_id == 6:
        add_stereo(sfx_buf, whoosh_sound(0.65, 0.13), start + 0.35, pan=-0.1)
        add_stereo(sfx_buf, retro_bleep_bloop(0.11), start + dur * 0.62, pan=0.15)
    elif scene_id == 7:
        add_stereo(sfx_buf, chime_sparkle(880.0, 0.9, 0.15), start + 0.2, pan=-0.1)
        # Warm final C-major chord
        for f in [261.63, 329.63, 392.00, 523.25, 783.99]:
            add_stereo(sfx_buf, marimba_note(f, 1.1, 0.11), start + dur - 1.1, pan=0.0)


def write_wav_stereo(path: Path, data: np.ndarray) -> None:
    clipped = np.clip(data, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def build_timeline_and_mix() -> dict[str, Any]:
    # Lead-in of 0.35s so the hook lands cleanly after frame 0
    cursor = 0.35
    scene_clips: list[tuple[dict[str, Any], np.ndarray, float, float]] = []

    for scene in SCENES:
        mp3_path = AUDIO_DIR / f"scene_{scene['id']}.mp3"
        raw = decode_to_mono_f32(mp3_path)
        trimmed = trim_silence(raw)
        speech_dur = len(trimmed) / SAMPLE_RATE
        scene_start = cursor
        scene_dur = speech_dur + scene["pad_after"]
        scene_clips.append((scene, trimmed, scene_start, scene_dur))
        cursor += scene_dur

    total_dur = cursor
    print(f"Total timeline duration: {total_dur:.2f}s (target: 35s-55s, strict: 30s-60s)")
    if not (32.0 <= total_dur <= 56.0):
        raise RuntimeError(f"Duration {total_dur:.2f}s out of target bounds!")

    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    voice_buf = np.zeros((n_samples, 2), dtype=np.float32)
    sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)

    timeline_scenes: list[dict[str, Any]] = []
    for scene, speech, s_start, s_dur in scene_clips:
        speech_dur = len(speech) / SAMPLE_RATE
        # Normalize speech gently so loudness is consistent across scenes
        peak = float(np.max(np.abs(speech))) or 1.0
        norm_speech = speech * (0.78 / peak)
        add_stereo(voice_buf, norm_speech, s_start, pan=0.0)
        add_scene_sfx(sfx_buf, scene["id"], s_start, s_dur)

        # Distribute subtitle chunk timings proportionally across spoken audio
        total_w = sum(sub["weight"] for sub in scene["subtitles"])
        sub_cursor = s_start
        sub_entries = []
        for idx, sub in enumerate(scene["subtitles"]):
            chunk_dur = speech_dur * (sub["weight"] / total_w)
            # Extend final subtitle chunk slightly into pad_after so it lingers nicely
            end_t = sub_cursor + chunk_dur + (min(0.32, scene["pad_after"] * 0.7) if idx == len(scene["subtitles"]) - 1 else 0.0)
            sub_entries.append(
                {
                    "text": sub["text"],
                    "highlights": sub["highlights"],
                    "start": round(sub_cursor, 3),
                    "end": round(end_t, 3),
                }
            )
            sub_cursor += chunk_dur

        timeline_scenes.append(
            {
                "id": scene["id"],
                "title": scene["title"],
                "start": round(s_start, 3),
                "end": round(s_start + s_dur, 3),
                "duration": round(s_dur, 3),
                "speech_duration": round(speech_dur, 3),
                "subtitles": sub_entries,
            }
        )

    music_buf = build_background_music(total_dur)

    # Duck music softly when voice is active
    voice_env = np.abs(voice_buf[:, 0])
    duck_win = int(0.15 * SAMPLE_RATE)
    smooth_env = np.convolve(voice_env, np.ones(duck_win, dtype=np.float32) / duck_win, mode="same")
    duck_gain = np.where(smooth_env > 0.03, 0.55, 1.0).astype(np.float32)[:, None]

    # Combine voice (0 dB), background music (~ -18 dB), and SFX (~ -12 dB)
    mixed = voice_buf + (music_buf * duck_gain * 0.42) + (sfx_buf * 0.55)
    # Soft limiting
    mixed = np.tanh(mixed * 0.95) / np.tanh(0.95)

    out_wav = AUDIO_DIR / "full_audio.wav"
    write_wav_stereo(out_wav, mixed)

    timeline = {
        "total_duration": round(total_dur, 3),
        "sample_rate": SAMPLE_RATE,
        "voice": VOICE,
        "scenes": timeline_scenes,
    }
    timeline_path = AUDIO_DIR / "timeline.json"
    timeline_path.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    return timeline


def main() -> None:
    asyncio.run(synthesize_scenes(rate="+2%"))
    tl = build_timeline_and_mix()
    for sc in tl["scenes"]:
        print(f"Scene {sc['id']} ({sc['title']}): {sc['start']:.2f}s -> {sc['end']:.2f}s (speech {sc['speech_duration']:.2f}s)")


if __name__ == "__main__":
    main()
