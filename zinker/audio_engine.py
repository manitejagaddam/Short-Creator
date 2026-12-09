"""Multi-voice TTS, upbeat BGM, action SFX, and Whisper word-alignment for Zinker V2.

Produces:
  - ``voice_wav_path``: clean EQ'd & normalized voice-only WAV (for Whisper sync)
  - ``mixed_wav_path``: final stereo WAV (voice + ducked upbeat BGM + action-synced SFX)
  - ``total_duration``: slot-enforced runtime (daily_short: 14.5-19.6s; comedy_long: 26.0-52.0s)
  - ``scenes_timing``: per-scene ``{id, start, end, speech_end, duration, sfx, text}``
  - ``word_timings``: canonical spoken words aligned via ``faster-whisper`` on
    ``voice_wav_path`` ONLY (zero Whisper hallucinations!)

Uses ``+0Hz`` neutral pitch across all Edge TTS voices to prevent WebSocket drops.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import time
import urllib.request
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from core.shared.media_qa import (
    SAMPLE_RATE as _SHARED_SAMPLE_RATE,
    add_stereo as _shared_add_stereo,
    compress_long_silences as _shared_compress_long_silences,
    decode_to_mono_f32 as _shared_decode_to_mono_f32,
    trim_silence as _shared_trim_silence,
    write_wav_stereo as _shared_write_wav_stereo,
)
from core.shared.whisper_align import decode_audio_ffmpeg as _shared_decode_whisper_16k, transcribe_words
from zinker.config import get_whisper_settings, get_zinker_setting, load_zinker_env

if TYPE_CHECKING:
    from core.config import ChannelConfig

SAMPLE_RATE = _SHARED_SAMPLE_RATE
DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"
FALLBACK_EDGE_VOICE = "en-IN-NeerjaNeural"
DEFAULT_GEMINI_TTS_MODEL = "gemini-2.5-flash-preview-tts"
DEFAULT_GEMINI_TTS_VOICE = "Puck"

# Cohesive +0Hz-safe Edge TTS cast: Neerja (primary female), Sonia (secondary female), Christopher (male)
_SPEAKER_VOICE_CAST: dict[str, tuple[str, str, str]] = {
    "Narrator": ("en-US-ChristopherNeural", "+4%", "+0Hz"),
    "MainDoodle": ("en-US-ChristopherNeural", "+6%", "+0Hz"),
    "CalmFriend": ("en-IN-NeerjaNeural", "+2%", "+0Hz"),
    "HyperFriend": ("en-US-ChristopherNeural", "+10%", "+0Hz"),
    "ChillFriend": ("en-US-ChristopherNeural", "-2%", "+0Hz"),
    "InventorFriend": ("en-GB-SoniaNeural", "+4%", "+0Hz"),
    # Legacy aliases map cleanly to the same distinct voices
    "Zink": ("en-US-ChristopherNeural", "+6%", "+0Hz"),
    "Plum": ("en-IN-NeerjaNeural", "+2%", "+0Hz"),
    "Boing": ("en-US-ChristopherNeural", "+10%", "+0Hz"),
    "Pebble": ("en-US-ChristopherNeural", "-2%", "+0Hz"),
    "Spark": ("en-GB-SoniaNeural", "+4%", "+0Hz"),
}

# Opt-in +0Hz-safe regional Indian Edge-TTS casts (default English behavior untouched)
_REGIONAL_SPEAKER_CASTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "en-IN": _SPEAKER_VOICE_CAST,
    "hi-IN": {
        "Narrator": ("hi-IN-MadhurNeural", "+2%", "+0Hz"),
        "MainDoodle": ("hi-IN-MadhurNeural", "+4%", "+0Hz"),
        "CalmFriend": ("hi-IN-SwaraNeural", "+0%", "+0Hz"),
        "HyperFriend": ("hi-IN-MadhurNeural", "+8%", "+0Hz"),
        "ChillFriend": ("hi-IN-MadhurNeural", "-2%", "+0Hz"),
        "InventorFriend": ("hi-IN-SwaraNeural", "+2%", "+0Hz"),
        "Zink": ("hi-IN-MadhurNeural", "+4%", "+0Hz"),
        "Plum": ("hi-IN-SwaraNeural", "+0%", "+0Hz"),
        "Boing": ("hi-IN-MadhurNeural", "+8%", "+0Hz"),
        "Pebble": ("hi-IN-MadhurNeural", "-2%", "+0Hz"),
        "Spark": ("hi-IN-SwaraNeural", "+2%", "+0Hz"),
    },
    "te-IN": {
        "Narrator": ("te-IN-MohanNeural", "+2%", "+0Hz"),
        "MainDoodle": ("te-IN-MohanNeural", "+4%", "+0Hz"),
        "CalmFriend": ("te-IN-ShrutiNeural", "+0%", "+0Hz"),
        "HyperFriend": ("te-IN-MohanNeural", "+8%", "+0Hz"),
        "ChillFriend": ("te-IN-MohanNeural", "-2%", "+0Hz"),
        "InventorFriend": ("te-IN-ShrutiNeural", "+2%", "+0Hz"),
        "Zink": ("te-IN-MohanNeural", "+4%", "+0Hz"),
        "Plum": ("te-IN-ShrutiNeural", "+0%", "+0Hz"),
        "Boing": ("te-IN-MohanNeural", "+8%", "+0Hz"),
        "Pebble": ("te-IN-MohanNeural", "-2%", "+0Hz"),
        "Spark": ("te-IN-ShrutiNeural", "+2%", "+0Hz"),
    },
    "ta-IN": {
        "Narrator": ("ta-IN-ValluvarNeural", "+2%", "+0Hz"),
        "MainDoodle": ("ta-IN-ValluvarNeural", "+4%", "+0Hz"),
        "CalmFriend": ("ta-IN-PallaviNeural", "+0%", "+0Hz"),
        "HyperFriend": ("ta-IN-ValluvarNeural", "+8%", "+0Hz"),
        "ChillFriend": ("ta-IN-ValluvarNeural", "-2%", "+0Hz"),
        "InventorFriend": ("ta-IN-PallaviNeural", "+2%", "+0Hz"),
        "Zink": ("ta-IN-ValluvarNeural", "+4%", "+0Hz"),
        "Plum": ("ta-IN-PallaviNeural", "+0%", "+0Hz"),
        "Boing": ("ta-IN-ValluvarNeural", "+8%", "+0Hz"),
        "Pebble": ("ta-IN-ValluvarNeural", "-2%", "+0Hz"),
        "Spark": ("ta-IN-PallaviNeural", "+2%", "+0Hz"),
    },
}

_ZINKER_LANG_ALIASES: dict[str, str] = {
    "en": "en-IN",
    "en-in": "en-IN",
    "english": "en-IN",
    "hi": "hi-IN",
    "hi-in": "hi-IN",
    "hindi": "hi-IN",
    "te": "te-IN",
    "te-in": "te-IN",
    "telugu": "te-IN",
    "ta": "ta-IN",
    "ta-in": "ta-IN",
    "tamil": "ta-IN",
}

_ALLOWED_EDGE_VOICES: set[str] = {
    "en-US-ChristopherNeural",
    "en-IN-NeerjaNeural",
    "en-GB-SoniaNeural",
    "en-IN-PrabhatNeural",
    "en-IN-NeerjaExpressiveNeural",
    "en-US-AndrewMultilingualNeural",
    "en-US-BrianMultilingualNeural",
    "en-US-JennyNeural",
    "en-US-GuyNeural",
    "en-US-AvaMultilingualNeural",
    "hi-IN-MadhurNeural",
    "hi-IN-SwaraNeural",
    "te-IN-MohanNeural",
    "te-IN-ShrutiNeural",
    "ta-IN-ValluvarNeural",
    "ta-IN-PallaviNeural",
}

_CAPTION_PROPER_FIXES: dict[str, str] = {
    "buoying": "bouncing",
}
_CAPTION_WORD_RE = re.compile(r"^([^A-Za-z0-9]*)([A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*)([^A-Za-z0-9]*)$")


def _normalize_zinker_lang(lang: str | None) -> str:
    raw = str(lang or "").strip().lower().replace("_", "-")
    if not raw:
        return "en-IN"
    return _ZINKER_LANG_ALIASES.get(raw, "en-IN")


def list_regional_voice_presets() -> dict[str, dict[str, tuple[str, str, str]]]:
    """Return available +0Hz-safe regional Indian Edge-TTS casts for Zinker V2."""
    return {loc: dict(cast) for loc, cast in _REGIONAL_SPEAKER_CASTS.items()}


def _normalize_speaker(speaker: str | None) -> str:
    low = str(speaker or "Narrator").strip().lower()
    for name in _SPEAKER_VOICE_CAST:
        if name.lower() == low:
            return name
    return "Narrator"


def _cfg_setting(
    key: str,
    default: str = "",
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str:
    if channel_cfg is not None:
        return channel_cfg.setting(key, default)
    return get_zinker_setting(key, default)


def _resolve_edge_voice(
    speaker: str | None,
    lang: str | None = None,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> tuple[str, str, str]:
    canon = _normalize_speaker(speaker)
    env_lang = _cfg_setting("ZINKER_TTS_LANG", "", channel_cfg=channel_cfg) or (
        "" if channel_cfg is not None else os.getenv("ZINKER_TTS_LANG", "")
    )
    locale = _normalize_zinker_lang(lang or env_lang)
    cast = _REGIONAL_SPEAKER_CASTS.get(locale, _SPEAKER_VOICE_CAST)
    voice, rate, _ = cast[canon]
    if canon == "Narrator":
        override = _cfg_setting("ZINKER_EDGE_TTS_VOICE", "", channel_cfg=channel_cfg).strip()
        if override and override in _ALLOWED_EDGE_VOICES:
            voice = override
    return voice, rate, "+0Hz"


def _decode_to_mono_f32(path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    return _shared_decode_to_mono_f32(path, sample_rate=sample_rate, empty_fallback_sec=0.4)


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
            f"atempo={tempo:.4f}",
            str(dst_path),
        ],
        check=True,
    )
    return dst_path


def _trim_silence(samples: np.ndarray, threshold: float = 0.008) -> np.ndarray:
    trimmed = _shared_trim_silence(
        samples,
        threshold=threshold,
        sample_rate=SAMPLE_RATE,
        pre_pad_sec=0.025,
        post_pad_sec=0.05,
    )
    return _shared_compress_long_silences(
        trimmed,
        sample_rate=SAMPLE_RATE,
        threshold=threshold,
        max_silence_sec=0.22,
        keep_sec=0.12,
    )


def _write_wav(path: Path, data: np.ndarray) -> None:
    _shared_write_wav_stereo(path, data, sample_rate=SAMPLE_RATE)


def _apply_ffmpeg_filter(samples: np.ndarray, af_filter: str) -> np.ndarray:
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
    except Exception:
        return samples


def _synthesize_edge_tts(
    text: str,
    out_path: Path,
    speaker: str,
    lang: str | None = None,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str:
    import edge_tts

    voice, rate, pitch = _resolve_edge_voice(speaker, lang=lang, channel_cfg=channel_cfg)

    async def _save(v_name: str, v_rate: str, v_pitch: str) -> None:
        comm = edge_tts.Communicate(text, v_name, rate=v_rate, pitch=v_pitch)
        await comm.save(str(out_path))

    def _run_sync(v_name: str, v_rate: str, v_pitch: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            new_loop = asyncio.new_event_loop()
            try:
                new_loop.run_until_complete(_save(v_name, v_rate, v_pitch))
            finally:
                new_loop.close()
        else:
            asyncio.run(_save(v_name, v_rate, v_pitch))

    attempts = [(voice, rate, "+0Hz"), (voice, "+0%", "+0Hz")]
    if voice != FALLBACK_EDGE_VOICE:
        attempts.append((FALLBACK_EDGE_VOICE, "+0%", "+0Hz"))
    if voice != "en-GB-SoniaNeural":
        attempts.append(("en-GB-SoniaNeural", "+0%", "+0Hz"))

    last_exc: Exception | None = None
    for idx, (v_name, v_rate, v_pitch) in enumerate(attempts):
        try:
            _run_sync(v_name, v_rate, v_pitch)
            if out_path.exists() and out_path.stat().st_size > 256:
                return f"edge_tts:{v_name}"
        except Exception as exc:
            last_exc = exc
            if idx < len(attempts) - 1:
                time.sleep(0.35)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Edge TTS failed for speaker={speaker}")


def _synthesize_gemini_tts(
    text: str,
    out_path: Path,
    api_key: str,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str:
    model = (
        _cfg_setting("ZINKER_GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL, channel_cfg=channel_cfg)
        or DEFAULT_GEMINI_TTS_MODEL
    )
    voice = (
        _cfg_setting("ZINKER_GEMINI_TTS_VOICE", DEFAULT_GEMINI_TTS_VOICE, channel_cfg=channel_cfg)
        or DEFAULT_GEMINI_TTS_VOICE
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": f"Speak in a lively, warm, conversational Indian English comedy storytelling tone:\n{text}"}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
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
        out_path.write_bytes(raw_bytes)
    else:
        wav_tmp = out_path.with_suffix(".tmp.wav")
        with wave.open(str(wav_tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(raw_bytes)
        subprocess.run(["ffmpeg", "-y", "-nostdin", "-v", "error", "-i", str(wav_tmp), str(out_path)], check=True)
        wav_tmp.unlink(missing_ok=True)
    return f"gemini:{model}:{voice}"


def _synthesize_scene_voice(
    text: str,
    out_mp3: Path,
    speaker: str,
    lang: str | None = None,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> str:
    v2_tts = (
        _cfg_setting("ZINKER_V2_TTS", "", channel_cfg=channel_cfg)
        or ("" if channel_cfg is not None else os.getenv("ZINKER_V2_TTS", ""))
    ).strip().lower()
    if v2_tts == "gemini":
        gem_key = _cfg_setting("ZINKER_GEMINI_API_KEY", "", channel_cfg=channel_cfg)
        if gem_key:
            try:
                return _synthesize_gemini_tts(text, out_mp3, gem_key, channel_cfg=channel_cfg)
            except Exception:
                pass
    return _synthesize_edge_tts(text, out_mp3, speaker=speaker, lang=lang, channel_cfg=channel_cfg)


# --- Synthesized Upbeat Comedy/Daily BGM & Action-Synced SFX ---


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


def _add_stereo(buf: np.ndarray, mono: np.ndarray, start_sec: float, pan: float = 0.0) -> None:
    _shared_add_stereo(buf, mono, start_sec, pan=pan, sample_rate=SAMPLE_RATE)


def _build_upbeat_bgm(total_dur: float, is_daily_short: bool) -> np.ndarray:
    """Build upbeat acoustic ukulele + playful marimba + bass + shaker BGM."""
    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    music = np.zeros((n_samples, 2), dtype=np.float32)

    chords = [
        [261.63, 329.63, 392.00, 523.25],  # C
        [196.00, 293.66, 392.00, 493.88],  # G
        [220.00, 329.63, 440.00, 523.25],  # Am
        [174.61, 261.63, 349.23, 440.00],  # F
    ]
    bass_roots = [130.81, 98.00, 110.00, 87.31]
    melody = [523.25, 659.25, 783.99, 659.25, 587.33, 659.25, 783.99, 1046.50]

    # Slightly brisker bounce for daily shorts, cheeky groove for comedy
    step = 0.285 if is_daily_short else 0.315
    t_cur = 0.0
    i = 0
    while t_cur < max(0.35, total_dur - 0.30):
        bar = (i // 4) % len(chords)
        chord = chords[bar]
        beat_in_bar = i % 4

        if beat_in_bar in (0, 2):
            for s_idx, f in enumerate(chord):
                note = _karplus_strong_pluck(
                    f,
                    0.46,
                    amp=0.14 if beat_in_bar == 0 else 0.11,
                    brightness=0.74,
                    decay=0.9955,
                    seed=100 + i * 7 + s_idx,
                )
                _add_stereo(music, note, t_cur + s_idx * 0.012, pan=-0.16 + s_idx * 0.10)
        else:
            arp_f = chord[(i + 1) % len(chord)]
            note = _karplus_strong_pluck(arp_f, 0.38, amp=0.13, brightness=0.68, decay=0.995, seed=200 + i)
            _add_stereo(music, note, t_cur, pan=0.14 if i % 2 else -0.14)

        if beat_in_bar in (0, 2):
            _add_stereo(
                music,
                _warm_bass_pluck(bass_roots[bar], 0.42, amp=0.17 if beat_in_bar == 0 else 0.13, seed=300 + i),
                t_cur,
                pan=0.0,
            )

        if beat_in_bar in (0, 3):
            mel_f = melody[(i // 2) % len(melody)]
            _add_stereo(music, _marimba_pop(mel_f, dur=0.24, amp=0.11), t_cur + step * 0.5, pan=0.12)

        shaker_amp = 0.044 if beat_in_bar in (0, 2) else 0.028
        _add_stereo(music, _soft_shaker(0.055, amp=shaker_amp, seed=500 + i), t_cur, pan=-0.12 if i % 2 == 0 else 0.12)

        t_cur += step
        i += 1

    music = _apply_ffmpeg_filter(music, "lowpass=f=5000")
    peak = float(np.max(np.abs(music))) or 1.0
    music = (music / peak) * 0.22

    fade_in = min(n_samples, int(0.25 * SAMPLE_RATE))
    fade_out = min(n_samples, int(0.75 * SAMPLE_RATE))
    if fade_in > 0:
        music[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)[:, None]
    if fade_out > 0:
        music[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)[:, None]
    return music


def _place_scene_sfx(
    sfx_buf: np.ndarray,
    sfx_tag: str,
    start: float,
    speech_end: float,
    end: float,
    total_dur: float,
) -> None:
    """Place crisp cartoon SFX at exact scene start or speech_end boundaries."""
    tag = (sfx_tag or "ding").strip().lower()
    if "boing" in tag:
        cue = min(max(start + 0.10, speech_end - 0.18), max(start, total_dur - 0.50))
        _add_stereo(sfx_buf, _sfx_boing(), cue, pan=0.10)
    elif "whoosh" in tag or "wind" in tag:
        cue = max(0.0, speech_end - 0.08) if speech_end < total_dur - 0.45 else start
        _add_stereo(sfx_buf, _sfx_whoosh(), cue, pan=-0.10)
    elif "splash" in tag or "water" in tag:
        cue = min(speech_end - 0.10, start + max(0.15, (speech_end - start) * 0.45))
        _add_stereo(sfx_buf, _sfx_splash(), max(start, cue), pan=0.05)
    elif "yay" in tag or "celebrat" in tag:
        cue = max(start, min(speech_end - 0.12, total_dur - 0.75))
        _add_stereo(sfx_buf, _sfx_yay(), cue, pan=0.0)
    elif "pop" in tag or "skid" in tag:
        _add_stereo(sfx_buf, _sfx_pop_skid(), max(0.0, start + 0.02), pan=-0.08)
    else:
        cue = max(start, min(speech_end - 0.06, end - 0.65))
        _add_stereo(sfx_buf, _sfx_ding(), cue, pan=0.10)


# --- Whisper Alignment (runs ONLY on voice_wav_path, zero hallucinations) ---


def _decode_whisper_16k(audio_path: Path) -> np.ndarray | None:
    return _shared_decode_whisper_16k(audio_path)


def _run_faster_whisper_on_voice(
    voice_wav_path: Path,
    out_json: Path,
    language: str = "en",
    *,
    channel_cfg: ChannelConfig | None = None,
) -> list[dict[str, Any]]:
    """Run shared Whisper word alignment strictly on Zinker's `voice_only.wav` in regional language."""
    if channel_cfg is not None:
        model_size = channel_cfg.setting("WHISPER_MODEL_SIZE", "base") or "base"
        device = channel_cfg.setting("WHISPER_DEVICE", "auto") or "auto"
        compute_type = channel_cfg.setting("WHISPER_COMPUTE_TYPE", "int8") or "int8"
    else:
        settings = get_whisper_settings()
        model_size = settings.get("model_size") or "base"
        device = settings.get("device") or "auto"
        compute_type = settings.get("compute_type") or "int8"

    result = transcribe_words(
        voice_wav_path,
        model_size=model_size,
        device=device,
        compute_type=compute_type,
        language=language or "en",
        out_json=out_json,
    )
    return list(result.get("words") or [])


