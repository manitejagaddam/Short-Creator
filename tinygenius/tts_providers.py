"""Modular TTS provider adapters for warm, cheerful kids storyteller voiceovers.

Supported providers (auto mode tries Gemini 3.8 Flash TTS first when GEMINI_API_KEY is set, with $0 Edge-TTS fallback):
  1. Gemini TTS   (GEMINI_API_KEY; $0 Free Tier gemini-3.8-flash-tts / gemini-3.8-flash-lite-tts)
  2. Edge-TTS     ($0, exact WordBoundary timings, per-scene prosody fallback)
  3. ElevenLabs   (ELEVENLABS_API_KEY; paid)
  4. OpenAI TTS   (OPENAI_API_KEY; paid; supports gpt-4o-mini-tts & tts-1-hd)
  5. Kokoro local (optional local `kokoro` package; $0 open-source)
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from core.shared import ai_quota
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any


_LOG = logging.getLogger("tinygenius.tts")

DEFAULT_STORYTELLER_STYLE = (
    "Speak like a captivating, expressive children's storyteller—warm, clear, lively, "
    "with genuine curiosity, playful wonder, and natural pauses before big reveals."
)

# Opt-in $0 regional Indian Edge-TTS voice presets (default English behavior preserved).
REGIONAL_INDIAN_EDGE_VOICES: dict[str, dict[str, str]] = {
    "en-IN": {
        "language": "English (India)",
        "primary": "en-IN-NeerjaNeural",
        "secondary": "en-GB-SoniaNeural",
        "alternate": "en-US-ChristopherNeural",
        "whisper_lang": "en",
        "rate": "+0%",
        "pitch": "+0Hz",
    },
    "hi-IN": {
        "language": "Hindi (India)",
        "primary": "hi-IN-SwaraNeural",
        "alternate": "hi-IN-MadhurNeural",
        "whisper_lang": "hi",
        "rate": "+0%",
        "pitch": "+0Hz",
    },
    "te-IN": {
        "language": "Telugu (India)",
        "primary": "te-IN-ShrutiNeural",
        "alternate": "te-IN-MohanNeural",
        "whisper_lang": "te",
        "rate": "+0%",
        "pitch": "+0Hz",
    },
    "ta-IN": {
        "language": "Tamil (India)",
        "primary": "ta-IN-PallaviNeural",
        "alternate": "ta-IN-ValluvarNeural",
        "whisper_lang": "ta",
        "rate": "+0%",
        "pitch": "+0Hz",
    },
}

# Filtered Telugu voice options across Gemini 3.8 TTS ($0 Free Tier, user-selected 4 voices)
# and Edge-TTS ($0 Free Tier, neural voices + prosody personas).
TELUGU_EDGE_PERSONAS: dict[str, dict[str, str]] = {
    "shruti_story": {"voice": "te-IN-ShrutiNeural", "rate": "+0%", "pitch": "+0Hz", "gender": "female", "label": "Shruti (Warm Storyteller)"},
    "shruti_playful": {"voice": "te-IN-ShrutiNeural", "rate": "+3%", "pitch": "+6Hz", "gender": "female", "label": "Shruti Playful (Lively Kids Host)"},
    "shruti_ammamma": {"voice": "te-IN-ShrutiNeural", "rate": "-4%", "pitch": "-4Hz", "gender": "female", "label": "Shruti Calm (Ammamma Storytime)"},
    "mohan_story": {"voice": "te-IN-MohanNeural", "rate": "+0%", "pitch": "+0Hz", "gender": "male", "label": "Mohan (Clear Narrator)"},
    "mohan_energetic": {"voice": "te-IN-MohanNeural", "rate": "+4%", "pitch": "+5Hz", "gender": "male", "label": "Mohan Energetic (Upbeat Anna)"},
    "mohan_calm": {"voice": "te-IN-MohanNeural", "rate": "-4%", "pitch": "-4Hz", "gender": "male", "label": "Mohan Calm (Gentle Guru)"},
}

GEMINI_TELUGU_VOICE_CATALOG: dict[str, dict[str, str]] = {
    # Filtered Telugu Gemini TTS voice set (only user-approved voices)
    "Callirrhoe": {"gender": "female", "role": "primary", "label": "Callirrhoe Studio (Companion & Peer, medium F)"},
    "Leda": {"gender": "female", "role": "secondary", "label": "Leda Studio (Video Voiceover & Host, high F)"},
    "te-in-concierge-2": {"gender": "male", "role": "male", "label": "Concierge 2 (Executive Assistant, low M, te-IN)"},
    "Fenrir": {"gender": "male", "role": "male", "label": "Fenrir Studio (Video Voiceover & Host, low M)"},
}

GEMINI_TELUGU_ROLE_POOL: dict[str, tuple[str, ...]] = {
    "primary": ("Callirrhoe", "Leda"),
    "secondary": ("Leda", "Callirrhoe"),
    "male": ("te-in-concierge-2", "Fenrir"),
}

_EDGE_LANG_ALIASES: dict[str, str] = {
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


def normalize_edge_lang(lang: str | None) -> str:
    """Normalize short language code/name to canonical BCP-47 regional Indian locale."""
    raw = (lang or "").strip().lower().replace("_", "-")
    if not raw:
        return "en-IN"
    return _EDGE_LANG_ALIASES.get(raw, "en-IN")


def resolve_edge_tts_voice(
    lang: str | None = None,
    voice: str | None = None,
    gender: str = "primary",
) -> tuple[str, str, str]:
    """Return `(voice_name, rate, pitch)` for Edge-TTS voices.

    Defaults to `en-IN-NeerjaNeural` (primary female), `en-GB-SoniaNeural`
    (secondary female), and `en-US-ChristopherNeural` (male/alternate),
    unless `lang`/`EDGE_TTS_LANG` or an explicit `voice`/`EDGE_TTS_VOICE` is set.
    """
    explicit_voice = (voice or "").strip()
    env_lang = os.getenv("EDGE_TTS_LANG", "").strip()
    env_voice = os.getenv("EDGE_TTS_VOICE", "").strip()
    rate_override = os.getenv("EDGE_TTS_RATE", "").strip()
    pitch_override = os.getenv("EDGE_TTS_PITCH", "").strip()

    effective_lang = normalize_edge_lang(lang or env_lang)
    preset = REGIONAL_INDIAN_EDGE_VOICES[effective_lang]
    role = (gender or "primary").strip().lower()
    persona = TELUGU_EDGE_PERSONAS.get(explicit_voice.lower()) or TELUGU_EDGE_PERSONAS.get(env_voice.lower())

    if persona:
        chosen_voice = persona["voice"]
        rate = rate_override or persona["rate"]
        pitch = pitch_override or persona["pitch"]
        return chosen_voice, rate, pitch

    if explicit_voice:
        chosen_voice = explicit_voice
    elif role in {"alternate", "male", "christopher"}:
        chosen_voice = preset["alternate"]
    elif role in {"secondary", "female_alt", "sonia"}:
        chosen_voice = preset.get("secondary", preset["primary"])
    elif (lang or env_lang) and effective_lang != "en-IN":
        chosen_voice = preset["primary"]
    elif env_voice and role in {"", "primary", "female", "neerja"}:
        chosen_voice = env_voice
    else:
        chosen_voice = preset["primary"]

    rate = rate_override or preset["rate"]
    pitch = pitch_override or preset["pitch"]
    return chosen_voice, rate, pitch


def list_edge_tts_presets() -> dict[str, dict[str, str]]:
    """Return available regional Indian Edge-TTS voice presets."""
    return {k: dict(v) for k, v in REGIONAL_INDIAN_EDGE_VOICES.items()}


def list_telugu_voice_options() -> dict[str, Any]:
    """Return all curated Telugu voice options across Gemini 3.8 TTS and Edge-TTS."""
    return {
        "gemini": {k: dict(v) for k, v in GEMINI_TELUGU_VOICE_CATALOG.items()},
        "edge_tts": {k: dict(v) for k, v in TELUGU_EDGE_PERSONAS.items()},
    }


def is_edge_tts_voice_name(voice: str | None) -> bool:
    """Return True when `voice` is an Edge-TTS Neural voice or Edge persona alias."""
    raw = (voice or "").strip()
    if not raw:
        return False
    return raw.lower().endswith("neural") or raw.lower() in TELUGU_EDGE_PERSONAS


def is_gemini_voice_name(voice: str | None) -> bool:
    """Return True when `voice` looks like a Gemini prebuilt/library/designed voice."""
    raw = (voice or "").strip()
    if not raw or is_edge_tts_voice_name(raw):
        return False
    if raw in GEMINI_TELUGU_VOICE_CATALOG:
        return True
    low = raw.lower()
    return low.startswith(("te-in-", "hi-in-", "ta-in-", "en-in-", "voice_", "voicekey_")) or raw[0].isupper()


@dataclass(frozen=True)
class TTSResult:
    provider: str
    voice: str
    output_path: Path


class TTSProvider(ABC):
    name: str = "base"
    is_free_tier: bool = False

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if required credentials/dependencies are available."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        output_path: Path,
        style_prompt: str = DEFAULT_STORYTELLER_STYLE,
    ) -> TTSResult:
        """Synthesize `text` to `output_path` (MP3 or WAV)."""


class TTSHTTPError(RuntimeError):
    """HTTP failure from a TTS API carrying the status code and optional Retry-After seconds."""

    def __init__(self, message: str, status: int, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _http_post_json(url: str, payload: dict, headers: dict[str, str], timeout: int = 60) -> tuple[bytes, str]:
    ticket = None
    if url.startswith("https://generativelanguage.googleapis.com/"):
        ticket = ai_quota.gemini_ticket(url, payload)
        if not ticket:
            raise RuntimeError("Gemini TTS deferred by AI quota")
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if ticket:
                ai_quota.settle(ticket, json.loads(raw))
            return raw, resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        if ticket:
            ai_quota.settle(ticket, {}, exc.code)
        err_body = exc.read().decode("utf-8", errors="replace")
        retry_after: float | None = None
        try:
            retry_after = float(exc.headers.get("Retry-After")) if exc.headers.get("Retry-After") else None
        except (TypeError, ValueError):
            retry_after = None
        raise TTSHTTPError(f"HTTP {exc.code} from {url}: {err_body[:400]}", exc.code, retry_after) from exc


def _retry_http(fn, *, attempts: int = 4, base_delay: float = 2.0, retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504)):
    """Run `fn()` retrying transient HTTP failures with exponential backoff (honours Retry-After, capped 30s)."""
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except TTSHTTPError as exc:
            last = exc
            if exc.status not in retry_statuses or attempt == attempts - 1:
                raise
            delay = min(30.0, exc.retry_after if exc.retry_after else base_delay * (2**attempt))
            _LOG.warning("TTS HTTP %s; retrying in %.1fs (attempt %d/%d)", exc.status, delay, attempt + 1, attempts)
            time.sleep(delay)
    assert last is not None
    raise last


def _convert_audio(src_audio: Path, dst_audio: Path) -> Path:
    if src_audio == dst_audio:
        return dst_audio
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src_audio)]
    if dst_audio.suffix.lower() == ".mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", "192k"]
    cmd.append(str(dst_audio))
    subprocess.run(cmd, check=True)
    return dst_audio


def _write_audio_bytes(raw_bytes: bytes, mime_type: str, output_path: Path) -> None:
    mime = (mime_type or "").lower()
    if "mp3" in mime or "mpeg" in mime:
        tmp = output_path.with_suffix(".mp3")
        tmp.write_bytes(raw_bytes)
    elif "wav" in mime:
        tmp = output_path.with_suffix(".wav")
        tmp.write_bytes(raw_bytes)
    else:
        # Raw linear16 PCM fallback (Gemini default 24 kHz mono 16-bit)
        tmp = output_path.with_suffix(".wav")
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(raw_bytes)

    if tmp != output_path:
        _convert_audio(tmp, output_path)
        tmp.unlink(missing_ok=True)


class ElevenLabsTTSProvider(TTSProvider):
    name = "elevenlabs"
    is_free_tier = False

    def __init__(self) -> None:
        self.api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        self.voice_id = os.getenv("ELEVENLABS_VOICE_ID", "EXAVITQu4vr4xnSDxMaL").strip()
        self.model_id = os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2").strip()

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def synthesize(self, text: str, output_path: Path, style_prompt: str = DEFAULT_STORYTELLER_STYLE) -> TTSResult:
        if not self.is_configured():
            raise RuntimeError("ELEVENLABS_API_KEY is not set.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}"
        payload = {
            "text": text,
            "model_id": self.model_id,
            "voice_settings": {
                "stability": 0.45,
                "similarity_boost": 0.80,
                "style": 0.55,
                "use_speaker_boost": True,
            },
        }
        audio_bytes, _ = _http_post_json(
            url,
            payload,
            headers={"xi-api-key": self.api_key, "Accept": "audio/mpeg"},
        )
        _write_audio_bytes(audio_bytes, "audio/mpeg", output_path)
        return TTSResult(provider=self.name, voice=self.voice_id, output_path=output_path)


class OpenAITTSProvider(TTSProvider):
    name = "openai"
    is_free_tier = False

    def __init__(self) -> None:
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.model = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts").strip()
        self.voice = os.getenv("OPENAI_TTS_VOICE", "coral").strip()

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def synthesize(self, text: str, output_path: Path, style_prompt: str = DEFAULT_STORYTELLER_STYLE) -> TTSResult:
        if not self.is_configured():
            raise RuntimeError("OPENAI_API_KEY is not set.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fmt = "wav" if output_path.suffix.lower() == ".wav" else "mp3"
        payload: dict[str, Any] = {
            "model": self.model,
            "voice": self.voice,
            "input": text,
            "response_format": fmt,
        }
        if self.model == "gpt-4o-mini-tts" and style_prompt:
            payload["instructions"] = style_prompt

        audio_bytes, _ = _http_post_json(
            "https://api.openai.com/v1/audio/speech",
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        mime_type = "audio/wav" if fmt == "wav" else "audio/mpeg"
        _write_audio_bytes(audio_bytes, mime_type, output_path)
        return TTSResult(provider=self.name, voice=f"{self.model}:{self.voice}", output_path=output_path)


class GeminiTTSProvider(TTSProvider):
    name = "gemini"
    is_free_tier = True

    def __init__(self) -> None:
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.model = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip()
        self.voice = os.getenv("GEMINI_TTS_VOICE", "Callirrhoe").strip()
        self.fallback_model = "gemini-3.8-flash-lite-tts"

    def is_configured(self) -> bool:
        return bool(self.api_key)

    @staticmethod
    def _extract_interactions_audio(data: dict[str, Any]) -> tuple[bytes, str]:
        # Check direct output_audio.data
        output_audio = data.get("output_audio")
        if isinstance(output_audio, dict) and output_audio.get("data"):
            return base64.b64decode(output_audio["data"]), output_audio.get("mime_type", "audio/pcm")

        # Check steps[].content[].data
        for step in data.get("steps", []):
            for item in step.get("content", []):
                if not isinstance(item, dict):
                    continue
                if item.get("data"):
                    return base64.b64decode(item["data"]), item.get("mime_type", "audio/pcm")
                inline = item.get("inlineData") or item.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    return base64.b64decode(inline["data"]), inline.get("mimeType", inline.get("mime_type", "audio/pcm"))

        # Check outputs[] fallback if returned
        for out in data.get("outputs", []):
            if isinstance(out, dict) and out.get("data"):
                return base64.b64decode(out["data"]), out.get("mime_type", "audio/pcm")

        raise RuntimeError(f"No audio payload found in Gemini interactions response: {list(data.keys())}")

    def _call_interactions(self, content_items: list[dict[str, Any]], model_name: str, voice_name: str) -> tuple[bytes, str]:
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"
        payload: dict[str, Any] = {
            "model": model_name,
            "input": [{"type": "user_input", "content": content_items}],
            "response_format": {"type": "audio"},
            "generation_config": {
                "speech_config": [{"voice": voice_name}],
            },
        }
        raw_json, _ = _retry_http(
            lambda: _http_post_json(url, payload, headers={"x-goog-api-key": self.api_key}),
            attempts=2,
            base_delay=2.0,
        )
        data = json.loads(raw_json.decode("utf-8"))
        return self._extract_interactions_audio(data)

    def _synthesize_interactions(self, text: str, style_prompt: str, voice_name: str | None = None) -> tuple[bytes, str]:
        content_item: dict[str, Any] = {"type": "text", "text": text}
        if style_prompt:
            content_item["annotations"] = [{"type": "speech_metadata", "style": style_prompt}]
        return self._call_interactions_with_fallback([content_item], voice_name or self.voice)

    def _call_interactions_with_fallback(self, content_items: list[dict[str, Any]], voice_name: str) -> tuple[bytes, str]:
        try:
            return self._call_interactions(content_items, self.model, voice_name)
        except Exception as exc:
            if self.fallback_model and self.model != self.fallback_model:
                _LOG.warning("Gemini TTS model '%s' failed (%s); trying '%s'.", self.model, exc, self.fallback_model)
                return self._call_interactions(content_items, self.fallback_model, voice_name)
            raise

    def _synthesize_generate_content_25(self, text: str, style_prompt: str, voice_name: str | None = None) -> tuple[bytes, str]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        prompt_text = f"{style_prompt}\n\nRead aloud clearly for kids:\n{text}" if style_prompt else text
        payload = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": (voice_name or self.voice).strip() or self.voice},
                    }
                },
            },
        }
        raw_json, _ = _retry_http(
            lambda: _http_post_json(url, payload, headers={"x-goog-api-key": self.api_key}),
            attempts=2,
            base_delay=2.0,
        )
        data = json.loads(raw_json.decode("utf-8"))
        part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        return base64.b64decode(part["data"]), part.get("mimeType", "audio/pcm")

    def synthesize_turns(
        self,
        turns: list[dict[str, Any]],
        output_path: Path,
        *,
        default_style: str = DEFAULT_STORYTELLER_STYLE,
        voice: str | None = None,
    ) -> TTSResult:
        """Synthesize multi-beat single-speaker narration in one Gemini 3.8 TTS request with per-beat acting style."""
        if not self.is_configured():
            raise RuntimeError("GEMINI_API_KEY is not set.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        active_voice = (voice or self.voice).strip() or self.voice

        if "2.5" in self.model:
            cleaned_parts: list[str] = []
            for t in turns:
                txt = str(t.get("text") or "").strip()
                txt = re.sub(r"<\s*short\s+pause\s*>", " ", txt, flags=re.IGNORECASE)
                txt = " ".join(txt.split())
                if txt:
                    cleaned_parts.append(txt)
            joined = " ".join(cleaned_parts)
            if not joined:
                raise ValueError("synthesize_turns requires at least one non-empty text turn.")
            audio_bytes, mime_type = self._synthesize_generate_content_25(joined, default_style, active_voice)
        else:
            content_items: list[dict[str, Any]] = []
            for item in turns:
                txt = str(item.get("text") or "").strip()
                if not txt:
                    continue
                style = str(item.get("style") or default_style).strip()
                c_item: dict[str, Any] = {"type": "text", "text": txt}
                if style:
                    c_item["annotations"] = [{"type": "speech_metadata", "style": style}]
                content_items.append(c_item)
            if not content_items:
                raise ValueError("synthesize_turns requires at least one non-empty text turn.")
            audio_bytes, mime_type = self._call_interactions_with_fallback(content_items, active_voice)

        _write_audio_bytes(audio_bytes, mime_type, output_path)
        return TTSResult(provider=self.name, voice=f"{self.model}:{active_voice}", output_path=output_path)

    def synthesize(self, text: str, output_path: Path, style_prompt: str = DEFAULT_STORYTELLER_STYLE) -> TTSResult:
        if not self.is_configured():
            raise RuntimeError("GEMINI_API_KEY is not set.")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if "2.5" in self.model:
            audio_bytes, mime_type = self._synthesize_generate_content_25(text, style_prompt)
        else:
            audio_bytes, mime_type = self._synthesize_interactions(text, style_prompt)

        _write_audio_bytes(audio_bytes, mime_type, output_path)
        return TTSResult(provider=self.name, voice=f"{self.model}:{self.voice}", output_path=output_path)


_KOKORO_PIPELINE: Any = None
_KOKORO_LOCK = threading.Lock()


def _get_kokoro_pipeline() -> Any:
    """Build the (heavy) Kokoro `KPipeline` once per process."""
    global _KOKORO_PIPELINE
    with _KOKORO_LOCK:
        if _KOKORO_PIPELINE is None:
            from kokoro import KPipeline  # type: ignore

            _KOKORO_PIPELINE = KPipeline(lang_code="a")
        return _KOKORO_PIPELINE


class KokoroTTSProvider(TTSProvider):
    name = "kokoro"
    is_free_tier = True

    def __init__(self) -> None:
        self.voice = os.getenv("KOKORO_VOICE", "af_heart").strip()

    def is_configured(self) -> bool:
        try:
            __import__("kokoro")
            return True
        except ImportError:
            return False

    def synthesize(self, text: str, output_path: Path, style_prompt: str = DEFAULT_STORYTELLER_STYLE) -> TTSResult:
        if not self.is_configured():
            raise RuntimeError("Local `kokoro` package is not installed.")
        import numpy as np

        output_path.parent.mkdir(parents=True, exist_ok=True)
        pipeline = _get_kokoro_pipeline()
        chunks = [audio for _, _, audio in pipeline(text, voice=self.voice, speed=1.0)]
        pcm = (np.clip(np.concatenate(chunks), -1.0, 1.0) * 32767.0).astype(np.int16)
        _write_audio_bytes(pcm.tobytes(), "audio/pcm", output_path)
        return TTSResult(provider=self.name, voice=self.voice, output_path=output_path)


class EdgeTTSProvider(TTSProvider):
    name = "edge_tts"
    is_free_tier = True

    def __init__(
        self,
        voice: str | None = None,
        lang: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
        gender: str = "primary",
    ) -> None:
        resolved_voice, resolved_rate, resolved_pitch = resolve_edge_tts_voice(
            lang=lang, voice=voice, gender=gender
        )
        self.lang = normalize_edge_lang(lang or os.getenv("EDGE_TTS_LANG", ""))
        self.voice = resolved_voice
        self.rate = (rate or resolved_rate).strip()
        self.pitch = (pitch or resolved_pitch).strip()
        # Exact `[{"word", "start", "end"}]` timings (seconds, relative to the raw MP3) from the last synthesize().
        self.last_word_boundaries: list[dict[str, Any]] = []

    def is_configured(self) -> bool:
        try:
            __import__("edge_tts")
            return True
        except ImportError:
            return False

    @staticmethod
    async def _stream_to_file(
        text: str, mp3_target: Path, voice: str, rate: str, pitch: str
    ) -> list[dict[str, Any]]:
        import edge_tts

        try:
            comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
        except TypeError:  # edge-tts < 7 emits word boundaries by default and has no `boundary` kwarg
            comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        words: list[dict[str, Any]] = []
        got_audio = False
        with open(mp3_target, "wb") as fh:
            async for chunk in comm.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    got_audio = True
                    fh.write(chunk["data"])
                elif ctype == "WordBoundary":
                    start = float(chunk.get("offset", 0)) / 1e7
                    dur = float(chunk.get("duration", 0)) / 1e7
                    words.append({"word": str(chunk.get("text") or "").strip(), "start": round(start, 3), "end": round(start + dur, 3)})
        if not got_audio:
            raise RuntimeError("edge-tts returned no audio (NoAudioReceived)")
        return words

    def _synthesize_with_backoff(
        self, text: str, mp3_target: Path, voice: str, rate: str, pitch: str, attempts: int = 4
    ) -> list[dict[str, Any]]:
        """Exponential backoff (1s, 2s, 4s) for NoAudioReceived / 403 / transient websocket errors."""
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                return asyncio.run(self._stream_to_file(text, mp3_target, voice, rate, pitch))
            except Exception as exc:  # noqa: BLE001 - edge-tts raises many transport-specific types
                last = exc
                if attempt == attempts - 1:
                    break
                delay = 1.0 * (2**attempt)
                _LOG.warning("edge-tts failed (%s); retry %d/%d in %.0fs", exc.__class__.__name__, attempt + 1, attempts - 1, delay)
                time.sleep(delay)
        assert last is not None
        raise last

    def synthesize(
        self,
        text: str,
        output_path: Path,
        style_prompt: str = DEFAULT_STORYTELLER_STYLE,
        lang: str | None = None,
        voice: str | None = None,
        gender: str | None = None,
        rate: str | None = None,
    ) -> TTSResult:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        mp3_target = output_path.with_suffix(".mp3")

        if lang or voice or gender:
            active_voice, active_rate, active_pitch = resolve_edge_tts_voice(
                lang=lang, voice=voice, gender=gender or "primary"
            )
        else:
            active_voice, active_rate, active_pitch = self.voice, self.rate, self.pitch
        if rate:
            active_rate = rate.strip()

        try:
            words = self._synthesize_with_backoff(text, mp3_target, active_voice, active_rate, active_pitch)
        except Exception:
            if (active_rate, active_pitch) != ("+0%", "+0Hz"):
                words = self._synthesize_with_backoff(text, mp3_target, active_voice, "+0%", "+0Hz", attempts=2)
            else:
                raise
        self.last_word_boundaries = words
        if output_path.suffix.lower() != ".mp3":
            _convert_audio(mp3_target, output_path)
            mp3_target.unlink(missing_ok=True)

        return TTSResult(provider=self.name, voice=active_voice, output_path=output_path)


PROVIDER_REGISTRY: dict[str, type[TTSProvider]] = {
    "gemini": GeminiTTSProvider,
    "elevenlabs": ElevenLabsTTSProvider,
    "openai": OpenAITTSProvider,
    "kokoro": KokoroTTSProvider,
    "edge_tts": EdgeTTSProvider,
}

# Gemini 3.8 Flash TTS is tried first when GEMINI_API_KEY is set for expressive storytelling,
# falling back cleanly to Edge-TTS (free, exact WordBoundary timings) when unavailable.
AUTO_ORDER_ALL = ("gemini", "edge_tts", "elevenlabs", "openai", "kokoro")
AUTO_ORDER_FREE = ("gemini", "edge_tts", "kokoro")


def is_free_tier_only() -> bool:
    return os.getenv("FREE_TIER_ONLY", "true").strip().lower() in {"1", "true", "yes"}


def list_provider_status() -> dict[str, bool]:
    return {name: cls().is_configured() for name, cls in PROVIDER_REGISTRY.items()}


def get_tts_provider(
    preferred: str | None = None,
    lang: str | None = None,
    voice: str | None = None,
    gender: str = "primary",
    *, gemini_api_key: str | None = None,
) -> TTSProvider:
    choice = (preferred or os.getenv("TTS_PROVIDER", "auto")).strip().lower()
    free_only = is_free_tier_only()

    def _build_provider(name: str) -> TTSProvider:
        if name == "edge_tts":
            return EdgeTTSProvider(voice=voice, lang=lang, gender=gender)
        provider = PROVIDER_REGISTRY[name]()
        if name == "gemini" and gemini_api_key is not None:
            provider.api_key = gemini_api_key
        return provider

    if choice and choice != "auto":
        if choice not in PROVIDER_REGISTRY:
            raise ValueError(f"Unknown TTS_PROVIDER={choice!r}. Valid: {list(PROVIDER_REGISTRY)}")
        provider = _build_provider(choice)
        if free_only and not provider.is_free_tier:
            raise RuntimeError(f"TTS_PROVIDER={choice!r} is paid-only while FREE_TIER_ONLY=true.")
        if not provider.is_configured():
            raise RuntimeError(f"TTS_PROVIDER={choice!r} requested, but it is not configured.")
        return provider

    # Respect explicit Gemini voice names in `auto` mode.
    if choice in {"", "auto"} and is_gemini_voice_name(voice):
        gem = _build_provider("gemini")
        if gem.is_configured():
            return gem

    # For Hindi/Tamil, keep Edge-TTS preference unless a Gemini voice is explicitly requested;
    # for Telugu (`te-IN`), Gemini 3.8 TTS supports 31+ native voices with automatic Edge-TTS fallback.
    target_lang = normalize_edge_lang(lang or os.getenv("EDGE_TTS_LANG", ""))
    if (lang or os.getenv("EDGE_TTS_LANG", "").strip()) and target_lang not in {"en-IN", "te-IN"}:
        edge = _build_provider("edge_tts")
        if edge.is_configured():
            return edge

    order = AUTO_ORDER_FREE if free_only else AUTO_ORDER_ALL
    for name in order:
        provider = _build_provider(name)
        if provider.is_configured():
            return provider
    raise RuntimeError("No TTS provider available.")


if __name__ == "__main__":
    status = list_provider_status()
    selected = get_tts_provider()
    gem = GeminiTTSProvider()
    print("FREE_TIER_ONLY:", is_free_tier_only())
    print("Gemini defaults:", {"model": gem.model, "voice": gem.voice})
    print("TTS provider availability:", json.dumps(status, indent=2))
    print(f"Auto-selected provider: {selected.name}")
