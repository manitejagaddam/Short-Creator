"""Audio synthesis, Karplus-Strong ukulele BGM, rich SFX mixing, and Whisper sync for Zinker.

Reads ONLY `ZINKER_GEMINI_API_KEY` for optional Gemini TTS (respecting
`FREE_TIER_ONLY=true`) and defaults to $0 `edge-tts` multi-voice cast (`_SPEAKER_VOICE_CAST`,
fallback `en-IN-NeerjaExpressiveNeural`) so episodes run completely free out of the box.
Never reads Tiny Genius's `GEMINI_API_KEY`, `ELEVENLABS_API_KEY`, or `OPENAI_API_KEY`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 44100
DEFAULT_EDGE_VOICE = "en-US-AvaMultilingualNeural"
FALLBACK_EDGE_VOICE = "en-IN-NeerjaExpressiveNeural"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_GEMINI_TTS_VOICE = "Kore"

DEFAULT_STORYTELLER_STYLE = (
    "Speak like a warm, cheerful, enthusiastic elder sister or fun storyteller "
    "telling a magical stickman adventure to 4-to-10-year-old children."
)

# Cohesive 3-voice warm English Edge TTS storybook cast: (voice_name, rate, pitch)
# Neutral "+0Hz" pitch prevents WebSocket ConnectionClosedBeforeAudio drops and keeps tone calm.
_SPEAKER_VOICE_CAST: dict[str, tuple[str, str, str]] = {
    "Narrator": ("en-US-AvaMultilingualNeural", "+1%", "+0Hz"),
    "Plum": ("en-US-EmmaMultilingualNeural", "+1%", "+0Hz"),
    "Pebble": ("en-US-AndrewMultilingualNeural", "-2%", "+0Hz"),
    "Zink": ("en-US-AndrewMultilingualNeural", "+3%", "+0Hz"),
    "Boing": ("en-US-AvaMultilingualNeural", "+4%", "+0Hz"),
    "Spark": ("en-US-AndrewMultilingualNeural", "+2%", "+0Hz"),
}


def _normalize_speaker_name(speaker: str | None) -> str:
    txt = str(speaker or "Narrator").strip().lower()
    for name in _SPEAKER_VOICE_CAST:
        if name.lower() == txt:
            return name
    return "Narrator"


def _resolve_edge_voice_and_prosody(speaker: str | None) -> tuple[str, str, str]:
    canon = _normalize_speaker_name(speaker)
    voice, rate, pitch = _SPEAKER_VOICE_CAST[canon]
    if canon == "Narrator":
        env_voice = _get_zinker_env("ZINKER_EDGE_TTS_VOICE", "").strip()
        if env_voice and env_voice != "en-US-AnaNeural":
            voice = env_voice
    return voice, rate, pitch


def _get_zinker_env(key: str, default: str = "") -> str:
    try:
        from stickman.config import get_zinker_setting, load_zinker_env

        load_zinker_env()
        return get_zinker_setting(key, default)
    except Exception:
        val = os.getenv(key, "").strip()
        return val if val else default


def _is_free_tier_only() -> bool:
    raw = _get_zinker_env("ZINKER_FREE_TIER_ONLY") or os.getenv("FREE_TIER_ONLY", "true")
    return raw.strip().lower() in {"1", "true", "yes"}


def _decode_to_mono_f32(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    res = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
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
            str(sample_rate),
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    if not res.stdout:
        return np.zeros(int(0.5 * sample_rate), dtype=np.float32)
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def _apply_atempo(src_path: Path, dst_path: Path, tempo: float) -> Path:
    tempo = max(0.5, min(2.0, tempo))
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(src_path),
            "-filter:a",
            f"atempo={tempo:.3f}",
            str(dst_path),
        ],
        check=True,
    )
    return dst_path


def _trim_silence(samples: np.ndarray, threshold: float = 0.008) -> np.ndarray:
    idx = np.where(np.abs(samples) > threshold)[0]
    if len(idx) == 0:
        return samples
    start = max(0, int(idx[0]) - int(0.03 * SAMPLE_RATE))
    end = min(len(samples), int(idx[-1]) + int(0.06 * SAMPLE_RATE))
    return samples[start:end]


def _write_wav_mono_or_stereo(path: Path, data: np.ndarray) -> None:
    clipped = np.clip(data, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    channels = 1 if data.ndim == 1 else data.shape[1]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _synthesize_gemini_tts(text: str, out_path: Path, api_key: str) -> str:
    model = _get_zinker_env("ZINKER_GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL) or DEFAULT_GEMINI_TTS_MODEL
    voice = _get_zinker_env("ZINKER_GEMINI_TTS_VOICE", DEFAULT_GEMINI_TTS_VOICE) or DEFAULT_GEMINI_TTS_VOICE
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt_text = f"{DEFAULT_STORYTELLER_STYLE}\n\nRead aloud clearly for kids:\n{text}"
    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice},
                }
            },
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    raw_bytes = base64.b64decode(part["data"])
    mime = (part.get("mimeType") or "audio/pcm").lower()
    if "mp3" in mime or "mpeg" in mime:
        out_path.with_suffix(".mp3").write_bytes(raw_bytes)
        if out_path.suffix.lower() != ".mp3":
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(out_path.with_suffix(".mp3")), str(out_path)],
                check=True,
            )
    else:
        wav_tmp = out_path.with_suffix(".wav")
        with wave.open(str(wav_tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(raw_bytes)
        if wav_tmp != out_path:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav_tmp), str(out_path)], check=True)
            wav_tmp.unlink(missing_ok=True)
    return f"gemini:{model}:{voice}"


def _synthesize_edge_tts(text: str, out_path: Path, speaker: str = "Narrator") -> str:
    import edge_tts

    primary_voice, rate, pitch = _resolve_edge_voice_and_prosody(speaker)

    async def _run(voice_name: str, v_rate: str, v_pitch: str) -> None:
        comm = edge_tts.Communicate(text, voice_name, rate=v_rate, pitch=v_pitch)
        await comm.save(str(out_path))

    def _run_sync(voice_name: str, v_rate: str, v_pitch: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            # Safe fallback if called inside an existing event loop
            new_loop = asyncio.new_event_loop()
            try:
                new_loop.run_until_complete(_run(voice_name, v_rate, v_pitch))
            finally:
                new_loop.close()
        else:
            asyncio.run(_run(voice_name, v_rate, v_pitch))

    import time

    last_exc: Exception | None = None
    attempts = [(rate, pitch)]
    if (rate, pitch) != ("+0%", "+0Hz"):
        attempts.append(("+0%", "+0Hz"))

    for idx, (v_rate, v_pitch) in enumerate(attempts):
        try:
            _run_sync(primary_voice, v_rate, v_pitch)
            return f"edge_tts:{primary_voice}"
        except Exception as exc:
            last_exc = exc
            if idx == 0:
                time.sleep(0.3)

    if primary_voice != FALLBACK_EDGE_VOICE:
        try:
            _run_sync(FALLBACK_EDGE_VOICE, rate, pitch)
            return f"edge_tts:{FALLBACK_EDGE_VOICE}"
        except Exception:
            _run_sync(FALLBACK_EDGE_VOICE, "+0%", "+0Hz")
            return f"edge_tts:{FALLBACK_EDGE_VOICE}"
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Edge TTS synthesis failed for {primary_voice}")


def _synthesize_scene_voice(text: str, out_mp3: Path, speaker: str) -> str:
    preferred = (_get_zinker_env("ZINKER_TTS_PROVIDER") or os.getenv("TTS_PROVIDER", "auto")).strip().lower()
    _ = _is_free_tier_only()  # Enforced: paid-only providers (ElevenLabs/OpenAI) are never invoked here.
    zinker_gemini_key = _get_zinker_env("ZINKER_GEMINI_API_KEY")

    if preferred in {"gemini", "auto"} and zinker_gemini_key:
        try:
            return _synthesize_gemini_tts(text, out_mp3, zinker_gemini_key)
        except Exception:
            if preferred == "gemini":
                pass  # Always degrade gracefully to $0 edge-tts

    return _synthesize_edge_tts(text, out_mp3, speaker=speaker)


def _apply_ffmpeg_filter(samples: np.ndarray, af_filter: str) -> np.ndarray:
    """Run mono or stereo float32 PCM through an FFmpeg audio filter graph."""
    if len(samples) == 0:
        return samples
    channels = 1 if samples.ndim == 1 else samples.shape[1]
    raw_in = np.ascontiguousarray(samples, dtype=np.float32).tobytes()
    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "f32le",
                "-ac",
                str(channels),
                "-ar",
                str(SAMPLE_RATE),
                "-i",
                "pipe:0",
                "-af",
                af_filter,
                "-f",
                "f32le",
                "-acodec",
                "pcm_f32le",
                "-ac",
                str(channels),
                "-ar",
                str(SAMPLE_RATE),
                "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if not res.stdout:
            return samples
        out = np.frombuffer(res.stdout, dtype=np.float32).copy()
        if channels > 1:
            n_frames = len(out) // channels
            out = out[: n_frames * channels].reshape((n_frames, channels))
            if len(out) >= len(samples):
                return out[: len(samples)]
            padded = np.zeros_like(samples)
            padded[: len(out)] = out
            return padded
        if len(out) >= len(samples):
            return out[: len(samples)]
        padded = np.zeros_like(samples)
        padded[: len(out)] = out
        return padded
    except Exception:
        return samples


# --- Warm Karplus-Strong Ukulele BGM & Rich Multi-Harmonic SFX ---


def _karplus_strong_pluck(
    freq: float,
    dur: float,
    amp: float = 0.22,
    brightness: float = 0.68,
    decay: float = 0.9955,
    seed: int = 0,
) -> np.ndarray:
    """Synthesize a warm plucked acoustic ukulele string via Karplus-Strong delay feedback."""
    n_samples = max(16, int(SAMPLE_RATE * dur))
    delay_len = max(2, int(round(SAMPLE_RATE / max(45.0, freq))))
    rng = np.random.default_rng(seed)

    # Warm nylon-string pluck excitation: smoothed noise + soft half-sine body impulse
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


def _warm_bass_pluck(freq: float, dur: float, amp: float = 0.20, seed: int = 11) -> np.ndarray:
    """Warm acoustic bass pluck combining damped Karplus-Strong and round fundamental bloom."""
    ks = _karplus_strong_pluck(freq, dur, amp=1.0, brightness=0.30, decay=0.9978, seed=seed)
    t = np.linspace(0.0, dur, len(ks), endpoint=False, dtype=np.float32)
    fund = np.sin(2.0 * np.pi * freq * t) * np.exp(-t * 4.0) * (1.0 - np.exp(-t * 140.0))
    sig = 0.62 * ks + 0.38 * fund
    peak = float(np.max(np.abs(sig))) or 1.0
    return (amp * sig / peak).astype(np.float32)


def _soft_shaker(dur: float = 0.065, amp: float = 0.045, seed: int = 23) -> np.ndarray:
    """Airy, non-harsh acoustic shaker pulse."""
    n = max(16, int(SAMPLE_RATE * dur))
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    # High-pass airiness then soft smoothing so it never hisses harshly
    hp = np.diff(noise, prepend=noise[0])
    smooth = np.convolve(hp, np.array([0.2, 0.6, 0.2], dtype=np.float32), mode="same")
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    env = np.exp(-t * 58.0) * (1.0 - np.exp(-t * 450.0))
    peak = float(np.max(np.abs(smooth))) or 1.0
    return (amp * env * (smooth / peak)).astype(np.float32)


def _sfx_boing(dur: float = 0.48, amp: float = 0.25) -> np.ndarray:
    """Multi-harmonic elastic cartoon spring boing with warm wooden body decay."""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    freqs = 195.0 + 235.0 * np.sin(2.0 * np.pi * 8.2 * t) * np.exp(-t * 3.8)
    phase = 2.0 * np.pi * np.cumsum(freqs) / SAMPLE_RATE
    body = (
        0.62 * np.sin(phase)
        + 0.24 * np.sin(2.0 * phase) * np.exp(-t * 4.0)
        + 0.14 * np.sin(3.0 * phase) * np.exp(-t * 7.5)
    )
    pluck = _karplus_strong_pluck(210.0, dur, amp=0.35, brightness=0.65, decay=0.994, seed=31)[:n]
    env = np.exp(-t * 4.5) * (1.0 - np.exp(-t * 220.0))
    rel = min(n, int(0.03 * SAMPLE_RATE))
    sig = env * body + 0.35 * pluck
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_pop_skid(dur: float = 0.30, amp: float = 0.24) -> np.ndarray:
    """Filtered rubber skid sweep into a crisp hollow comic pop."""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    # Soft rubber skid friction tail (first 0.16s)
    rng = np.random.default_rng(41)
    skid_noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    skid_smooth = np.convolve(skid_noise, np.ones(18, dtype=np.float32) / 18.0, mode="same")
    skid_mod = np.sin(2.0 * np.pi * (420.0 - 190.0 * (t / dur)) * t)
    skid_env = np.exp(-t * 14.0) * (1.0 - np.exp(-t * 240.0))
    skid = 0.32 * skid_smooth * skid_mod * skid_env

    # Filtered rubber pop transient (starts around 0.07s)
    pop_t = np.maximum(0.0, t - 0.06)
    active = (t >= 0.06).astype(np.float32)
    pop_freq = 280.0 + 480.0 * (1.0 - np.exp(-pop_t * 26.0)) * np.exp(-pop_t * 9.0)
    pop_phase = 2.0 * np.pi * np.cumsum(pop_freq) / SAMPLE_RATE
    pop_env = active * np.exp(-pop_t * 20.0) * (1.0 - np.exp(-pop_t * 420.0))
    pop = pop_env * (0.72 * np.sin(pop_phase) + 0.28 * np.sin(2.0 * pop_phase))

    sig = skid + pop
    rel = min(n, int(0.025 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_whoosh(dur: float = 0.46, amp: float = 0.18) -> np.ndarray:
    """Dual-band swept airflow whoosh with subtle harmonic wind whistle."""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    low_air = np.convolve(noise, np.ones(42, dtype=np.float32) / 42.0, mode="same")
    mid_air = np.convolve(noise, np.ones(14, dtype=np.float32) / 14.0, mode="same")
    sweep = np.sin(np.pi * t / dur)
    airflow = (1.0 - 0.55 * sweep) * low_air * 2.4 + (0.65 * sweep) * mid_air * 1.4
    whistle_f = 380.0 + 260.0 * sweep
    whistle = 0.14 * np.sin(2.0 * np.pi * np.cumsum(whistle_f) / SAMPLE_RATE) * (sweep ** 2)
    env = sweep ** 1.5
    return (amp * env * (airflow + whistle)).astype(np.float32)


def _sfx_ding(base_freq: float = 880.0, dur: float = 0.72, amp: float = 0.22) -> np.ndarray:
    """Rich multi-harmonic acoustic celesta/glockenspiel sparkle chime."""
    notes = [base_freq, base_freq * 1.25, base_freq * 1.5, base_freq * 2.0]
    out = np.zeros(int(SAMPLE_RATE * dur), dtype=np.float32)
    for idx, f in enumerate(notes):
        offset = int(idx * 0.058 * SAMPLE_RATE)
        n_dur = max(0.24, dur - idx * 0.058)
        n_s = int(SAMPLE_RATE * n_dur)
        t = np.linspace(0.0, n_dur, n_s, endpoint=False, dtype=np.float32)
        env = np.exp(-t * 6.5) * (1.0 - np.exp(-t * 320.0))
        # Acoustic bell harmonics (1.0, 2.0, 2.76, 4.0) with fast upper partial decay
        tone = env * (
            0.64 * np.sin(2.0 * np.pi * f * t)
            + 0.22 * np.sin(2.0 * np.pi * f * 2.0 * t) * np.exp(-t * 4.5)
            + 0.09 * np.sin(2.0 * np.pi * f * 2.756 * t) * np.exp(-t * 9.0)
            + 0.05 * np.sin(2.0 * np.pi * f * 4.0 * t) * np.exp(-t * 14.0)
        )
        end = min(len(out), offset + len(tone))
        out[offset:end] += (amp * tone[: end - offset]).astype(np.float32)
    return out


def _sfx_splash(dur: float = 0.55, amp: float = 0.23) -> np.ndarray:
    """Soft water plops (multi-bubble rising bloops + gentle water spray shimmer)."""
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

    # Three staggered liquid bubble plops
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

    # Soft aerated splash shimmer
    rng = np.random.default_rng(19)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    smooth = np.convolve(noise, np.ones(20, dtype=np.float32) / 20.0, mode="same")
    water_env = np.exp(-t * 6.8) * (1.0 - np.exp(-t * 140.0))
    out += 0.42 * smooth * water_env
    return (amp * out).astype(np.float32)


def _sfx_yay(dur: float = 0.75, amp: float = 0.22) -> np.ndarray:
    """Warm celebratory ukulele + acoustic chime chord flourish."""
    out = np.zeros(int(SAMPLE_RATE * dur), dtype=np.float32)
    chord = [523.25, 659.25, 783.99, 1046.50]
    for idx, f in enumerate(chord):
        offset = int(idx * 0.048 * SAMPLE_RATE)
        n_dur = max(0.34, dur - idx * 0.048)
        pluck = _karplus_strong_pluck(f, n_dur, amp=amp * 0.52, brightness=0.80, decay=0.996, seed=60 + idx)
        t = np.linspace(0.0, n_dur, len(pluck), endpoint=False, dtype=np.float32)
        bell = amp * 0.26 * np.exp(-t * 6.5) * (0.75 * np.sin(2.0 * np.pi * f * t) + 0.25 * np.sin(2.0 * np.pi * f * 2.0 * t))
        note = pluck + bell
        end = min(len(out), offset + len(note))
        out[offset:end] += note[: end - offset]
    return out


def _add_stereo(buf: np.ndarray, mono: np.ndarray, start_sec: float, pan: float = 0.0) -> None:
    idx = int(start_sec * SAMPLE_RATE)
    if idx < 0 or idx >= buf.shape[0]:
        return
    n = min(len(mono), buf.shape[0] - idx)
    left_gain = float(np.sqrt(0.5 * (1.0 - pan)))
    right_gain = float(np.sqrt(0.5 * (1.0 + pan)))
    buf[idx : idx + n, 0] += mono[:n] * left_gain
    buf[idx : idx + n, 1] += mono[:n] * right_gain


def _build_warm_ukulele_bgm(total_dur: float) -> np.ndarray:
    """Build warm Karplus-Strong ukulele + bass + soft shaker BGM, FFmpeg lowpass filtered."""
    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    music = np.zeros((n_samples, 2), dtype=np.float32)

    # Cheerful C - G - Am - F acoustic ukulele chord voicings
    chords = [
        [261.63, 329.63, 392.00, 523.25],  # C
        [196.00, 293.66, 392.00, 493.88],  # G
        [220.00, 329.63, 440.00, 523.25],  # Am
        [174.61, 261.63, 349.23, 440.00],  # F
    ]
    bass_roots = [130.81, 98.00, 110.00, 87.31]  # C3, G2, A2, F2
    melody = [523.25, 587.33, 659.25, 783.99, 659.25, 587.33, 523.25, 659.25]

    step = 0.34  # ~88 BPM eighth-note bouncy storybook groove
    t_cur = 0.0
    i = 0
    while t_cur < max(0.4, total_dur - 0.35):
        bar = (i // 4) % len(chords)
        chord = chords[bar]
        beat_in_bar = i % 4

        # Strummed ukulele chord on beat 1 & 3, gentle arpeggio pluck on 2 & 4
        if beat_in_bar in (0, 2):
            for s_idx, f in enumerate(chord):
                strum_delay = s_idx * 0.014
                note = _karplus_strong_pluck(
                    f,
                    0.52,
                    amp=0.14 if beat_in_bar == 0 else 0.11,
                    brightness=0.72,
                    decay=0.9955,
                    seed=100 + i * 7 + s_idx,
                )
                _add_stereo(music, note, t_cur + strum_delay, pan=-0.18 + s_idx * 0.11)
        else:
            arp_freq = chord[(i + 1) % len(chord)]
            note = _karplus_strong_pluck(
                arp_freq,
                0.42,
                amp=0.13,
                brightness=0.66,
                decay=0.995,
                seed=200 + i,
            )
            _add_stereo(music, note, t_cur, pan=0.14 if i % 2 else -0.14)

        # Warm bass pluck on beats 1 and 3
        if beat_in_bar in (0, 2):
            b_amp = 0.16 if beat_in_bar == 0 else 0.12
            _add_stereo(music, _warm_bass_pluck(bass_roots[bar], 0.48, amp=b_amp, seed=300 + i), t_cur, pan=0.0)

        # Playful melody pluck accent once per bar
        if beat_in_bar == 0:
            mel_f = melody[(i // 4) % len(melody)]
            _add_stereo(
                music,
                _karplus_strong_pluck(mel_f, 0.55, amp=0.10, brightness=0.75, decay=0.9958, seed=400 + i),
                t_cur + 0.17,
                pan=0.10,
            )

        # Soft shaker pulse on every step
        shaker_amp = 0.042 if beat_in_bar in (0, 2) else 0.026
        _add_stereo(music, _soft_shaker(0.06, amp=shaker_amp, seed=500 + i), t_cur, pan=-0.12 if i % 2 == 0 else 0.12)

        t_cur += step
        i += 1

    # Smooth FFmpeg lowpass warmth so BGM sounds acoustic, warm, and crisp under voice
    music = _apply_ffmpeg_filter(music, "lowpass=f=4800")

    peak = float(np.max(np.abs(music))) or 1.0
    music = (music / peak) * 0.22

    fade_in = min(n_samples, int(0.30 * SAMPLE_RATE))
    fade_out = min(n_samples, int(0.85 * SAMPLE_RATE))
    if fade_in > 0:
        music[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)[:, None]
    if fade_out > 0:
        music[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)[:, None]
    return music


def _place_scene_sfx(sfx_buf: np.ndarray, sfx_tag: str, start: float, speech_dur: float, scene_dur: float) -> None:
    tag = (sfx_tag or "ding").lower()
    if "boing" in tag:
        cue = start + min(max(0.32, speech_dur * 0.52), max(0.32, scene_dur - 0.55))
        _add_stereo(sfx_buf, _sfx_boing(), cue, pan=0.10)
    elif "whoosh" in tag or "wind" in tag:
        cue = start + min(0.30, speech_dur * 0.22)
        _add_stereo(sfx_buf, _sfx_whoosh(), cue, pan=-0.10)
    elif "splash" in tag or "water" in tag:
        cue = start + min(0.35, speech_dur * 0.25)
        _add_stereo(sfx_buf, _sfx_splash(), cue, pan=0.05)
    elif "yay" in tag or "celebrat" in tag:
        cue = start + min(0.28, speech_dur * 0.22)
        _add_stereo(sfx_buf, _sfx_yay(), cue, pan=0.0)
    elif "pop" in tag or "skid" in tag:
        _add_stereo(sfx_buf, _sfx_pop_skid(), start + 0.03, pan=-0.08)
    else:
        cue = start + min(0.45, speech_dur * 0.30)
        _add_stereo(sfx_buf, _sfx_ding(), cue, pan=0.10)


def _token_speech_weight(tok: str) -> float:
    """Estimate relative spoken duration weight for a canonical narration token."""
    alnum = re.sub(r"[^A-Za-z0-9]", "", tok)
    # Count rough vowel groups as syllable proxy, blended with character length
    syllables = len(re.findall(r"[aeiouyAEIOUY]+", alnum)) or 1
    base = 1.1 + 0.55 * syllables + 0.14 * len(alnum)
    if tok.endswith((".", "!", "?")):
        base += 0.9
    elif tok.endswith((",", ";", ":", "—")):
        base += 0.45
    return max(1.2, base)


def _interpolate_whisper_timeline(u: float, win_start: float, win_end: float, sc_whisper: list[dict[str, Any]]) -> float:
    """Map normalized token progress u in [0, 1] onto Whisper speech landmarks inside [win_start, win_end]."""
    u_c = max(0.0, min(1.0, u))
    if len(sc_whisper) < 2:
        return win_start + (win_end - win_start) * u_c

    m = len(sc_whisper)
    anchors: list[tuple[float, float]] = [(0.0, win_start)]
    prev_t = win_start
    for j, w in enumerate(sc_whisper):
        ws = max(prev_t, min(win_end, float(w.get("start", prev_t))))
        we = max(ws, min(win_end, float(w.get("end", ws))))
        if j > 0:
            anchors.append((j / m, ws))
        prev_t = we
        if j < m - 1:
            anchors.append(((j + 0.95) / m, we))
    anchors.append((1.0, max(prev_t, win_end)))

    for idx in range(len(anchors) - 1):
        u0, t0 = anchors[idx]
        u1, t1 = anchors[idx + 1]
        if u_c <= u1 or idx == len(anchors) - 2:
            span_u = max(1e-6, u1 - u0)
            frac = max(0.0, min(1.0, (u_c - u0) / span_u))
            return t0 + (t1 - t0) * frac
    return win_end


def _align_words_to_scene_scripts(
    scenes: list[dict[str, Any]],
    scenes_timing: list[dict[str, Any]],
    whisper_words: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Align ONLY clean canonical `sc['narration']` words onto detected scene speech timing.

    Uses faster-whisper word spans when available to track natural speech cadence while
    guaranteeing zero hallucinated Whisper tokens ever appear in subtitles.
    """
    raw_words = [
        w for w in (whisper_words or [])
        if str(w.get("word") or "").strip() and w.get("start") is not None and w.get("end") is not None
    ]

    # Assign each Whisper word to its closest containing scene window
    per_scene_whisper: list[list[dict[str, Any]]] = [[] for _ in scenes_timing]
    for w in raw_words:
        w_start = float(w["start"])
        w_end = max(w_start, float(w["end"]))
        mid = 0.5 * (w_start + w_end)
        best_idx = -1
        best_dist = 1e9
        for s_idx, tm in enumerate(scenes_timing):
            st = float(tm["start"])
            sp_end = float(tm.get("speech_end") or tm["end"])
            if (st - 0.14) <= mid <= (sp_end + 0.14):
                center = 0.5 * (st + sp_end)
                dist = abs(mid - center)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = s_idx
        if best_idx >= 0:
            per_scene_whisper[best_idx].append(w)

    words_out: list[dict[str, Any]] = []
    for s_idx, (sc, tm) in enumerate(zip(scenes, scenes_timing)):
        tokens = [w for w in str(sc.get("narration") or "").split() if w.strip()]
        if not tokens:
            continue
        start_t = float(tm["start"])
        speech_end = max(start_t + 0.25, float(tm.get("speech_end") or tm["end"]))
        sc_w = sorted(per_scene_whisper[s_idx], key=lambda item: float(item["start"]))

        # Exact 1-to-1 Whisper word count match inside this scene: use real Whisper spans on clean tokens
        if len(sc_w) == len(tokens):
            prev_end = start_t
            for tok, rw in zip(tokens, sc_w):
                ws = max(prev_end, min(speech_end - 0.05, float(rw["start"])))
                we = max(ws + 0.06, min(speech_end, float(rw["end"])))
                words_out.append(
                    {
                        "word": tok,
                        "start": round(ws, 3),
                        "end": round(we, 3),
                        "probability": 1.0,
                    }
                )
                prev_end = we
            continue

        # Smooth syllable/character-weighted distribution anchored to Whisper's detected speech span
        if sc_w:
            w_first = float(sc_w[0]["start"])
            w_last = float(sc_w[-1]["end"])
            win_start = max(start_t, min(start_t + 0.18, w_first))
            win_end = min(speech_end, max(speech_end - 0.18, w_last))
            if win_end - win_start < 0.35:
                win_start, win_end = start_t, speech_end
        else:
            win_start, win_end = start_t, speech_end

        weights = [_token_speech_weight(tok) for tok in tokens]
        total_w = sum(weights) or 1.0
        cum = 0.0
        prev_end = win_start
        for tok, w_val in zip(tokens, weights):
            u0 = cum / total_w
            cum += w_val
            u1 = cum / total_w
            ws = max(prev_end, _interpolate_whisper_timeline(u0, win_start, win_end, sc_w))
            we = max(ws + 0.06, _interpolate_whisper_timeline(u1, win_start, win_end, sc_w))
            # Leave a crisp tiny breath before next word
            we_disp = max(ws + 0.06, min(speech_end, ws + (we - ws) * 0.94))
            words_out.append(
                {
                    "word": tok,
                    "start": round(ws, 3),
                    "end": round(we_disp, 3),
                    "probability": 1.0,
                }
            )
            prev_end = we_disp

    return words_out


