"""Transcribe audio with faster-whisper (or openai-whisper fallback) for word-level subtitle sync.

Delegates core decoding, transcription, and SRT chunking to `shared.whisper_align`
while preserving existing `demo_short.whisper_sync` defaults and CLI behavior.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import numpy as np

from core.shared.whisper_align import (
    build_srt_chunks,
    decode_audio_ffmpeg,
    format_srt_time,
    transcribe_words,
)

BASE_DIR = Path(__file__).resolve().parent
AUDIO_DIR = BASE_DIR / "assets" / "audio"
DEFAULT_AUDIO = AUDIO_DIR / "full_audio.wav"
DEFAULT_JSON = AUDIO_DIR / "whisper_words.json"
DEFAULT_SRT = AUDIO_DIR / "whisper_words.srt"


def _format_srt_time(seconds: float) -> str:
    return format_srt_time(seconds)


def _build_srt_chunks(words: list[dict[str, Any]], max_words: int = 4) -> str:
    """Group word timestamps into readable 3-4 word Shorts/Reels subtitle chunks."""
    return build_srt_chunks(words, max_words=max_words)


def _decode_audio_ffmpeg(audio_path: Path) -> np.ndarray | None:
    """Decode audio to 16kHz mono float32 PCM via ffmpeg, bypassing PyAV metadata_errors mismatches."""
    return decode_audio_ffmpeg(audio_path)


def _resolve_tg_language(language: str | None = None) -> str:
    if isinstance(language, str) and language.strip():
        return language.strip()
    explicit = os.getenv("WHISPER_LANGUAGE", "").strip()
    if explicit:
        return explicit
    edge_lang = os.getenv("EDGE_TTS_LANG", "").strip()
    if edge_lang:
        try:
            from tinygenius.tts_providers import REGIONAL_INDIAN_EDGE_VOICES, normalize_edge_lang

            preset = REGIONAL_INDIAN_EDGE_VOICES.get(normalize_edge_lang(edge_lang), {})
            if preset.get("whisper_lang"):
                return str(preset["whisper_lang"])
        except Exception:
            pass
    return "en"


def transcribe_word_timestamps(
    audio_path: Path = DEFAULT_AUDIO,
    out_json: Path = DEFAULT_JSON,
    out_srt: Path = DEFAULT_SRT,
    model_size: str | None = None,
    *,
    language: str | None = None,
    device: str | None = None,
    compute_type: str | None = None,
) -> dict[str, Any]:
    """Transcribe word-level timestamps using `shared.whisper_align.transcribe_words`."""
    apath = Path(audio_path)
    if not apath.exists():
        raise FileNotFoundError(f"Audio file not found: {apath}")

    size = (model_size or os.getenv("WHISPER_MODEL_SIZE", "base")).strip() or "base"
    dev = (device or os.getenv("WHISPER_DEVICE", "cpu")).strip() or "cpu"
    comp = (compute_type or os.getenv("WHISPER_COMPUTE_TYPE", "int8")).strip() or "int8"
    lang = _resolve_tg_language(language)

    return transcribe_words(
        apath,
        model_size=size,
        device=dev,
        compute_type=comp,
        language=lang,
        out_json=out_json,
        out_srt=out_srt,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate word-level subtitle timestamps using Whisper.")
    parser.add_argument("--audio", type=Path, default=DEFAULT_AUDIO, help="Input WAV/MP3 audio path")
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON, help="Output JSON path")
    parser.add_argument("--out-srt", type=Path, default=DEFAULT_SRT, help="Output SRT path")
    parser.add_argument("--model", type=str, default=None, help="Whisper model size (tiny/base/small)")
    parser.add_argument("--language", type=str, default=None, help="Explicit Whisper language code (default: auto from EDGE_TTS_LANG / en)")
    args = parser.parse_args()

    res = transcribe_word_timestamps(
        args.audio,
        args.out_json,
        args.out_srt,
        args.model,
        language=args.language,
    )
    print(
        f"Transcribed {len(res['words'])} words across {len(res['segments'])} segments "
        f"({res['duration']}s) using {res['backend']} ({res['model_size']})."
    )
    print(f"Wrote {args.out_json} and {args.out_srt}")


if __name__ == "__main__":
    main()