def _token_speech_weight(tok: str) -> float:
    alnum = re.sub(r"[^A-Za-z0-9]", "", tok)
    syllables = len(re.findall(r"[aeiouyAEIOUY]+", alnum)) or 1
    base = 1.1 + 0.55 * syllables + 0.14 * len(alnum)
    if tok.endswith((".", "!", "?")):
        base += 0.85
    elif tok.endswith((",", ";", ":", "—")):
        base += 0.40
    return max(1.2, base)


def _interpolate_whisper_timeline(u: float, win_start: float, win_end: float, sc_whisper: list[dict[str, Any]]) -> float:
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
            frac = max(0.0, min(1.0, (u_c - u0) / max(1e-6, u1 - u0)))
            return t0 + (t1 - t0) * frac
    return win_end


def _normalize_caption_word(tok: str) -> str:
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
    return tok


def _align_canonical_words(
    scenes: list[dict[str, Any]],
    scenes_timing: list[dict[str, Any]],
    whisper_words: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Map Whisper speech timings strictly onto canonical ``sc['narration']`` tokens."""
    per_scene_whisper: list[list[dict[str, Any]]] = [[] for _ in scenes_timing]
    for w in whisper_words:
        if not str(w.get("word") or "").strip():
            continue
        ws = float(w["start"])
        we = max(ws, float(w["end"]))
        mid = 0.5 * (ws + we)
        best_idx = -1
        best_dist = 1e9
        for s_idx, tm in enumerate(scenes_timing):
            st = float(tm["start"])
            sp_end = float(tm["speech_end"])
            if (st - 0.14) <= mid <= (sp_end + 0.14):
                dist = abs(mid - 0.5 * (st + sp_end))
                if dist < best_dist:
                    best_dist = dist
                    best_idx = s_idx
        if best_idx >= 0:
            per_scene_whisper[best_idx].append(w)

    word_timings: list[dict[str, Any]] = []
    for s_idx, (sc, tm) in enumerate(zip(scenes, scenes_timing)):
        sid = int(tm["id"])
        tokens = [_normalize_caption_word(w) for w in str(sc.get("narration") or "").split() if w.strip()]
        if not tokens:
            continue
        start_t = float(tm["start"])
        speech_end = max(start_t + 0.25, float(tm["speech_end"]))
        sc_w = sorted(per_scene_whisper[s_idx], key=lambda item: float(item["start"]))

        if len(sc_w) == len(tokens):
            prev_end = start_t
            for tok, rw in zip(tokens, sc_w):
                ws = max(prev_end, min(speech_end - 0.05, float(rw["start"])))
                we = max(ws + 0.06, min(speech_end, float(rw["end"])))
                word_timings.append(
                    {"word": tok, "start": round(ws, 3), "end": round(we, 3), "scene_id": sid, "probability": 1.0}
                )
                prev_end = we
            continue

        if sc_w:
            win_start = max(start_t, min(start_t + 0.18, float(sc_w[0]["start"])))
            win_end = min(speech_end, max(speech_end - 0.18, float(sc_w[-1]["end"])))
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
            we_disp = max(ws + 0.06, min(speech_end, ws + (we - ws) * 0.94))
            word_timings.append(
                {"word": tok, "start": round(ws, 3), "end": round(we_disp, 3), "scene_id": sid, "probability": 1.0}
            )
            prev_end = we_disp

    return word_timings


def _build_captions(word_timings: list[dict[str, Any]], total_dur: float, max_words: int = 3) -> list[dict[str, Any]]:
    captions: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    for w in word_timings:
        buf.append(w)
        tok = str(w["word"]).strip()
        ends_phrase = tok.endswith((".", "!", "?", ","))
        scene_change = len(buf) >= 2 and buf[-1]["scene_id"] != buf[-2]["scene_id"]
        if scene_change:
            prev_buf = buf[:-1]
            s_t = max(0.0, round(float(prev_buf[0]["start"]), 3))
            e_t = min(total_dur, max(s_t + 0.16, round(float(prev_buf[-1]["end"]), 3)))
            captions.append({"start": s_t, "end": e_t, "text": " ".join(x["word"] for x in prev_buf), "scene_id": prev_buf[0]["scene_id"]})
            buf = [w]
            continue
        if len(buf) >= max_words or (ends_phrase and len(buf) >= 2):
            s_t = max(0.0, round(float(buf[0]["start"]), 3))
            e_t = min(total_dur, max(s_t + 0.16, round(float(buf[-1]["end"]), 3)))
            captions.append({"start": s_t, "end": e_t, "text": " ".join(x["word"] for x in buf), "scene_id": buf[0]["scene_id"]})
            buf = []
    if buf:
        s_t = max(0.0, round(float(buf[0]["start"]), 3))
        e_t = min(total_dur, max(s_t + 0.16, round(float(buf[-1]["end"]), 3)))
        captions.append({"start": s_t, "end": e_t, "text": " ".join(x["word"] for x in buf), "scene_id": buf[0]["scene_id"]})
    return captions


def synthesize_v2_audio(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path | str,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Synthesize multi-voice narration, mix ducked BGM + SFX, and align words via Whisper."""
    if channel_cfg is None:
        load_zinker_env()
    work_path = Path(work_dir)
    work_path.mkdir(parents=True, exist_ok=True)

    scenes = list(story.get("scenes") or [])
    if not scenes:
        raise ValueError("Story has no scenes to synthesize.")

    raw_clips: list[tuple[dict[str, Any], Path, np.ndarray]] = []
    used_providers: list[str] = []
    tts_lang = (
        str(
            ep.get("tts_lang")
            or story.get("tts_lang")
            or _cfg_setting("ZINKER_TTS_LANG", "", channel_cfg=channel_cfg)
            or ("" if channel_cfg is not None else os.getenv("ZINKER_TTS_LANG", ""))
        )
        .strip()
        or None
    )
    resolved_locale = _normalize_zinker_lang(tts_lang)
    whisper_lang = resolved_locale.split("-", 1)[0] if resolved_locale != "en-IN" else "en"

    for idx, sc in enumerate(scenes, start=1):
        sid = int(sc.get("id") or idx)
        narration = str(sc.get("narration") or "").strip() or str(sc.get("on_screen_text") or "Look!")
        speaker = str(sc.get("speaker") or "Narrator")
        clip_mp3 = work_path / f"scene_{sid:02d}.mp3"
        provider_tag = _synthesize_scene_voice(
            narration,
            clip_mp3,
            speaker=speaker,
            lang=tts_lang,
            channel_cfg=channel_cfg,
        )
        used_providers.append(provider_tag)
        samples = _trim_silence(_decode_to_mono_f32(clip_mp3))
        raw_clips.append((sc, clip_mp3, samples))

    # Slot-aware un-cramped runtime targets: let good scripts breathe cleanly without rushing speech
    runtime_mode = str(ep.get("runtime_mode") or "").strip().lower()
    genre_l = str(ep.get("genre") or "").strip().lower()
    slot_l = str(ep.get("slot") or "").strip().lower()
    is_cringe_tease = (
        runtime_mode == "cringe_tease"
        or any(tok in genre_l for tok in ("cringe", "teas", "roast"))
        or (slot_l == "afternoon_1430" and runtime_mode not in {"daily_short", "comedy_long"})
    )
    is_daily_short = not is_cringe_tease and (
        runtime_mode == "daily_short"
        or ("daily" in genre_l)
        or (slot_l == "morning_0900" and runtime_mode != "comedy_long")
    )

    if is_daily_short:
        lead_in = 0.08
        default_pause = 0.14
        end_pad = 0.22
        min_target_dur = 17.5
        max_target_dur = 34.0
        min_pause, max_pause = 0.08, 0.25
    elif is_cringe_tease:
        lead_in = 0.09
        default_pause = 0.16
        end_pad = 0.25
        min_target_dur = 23.0
        max_target_dur = 42.0
        min_pause, max_pause = 0.08, 0.25
    else:
        lead_in = 0.10
        default_pause = 0.20
        end_pad = 0.28
        min_target_dur = 28.0
        max_target_dur = 55.0
        min_pause, max_pause = 0.08, 0.25

    pads: list[float] = []
    for i, (sc, _, _) in enumerate(raw_clips):
        if i < len(raw_clips) - 1:
            raw_hold = sc.get("pause_after_sec")
            if raw_hold is None:
                raw_hold = sc.get("visual_hold_sec")
            hold = float(raw_hold) if raw_hold is not None else default_pause
            pads.append(max(min_pause, min(max_pause, hold)))
        else:
            pads.append(end_pad)

    speech_total = sum(len(s) / SAMPLE_RATE for _, _, s in raw_clips)
    total_dur = lead_in + speech_total + sum(pads)

    if total_dur > max_target_dur:
        # Step 1: tighten pauses cleanly before adjusting speech speed
        tight_inter = 0.10 if is_daily_short else (0.12 if is_cringe_tease else 0.14)
        tight_end = 0.18 if is_daily_short else (0.20 if is_cringe_tease else 0.22)
        pads = [tight_inter if i < len(pads) - 1 else tight_end for i in range(len(pads))]
        total_dur = lead_in + speech_total + sum(pads)

        # Step 2: apply smooth FFmpeg atempo if still above max_target_dur
        if total_dur > max_target_dur:
            speech_floor = 10.0 if is_daily_short else (14.0 if is_cringe_tease else 20.0)
            target_speech = max(speech_floor, (max_target_dur - 0.25) - lead_in - sum(pads))
            tempo = min(1.32, max(1.01, speech_total / target_speech))
            sped_clips: list[tuple[dict[str, Any], Path, np.ndarray]] = []
            for sc, mp3_p, _ in raw_clips:
                fast_p = mp3_p.with_name(mp3_p.stem + "_fast.mp3")
                _apply_atempo(mp3_p, fast_p, tempo)
                sped_clips.append((sc, fast_p, _trim_silence(_decode_to_mono_f32(fast_p))))
            raw_clips = sped_clips
            speech_total = sum(len(s) / SAMPLE_RATE for _, _, s in raw_clips)
            total_dur = lead_in + speech_total + sum(pads)

    if total_dur < min_target_dur and pads:
        extra = (min_target_dur + 0.30) - total_dur
        inter_room = [max(0.0, max_pause - p) for p in pads[:-1]]
        total_inter_room = sum(inter_room)
        if total_inter_room > 0.0:
            use_inter = min(extra, total_inter_room)
            scale = use_inter / total_inter_room
            for i in range(len(pads) - 1):
                pads[i] = min(max_pause, pads[i] + inter_room[i] * scale)
            extra -= use_inter
        if extra > 0.0:
            pads[-1] += extra
        total_dur = lead_in + speech_total + sum(pads)

    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    voice_mono = np.zeros(n_samples, dtype=np.float32)
    sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
    scenes_timing: list[dict[str, Any]] = []

    cursor = lead_in
    for idx, ((sc, _, speech), pad) in enumerate(zip(raw_clips, pads), start=1):
        sid = int(sc.get("id") or idx)
        speech_dur = len(speech) / SAMPLE_RATE
        scene_dur = speech_dur + pad
        peak = float(np.max(np.abs(speech))) or 1.0
        norm_speech = speech * (0.78 / peak)
        idx0 = int(round(cursor * SAMPLE_RATE))
        n_cp = min(len(norm_speech), n_samples - idx0)
        if n_cp > 0 and idx0 >= 0:
            voice_mono[idx0 : idx0 + n_cp] += norm_speech[:n_cp]

        sc_start = round(cursor, 3)
        sc_speech_end = round(cursor + speech_dur, 3)
        sc_end = round(cursor + scene_dur, 3)
        sfx_tag = str(sc.get("sfx") or "ding").strip()
        _place_scene_sfx(sfx_buf, sfx_tag, sc_start, sc_speech_end, sc_end, total_dur)

        speaker = _normalize_speaker(sc.get("speaker"))
        voice_name, _, _ = _resolve_edge_voice(speaker, lang=tts_lang, channel_cfg=channel_cfg)
        scenes_timing.append(
            {
                "id": sid,
                "start": sc_start,
                "speech_end": sc_speech_end,
                "end": sc_end,
                "duration": round(scene_dur, 3),
                "sfx": sfx_tag,
                "text": str(sc.get("narration") or "").strip(),
                "speaker": speaker,
                "voice": voice_name,
            }
        )
        cursor += scene_dur

    # Broadcast voice clarity EQ & gentle compression BEFORE writing voice_only.wav
    voice_mono = _apply_ffmpeg_filter(
        voice_mono,
        "highpass=f=85,equalizer=f=3200:t=q:w=1.4:g=2.5,acompressor=threshold=-16dB:ratio=2.8",
    )
    v_peak = float(np.max(np.abs(voice_mono))) or 1.0
    voice_mono = (voice_mono * (0.85 / v_peak)).astype(np.float32)

    voice_wav_path = work_path / "voice_only.wav"
    _write_wav(voice_wav_path, voice_mono)

    # Mix upbeat BGM ducked under voice + action-synced SFX
    voice_buf = np.stack([voice_mono, voice_mono], axis=1)
    music_buf = _build_upbeat_bgm(total_dur, is_daily_short=is_daily_short)
    duck_win = max(1, int(0.18 * SAMPLE_RATE))
    smooth_env = np.convolve(np.abs(voice_mono), np.ones(duck_win, dtype=np.float32) / duck_win, mode="same")
    speech_activity = np.clip((smooth_env - 0.012) / 0.025, 0.0, 1.0)
    duck_gain = (0.86 - 0.44 * speech_activity).astype(np.float32)[:, None]

    mixed = voice_buf + (music_buf * duck_gain) + (sfx_buf * 0.62)
    mixed = np.tanh(mixed * 0.94) / np.tanh(0.94)

    mixed_wav_path = work_path / "mixed_audio.wav"
    _write_wav(mixed_wav_path, mixed)

    # Run faster-whisper strictly on voice_wav_path ONLY, then align canonical words
    whisper_raw: list[dict[str, Any]] = []
    try:
        whisper_raw = _run_faster_whisper_on_voice(
            voice_wav_path,
            work_path / "whisper_words.json",
            language=whisper_lang,
            channel_cfg=channel_cfg,
        )
    except Exception:
        whisper_raw = []

    word_timings = _align_canonical_words(scenes, scenes_timing, whisper_raw)
    captions = _build_captions(word_timings, total_dur=total_dur, max_words=3)

    unique_providers = list(dict.fromkeys(used_providers))
    tts_provider = " | ".join(unique_providers) if unique_providers else f"edge_tts:{DEFAULT_EDGE_VOICE}"

    return {
        "voice_wav_path": voice_wav_path,
        "mixed_wav_path": mixed_wav_path,
        "wav_path": mixed_wav_path,
        "total_duration": round(total_dur, 3),
        "duration_sec": round(total_dur, 3),
        "scenes_timing": scenes_timing,
        "word_timings": word_timings,
        "words": word_timings,
        "captions": captions,
        "tts_provider": tts_provider,
    }


__all__ = ["list_regional_voice_presets", "synthesize_v2_audio"]