def _fallback_word_timestamps(scenes: list[dict[str, Any]], scenes_timing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _align_words_to_scene_scripts(scenes, scenes_timing, [])


_CAPTION_PROPER_FIXES: dict[str, str] = {
    "buoying": "Boing",
    "buoying's": "Boing's",
    "buoyings": "Boing's",
    "boing": "Boing",
    "boing's": "Boing's",
    "zinke": "Zink",
    "zinke's": "Zink's",
    "zink": "Zink",
    "zink's": "Zink's",
}

_CAPTION_COMMON_FIXES: dict[str, str] = {
    "doops": "oops",
}

_CAPTION_WORD_RE = re.compile(r"^([^A-Za-z0-9]*)([A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*)([^A-Za-z0-9]*)$")


def _normalize_caption_word(tok: str) -> str:
    """Fix common phonetic Whisper slips in character/SFX captions while keeping case & punctuation."""
    m = _CAPTION_WORD_RE.match(tok)
    if not m:
        return tok
    prefix, core, suffix = m.groups()
    key = core.replace("’", "'").lower()

    if key in _CAPTION_PROPER_FIXES:
        repl = _CAPTION_PROPER_FIXES[key]
        if core.isupper() and len(core) > 1 and "'s" not in key:
            repl = repl.upper()
        return f"{prefix}{repl}{suffix}"

    if key in _CAPTION_COMMON_FIXES:
        repl = _CAPTION_COMMON_FIXES[key]
        if core.isupper() and len(core) > 1:
            repl = repl.upper()
        elif core[0].isupper():
            repl = repl[0].upper() + repl[1:]
        return f"{prefix}{repl}{suffix}"

    return tok


def _build_captions_from_words(words: list[dict[str, Any]], total_dur: float, max_words: int = 4) -> list[dict[str, Any]]:
    captions: list[dict[str, Any]] = []
    buf: list[tuple[dict[str, Any], str]] = []
    for w in words:
        raw_tok = str(w.get("word", "")).strip()
        if not raw_tok:
            continue
        tok = _normalize_caption_word(raw_tok)
        buf.append((w, tok))
        ends_phrase = tok.endswith((".", "!", "?", ","))
        if len(buf) >= max_words or (ends_phrase and len(buf) >= 2):
            s_t = max(0.0, round(float(buf[0][0]["start"]), 3))
            e_t = min(total_dur, max(s_t + 0.18, round(float(buf[-1][0]["end"]), 3)))
            captions.append({"start": s_t, "end": e_t, "text": " ".join(t for _, t in buf)})
            buf = []
    if buf:
        s_t = max(0.0, round(float(buf[0][0]["start"]), 3))
        e_t = min(total_dur, max(s_t + 0.18, round(float(buf[-1][0]["end"]), 3)))
        captions.append({"start": s_t, "end": e_t, "text": " ".join(t for _, t in buf)})
    return captions


def synthesize_and_mix(ep: dict[str, Any], story: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    """Synthesize scene narration, mix warm Karplus-Strong BGM (-18dB) + SFX, and run Whisper alignment."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    scenes = story.get("scenes") or []
    if not scenes:
        raise ValueError("Story has no scenes to synthesize.")

    raw_clips: list[tuple[dict[str, Any], Path, np.ndarray]] = []
    used_providers: list[str] = []

    for idx, sc in enumerate(scenes, start=1):
        sid = int(sc.get("id") or idx)
        narration = str(sc.get("narration") or "").strip() or str(sc.get("on_screen_text") or "Look!")
        speaker = str(sc.get("speaker") or "Narrator")
        clip_mp3 = work_dir / f"scene_{sid}.mp3"
        provider_tag = _synthesize_scene_voice(narration, clip_mp3, speaker=speaker)
        used_providers.append(provider_tag)
        samples = _trim_silence(_decode_to_mono_f32(clip_mp3))
        raw_clips.append((sc, clip_mp3, samples))

    # Slot-aware duration targets: Daily Life Relatable (<20s: 15-19.6s) vs Comedy Slapstick (26-52s)
    genre_l = str(ep.get("genre") or "").strip().lower()
    slot_l = str(ep.get("slot") or "").strip().lower()
    is_daily_short = ("daily" in genre_l) or (slot_l == "morning_0900")

    if is_daily_short:
        lead_in = 0.16
        inter_scene_pad = 0.42
        end_pad = 0.55
        max_target_dur = 19.6
        min_target_dur = 14.5
        tempo_cap = 1.20
    else:
        lead_in = 0.22
        inter_scene_pad = 0.68
        end_pad = 0.85
        max_target_dur = 52.0
        min_target_dur = 26.0
        tempo_cap = 1.12

    pads: list[float] = []
    for i, (sc, _, _) in enumerate(raw_clips):
        if i < len(raw_clips) - 1:
            hold_raw = sc.get("visual_hold_sec")
            if is_daily_short:
                hold = min(0.55, max(0.32, float(hold_raw))) if hold_raw is not None else inter_scene_pad
            else:
                hold = max(0.60, float(hold_raw)) if hold_raw is not None else inter_scene_pad
            pads.append(hold)
        else:
            pads.append(end_pad)
    speech_total = sum(len(s) / SAMPLE_RATE for _, _, s in raw_clips)
    total_dur = lead_in + speech_total + sum(pads)

    if total_dur > max_target_dur:
        if is_daily_short:
            pads = [0.28 if i < len(pads) - 1 else 0.42 for i in range(len(pads))]
            total_dur = lead_in + speech_total + sum(pads)
        if total_dur > max_target_dur:
            target_speech = max(9.0 if is_daily_short else 20.0, (max_target_dur - 0.35) - lead_in - sum(pads))
            tempo = min(tempo_cap, max(1.01, speech_total / target_speech))
            sped_clips: list[tuple[dict[str, Any], Path, np.ndarray]] = []
            for sc, mp3_p, _ in raw_clips:
                fast_p = mp3_p.with_name(mp3_p.stem + "_fast.mp3")
                _apply_atempo(mp3_p, fast_p, tempo)
                sped_clips.append((sc, fast_p, _trim_silence(_decode_to_mono_f32(fast_p))))
            raw_clips = sped_clips
            speech_total = sum(len(s) / SAMPLE_RATE for _, _, s in raw_clips)
            total_dur = lead_in + speech_total + sum(pads)

    if total_dur < min_target_dur:
        extra = (min_target_dur + 0.3) - total_dur
        per_scene_extra = extra / len(pads)
        pads = [p + per_scene_extra for p in pads]
        total_dur = lead_in + speech_total + sum(pads)

    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    voice_mono = np.zeros(n_samples, dtype=np.float32)
    sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
    scenes_timing: list[dict[str, Any]] = []

    cursor = lead_in
    for (sc, _, speech), pad in zip(raw_clips, pads):
        sid = int(sc.get("id") or (len(scenes_timing) + 1))
        speech_dur = len(speech) / SAMPLE_RATE
        scene_dur = speech_dur + pad
        peak = float(np.max(np.abs(speech))) or 1.0
        norm_speech = speech * (0.78 / peak)
        idx0 = int(cursor * SAMPLE_RATE)
        n_cp = min(len(norm_speech), n_samples - idx0)
        if n_cp > 0 and idx0 >= 0:
            voice_mono[idx0 : idx0 + n_cp] += norm_speech[:n_cp]
        _place_scene_sfx(sfx_buf, str(sc.get("sfx") or "ding"), cursor, speech_dur, scene_dur)
        scenes_timing.append(
            {
                "id": sid,
                "start": round(cursor, 3),
                "speech_end": round(cursor + speech_dur, 3),
                "end": round(cursor + scene_dur, 3),
            }
        )
        cursor += scene_dur

    # Broadcast voice clarity EQ & compression so voices cut cleanly over phone speakers and BGM
    voice_mono = _apply_ffmpeg_filter(
        voice_mono,
        "highpass=f=85,equalizer=f=3200:t=q:w=1.4:g=2.5,acompressor=threshold=-16dB:ratio=2.8",
    )
    v_peak = float(np.max(np.abs(voice_mono))) or 1.0
    voice_mono = (voice_mono * (0.84 / v_peak)).astype(np.float32)
    voice_buf = np.stack([voice_mono, voice_mono], axis=1)

    # Warm Karplus-Strong ukulele BGM smoothly ducked to ~-18dB under active voice
    music_buf = _build_warm_ukulele_bgm(total_dur)
    voice_env = np.abs(voice_mono)
    duck_win = int(0.18 * SAMPLE_RATE)
    smooth_env = np.convolve(voice_env, np.ones(duck_win, dtype=np.float32) / duck_win, mode="same")
    # Smooth continuous ducking curve: 0.46 (~-18dB under voice) when speaking, 0.88 in pauses
    speech_activity = np.clip((smooth_env - 0.012) / 0.025, 0.0, 1.0)
    duck_gain = (0.88 - 0.42 * speech_activity).astype(np.float32)[:, None]

    mixed = voice_buf + (music_buf * duck_gain) + (sfx_buf * 0.65)
    mixed = np.tanh(mixed * 0.94) / np.tanh(0.94)

    wav_path = work_dir / "full_audio.wav"
    voice_only_wav = work_dir / "voice_only.wav"
    _write_wav_mono_or_stereo(wav_path, mixed)
    _write_wav_mono_or_stereo(voice_only_wav, voice_mono)

    # Run Whisper word alignment via ffmpeg float32 decode, then map strictly onto canonical scripts
    raw_whisper_words: list[dict[str, Any]] = []
    try:
        from demo_short.whisper_sync import transcribe_word_timestamps

        whisper_res = transcribe_word_timestamps(
            audio_path=voice_only_wav,
            out_json=work_dir / "whisper_words.json",
            out_srt=work_dir / "whisper_words.srt",
        )
        raw_whisper_words = list(whisper_res.get("words") or [])
    except Exception:
        raw_whisper_words = []

    words = _align_words_to_scene_scripts(scenes, scenes_timing, raw_whisper_words)
    if not words:
        words = _fallback_word_timestamps(scenes, scenes_timing)

    for w in words:
        raw_tok = str(w.get("word") or "").strip()
        if raw_tok:
            w["word"] = _normalize_caption_word(raw_tok)

    captions = _build_captions_from_words(words, total_dur=total_dur)
    if not captions:
        captions = [
            {"start": tm["start"], "end": tm["end"], "text": str(sc.get("on_screen_text") or sc.get("narration", ""))}
            for sc, tm in zip(scenes, scenes_timing)
        ]

    # Primary provider label
    unique_providers = list(dict.fromkeys(used_providers))
    tts_provider = " | ".join(unique_providers) if unique_providers else f"edge_tts:{DEFAULT_EDGE_VOICE}"

    return {
        "wav_path": wav_path,
        "duration_sec": round(total_dur, 3),
        "scenes_timing": scenes_timing,
        "words": words,
        "captions": captions,
        "tts_provider": tts_provider,
    }
