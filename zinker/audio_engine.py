"""Multi-voice TTS, upbeat BGM, action SFX, and Whisper word-alignment for Zinker V2.

Produces:
  - ``voice_wav_path``: clean EQ'd & normalized voice-only WAV (for Whisper sync)
  - ``mixed_wav_path``: final stereo WAV (voice + ducked upbeat BGM + action-synced SFX)
  - ``total_duration``: slot-enforced runtime (daily_short: 14.5-19.6s; comedy_long: 26.0-52.0s)
  - ``scenes_timing``: per-scene ``{id, start, end, speech_end, duration, sfx, text}``
  - ``word_timings``: canonical spoken words aligned via ``faster-whisper`` on
    ``voice_wav_path`` ONLY (zero Whisper hallucinations!)

Uses ``+0Hz`` neutral pitch across all Edge TTS voices to prevent WebSocket drops.

Soundtrack: every episode gets a deterministic BGM preset (key/mode/tempo/instruments/pattern, see
``zinker.bgm_presets``), a 0.4s audio hook at t=0 and a meme stinger (vine boom / record scratch / rimshot)
on the punchline. The music is ducked with a fast-attack / slow-release envelope and never fades to silence,
so the Short loops cleanly.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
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
    decode_to_mono_f32 as _shared_decode_to_mono_f32,
    trim_silence as _shared_trim_silence,
    write_wav_stereo as _shared_write_wav_stereo,
)
from core.shared.whisper_align import decode_audio_ffmpeg as _shared_decode_whisper_16k, transcribe_words
from zinker.bgm_presets import MODES, PRESETS, BgmPreset, pick_hook, pick_preset, pick_stinger, preset_seed
from zinker.config import get_whisper_settings, get_zinker_setting, load_zinker_env

if TYPE_CHECKING:
    from core.config import ChannelConfig

logger = logging.getLogger(__name__)

SAMPLE_RATE = _SHARED_SAMPLE_RATE
DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"
FALLBACK_EDGE_VOICE = "en-IN-NeerjaNeural"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
FALLBACK_GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_GEMINI_TTS_VOICE = "Charon"
LONG_SPECIAL_MIN_DURATION_SEC = 150.0
LONG_SPECIAL_MAX_DURATION_SEC = 420.0

_GEMINI_SPEAKER_CAST: dict[str, tuple[str, str]] = {
    "Narrator": ("Charon", "crisp, expressive comedy storyteller with snappy timing"),
    "MainDoodle": ("Puck", "lively relatable teen reacting with expressive comic panic"),
    "CalmFriend": ("Sulafat", "calm, composed, dry deadpan wit"),
    "HyperFriend": ("Fenrir", "fast, dramatic, panicked excitement"),
    "ChillFriend": ("Zubenelgenubi", "laid-back, unbothered, dry sarcasm"),
    "InventorFriend": ("Leda", "bright, excited nerdy energy"),
    "Zink": ("Puck", "lively relatable teen reacting with expressive comic panic"),
    "Plum": ("Sulafat", "calm, composed, dry deadpan wit"),
    "Boing": ("Fenrir", "fast, dramatic, panicked excitement"),
    "Pebble": ("Zubenelgenubi", "laid-back, unbothered, dry sarcasm"),
    "Spark": ("Leda", "bright, excited nerdy energy"),
}

_TELUGU_GEMINI_SPEAKER_CAST: dict[str, tuple[str, str]] = {
    "Narrator": ("te-in-concierge-2", "crisp, expressive Telugu comedy storyteller with snappy timing"),
    "MainDoodle": ("Fenrir", "lively relatable Telugu teen reacting with expressive comic panic"),
    "CalmFriend": ("Callirrhoe", "calm, composed, friendly deadpan wit in Telugu"),
    "HyperFriend": ("Fenrir", "fast, dramatic, panicked excitement in Telugu"),
    "ChillFriend": ("te-in-concierge-2", "laid-back, unbothered, dry sarcasm in Telugu"),
    "InventorFriend": ("Leda", "bright, excited nerdy energy in Telugu"),
    "Zink": ("Fenrir", "lively relatable Telugu teen reacting with expressive comic panic"),
    "Plum": ("Callirrhoe", "calm, composed, friendly deadpan wit in Telugu"),
    "Boing": ("Fenrir", "fast, dramatic, panicked excitement in Telugu"),
    "Pebble": ("te-in-concierge-2", "laid-back, unbothered, dry sarcasm in Telugu"),
    "Spark": ("Leda", "bright, excited nerdy energy in Telugu"),
}

# +0Hz-safe Edge TTS cast with six DISTINCT voices (previously four roles shared Christopher):
#   Narrator   Christopher (US male, storyteller)     MainDoodle     Prabhat (en-IN male lead)
#   CalmFriend Neerja (en-IN female)                  HyperFriend    Guy (US male, energetic)
#   ChillFriend Andrew (US male, relaxed)             InventorFriend Sonia (en-GB female)
_SPEAKER_VOICE_CAST: dict[str, tuple[str, str, str]] = {
    "Narrator": ("en-US-ChristopherNeural", "+4%", "+0Hz"),
    "MainDoodle": ("en-IN-PrabhatNeural", "+6%", "+0Hz"),
    "CalmFriend": ("en-IN-NeerjaNeural", "+2%", "+0Hz"),
    "HyperFriend": ("en-US-GuyNeural", "+10%", "+0Hz"),
    "ChillFriend": ("en-US-AndrewMultilingualNeural", "-4%", "+0Hz"),
    "InventorFriend": ("en-GB-SoniaNeural", "+4%", "+0Hz"),
    # Legacy aliases map cleanly to the same distinct voices
    "Zink": ("en-IN-PrabhatNeural", "+6%", "+0Hz"),
    "Plum": ("en-IN-NeerjaNeural", "+2%", "+0Hz"),
    "Boing": ("en-US-GuyNeural", "+10%", "+0Hz"),
    "Pebble": ("en-US-AndrewMultilingualNeural", "-4%", "+0Hz"),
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
    samples = _shared_decode_to_mono_f32(path, sample_rate=sample_rate, empty_fallback_sec=0.0)
    if len(samples) == 0 or float(np.max(np.abs(samples))) < 1e-4:
        raise RuntimeError(f"Empty or silent TTS audio decoded from {path.name}")
    return samples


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
    return _shared_trim_silence(
        samples,
        threshold=threshold,
        sample_rate=SAMPLE_RATE,
        pre_pad_sec=0.025,
        post_pad_sec=0.055,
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
            logger.warning("ffmpeg filter %r produced no audio; using unfiltered samples", af_filter[:60])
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
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or b"").decode("utf-8", errors="replace").strip()[-300:]
        logger.warning("ffmpeg audio filter %r failed (rc=%s): %s; using unfiltered samples", af_filter[:60], exc.returncode, err)
        return samples
    except Exception as exc:
        logger.warning("ffmpeg audio filter %r raised %s: %s; using unfiltered samples", af_filter[:60], type(exc).__name__, exc)
        return samples


def _resolve_delivery_pacing(base_rate: str, delivery: str | None) -> tuple[str, float]:
    """Adjust Edge TTS speaking rate (+0Hz-safe) and pause multiplier from optional `delivery` hint."""
    raw_rate = str(base_rate or "+0%").strip()
    m = re.match(r"^([+-]?\d+)%$", raw_rate)
    pct = int(m.group(1)) if m else 0
    low = str(delivery or "").strip().lower()
    pause_mult = 1.0
    if low:
        if any(tok in low for tok in ("panic", "frantic", "fast", "urgent", "hyper", "rush", "excited", "shock")):
            pct += 10
            pause_mult = 0.85
        elif any(tok in low for tok in ("deadpan", "awkward", "slow", "dramatic", "suspense", "whisper", "tired", "sarcast")):
            pct -= 10
            pause_mult = 1.25
        elif any(tok in low for tok in ("confident", "snappy", "punchy", "smug", "cheerful")):
            pct += 4
            pause_mult = 0.95
    pct = max(-22, min(24, pct))
    return f"{pct:+d}%", pause_mult


def _synthesize_edge_tts(
    text: str,
    out_path: Path,
    speaker: str,
    lang: str | None = None,
    *,
    delivery: str = "",
    channel_cfg: ChannelConfig | None = None,
) -> str:
    import edge_tts

    voice, base_rate, pitch = _resolve_edge_voice(speaker, lang=lang, channel_cfg=channel_cfg)
    rate, _ = _resolve_delivery_pacing(base_rate, delivery)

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


def _extract_gemini_interactions_audio(data: dict[str, Any]) -> tuple[bytes, str]:
    output_audio = data.get("output_audio")
    if isinstance(output_audio, dict) and output_audio.get("data"):
        return base64.b64decode(output_audio["data"]), str(output_audio.get("mime_type") or "audio/wav")
    for step in data.get("steps") or []:
        for item in step.get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("data"):
                return base64.b64decode(item["data"]), str(item.get("mime_type") or "audio/wav")
            inline = item.get("inlineData") or item.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                return base64.b64decode(inline["data"]), str(inline.get("mimeType") or inline.get("mime_type") or "audio/wav")
    raise RuntimeError(f"No audio payload found in Gemini TTS response: {list(data.keys())}")


def _write_decoded_gemini_audio(raw_bytes: bytes, mime: str, out_path: Path) -> None:
    low_m = (mime or "").lower()
    if "mp3" in low_m or "mpeg" in low_m:
        out_path.write_bytes(raw_bytes)
        return
    if "wav" in low_m or raw_bytes[:4] == b"RIFF":
        wav_tmp = out_path.with_suffix(".tmp.wav")
        wav_tmp.write_bytes(raw_bytes)
    else:
        wav_tmp = out_path.with_suffix(".tmp.wav")
        with wave.open(str(wav_tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(raw_bytes)
    subprocess.run(["ffmpeg", "-y", "-nostdin", "-v", "error", "-i", str(wav_tmp), str(out_path)], check=True)
    wav_tmp.unlink(missing_ok=True)


def _synthesize_gemini_tts(
    text: str,
    out_path: Path,
    api_key: str,
    *,
    speaker: str = "Narrator",
    delivery: str = "",
    lang: str | None = None,
    channel_cfg: ChannelConfig | None = None,
) -> str:
    model = (
        _cfg_setting("ZINKER_GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL, channel_cfg=channel_cfg)
        or DEFAULT_GEMINI_TTS_MODEL
    ).strip()
    canon = _normalize_speaker(speaker)
    env_lang = _cfg_setting("ZINKER_TTS_LANG", "", channel_cfg=channel_cfg) or (
        "" if channel_cfg is not None else os.getenv("ZINKER_TTS_LANG", "")
    )
    is_te = _normalize_zinker_lang(lang or env_lang) == "te-IN"
    cast_map = _TELUGU_GEMINI_SPEAKER_CAST if is_te else _GEMINI_SPEAKER_CAST
    default_v = "te-in-concierge-2" if is_te else DEFAULT_GEMINI_TTS_VOICE
    cast_voice, cast_style = cast_map.get(canon, (default_v, "expressive comedy storyteller"))
    voice_override = _cfg_setting("ZINKER_GEMINI_TTS_VOICE", "", channel_cfg=channel_cfg).strip()
    allowed_te = {"te-in-concierge-2", "Callirrhoe", "Fenrir", "Leda"}
    if is_te and voice_override and voice_override not in allowed_te:
        voice_override = ""
    voice = voice_override if (canon == "Narrator" and voice_override) else cast_voice
    style = f"{cast_style}; {delivery}".strip("; ") if delivery else cast_style

    if "2.5" in model:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": f"Speak in style ({style}):\n{text}"}]}],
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
        _write_decoded_gemini_audio(base64.b64decode(part["data"]), part.get("mimeType") or "audio/pcm", out_path)
        return f"gemini:{model}:{voice}"

    url = "https://generativelanguage.googleapis.com/v1beta/interactions"

    def _call_model(m_name: str) -> tuple[bytes, str]:
        content_item: dict[str, Any] = {
            "type": "text",
            "text": text,
            "annotations": [{"type": "speech_metadata", "style": style}],
        }
        payload = {
            "model": m_name,
            "input": [{"type": "user_input", "content": [content_item]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return _extract_gemini_interactions_audio(data)

    used_model = model
    try:
        raw_bytes, mime = _call_model(model)
    except Exception:
        if FALLBACK_GEMINI_TTS_MODEL and model != FALLBACK_GEMINI_TTS_MODEL:
            used_model = FALLBACK_GEMINI_TTS_MODEL
            raw_bytes, mime = _call_model(used_model)
        else:
            raise
    _write_decoded_gemini_audio(raw_bytes, mime, out_path)
    return f"gemini:{used_model}:{voice}"


def _synthesize_scene_voice(
    text: str,
    out_mp3: Path,
    speaker: str,
    lang: str | None = None,
    *,
    delivery: str = "",
    channel_cfg: ChannelConfig | None = None,
) -> str:
    v2_tts = (
        _cfg_setting("ZINKER_V2_TTS", "", channel_cfg=channel_cfg)
        or _cfg_setting("ZINKER_TTS_PROVIDER", "", channel_cfg=channel_cfg)
        or ("" if channel_cfg is not None else (os.getenv("ZINKER_V2_TTS", "") or os.getenv("ZINKER_TTS_PROVIDER", "")))
    ).strip().lower()
    if v2_tts in {"", "auto", "gemini"}:
        gem_key = _cfg_setting("ZINKER_GEMINI_API_KEY", "", channel_cfg=channel_cfg)
        if gem_key:
            try:
                return _synthesize_gemini_tts(
                    text,
                    out_mp3,
                    gem_key,
                    speaker=speaker,
                    delivery=delivery,
                    lang=lang,
                    channel_cfg=channel_cfg,
                )
            except Exception as exc:
                logger.warning("Gemini TTS failed (%s: %s); falling back to Edge TTS", type(exc).__name__, exc)
    return _synthesize_edge_tts(
        text,
        out_mp3,
        speaker=speaker,
        lang=lang,
        delivery=delivery,
        channel_cfg=channel_cfg,
    )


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


def _add_stereo(buf: np.ndarray, mono: np.ndarray, start_sec: float, pan: float = 0.0) -> None:
    _shared_add_stereo(buf, mono, start_sec, pan=pan, sample_rate=SAMPLE_RATE)


def _midi_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def _degree_midi(preset: BgmPreset, degree: int) -> int:
    """MIDI note of a scale degree (can be negative or exceed one octave) in the preset's key and mode."""
    intervals = MODES.get(preset.mode, MODES["major"])
    octave, idx = divmod(int(degree), len(intervals))
    return preset.root_midi + intervals[idx] + 12 * octave


