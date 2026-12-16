"""Reusable audio DSP, per-episode synthesised BGM presets (tech / god / playful), and scene SFX helpers for Tiny Genius."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
SAMPLE_RATE = _SHARED_SAMPLE_RATE
VOICE = "en-IN-NeerjaNeural"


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


# ----------------------------------------------------------------------------------------------
# Additional synthesised instruments (all $0, pure numpy)
# ----------------------------------------------------------------------------------------------
def _t(dur: float) -> np.ndarray:
    return np.linspace(0, dur, max(1, int(SAMPLE_RATE * dur)), endpoint=False)


def pluck_note(freq: float, dur: float, amp: float = 0.1) -> np.ndarray:
    """Bright decaying pluck (guitar/veena-ish) built from decaying harmonics."""
    t = _t(dur)
    sig = np.zeros_like(t)
    for k in range(1, 7):
        sig += (1.0 / k**1.25) * np.sin(2 * np.pi * freq * k * t) * np.exp(-t * (5.0 + 3.2 * k))
    env = 1.0 - np.exp(-t * 600.0)
    return (amp * env * sig).astype(np.float32)


def synth_pluck_note(freq: float, dur: float, amp: float = 0.1) -> np.ndarray:
    """Soft chip/synth pluck: gently clipped sine + octave with fast filter-like decay."""
    t = _t(dur)
    body = np.tanh(2.0 * np.sin(2 * np.pi * freq * t)) * np.exp(-t * 9.0)
    top = 0.35 * np.sin(2 * np.pi * freq * 2.0 * t) * np.exp(-t * 16.0)
    return (amp * (1.0 - np.exp(-t * 400.0)) * (0.7 * body + top)).astype(np.float32)


def bell_note(freq: float, dur: float, amp: float = 0.08) -> np.ndarray:
    """Temple-bell / glockenspiel tone using inharmonic partials with long decay."""
    t = _t(dur)
    sig = np.zeros_like(t)
    for ratio, a, decay in ((1.0, 1.0, 2.4), (2.76, 0.55, 3.4), (5.40, 0.3, 4.8), (8.93, 0.16, 6.5)):
        sig += a * np.sin(2 * np.pi * freq * ratio * t) * np.exp(-t * decay)
    return (amp * (1.0 - np.exp(-t * 500.0)) * sig / 1.6).astype(np.float32)


def kalimba_note(freq: float, dur: float, amp: float = 0.1) -> np.ndarray:
    t = _t(dur)
    sig = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * freq * 5.4 * t) * np.exp(-t * 30.0)
    return (amp * (1.0 - np.exp(-t * 700.0)) * np.exp(-t * 6.0) * sig).astype(np.float32)


def music_box_note(freq: float, dur: float, amp: float = 0.08) -> np.ndarray:
    t = _t(dur)
    sig = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 3.0 * t) * np.exp(-t * 8.0)
    return (amp * (1.0 - np.exp(-t * 900.0)) * np.exp(-t * 4.2) * sig).astype(np.float32)


def sine_bass_note(freq: float, dur: float, amp: float = 0.09) -> np.ndarray:
    t = _t(dur)
    env = np.minimum(1.0, t / 0.02) * np.exp(-t * 2.6)
    return (amp * env * (np.sin(2 * np.pi * freq * t) + 0.18 * np.sin(2 * np.pi * freq * 2.0 * t))).astype(np.float32)


def pad_note(freq: float, dur: float, amp: float = 0.05) -> np.ndarray:
    """Slow-attack detuned pad for the soft 'god' moods."""
    t = _t(dur)
    env = np.minimum(1.0, t / min(0.9, dur * 0.4)) * np.minimum(1.0, (dur - t) / min(1.2, dur * 0.5))
    sig = sum(np.sin(2 * np.pi * freq * d * t) for d in (0.997, 1.0, 1.003)) / 3.0
    sig += 0.25 * np.sin(2 * np.pi * freq * 2.0 * t)
    return (amp * env * sig).astype(np.float32)


def tanpura_pluck(freq: float, dur: float, amp: float = 0.05) -> np.ndarray:
    """Drone string with 'jivari' buzz (many close harmonics) and a long shimmering decay."""
    t = _t(dur)
    sig = np.zeros_like(t)
    for k in range(1, 9):
        sig += (1.0 / k**0.9) * np.sin(2 * np.pi * freq * k * t + 0.4 * k) * np.exp(-t * (0.9 + 0.35 * k))
    shimmer = 1.0 + 0.08 * np.sin(2 * np.pi * 5.0 * t)
    return (amp * (1.0 - np.exp(-t * 90.0)) * shimmer * sig / 2.0).astype(np.float32)


_INSTRUMENTS = {
    "marimba": marimba_note,
    "flute": flute_note,
    "pluck": pluck_note,
    "synth": synth_pluck_note,
    "bell": bell_note,
    "kalimba": kalimba_note,
    "musicbox": music_box_note,
    "bass": sine_bass_note,
    "pad": pad_note,
    "tanpura": tanpura_pluck,
}

_SCALES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "bhairavi": (0, 1, 3, 5, 7, 8, 10),  # Indian-flavoured, soft
    "yaman": (0, 2, 4, 6, 7, 9, 11),
    "pentatonic": (0, 2, 4, 7, 9),
}
_PROGRESSIONS: tuple[tuple[int, ...], ...] = (
    (0, 4, 5, 3),
    (0, 3, 4, 3),
    (5, 3, 0, 4),
    (0, 2, 3, 4),
    (0, 5, 3, 4),
    (0, 3, 0, 4),
)
_ARP_PATTERNS: tuple[tuple[int, ...], ...] = (
    (0, 1, 2, 3),
    (0, 2, 1, 3),
    (0, 1, 2, 1),
    (0, 2, 3, 2),
    (3, 2, 1, 0),
    (0, 3, 1, 2),
)


@dataclass(frozen=True)
class BGMPreset:
    name: str
    family: str  # "tech" | "god" | "play"
    bpm: tuple[int, int]
    modes: tuple[str, ...]
    comp: str  # arpeggio instrument
    bass: str
    lead: str
    step_beats: float = 0.5
    lead_every: int = 4
    comp_amp: float = 0.095
    bass_amp: float = 0.075
    lead_amp: float = 0.05
    drone: bool = False
    bells: bool = False
    pad: bool = False
    swing: float = 0.0
    root_semis: tuple[int, ...] = (-5, -3, -2, 0, 2, 3, 5)  # transposition from C4 pitch classes


BGM_PRESETS: dict[str, BGMPreset] = {
    p.name: p
    for p in (
        # --- tech: bright pluck / synth-ish -------------------------------------------------
        BGMPreset("tech_pluck_arp", "tech", (116, 132), ("mixolydian", "dorian", "minor"), "pluck", "bass", "synth", 0.5, 4, 0.10, 0.07, 0.05),
        BGMPreset("tech_chip_pulse", "tech", (122, 140), ("major", "mixolydian", "pentatonic"), "synth", "bass", "bell", 0.5, 4, 0.085, 0.07, 0.045, swing=0.0),
        BGMPreset("tech_glass_bells", "tech", (104, 118), ("lydian", "major", "dorian"), "bell", "bass", "synth", 0.5, 8, 0.075, 0.065, 0.05, pad=True),
        # --- god: soft flute / bells / tanpura drone ---------------------------------------
        BGMPreset("god_flute_drone", "god", (66, 80), ("bhairavi", "yaman", "major"), "pluck", "tanpura", "flute", 1.0, 2, 0.05, 0.06, 0.07, drone=True),
        BGMPreset("god_temple_bells", "god", (60, 74), ("yaman", "pentatonic", "major"), "bell", "tanpura", "flute", 1.0, 4, 0.06, 0.05, 0.06, drone=True, bells=True, pad=True),
        BGMPreset("god_veena_pad", "god", (70, 84), ("bhairavi", "dorian", "yaman"), "pluck", "pad", "flute", 0.5, 4, 0.06, 0.05, 0.06, drone=True, pad=True),
        # --- playful marimba family --------------------------------------------------------
        BGMPreset("play_marimba_classic", "play", (150, 164), ("major", "pentatonic"), "marimba", "marimba", "flute", 0.5, 4, 0.095, 0.075, 0.048),
        BGMPreset("play_marimba_bounce", "play", (132, 148), ("mixolydian", "major", "lydian"), "marimba", "bass", "kalimba", 0.5, 2, 0.09, 0.07, 0.07, swing=0.18),
        BGMPreset("play_music_box", "play", (112, 126), ("major", "lydian", "pentatonic"), "musicbox", "marimba", "kalimba", 0.5, 4, 0.07, 0.06, 0.08),
        BGMPreset("play_kalimba_skip", "play", (124, 138), ("pentatonic", "major", "dorian"), "kalimba", "bass", "marimba", 0.5, 4, 0.09, 0.065, 0.07, bells=True),
    )
}
BGM_FAMILY_ORDER = {
    "tech": ("tech_pluck_arp", "tech_chip_pulse", "tech_glass_bells"),
    "god": ("god_flute_drone", "god_temple_bells", "god_veena_pad"),
    "play": ("play_marimba_classic", "play_marimba_bounce", "play_music_box", "play_kalimba_skip"),
}
_BGM_TARGET_RMS = 0.0185  # crisp warmth behind narration without stepping on vocal formants


def bgm_family_for(ep: dict[str, Any]) -> str:
    """Map an episode to a mood family: tech -> bright pluck/synth, god -> flute/bells/drone, else playful marimba."""
    cat = str(ep.get("topic_category") or "").strip().lower()
    skey = str(ep.get("series_key") or "").strip().lower()
    if cat == "god" or "devotional" in skey:
        return "god"
    if cat == "tech":
        return "tech"
    return "play"


def _publish_sort_key(e: dict[str, Any]) -> tuple[str, str, int]:
    return (str(e.get("scheduled_date") or ""), str(e.get("publish_time_ist") or ""), int(e.get("episode_id") or 0))


def select_bgm_preset(ep: dict[str, Any], episodes: list[dict[str, Any]] | None = None) -> str:
    """Deterministically pick a preset name for `ep`.

    Presets rotate within the mood family in PUBLISH order (date, time, id), so two consecutive episodes of the
    same family never share a preset, and different families never share one either.
    """
    family = bgm_family_for(ep)
    pool = BGM_FAMILY_ORDER[family]
    ep_id = int(ep.get("episode_id") or 0)
    if episodes is None:
        try:
            doc = json.loads((BASE_DIR / "data" / "episodes_status.json").read_text(encoding="utf-8"))
            episodes = [e for e in doc.get("episodes", []) if isinstance(e, dict)]
        except Exception:
            episodes = []
    same = sorted(
        [e for e in episodes if bgm_family_for(e) == family and int(e.get("episode_id") or 0) != ep_id] + [ep],
        key=_publish_sort_key,
    )
    try:
        rank = next(i for i, e in enumerate(same) if int(e.get("episode_id") or 0) == ep_id)
    except StopIteration:
        rank = ep_id
    return pool[rank % len(pool)]


def _bgm_seed(seed: Any) -> int:
    return int(hashlib.sha1(str(seed).encode("utf-8")).hexdigest()[:8], 16)


def _scale_freq(root_hz: float, scale: tuple[int, ...], degree: int) -> float:
    octave, idx = divmod(degree, len(scale))
    return root_hz * (2.0 ** ((scale[idx] + 12 * octave) / 12.0))


def build_background_music(
    total_dur: float,
    seed: Any = None,
    preset: str | None = None,
) -> np.ndarray:
    """Synthesise a stereo BGM bed. `seed` (e.g. f"{episode_id}:{series_key}") varies key/mode/tempo/pattern.

    Without `seed`/`preset` this renders the classic playful marimba bed (backward compatible). Output level is
    RMS-normalised to the legacy bed so the existing ducking / mix gains stay valid.
    """
    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    music = np.zeros((n_samples, 2), dtype=np.float32)
    spec = BGM_PRESETS.get(preset or "play_marimba_classic", BGM_PRESETS["play_marimba_classic"])
    rng = random.Random(_bgm_seed(seed if seed is not None else "default"))

    if seed is None and preset is None:
        root_semi, mode, bpm = 0, "major", 160
        prog = _PROGRESSIONS[0]
        arp = _ARP_PATTERNS[0]
    else:
        root_semi = rng.choice(spec.root_semis)
        mode = rng.choice(spec.modes)
        bpm = rng.randint(*spec.bpm)
        prog = rng.choice(_PROGRESSIONS)
        arp = rng.choice(_ARP_PATTERNS)
    scale = _SCALES[mode]
    root_hz = 261.63 * (2.0 ** (root_semi / 12.0))
    step = 60.0 / bpm * spec.step_beats
    motif_len = 8
    # seeded stepwise melodic motif (scale degrees), always resolving near the tonic
    motif: list[int] = []
    deg = rng.choice((2, 4, 7))
    for _ in range(motif_len - 1):
        motif.append(deg)
        deg = max(0, min(len(scale) + 3, deg + rng.choice((-2, -1, -1, 0, 1, 1, 2))))
    motif.append(rng.choice((0, 2, 4)) + len(scale))
    motif = [m + len(scale) if m < 2 else m for m in motif]

    chord_degs = [[c, c + 2, c + 4, c + 7] for c in prog]
    bar_steps = max(2, int(round(4 / spec.step_beats)))  # one chord per bar
    t_cur = 0.0
    i = 0
    last_chord = -1
    while t_cur < total_dur - 0.5:
        ci = (i // bar_steps) % len(prog)
        cd = chord_degs[ci]
        chord_start = i % bar_steps == 0
        swing_off = step * spec.swing if i % 2 == 1 else 0.0
        t_note = t_cur + swing_off
        pan = -0.18 if i % 2 == 0 else 0.18

        comp_f = _scale_freq(root_hz, scale, cd[arp[i % len(arp)] % len(cd)])
        comp_dur = 0.45 if spec.family != "god" else 0.9
        add_stereo(music, _INSTRUMENTS[spec.comp](comp_f, comp_dur, spec.comp_amp), t_note, pan=pan)

        if spec.bass == "tanpura":
            pass  # drone handled below
        elif spec.bass == "pad":
            if chord_start:
                for dg in cd[:3]:
                    add_stereo(music, pad_note(_scale_freq(root_hz, scale, dg) * 0.5, step * bar_steps, spec.bass_amp * 0.6), t_note)
        elif i % 2 == 0:
            bass_f = _scale_freq(root_hz, scale, cd[0]) * 0.5
            add_stereo(music, _INSTRUMENTS[spec.bass](bass_f, 0.5, spec.bass_amp), t_note)

        if spec.pad and spec.bass != "pad" and chord_start:
            for dg in cd[:3]:
                add_stereo(music, pad_note(_scale_freq(root_hz, scale, dg), step * bar_steps, 0.035), t_note)

        if i % spec.lead_every == 0:
            lead_f = _scale_freq(root_hz, scale, motif[(i // spec.lead_every) % len(motif)]) * (1.0 if spec.family != "god" else 1.0)
            lead_dur = 0.85 if spec.lead in ("flute", "bell") else 0.6
            add_stereo(music, _INSTRUMENTS[spec.lead](lead_f, lead_dur, spec.lead_amp), t_note, pan=0.10)

        if spec.bells and chord_start and ci != last_chord:
            add_stereo(music, bell_note(_scale_freq(root_hz, scale, cd[2]) * 2.0, 2.2, 0.05), t_note, pan=-0.12)
        last_chord = ci if chord_start else last_chord
        t_cur += step
        i += 1

    if spec.drone:
        drone_root = root_hz * 0.5
        interval = 60.0 / bpm * 4.0
        td = 0.0
        k = 0
        while td < total_dur - 0.8:
            for off, mult in ((0.0, 1.0), (0.35, 1.4983), (0.7, 2.0), (1.05, 1.0)):
                add_stereo(music, tanpura_pluck(drone_root * mult, 3.2, spec.bass_amp * 0.9), td + off, pan=-0.05 + 0.1 * (k % 2))
            td += max(2.4, interval)
            k += 1

    # RMS-normalise the body so every mood sits at the same level as the legacy bed.
    lo, hi = int(0.8 * SAMPLE_RATE), max(int(0.8 * SAMPLE_RATE) + 1, n_samples - int(1.5 * SAMPLE_RATE))
    body = music[lo:hi] if hi > lo else music
    rms = float(np.sqrt(np.mean(body**2))) if body.size else 0.0
    if rms > 1e-6:
        music *= _BGM_TARGET_RMS / rms
    peak = float(np.max(np.abs(music))) if music.size else 0.0
    if peak > 0.35:  # protect against rare transient spikes after normalisation
        music *= 0.35 / peak

    fade_in = min(n_samples, int(0.6 * SAMPLE_RATE))
    fade_out = min(n_samples, int(1.5 * SAMPLE_RATE))
    music[:fade_in] *= np.linspace(0.0, 1.0, fade_in)[:, None]
    music[-fade_out:] *= np.linspace(1.0, 0.0, fade_out)[:, None]
    return music


def add_scene_sfx(sfx_buf: np.ndarray, scene_id: int, start: float, dur: float) -> None:
    if scene_id == 1:
        add_stereo(sfx_buf, pop_sound(320, 820, 0.14, 0.15), max(0.0, start))
        add_stereo(sfx_buf, chime_sparkle(784.0, 0.7, 0.10), start + 0.18, pan=0.15)
        add_stereo(sfx_buf, chime_sparkle(1046.5, 0.65, 0.09), start + dur * 0.58, pan=-0.15)
    elif scene_id == 2:
        for k, f in enumerate([523.25, 587.33, 659.25]):
            add_stereo(sfx_buf, marimba_note(f, 0.22, 0.11), start + 0.55 + k * 0.28, pan=-0.2 + k * 0.2)
        add_stereo(sfx_buf, boing_sound(0.40, 0.10), start + dur * 0.54, pan=0.1)
    elif scene_id == 3:
        add_stereo(sfx_buf, whoosh_sound(0.36, 0.08), start + 0.42, pan=-0.1)
        add_stereo(sfx_buf, chime_sparkle(987.77, 0.70, 0.11), start + dur * 0.50, pan=0.12)
    elif scene_id == 4:
        add_stereo(sfx_buf, chime_sparkle(659.25, 0.80, 0.10), start + 0.35, pan=-0.15)
        # Superhero ta-da triad
        for k, f in enumerate([523.25, 659.25, 783.99, 1046.5]):
            add_stereo(sfx_buf, marimba_note(f, 0.42, 0.11), start + dur * 0.58 + k * 0.08, pan=0.1)
    elif scene_id == 5:
        add_stereo(sfx_buf, pop_sound(220, 960, 0.18, 0.18), start + dur * 0.42)
        add_stereo(sfx_buf, whoosh_sound(0.40, 0.08), start + dur * 0.44)
        for k, f in enumerate([523.25, 659.25, 783.99, 1046.5, 1318.5]):
            add_stereo(sfx_buf, marimba_note(f, 0.26, 0.10), start + dur * 0.60 + k * 0.11, pan=(k - 2) * 0.15)
    elif scene_id == 6:
        add_stereo(sfx_buf, whoosh_sound(0.55, 0.09), start + 0.38, pan=-0.1)
        add_stereo(sfx_buf, retro_bleep_bloop(0.08), start + dur * 0.64, pan=0.15)
    elif scene_id == 7:
        add_stereo(sfx_buf, chime_sparkle(880.0, 0.75, 0.10), start + 0.25, pan=-0.1)
        # Warm final C-major chord
        for f in [261.63, 329.63, 392.00, 523.25, 783.99]:
            add_stereo(sfx_buf, marimba_note(f, 1.0, 0.09), start + dur - 1.1, pan=0.0)


def write_wav_stereo(path: Path, data: np.ndarray) -> None:
    _shared_write_wav_stereo(path, data, sample_rate=SAMPLE_RATE)


def synthesize_long_audio(ep: dict, audio_dir: Path, *, gemini_api_key: str | None = None) -> dict:
    """Align each act independently. Preserve the natural speaking rate and quiz pause."""
    from tinygenius.episode_generator import (
        _apply_voice_and_edge_tts, _apply_voice_clarity_eq, _normalize_active_speech_rms,
        _shape_bgm_vocal_pocket, smooth_duck_gain, loudnorm_two_pass,
    )

    story = ep["story_override"]
    parts, timings = [], []
    cursor = 0
    for act in (1, 2, 3):
        scenes = [s for s in story["scenes"] if s["act"] == act]
        folder = audio_dir / f"act_{act}"
        folder.mkdir(parents=True, exist_ok=True)
        voice, _, _, _, bounds = _apply_voice_and_edge_tts(ep, scenes, folder, gemini_api_key=gemini_api_key)
        if not bounds or len(bounds) != len(scenes) + 1:
            raise ValueError("Missing act alignment")
        voice = _normalize_active_speech_rms(_apply_voice_clarity_eq(voice, long_form=True))
        edges = [0] + [round(t * SAMPLE_RATE) for t in bounds[1:-1]] + [len(voice)]
        for sc, left, right in zip(scenes, edges, edges[1:]):
            if not 0 <= left < right <= len(voice):
                raise ValueError("Invalid speech bounds")
            start = cursor / SAMPLE_RATE
            parts.append(voice[left:right])
            cursor += right - left
            speech_end = cursor / SAMPLE_RATE
            if sc["id"] == story["quiz_scene_id"]:
                parts.append(np.zeros(3 * SAMPLE_RATE, np.float32))
                cursor += len(parts[-1])
            timings.append(dict(id=sc["id"], act=act, start=start, speech_end=speech_end,
                                end=cursor / SAMPLE_RATE))
    duration = cursor / SAMPLE_RATE
    if not 180 <= duration <= 360:
        raise ValueError(f"Deep dive narration outside 3–6 minutes ({duration:.1f}s)")
    speech = np.concatenate(parts)
    parts.clear()
    bed = build_background_music(duration, seed=ep["title"], preset=select_bgm_preset(ep))
    mix = _shape_bgm_vocal_pocket(bed[:cursor])
    mix *= smooth_duck_gain(speech)[:, None] * .27
    mix += speech[:, None]
    raw, master = audio_dir / "mix.wav", audio_dir / "master.wav"
    write_wav_stereo(raw, np.clip(mix, -.99, .99))
    loudnorm_two_pass(raw, master)
    return dict(mixed_wav_path=str(master), scenes_timing=timings, total_duration=duration)
