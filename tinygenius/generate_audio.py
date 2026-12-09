"""Reusable audio DSP, cheerful marimba/flute BGM, and scene SFX helpers for Tiny Genius."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from core.shared.media_qa import (
    SAMPLE_RATE as _SHARED_SAMPLE_RATE,
    add_stereo as _shared_add_stereo,
    compress_long_silences as _shared_compress_long_silences,
    decode_to_mono_f32 as _shared_decode_to_mono_f32,
    trim_silence as _shared_trim_silence,
    write_wav_stereo as _shared_write_wav_stereo,
)

BASE_DIR = Path(__file__).resolve().parent
AUDIO_DIR = BASE_DIR / "assets" / "audio"
SAMPLE_RATE = _SHARED_SAMPLE_RATE
VOICE = "en-IN-NeerjaNeural"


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
    return _shared_decode_to_mono_f32(path, sample_rate=SAMPLE_RATE)


def trim_silence(
    samples: np.ndarray,
    threshold: float = 0.008,
    post_pad_sec: float = 0.05,
) -> np.ndarray:
    return _shared_trim_silence(
        samples,
        threshold=threshold,
        sample_rate=SAMPLE_RATE,
        pre_pad_sec=0.04,
        post_pad_sec=post_pad_sec,
    )


def compress_long_silences(
    samples: np.ndarray,
    threshold: float = 0.008,
    max_silence_sec: float = 0.22,
    keep_sec: float = 0.12,
) -> np.ndarray:
    return _shared_compress_long_silences(
        samples,
        sample_rate=SAMPLE_RATE,
        threshold=threshold,
        max_silence_sec=max_silence_sec,
        keep_sec=keep_sec,
    )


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
    _shared_add_stereo(buf, mono, start_sec, pan=pan, sample_rate=SAMPLE_RATE)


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
    _shared_write_wav_stereo(path, data, sample_rate=SAMPLE_RATE)