def _soft_pad(freq: float, dur: float, amp: float = 0.05) -> np.ndarray:
    n = max(16, int(SAMPLE_RATE * dur))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    tone = (
        np.sin(2.0 * np.pi * freq * t)
        + 0.5 * np.sin(2.0 * np.pi * freq * 1.004 * t)
        + 0.25 * np.sin(2.0 * np.pi * freq * 2.0 * t)
    )
    env = np.minimum(1.0, t / 0.06) * np.minimum(1.0, (dur - t) / 0.12)
    return (amp * env * tone / 1.75).astype(np.float32)


def _bell_tone(freq: float, dur: float = 0.5, amp: float = 0.09) -> np.ndarray:
    n = max(16, int(SAMPLE_RATE * dur))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    env = np.exp(-t * 7.0) * (1.0 - np.exp(-t * 500.0))
    tone = (
        np.sin(2.0 * np.pi * freq * t)
        + 0.38 * np.sin(2.0 * np.pi * freq * 2.76 * t) * np.exp(-t * 10.0)
        + 0.2 * np.sin(2.0 * np.pi * freq * 5.4 * t) * np.exp(-t * 16.0)
    )
    return (amp * env * tone / 1.4).astype(np.float32)


def _square_blip(freq: float, dur: float = 0.16, amp: float = 0.06) -> np.ndarray:
    n = max(16, int(SAMPLE_RATE * dur))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    sq = np.sign(np.sin(2.0 * np.pi * freq * t)) * 0.7 + 0.3 * np.sin(2.0 * np.pi * freq * t)
    env = np.exp(-t * 11.0) * (1.0 - np.exp(-t * 600.0))
    return (amp * env * sq).astype(np.float32)


