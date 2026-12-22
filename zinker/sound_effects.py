"""Synthesized instruments and sound effects for Zinker mixes."""

from typing import Any
import numpy as np

from core.shared.media_qa import SAMPLE_RATE


def _karplus_strong_pluck(
    freq: float,
    dur: float,
    amp: float = 0.22,
    brightness: float = 0.72,
    decay: float = 0.9955,
    seed: int = 0,
) -> np.ndarray:
    n_samples = max(16, int(SAMPLE_RATE * dur))
    delay_len = max(2, int(round(SAMPLE_RATE / max(45.0, freq))))
    rng = np.random.default_rng(seed)

    noise = rng.uniform(-1.0, 1.0, delay_len).astype(np.float32)
    smooth_exc = np.convolve(noise, np.array([0.22, 0.56, 0.22], dtype=np.float32), mode="same")
    body_pulse = np.sin(np.linspace(0.0, np.pi, delay_len, dtype=np.float32))
    exc = 0.68 * smooth_exc + 0.32 * body_pulse
    exc -= float(np.mean(exc))
    peak = float(np.max(np.abs(exc))) or 1.0
    exc = (exc / peak).astype(np.float32)

    buf = np.zeros(n_samples + delay_len + 1, dtype=np.float32)
    buf[1 : delay_len + 1] = exc
    w = float(np.clip(0.25 + 0.35 * brightness, 0.2, 0.75))
    for start in range(delay_len + 1, n_samples + delay_len + 1, delay_len):
        end = min(start + delay_len, n_samples + delay_len + 1)
        seg = end - start
        x0 = buf[start - delay_len : start - delay_len + seg]
        x1 = buf[start - delay_len - 1 : start - delay_len - 1 + seg]
        buf[start:end] = decay * (w * x0 + (1.0 - w) * x1)

    sig = buf[delay_len + 1 : delay_len + 1 + n_samples].copy()
    atk = min(n_samples, int(0.004 * SAMPLE_RATE))
    rel = min(n_samples, int(0.035 * SAMPLE_RATE))
    if atk > 1:
        sig[:atk] *= np.linspace(0.0, 1.0, atk, dtype=np.float32)
    if rel > 1:
        sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _warm_bass_pluck(freq: float, dur: float, amp: float = 0.19, seed: int = 11) -> np.ndarray:
    ks = _karplus_strong_pluck(freq, dur, amp=1.0, brightness=0.32, decay=0.9978, seed=seed)
    t = np.linspace(0.0, dur, len(ks), endpoint=False, dtype=np.float32)
    fund = np.sin(2.0 * np.pi * freq * t) * np.exp(-t * 4.2) * (1.0 - np.exp(-t * 140.0))
    sig = 0.60 * ks + 0.40 * fund
    peak = float(np.max(np.abs(sig))) or 1.0
    return (amp * sig / peak).astype(np.float32)


def _marimba_pop(freq: float, dur: float = 0.24, amp: float = 0.11) -> np.ndarray:
    n = max(16, int(SAMPLE_RATE * dur))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    env = np.exp(-t * 14.0) * (1.0 - np.exp(-t * 420.0))
    tone = 0.78 * np.sin(2.0 * np.pi * freq * t) + 0.22 * np.sin(2.0 * np.pi * freq * 4.0 * t) * np.exp(-t * 28.0)
    return (amp * env * tone).astype(np.float32)


def _soft_shaker(dur: float = 0.06, amp: float = 0.045, seed: int = 23) -> np.ndarray:
    n = max(16, int(SAMPLE_RATE * dur))
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    hp = np.diff(noise, prepend=noise[0])
    smooth = np.convolve(hp, np.array([0.2, 0.6, 0.2], dtype=np.float32), mode="same")
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    env = np.exp(-t * 58.0) * (1.0 - np.exp(-t * 450.0))
    peak = float(np.max(np.abs(smooth))) or 1.0
    return (amp * env * (smooth / peak)).astype(np.float32)