def _chord_hit(instr: str, freqs: list[float], t_cur: float, music: np.ndarray, beat: int, step: float, seed: int, strong: bool) -> None:
    amp_main = 0.14 if strong else 0.11
    if instr == "pad":
        for s_idx, f in enumerate(freqs):
            _add_stereo(music, _soft_pad(f, step * 2.1, amp=0.05), t_cur, pan=-0.2 + s_idx * 0.13)
        return
    for s_idx, f in enumerate(freqs):
        if instr == "pizzicato":
            note = _karplus_strong_pluck(f, 0.20, amp=amp_main * 1.1, brightness=0.86, decay=0.990, seed=seed + s_idx)
            stagger = 0.004
        elif instr == "muted":
            note = _karplus_strong_pluck(f, 0.13, amp=amp_main * 1.2, brightness=0.46, decay=0.985, seed=seed + s_idx)
            stagger = 0.006
        else:  # ukulele strum
            note = _karplus_strong_pluck(f, 0.46, amp=amp_main, brightness=0.74, decay=0.9955, seed=seed + s_idx)
            stagger = 0.012
        _add_stereo(music, note, t_cur + s_idx * stagger, pan=-0.16 + s_idx * 0.10)


def _build_preset_bgm(total_dur: float, preset: BgmPreset, seed: int = 0) -> np.ndarray:
    """Synthesize an upbeat comedy BGM from a deterministic preset (all $0, no samples).

    Same loudness contract as the old fixed ukulele loop (peak 0.22), a short anti-click ramp at the start
    and end, NO fade-to-silence so the Short loops cleanly.
    """
    n_samples = int(np.ceil(total_dur * SAMPLE_RATE))
    music = np.zeros((n_samples, 2), dtype=np.float32)
    rng = np.random.default_rng(seed or 1)

    # +/-3% tempo jitter and a melody phase offset from the episode seed keep same-preset episodes from sounding identical
    step = preset.step * (1.0 + ((seed % 7) - 3) * 0.01)
    mel_off = seed % len(preset.melody)
    bass_base = preset.root_midi - 12
    while bass_base > 52:
        bass_base -= 12

    t_cur = 0.0
    i = 0
    horizon = max(0.35, total_dur - 0.12)
    while t_cur < horizon:
        bar = (i // 4) % len(preset.progression)
        beat = i % 4
        degree = preset.progression[bar]
        swing_shift = preset.swing * step if beat % 2 == 1 else 0.0
        t_now = t_cur + swing_shift
        chord_midis = [_degree_midi(preset, degree + k) for k in (0, 2, 4, 7)]
        chord_freqs = [_midi_hz(m) for m in chord_midis]

        if beat in preset.chord_hits:
            _chord_hit(preset.chord_instr, chord_freqs, t_now, music, beat, step, 100 + i * 7, strong=(beat == 0))
        elif preset.chord_instr != "pad":
            arp_f = chord_freqs[(i + 1) % len(chord_freqs)]
            note = _karplus_strong_pluck(arp_f, 0.30 if preset.chord_instr == "ukulele" else 0.16, amp=0.12, brightness=0.68, decay=0.994, seed=200 + i)
            _add_stereo(music, note, t_now, pan=0.14 if i % 2 else -0.14)

        bass_tag = preset.bass_pattern[beat % len(preset.bass_pattern)]
        if bass_tag:
            if bass_tag == "5":
                b_midi = _degree_midi(preset, degree + 4) - 12
            elif bass_tag == "3":
                b_midi = _degree_midi(preset, degree + 2) - 12
            elif bass_tag == "o":
                b_midi = _degree_midi(preset, degree) + 0
            else:
                b_midi = _degree_midi(preset, degree) - 12
            while b_midi > bass_base + 14:
                b_midi -= 12
            while b_midi < bass_base - 14:
                b_midi += 12
            _add_stereo(
                music,
                _warm_bass_pluck(_midi_hz(b_midi), 0.42, amp=0.17 if beat == 0 else 0.13, seed=300 + i),
                t_now,
                pan=0.0,
            )

        if beat in preset.lead_steps:
            lead_deg = preset.melody[(i // 2 + mel_off) % len(preset.melody)]
            if lead_deg < 7:
                lead_deg += 7
            lead_f = _midi_hz(_degree_midi(preset, lead_deg))
            lead_t = t_now + step * 0.5
            if preset.lead_instr == "bell":
                lead = _bell_tone(lead_f, 0.5, amp=0.10)
            elif preset.lead_instr == "square":
                lead = _square_blip(lead_f, 0.16, amp=0.07)
            elif preset.lead_instr == "pluck":
                lead = _karplus_strong_pluck(lead_f, 0.26, amp=0.11, brightness=0.9, decay=0.992, seed=400 + i)
            else:
                lead = _marimba_pop(lead_f, dur=0.24, amp=0.11)
            _add_stereo(music, lead, lead_t, pan=0.12)

        if preset.shaker > 0.0 and (beat in (0, 2) or rng.random() < preset.shaker):
            shaker_amp = (0.044 if beat in (0, 2) else 0.028) * (0.6 + 0.4 * preset.shaker)
            _add_stereo(music, _soft_shaker(0.055, amp=shaker_amp, seed=500 + i), t_now, pan=-0.12 if i % 2 == 0 else 0.12)

        t_cur += step
        i += 1

    music = _apply_ffmpeg_filter(music, "lowpass=f=5000")
    peak = float(np.max(np.abs(music))) or 1.0
    music = (music / peak) * (0.22 * preset.level)

    # Anti-click ramps only: the track keeps its level to the last frame so the loop point is seamless.
    ramp_in = min(n_samples, int(0.03 * SAMPLE_RATE))
    ramp_out = min(n_samples, int(0.06 * SAMPLE_RATE))
    if ramp_in > 0:
        music[:ramp_in] *= np.linspace(0.0, 1.0, ramp_in, dtype=np.float32)[:, None]
    if ramp_out > 0:
        music[-ramp_out:] *= np.linspace(1.0, 0.0, ramp_out, dtype=np.float32)[:, None]
    return music


def _build_upbeat_bgm(total_dur: float, is_daily_short: bool) -> np.ndarray:
    """Backward-compatible entry point: the classic sunny ukulele preset."""
    return _build_preset_bgm(total_dur, pick_preset(0, "daily_short" if is_daily_short else "comedy_long"), seed=0)


# --- Meme stingers (punchline) and the 0.4s audio hook (t=0) ---


def _sfx_vine_boom(dur: float = 0.62, amp: float = 0.34) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    freq = 46.0 + 70.0 * np.exp(-t * 9.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    body = np.sin(phase) + 0.35 * np.sin(2.0 * phase) * np.exp(-t * 6.0)
    rng = np.random.default_rng(77)
    thump = np.convolve(rng.normal(0.0, 1.0, n).astype(np.float32), np.ones(24, dtype=np.float32) / 24.0, mode="same")
    sig = body * np.exp(-t * 3.4) + 0.9 * thump * np.exp(-t * 38.0)
    sig = np.tanh(2.4 * sig) / np.tanh(2.4)
    sig *= 1.0 - np.exp(-t * 900.0)
    rel = min(n, int(0.05 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_record_scratch(dur: float = 0.46, amp: float = 0.24) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    # scratch: fast pitch dip down then back up, rough buzzy waveform
    freq = 1100.0 - 900.0 * np.abs(np.sin(np.pi * np.clip(t / 0.30, 0.0, 1.0))) ** 0.8
    phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    saw = 2.0 * ((phase / (2.0 * np.pi)) % 1.0) - 1.0
    rng = np.random.default_rng(91)
    grit = rng.normal(0.0, 1.0, n).astype(np.float32)
    sig = (0.7 * saw + 0.35 * grit) * np.exp(-t * 4.0) * (1.0 - np.exp(-t * 400.0))
    sig = np.tanh(1.8 * sig)
    rel = min(n, int(0.04 * SAMPLE_RATE))
    sig[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return (amp * sig).astype(np.float32)


def _sfx_rimshot(dur: float = 0.62, amp: float = 0.30) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(55)

    def _hit(start: float, f0: float, noise_amt: float) -> None:
        off = int(start * SAMPLE_RATE)
        m = min(n - off, int(0.22 * SAMPLE_RATE))
        if m <= 16:
            return
        tt = np.linspace(0.0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        thump = np.sin(2.0 * np.pi * (f0 + 90.0 * np.exp(-tt * 40.0)) * tt) * np.exp(-tt * 16.0)
        snap = rng.normal(0.0, 1.0, m).astype(np.float32) * np.exp(-tt * 34.0) * noise_amt
        out[off : off + m] += thump + snap

    _hit(0.0, 150.0, 0.55)
    _hit(0.12, 120.0, 0.65)
    off = int(0.26 * SAMPLE_RATE)
    m = n - off
    if m > 16:
        tt = np.linspace(0.0, m / SAMPLE_RATE, m, endpoint=False, dtype=np.float32)
        hiss = np.diff(rng.normal(0.0, 1.0, m + 1).astype(np.float32))
        out[off:] += 0.5 * hiss * np.exp(-tt * 9.0) * (1.0 - np.exp(-tt * 300.0))
    rel = min(n, int(0.04 * SAMPLE_RATE))
    out[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    peak = float(np.max(np.abs(out))) or 1.0
    return (amp * out / peak).astype(np.float32)


_STINGERS = {
    "vine_boom": _sfx_vine_boom,
    "record_scratch": _sfx_record_scratch,
    "record_stop": _sfx_record_scratch,
    "rimshot": _sfx_rimshot,
    "sad_trombone": _sfx_sad_trombone,
    "cricket": _sfx_cricket,
    "slam": _sfx_slam,
    "gasp": _sfx_gasp,
    "notification_ding": _sfx_notification_ding,
}

_PRESETS_BY_NAME: dict[str, BgmPreset] = {p.name: p for p in PRESETS}
_DROPOUT_MOODS = frozenset({"record_stop", "awkward_silence", "silence", "music_stop", "dropout", "mute", "deadpan_silence"})


def list_sfx_bank() -> dict[str, Any]:
    """Return the available procedural SFX generators for Zinker V2."""
    return {**SFX_BANK, "vine_boom": _sfx_vine_boom, "record_scratch": _sfx_record_scratch, "rimshot": _sfx_rimshot}


def _is_dropout_mood(mood: str | None) -> bool:
    low = str(mood or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not low:
        return False
    return low in _DROPOUT_MOODS or "record_stop" in low or "awkward_silence" in low


def _pick_preset_for_mood(
    ep_num: int,
    track_key: str,
    mood: str | None,
    default_preset: BgmPreset,
) -> BgmPreset:
    """Resolve a deterministic BgmPreset matching a scene's `music_mood` hint."""
    low = str(mood or "").strip().lower().replace("-", "_")
    if not low or _is_dropout_mood(low):
        return default_preset

    mood_to_preset: list[tuple[tuple[str, ...], str]] = [
        (("chaos", "frantic", "panic", "chase", "intense", "fast"), "chaos_caper"),
        (("silly", "slapstick", "goofy", "playful", "comedy", "fun"), "slapstick_waltzy" if track_key == "comedy_long" else "sunny_ukulele"),
        (("sneaky", "scheming", "tense", "tension", "suspense", "mystery", "tiptoe"), "heist_tiptoe"),
        (("punchy", "triumph", "climax", "victory", "funk", "epic", "reveal"), "big_finish_funk"),
        (("chill", "mellow", "calm", "warm", "lofi", "relax", "emotion"), "lofi_campus"),
        (("roast", "cheeky", "smug"), "roast_groove"),
        (("glitch", "cringe", "tech"), "cringe_chiptune"),
        (("awkward", "deadpan"), "awkward_pause_waltz"),
        (("peppy", "upbeat", "bright", "happy", "energetic"), "tuition_bounce" if ep_num % 2 else "sunny_ukulele"),
    ]
    for tokens, preset_name in mood_to_preset:
        if any(tok in low for tok in tokens):
            return _PRESETS_BY_NAME.get(preset_name, default_preset)
    return default_preset


def _build_mood_segmented_bgm(
    total_dur: float,
    scenes: list[dict[str, Any]],
    scenes_timing: list[dict[str, Any]],
    *,
    ep_num: int,
    track_key: str,
    default_preset: BgmPreset,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], list[tuple[float, str]]]:
    """Build act/mood-segmented stereo BGM with crossfades and comedic dropout windows.

    Returns ``(music_buf, dropout_mask, segments_meta, dropout_cues)`` where ``dropout_mask``
    zeroes out music cleanly during ``record_stop`` / ``awkward_silence`` punchlines.
    """
    n_samples = max(1, int(np.ceil(total_dur * SAMPLE_RATE)))
    if not scenes or len(scenes) != len(scenes_timing):
        raw_bgm = _shape_stereo_bgm_pocket(_build_preset_bgm(total_dur, default_preset, seed=preset_seed(ep_num)))
        return (
            raw_bgm[:n_samples],
            np.ones(n_samples, dtype=np.float32),
            [{"start": 0.0, "end": round(total_dur, 3), "mood": default_preset.mood, "preset": default_preset.name, "dropout": False}],
            [],
        )

    raw_segs: list[dict[str, Any]] = []
    for sc, tm in zip(scenes, scenes_timing):
        mood_raw = str(sc.get("music_mood") or "").strip().lower()
        is_drop = _is_dropout_mood(mood_raw)
        preset = _pick_preset_for_mood(ep_num, track_key, mood_raw, default_preset)
        st = max(0.0, float(tm.get("start", 0.0)))
        en = min(total_dur, max(st, float(tm.get("end", st))))
        if (
            raw_segs
            and raw_segs[-1]["dropout"] == is_drop
            and ((raw_segs[-1]["mood"] == (mood_raw or raw_segs[-1]["mood"])) if is_drop else (raw_segs[-1]["preset"].name == preset.name))
            and abs(raw_segs[-1]["end"] - st) <= 0.05
        ):
            raw_segs[-1]["end"] = en
        else:
            raw_segs.append(
                {
                    "start": st,
                    "end": en,
                    "mood": mood_raw or preset.mood,
                    "preset": preset,
                    "dropout": is_drop,
                }
            )

    if raw_segs:
        raw_segs[0]["start"] = 0.0
        raw_segs[-1]["end"] = total_dur

    has_dropouts = any(s["dropout"] for s in raw_segs)
    unique_presets = {s["preset"].name for s in raw_segs if not s["dropout"]}
    if not has_dropouts and len(unique_presets) <= 1:
        only_preset = raw_segs[0]["preset"] if raw_segs else default_preset
        raw_bgm = _shape_stereo_bgm_pocket(_build_preset_bgm(total_dur, only_preset, seed=preset_seed(ep_num)))
        return (
            raw_bgm[:n_samples],
            np.ones(n_samples, dtype=np.float32),
            [{"start": 0.0, "end": round(total_dur, 3), "mood": only_preset.mood, "preset": only_preset.name, "dropout": False}],
            [],
        )

    music_buf = np.zeros((n_samples, 2), dtype=np.float32)
    dropout_mask = np.ones(n_samples, dtype=np.float32)
    dropout_cues: list[tuple[float, str]] = []
    xfade_sec = 0.35

    for idx, seg in enumerate(raw_segs):
        if seg["dropout"]:
            s_idx = max(0, min(n_samples, int(round(seg["start"] * SAMPLE_RATE))))
            e_idx = max(s_idx, min(n_samples, int(round(seg["end"] * SAMPLE_RATE))))
            if e_idx > s_idx:
                ramp_down = min(e_idx - s_idx, int(0.020 * SAMPLE_RATE))
                ramp_up = min(e_idx - s_idx, int(0.055 * SAMPLE_RATE))
                dropout_mask[s_idx:e_idx] = 0.0
                if ramp_down > 1 and s_idx > 0:
                    dropout_mask[s_idx : s_idx + ramp_down] = np.linspace(1.0, 0.0, ramp_down, dtype=np.float32)
                if ramp_up > 1 and e_idx < n_samples:
                    dropout_mask[e_idx - ramp_up : e_idx] = np.linspace(0.0, 1.0, ramp_up, dtype=np.float32)
            dropout_cues.append((seg["start"], seg["mood"]))
            continue

        prev_non_drop = idx > 0 and not raw_segs[idx - 1]["dropout"]
        next_non_drop = idx < len(raw_segs) - 1 and not raw_segs[idx + 1]["dropout"]
        pad_l = xfade_sec * 0.5 if prev_non_drop else 0.0
        pad_r = xfade_sec * 0.5 if next_non_drop else 0.0
        s0 = max(0.0, seg["start"] - pad_l)
        s1 = min(total_dur, seg["end"] + pad_r)
        seg_dur = max(0.40, s1 - s0)
        seg_bgm = _build_preset_bgm(seg_dur, seg["preset"], seed=preset_seed(ep_num) + idx * 31)

        i0 = max(0, min(n_samples, int(round(s0 * SAMPLE_RATE))))
        i1 = max(i0, min(n_samples, int(round(s1 * SAMPLE_RATE))))
        take = min(i1 - i0, len(seg_bgm))
        if take <= 0:
            continue
        piece = seg_bgm[:take].copy()
        if prev_non_drop:
            fi = min(take, int(round(xfade_sec * SAMPLE_RATE)))
            if fi > 1:
                piece[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
        if next_non_drop:
            fo = min(take, int(round(xfade_sec * SAMPLE_RATE)))
            if fo > 1:
                piece[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
        music_buf[i0 : i0 + take] += piece

    music_buf = _shape_stereo_bgm_pocket(music_buf)
    music_buf *= dropout_mask[:, None]
    segments_meta = [
        {
            "start": round(s["start"], 3),
            "end": round(s["end"], 3),
            "mood": s["mood"],
            "preset": s["preset"].name,
            "dropout": bool(s["dropout"]),
        }
        for s in raw_segs
    ]
    return music_buf, dropout_mask, segments_meta, dropout_cues


def _hook_sound(kind: str, dur: float = 0.4, amp: float = 0.20) -> np.ndarray:
    """0.4s attention hook for t=0 (rising bloop, double pop or whip+tick)."""
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    if kind == "pop_pop":
        for off, f in ((0.0, 660.0), (0.13, 988.0)):
            pop = _marimba_pop(f, dur=0.2, amp=amp * 1.8)
            o = int(off * SAMPLE_RATE)
            out[o : o + len(pop)] += pop[: max(0, n - o)]
    elif kind == "whip_tick":
        out += _sfx_whoosh(dur=dur, amp=amp * 0.9)[:n]
        tick = _marimba_pop(1318.5, dur=0.12, amp=amp * 1.5)
        o = int(0.24 * SAMPLE_RATE)
        out[o : o + len(tick)] += tick[: max(0, n - o)]
    else:  # bloop_rise
        freq = 280.0 * np.exp(np.log(3.5) * np.clip(t / 0.26, 0.0, 1.0))
        phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        env = (1.0 - np.exp(-t * 300.0)) * np.exp(-np.maximum(0.0, t - 0.22) * 22.0)
        out += amp * env * (0.8 * np.sin(phase) + 0.2 * np.sin(2.0 * phase))
    rel = min(n, int(0.03 * SAMPLE_RATE))
    out[-rel:] *= np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return out.astype(np.float32)


def _normalize_active_speech_rms(
    speech: np.ndarray,
    target_rms: float = 0.180,
    max_peak: float = 0.84,
) -> np.ndarray:
    """Normalize active speech RMS per speaker clip so dialogue sits uniformly upfront."""
    if len(speech) == 0:
        return speech
    out = np.asarray(speech, dtype=np.float32).copy()
    active = out[np.abs(out) > 0.015]
    if active.size < 64:
        active = out
    rms = float(np.sqrt(np.mean(active**2))) if active.size else 0.0
    if rms > 1e-5:
        out *= target_rms / rms
    peak = float(np.max(np.abs(out)))
    if peak > max_peak:
        excess = np.maximum(0.0, np.abs(out) - max_peak)
        capped = max_peak + 0.06 * np.tanh(excess / 0.12)
        out = np.where(np.abs(out) > max_peak, np.sign(out) * capped, out)
        p2 = float(np.max(np.abs(out)))
        if p2 > 0.94:
            out *= 0.94 / p2
    return out.astype(np.float32)


def _shape_stereo_bgm_pocket(music_buf: np.ndarray) -> np.ndarray:
    """Carve a clean mid-band vocal pocket out of stereo BGM so dialogue stands crisp on mobile speakers."""
    if len(music_buf) == 0:
        return music_buf
    raw_in = np.ascontiguousarray(music_buf, dtype=np.float32).tobytes()
    af = "highpass=f=75,equalizer=f=1100:t=q:w=0.8:g=-3.5,lowpass=f=8500"
    try:
        import subprocess

        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "-i", "pipe:0",
                "-af", af,
                "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if res.stdout:
            out = np.frombuffer(res.stdout, dtype=np.float32).reshape(-1, 2).copy()
            if len(out) >= len(music_buf):
                return out[: len(music_buf)]
            padded = np.zeros_like(music_buf)
            padded[: len(out)] = out
            return padded
    except Exception:
        pass
    return music_buf


def _duck_gain_curve(
    voice_mono: np.ndarray,
    *,
    base: float = 0.46,
    depth: float = 0.32,
    hop_sec: float = 0.01,
    window_sec: float = 0.04,
    lookahead_sec: float = 0.08,
    attack_sec: float = 0.025,
    release_sec: float = 0.19,
) -> np.ndarray:
    """Music gain under the voice: cumsum moving-average level, lookahead, fast attack and slow release.

    Replaces the old O(N*K) `np.convolve` with a 7938-sample kernel (symmetric ~0.18s ramps both ways).
    Runs at a 100 Hz control rate (cumsum for the level, a tiny loop for the attack/release smoother) and is
    linearly interpolated back to the sample rate.
    """
    n = len(voice_mono)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    hop = max(1, int(hop_sec * SAMPLE_RATE))
    half = max(1, int(window_sec * SAMPLE_RATE) // 2)
    cs = np.concatenate(([0.0], np.cumsum(np.abs(voice_mono), dtype=np.float64)))
    idx = np.arange(0, n, hop)
    lo = np.clip(idx - half, 0, n)
    hi = np.clip(idx + half, 0, n)
    level = (cs[hi] - cs[lo]) / np.maximum(1, hi - lo)
    activity = np.clip((level - 0.012) / 0.025, 0.0, 1.0)
    la = int(round(lookahead_sec / hop_sec))
    if la > 0 and len(activity) > la:
        activity = np.concatenate((activity[la:], np.zeros(la)))
    a_att = 1.0 - np.exp(-hop_sec / max(1e-3, attack_sec))
    a_rel = 1.0 - np.exp(-hop_sec / max(1e-3, release_sec))
    smoothed = np.empty_like(activity)
    s = 0.0
    for k, a in enumerate(activity):
        s += (a_att if a > s else a_rel) * (a - s)
        smoothed[k] = s
    gain_ctrl = base - depth * smoothed
    gain = np.interp(np.arange(n), idx, gain_ctrl)
    return gain.astype(np.float32)


def _place_scene_sfx(
    sfx_buf: np.ndarray,
    sfx_tag: str,
    start: float,
    speech_end: float,
    end: float,
    total_dur: float,
) -> None:
    """Place crisp cartoon SFX at exact scene start or speech_end boundaries."""
    tag = (sfx_tag or "ding").strip().lower().replace("-", "_")
    is_silent = abs(speech_end - start) < 0.05
    if "record_stop" in tag or "record_scratch" in tag or "scratch" in tag:
        _add_stereo(sfx_buf, _sfx_record_scratch(), max(0.0, start), pan=0.0)
    elif "vine_boom" in tag or "boom" in tag:
        cue = max(start, speech_end - 0.08) if not is_silent else start + 0.05
        _add_stereo(sfx_buf, _sfx_vine_boom(), min(cue, max(0.0, total_dur - 0.65)), pan=0.0)
    elif "rimshot" in tag:
        cue = max(start, speech_end + 0.02)
        _add_stereo(sfx_buf, _sfx_rimshot(), min(cue, max(0.0, total_dur - 0.65)), pan=0.0)
    elif "sad_trombone" in tag or "trombone" in tag:
        cue = start + 0.08 if is_silent else max(start, min(speech_end - 0.08, total_dur - 1.18))
        _add_stereo(sfx_buf, _sfx_sad_trombone(), max(0.0, cue), pan=0.0)
    elif "cricket" in tag:
        cue = start + 0.12 if is_silent else max(start, min(speech_end + 0.04, total_dur - 0.98))
        _add_stereo(sfx_buf, _sfx_cricket(), max(0.0, cue), pan=0.05)
    elif "slam" in tag or "thud" in tag:
        cue = start + 0.04 if is_silent else max(start, min(speech_end - 0.10, total_dur - 0.48))
        _add_stereo(sfx_buf, _sfx_slam(), max(0.0, cue), pan=-0.05)
    elif "gasp" in tag:
        _add_stereo(sfx_buf, _sfx_gasp(), max(0.0, start + 0.02), pan=0.06)
    elif "notification" in tag or "notif" in tag or "ping" in tag:
        _add_stereo(sfx_buf, _sfx_notification_ding(), max(0.0, start + 0.04), pan=0.08)
    elif "boing" in tag:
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
        has_explicit_empty = ("narration" in sc) and (str(sc.get("narration") or "").strip() == "")
        is_silent_beat = has_explicit_empty or bool(sc.get("silent"))
        clip_mp3 = work_path / f"scene_{sid:02d}.mp3"
        if is_silent_beat:
            raw_clips.append((sc, clip_mp3, np.zeros(0, dtype=np.float32)))
            continue
        narration = str(sc.get("narration") or "").strip() or str(sc.get("on_screen_text") or "Look!")
        speaker = str(sc.get("speaker") or "Narrator")
        provider_tag = _synthesize_scene_voice(
            narration,
            clip_mp3,
            speaker=speaker,
            lang=tts_lang,
            delivery=str(sc.get("delivery") or "").strip(),
            channel_cfg=channel_cfg,
        )
        used_providers.append(provider_tag)
        samples = _trim_silence(_decode_to_mono_f32(clip_mp3))
        raw_clips.append((sc, clip_mp3, samples))

    speech_total = sum(len(s) / SAMPLE_RATE for _, _, s in raw_clips)

    # Slot-aware un-cramped runtime targets: let good scripts breathe cleanly without rushing speech
    runtime_mode = str(ep.get("runtime_mode") or "").strip().lower()
    genre_l = str(ep.get("genre") or "").strip().lower()
    slot_l = str(ep.get("slot") or "").strip().lower()
    is_long_special = runtime_mode in {"long_special", "long_16x9", "long_story"} or bool(ep.get("is_long_episode"))
    is_cringe_tease = (
        not is_long_special
        and (
            runtime_mode == "cringe_tease"
            or any(tok in genre_l for tok in ("cringe", "teas", "roast"))
            or (slot_l == "afternoon_1430" and runtime_mode not in {"daily_short", "comedy_long"})
        )
    )
    is_daily_short = not is_long_special and not is_cringe_tease and (
        runtime_mode == "daily_short"
        or ("daily" in genre_l)
        or (slot_l == "morning_0900" and runtime_mode != "comedy_long")
    )

    track_key = (
        "comedy_long"
        if is_long_special
        else ("cringe_tease" if is_cringe_tease else ("daily_short" if is_daily_short else "comedy_long"))
    )
    try:
        ep_num = int(ep.get("episode_id") or ep.get("id") or 0)
    except (TypeError, ValueError):
        ep_num = 0
    bgm_preset = pick_preset(ep_num, track_key)
    stinger_kind = pick_stinger(ep_num)
    hook_kind = pick_hook(ep_num)
    stinger = _STINGERS.get(stinger_kind, _sfx_vine_boom)()
    stinger_pad_min = (len(stinger) / SAMPLE_RATE) + 0.08

    if is_long_special:
        lead_in = 0.22
        default_pause = 0.34
        end_pad = 0.85
        raw_min = ep.get("min_duration_sec") or story.get("min_duration_sec")
        raw_max = ep.get("max_duration_sec") or story.get("max_duration_sec")
        max_target_dur = float(raw_max) if raw_max is not None else LONG_SPECIAL_MAX_DURATION_SEC
        if raw_min is not None:
            min_target_dur = float(raw_min)
        elif len(scenes) >= 18 or speech_total >= 95.0:
            min_target_dur = LONG_SPECIAL_MIN_DURATION_SEC
        elif len(scenes) >= 12 or speech_total >= 65.0:
            min_target_dur = 120.0
        else:
            min_target_dur = 0.0
        min_pause, max_pause = 0.12, 1.05
    elif is_daily_short:
        lead_in = 0.10
        default_pause = 0.20
        end_pad = 0.40
        min_target_dur = 15.0
        max_target_dur = 22.0
        min_pause, max_pause = 0.06, 0.55
    elif is_cringe_tease:
        lead_in = 0.12
        default_pause = 0.22
        end_pad = 0.42
        min_target_dur = 15.5
        max_target_dur = 22.5
        min_pause, max_pause = 0.07, 0.60
    else:
        lead_in = 0.12
        default_pause = 0.24
        end_pad = 0.44
        min_target_dur = 16.0
        max_target_dur = 24.0
        min_pause, max_pause = 0.08, 0.65

    pads: list[float] = []
    for i, (sc, _, speech_arr) in enumerate(raw_clips):
        is_silent = len(speech_arr) == 0
        _, pause_mult = _resolve_delivery_pacing("+0%", str(sc.get("delivery") or ""))
        if is_silent:
            raw_hold = sc.get("duration_hint") or sc.get("pause_after_sec") or sc.get("visual_hold_sec") or 2.0
            pads.append(max(1.0, min(4.0, float(raw_hold))))
        elif i < len(raw_clips) - 1:
            raw_hold = sc.get("pause_after_sec")
            if raw_hold is None:
                raw_hold = sc.get("visual_hold_sec")
            hold = float(raw_hold) if raw_hold is not None else (default_pause * pause_mult)
            pads.append(max(min_pause, min(max_pause, hold)))
        else:
            pads.append(max(end_pad, stinger_pad_min))

    total_dur = lead_in + speech_total + sum(pads)

    if total_dur > max_target_dur:
        # Step 1: tighten pauses cleanly before adjusting speech speed (preserving stinger tail & silent beats)
        tight_inter = 0.24 if is_long_special else (0.18 if is_daily_short else (0.20 if is_cringe_tease else 0.22))
        tight_end = max(
            0.55 if is_long_special else (0.36 if is_daily_short else (0.40 if is_cringe_tease else 0.44)),
            stinger_pad_min,
        )
        new_pads: list[float] = []
        for i, (_, _, speech_arr) in enumerate(raw_clips):
            if i == len(pads) - 1:
                new_pads.append(tight_end)
            elif len(speech_arr) == 0:
                new_pads.append(max(1.0, min(1.8, pads[i])))
            else:
                new_pads.append(tight_inter)
        pads = new_pads
        total_dur = lead_in + speech_total + sum(pads)

        # Step 2: apply smooth FFmpeg atempo if still above max_target_dur
        if total_dur > max_target_dur and speech_total > 0.0:
            speech_floor = 120.0 if is_long_special else (10.0 if is_daily_short else (11.0 if is_cringe_tease else 12.0))
            target_speech = max(speech_floor, (max_target_dur - 0.10) - lead_in - sum(pads))
            tempo = min(1.30, max(1.01, speech_total / target_speech))
            sped_clips: list[tuple[dict[str, Any], Path, np.ndarray]] = []
            for sc, mp3_p, s_arr in raw_clips:
                if len(s_arr) == 0:
                    sped_clips.append((sc, mp3_p, s_arr))
                    continue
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
            pads[-1] += min(extra, 15.0) if is_long_special else extra
        total_dur = lead_in + speech_total + sum(pads)

    n_samples = max(1, int(np.ceil(total_dur * SAMPLE_RATE)))
    voice_mono = np.zeros(n_samples, dtype=np.float32)
    sfx_buf = np.zeros((n_samples, 2), dtype=np.float32)
    scenes_timing: list[dict[str, Any]] = []

    cursor = lead_in
    for idx, ((sc, _, speech), pad) in enumerate(zip(raw_clips, pads), start=1):
        sid = int(sc.get("id") or idx)
        speech_dur = len(speech) / SAMPLE_RATE
        scene_dur = speech_dur + pad
        if len(speech) > 0:
            norm_speech = _normalize_active_speech_rms(speech, target_rms=0.175, max_peak=0.82)
            idx0 = int(round(cursor * SAMPLE_RATE))
            n_cp = min(len(norm_speech), n_samples - idx0)
            if n_cp > 0 and idx0 >= 0:
                voice_mono[idx0 : idx0 + n_cp] += norm_speech[:n_cp]

        sc_start = round(cursor, 3)
        sc_speech_end = round(cursor + speech_dur, 3)
        sc_end = round(cursor + scene_dur, 3)
        sfx_tag = str(sc.get("sfx") or "ding").strip()
        sfx_low = sfx_tag.lower().replace("-", "_")
        explicit_punch_sfx = any(
            k in sfx_low
            for k in ("sad_trombone", "cricket", "record_scratch", "record_stop", "slam", "gasp", "rimshot", "vine_boom")
        )
        if idx == len(raw_clips) and not explicit_punch_sfx:
            # Punchline: a meme stinger right after the last spoken word replaces the generic scene SFX.
            cue = max(sc_speech_end + 0.05, min(sc_speech_end + 0.05, total_dur - len(stinger) / SAMPLE_RATE - 0.02))
            _add_stereo(sfx_buf, stinger, max(0.0, cue), pan=0.0)
        else:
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
                "music_mood": str(sc.get("music_mood") or "").strip().lower(),
                "text": str(sc.get("narration") or "").strip(),
                "speaker": speaker,
                "voice": voice_name,
            }
        )
        cursor += scene_dur

    # Broadcast voice clarity EQ & gentle compression BEFORE writing voice_only.wav
    if float(np.max(np.abs(voice_mono))) > 1e-5:
        voice_mono = _apply_ffmpeg_filter(
            voice_mono,
            "highpass=f=90,equalizer=f=245:t=q:w=1.2:g=-2.6,equalizer=f=2800:t=q:w=1.1:g=2.6,"
            "equalizer=f=6200:t=q:w=1.0:g=1.6,acompressor=threshold=-18dB:ratio=3.0:attack=8:release=110:makeup=1.5,"
            "alimiter=limit=0.89:attack=3:release=50",
        )
        voice_mono = _normalize_active_speech_rms(voice_mono, target_rms=0.185, max_peak=0.86)

    voice_wav_path = work_path / "voice_only.wav"
    _write_wav(voice_wav_path, voice_mono)

    # Mix act/mood-segmented BGM (with crossfades & hard comedic dropouts) + action-synced SFX
    voice_buf = np.stack([voice_mono, voice_mono], axis=1)
    music_buf, dropout_mask, bgm_segments, dropout_cues = _build_mood_segmented_bgm(
        total_dur,
        scenes,
        scenes_timing,
        ep_num=ep_num,
        track_key=track_key,
        default_preset=bgm_preset,
    )
    duck_gain = _duck_gain_curve(voice_mono) * dropout_mask
    if len(scenes_timing) >= 3:
        pre_p = float(scenes_timing[-2]["speech_end"])
        punch_s = float(scenes_timing[-1]["start"])
        i0 = max(0, int((pre_p - 0.05) * SAMPLE_RATE))
        i1 = min(n_samples, int((punch_s + 0.06) * SAMPLE_RATE))
        if i1 > i0:
            dip = 1.0 - 0.68 * np.hanning(i1 - i0).astype(np.float32)
            duck_gain[i0:i1] *= dip
    for cue_t, mood_name in dropout_cues:
        if "record_stop" in mood_name:
            _add_stereo(sfx_buf, _sfx_record_scratch(), max(0.0, cue_t - 0.02), pan=0.0)
    _add_stereo(sfx_buf, _hook_sound(hook_kind), 0.0, pan=0.0)

    mixed = voice_buf + (music_buf * duck_gain[:, None] * 0.82) + (sfx_buf * 0.42)
    m_peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
    if m_peak > 0.94:
        mixed = np.where(np.abs(mixed) > 0.94, np.sign(mixed) * (0.94 + 0.04 * np.tanh((np.abs(mixed) - 0.94) / 0.08)), mixed)

    mixed_wav_path = work_path / "mixed_audio.wav"
    _write_wav(mixed_wav_path, mixed)

    # Run faster-whisper strictly on voice_wav_path ONLY, then align canonical words
    whisper_raw: list[dict[str, Any]] = []
    if float(np.max(np.abs(voice_mono))) > 1e-5:
        try:
            whisper_raw = _run_faster_whisper_on_voice(
                voice_wav_path,
                work_path / "whisper_words.json",
                language=whisper_lang,
                channel_cfg=channel_cfg,
            )
        except Exception as exc:
            logger.warning(
                "Whisper word alignment failed (%s: %s); falling back to weighted word timing for captions",
                type(exc).__name__,
                exc,
            )
            whisper_raw = []
    if not whisper_raw:
        logger.info("Whisper returned no words for %s; captions use syllable-weighted timing", voice_wav_path.name)

    word_timings = _align_canonical_words(scenes, scenes_timing, whisper_raw)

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
        "tts_provider": tts_provider,
        "bgm_preset": bgm_preset.name,
        "bgm_segments": bgm_segments,
        "stinger": stinger_kind,
        "hook": hook_kind,
    }


def synthesize_v2_dialogue(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path | str,
    *,
    channel_cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Alias for `synthesize_v2_audio` supporting multi-speaker dialogue & `delivery` pacing hints."""
    return synthesize_v2_audio(ep, story, work_dir, channel_cfg=channel_cfg)


__all__ = [
    "LONG_SPECIAL_MAX_DURATION_SEC",
    "LONG_SPECIAL_MIN_DURATION_SEC",
    "SFX_BANK",
    "list_regional_voice_presets",
    "list_sfx_bank",
    "synthesize_v2_audio",
    "synthesize_v2_dialogue",
]