def _sfx_boing(dur: float = 0.46, amp: float = 0.26) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    freqs = 205.0 + 245.0 * np.sin(2.0 * np.pi * 8.4 * t) * np.exp(-t * 3.8)
    phase = 2.0 * np.pi * np.cumsum(freqs) / SAMPLE_RATE
    body = 0.64 * np.sin(phase) + 0.24 * np.sin(2.0 * phase) * np.exp(-t * 4.0) + 0.12 * np.sin(3.0 * phase) * np.exp(-t * 7.5)
    pluck = _karplus_strong_pluck(215.0, dur, amp=0.35, brightness=0.66, decay=0.994, seed=31)[:n]
    env = np.exp(-t * 4.5) * (1.0 - np.exp(-t * 220.0))
    sig = env * body + 0.35 * pluck
    rel = min(n, int(0.03 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_pop_skid(dur: float = 0.28, amp: float = 0.25) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(41)
    skid_noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    skid_smooth = np.convolve(skid_noise, np.ones(16, dtype=np.float32) / 16.0, mode="same")
    skid_mod = np.sin(2.0 * np.pi * (440.0 - 200.0 * (t / dur)) * t)
    skid = 0.32 * skid_smooth * skid_mod * np.exp(-t * 14.0) * (1.0 - np.exp(-t * 240.0))

    pop_t = np.maximum(0.0, t - 0.05)
    active = (t >= 0.05).astype(np.float32)
    pop_freq = 290.0 + 490.0 * (1.0 - np.exp(-pop_t * 26.0)) * np.exp(-pop_t * 9.0)
    pop_phase = 2.0 * np.pi * np.cumsum(pop_freq) / SAMPLE_RATE
    pop_env = active * np.exp(-pop_t * 20.0) * (1.0 - np.exp(-pop_t * 420.0))
    pop = pop_env * (0.72 * np.sin(pop_phase) + 0.28 * np.sin(2.0 * pop_phase))

    sig = skid + pop
    rel = min(n, int(0.025 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_whoosh(dur: float = 0.42, amp: float = 0.20) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    low_air = np.convolve(noise, np.ones(40, dtype=np.float32) / 40.0, mode="same")
    mid_air = np.convolve(noise, np.ones(14, dtype=np.float32) / 14.0, mode="same")
    sweep = np.sin(np.pi * t / dur)
    airflow = (1.0 - 0.55 * sweep) * low_air * 2.3 + (0.65 * sweep) * mid_air * 1.4
    whistle_f = 390.0 + 280.0 * sweep
    whistle = 0.14 * np.sin(2.0 * np.pi * np.cumsum(whistle_f) / SAMPLE_RATE) * (sweep ** 2)
    return (amp * (sweep ** 1.5) * (airflow + whistle)).astype(np.float32)


def _sfx_ding(base_freq: float = 880.0, dur: float = 0.68, amp: float = 0.22) -> np.ndarray:
    notes = [base_freq, base_freq * 1.25, base_freq * 1.5, base_freq * 2.0]
    out = np.zeros(int(SAMPLE_RATE * dur), dtype=np.float32)
    for idx, f in enumerate(notes):
        offset = int(idx * 0.055 * SAMPLE_RATE)
        n_dur = max(0.22, dur - idx * 0.055)
        n_s = int(SAMPLE_RATE * n_dur)
        t = np.linspace(0.0, n_dur, n_s, endpoint=False, dtype=np.float32)
        env = np.exp(-t * 6.5) * (1.0 - np.exp(-t * 320.0))
        tone = env * (
            0.64 * np.sin(2.0 * np.pi * f * t)
            + 0.22 * np.sin(2.0 * np.pi * f * 2.0 * t) * np.exp(-t * 4.5)
            + 0.14 * np.sin(2.0 * np.pi * f * 2.756 * t) * np.exp(-t * 9.0)
        )
        end = min(len(out), offset + len(tone))
        out[offset:end] += (amp * tone[: end - offset]).astype(np.float32)
    return out


def _sfx_splash(dur: float = 0.52, amp: float = 0.24) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    for idx, (delay, f0, f1) in enumerate([(0.00, 270.0, 680.0), (0.09, 340.0, 820.0), (0.17, 290.0, 740.0)]):
        off = int(delay * SAMPLE_RATE)
        rem = n - off
        if rem <= 16:
            continue
        tb = np.linspace(0.0, rem / SAMPLE_RATE, rem, endpoint=False, dtype=np.float32)
        bf = f0 + (f1 - f0) * (1.0 - np.exp(-tb * 24.0))
        b_phase = 2.0 * np.pi * np.cumsum(bf) / SAMPLE_RATE
        b_env = np.exp(-tb * 15.0) * (1.0 - np.exp(-tb * 360.0))
        plop = (0.48 if idx == 0 else 0.34) * b_env * (0.78 * np.sin(b_phase) + 0.22 * np.sin(2.0 * b_phase))
        out[off:] += plop.astype(np.float32)
    rng = np.random.default_rng(19)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    smooth = np.convolve(noise, np.ones(18, dtype=np.float32) / 18.0, mode="same")
    out += 0.42 * smooth * np.exp(-t * 6.8) * (1.0 - np.exp(-t * 140.0))
    return (amp * out).astype(np.float32)


def _sfx_yay(dur: float = 0.72, amp: float = 0.23) -> np.ndarray:
    out = np.zeros(int(SAMPLE_RATE * dur), dtype=np.float32)
    chord = [523.25, 659.25, 783.99, 1046.50]
    for idx, f in enumerate(chord):
        offset = int(idx * 0.045 * SAMPLE_RATE)
        n_dur = max(0.32, dur - idx * 0.045)
        pluck = _karplus_strong_pluck(f, n_dur, amp=amp * 0.52, brightness=0.80, decay=0.996, seed=60 + idx)
        t = np.linspace(0.0, n_dur, len(pluck), endpoint=False, dtype=np.float32)
        bell = amp * 0.26 * np.exp(-t * 6.5) * (0.75 * np.sin(2.0 * np.pi * f * t) + 0.25 * np.sin(2.0 * np.pi * f * 2.0 * t))
        note = pluck + bell
        end = min(len(out), offset + len(note))
        out[offset:end] += note[: end - offset]
    return out


def _sfx_slam(dur: float = 0.45, amp: float = 0.30) -> np.ndarray:
    """Heavy comic desk/door slam with low sub-thump and crisp transient slap."""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    freq = 42.0 + 78.0 * np.exp(-t * 18.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    sub = np.sin(phase) * np.exp(-t * 7.5)
    rng = np.random.default_rng(101)
    slap_noise = np.convolve(rng.normal(0.0, 1.0, n).astype(np.float32), np.ones(10, dtype=np.float32) / 10.0, mode="same")
    slap = slap_noise * np.exp(-t * 28.0) + 0.45 * np.sin(2.0 * np.pi * 215.0 * t) * np.exp(-t * 22.0)
    sig = np.tanh(2.1 * (0.75 * sub + 0.65 * slap)) / np.tanh(2.1)
    sig *= 1.0 - np.exp(-t * 800.0)
    rel = min(n, int(0.04 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_gasp(dur: float = 0.42, amp: float = 0.24) -> np.ndarray:
    """Sharp comedic inhale gasp via rising breathy formant-filtered noise."""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(109)
    raw = rng.normal(0.0, 1.0, n).astype(np.float32)
    bp = np.diff(raw, prepend=raw[0])
    smooth = np.convolve(bp, np.ones(12, dtype=np.float32) / 12.0, mode="same")
    formant_f = 560.0 + 780.0 * np.clip(t / max(0.08, dur * 0.72), 0.0, 1.0)
    formant = np.sin(2.0 * np.pi * np.cumsum(formant_f) / SAMPLE_RATE)
    env = np.sin(np.pi * np.clip(t / dur, 0.0, 1.0)) ** 0.9 * np.exp(-np.maximum(0.0, t - dur * 0.45) * 8.0)
    sig = env * (0.85 * smooth + 0.25 * formant * (0.4 + 0.6 * np.abs(smooth)))
    peak = float(np.max(np.abs(sig))) or 1.0
    return (amp * sig / peak).astype(np.float32)


def _sfx_cricket(dur: float = 0.95, amp: float = 0.20) -> np.ndarray:
    """Classic awkward-silence cricket chirps (three rhythmic pulse-train bursts)."""
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    for idx, onset in enumerate((0.04, 0.35, 0.66)):
        burst_dur = 0.22
        m = int(SAMPLE_RATE * burst_dur)
        off = int(onset * SAMPLE_RATE)
        if off >= n:
            continue
        m = min(m, n - off)
        tb = np.linspace(0.0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        pulse = 0.5 * (1.0 + np.sin(2.0 * np.pi * 29.0 * tb)) ** 2
        carrier = 0.72 * np.sin(2.0 * np.pi * (4080.0 + idx * 45.0) * tb) + 0.28 * np.sin(2.0 * np.pi * 8160.0 * tb)
        env = np.sin(np.pi * tb / max(0.05, m / SAMPLE_RATE)) ** 0.6
        out[off : off + m] += (carrier * pulse * env).astype(np.float32)
    peak = float(np.max(np.abs(out))) or 1.0
    return (amp * out / peak).astype(np.float32)


def _sfx_sad_trombone(dur: float = 1.15, amp: float = 0.25) -> np.ndarray:
    """Classic comedic 'wah-wah-wah-waaaah' descending brass trombone fail cue."""
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    notes = (
        (0.00, 0.22, 293.66, 286.0),
        (0.24, 0.22, 277.18, 270.0),
        (0.48, 0.22, 261.63, 254.0),
        (0.72, max(0.32, dur - 0.72), 246.94, 212.0),
    )
    for start_s, n_dur, f_start, f_end in notes:
        off = int(start_s * SAMPLE_RATE)
        m = min(n - off, int(n_dur * SAMPLE_RATE))
        if m <= 16:
            continue
        tb = np.linspace(0.0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        u = tb / max(0.05, m / SAMPLE_RATE)
        vibrato = 1.0 + (0.014 * np.sin(2.0 * np.pi * 5.8 * tb) if n_dur > 0.30 else 0.0)
        freq = (f_start + (f_end - f_start) * (u ** 1.6)) * vibrato
        phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        brass = (
            0.55 * np.sin(phase)
            + 0.30 * np.sin(2.0 * phase)
            + 0.15 * np.sin(3.0 * phase)
            + 0.08 * np.sin(4.0 * phase)
        )
        wah = 0.55 + 0.45 * np.sin(np.pi * np.clip(u * 1.15, 0.0, 1.0))
        env = (1.0 - np.exp(-tb * 45.0)) * np.exp(-np.maximum(0.0, tb - n_dur * 0.65) * 6.5)
        out[off : off + m] += (brass * wah * env).astype(np.float32)
    rel = min(n, int(0.05 * SAMPLE_RATE))
    if rel > 0:
        out[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    peak = float(np.max(np.abs(out))) or 1.0
    return (amp * out / peak).astype(np.float32)


def _sfx_notification_ding(dur: float = 0.50, amp: float = 0.24) -> np.ndarray:
    """Crisp two-note smartphone notification chime."""
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    for off_s, freq in ((0.00, 1174.66), (0.095, 1567.98)):
        off = int(off_s * SAMPLE_RATE)
        m = n - off
        if m <= 16:
            continue
        tb = np.linspace(0.0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        env = np.exp(-tb * 9.5) * (1.0 - np.exp(-tb * 480.0))
        chime = env * (0.72 * np.sin(2.0 * np.pi * freq * tb) + 0.28 * np.sin(2.0 * np.pi * freq * 2.0 * tb) * np.exp(-tb * 6.0))
        out[off:] += chime.astype(np.float32)
    peak = float(np.max(np.abs(out))) or 1.0
    return (amp * out / peak).astype(np.float32)


SFX_BANK: dict[str, Any] = {
    "pop_skid": _sfx_pop_skid,
    "boing": _sfx_boing,
    "whoosh": _sfx_whoosh,
    "ding": _sfx_ding,
    "yay": _sfx_yay,
    "splash": _sfx_splash,
    "slam": _sfx_slam,
    "gasp": _sfx_gasp,
    "cricket": _sfx_cricket,
    "sad_trombone": _sfx_sad_trombone,
    "notification_ding": _sfx_notification_ding,
}
