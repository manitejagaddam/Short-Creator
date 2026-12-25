"""Stateless Whisper word-level alignment helper.

Wraps `faster_whisper` (decoding audio via FFmpeg 16kHz mono float32 PCM) with
`openai-whisper` fallback. Never hardcodes `language` and never reads `os.getenv`.
"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import numpy as np

_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_MODEL_LOCK = threading.Lock()


def _get_faster_whisper_model(model_size: str, device: str, compute_type: str) -> Any:
    """Load a `WhisperModel` once per process (keyed by size/device/compute) instead of once per call."""
    from faster_whisper import WhisperModel

    key = (model_size, device, compute_type)
    with _MODEL_LOCK:
        model = _MODEL_CACHE.get(key)
        if model is not None:
            return model
        try:
            model = WhisperModel(model_size, device=device, compute_type=compute_type)
        except Exception:
            if device != "cpu" or compute_type != "int8":
                key = (model_size, "cpu", "int8")
                model = _MODEL_CACHE.get(key) or WhisperModel(model_size, device="cpu", compute_type="int8")
            else:
                raise
        _MODEL_CACHE[key] = model
        _MODEL_CACHE[(model_size, device, compute_type)] = model
        return model


def format_srt_time(seconds: float) -> str:
    """Format seconds as `HH:MM:SS,mmm` SRT timestamp."""
    ms_total = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def build_srt_chunks(words: list[dict[str, Any]], max_words: int = 4) -> str:
    """Group word timestamps into readable 3-4 word Shorts/Reels SRT chunks."""
    chunks: list[tuple[float, float, str]] = []
    buf: list[dict[str, Any]] = []
    for w in words:
        buf.append(w)
        text = str(w.get("word") or "").strip()
        ends_phrase = text.endswith((".", "!", "?", ","))
        if len(buf) >= max_words or (ends_phrase and len(buf) >= 2):
            chunks.append(
                (
                    float(buf[0]["start"]),
                    float(buf[-1]["end"]),
                    " ".join(str(x.get("word") or "").strip() for x in buf),
                )
            )
            buf = []
    if buf:
        chunks.append(
            (
                float(buf[0]["start"]),
                float(buf[-1]["end"]),
                " ".join(str(x.get("word") or "").strip() for x in buf),
            )
        )

    lines: list[str] = []
    prev_end = 0.0
    for idx, (raw_start, raw_end, txt) in enumerate(chunks, start=1):
        start = max(prev_end, float(raw_start))
        end = max(start + 0.12, float(raw_end))
        prev_end = end
        lines.append(f"{idx}")
        lines.append(f"{format_srt_time(start)} --> {format_srt_time(end)}")
        lines.append(txt)
        lines.append("")
    return "\n".join(lines)


def decode_audio_ffmpeg(audio_path: Path | str) -> np.ndarray | None:
    """Decode audio to 16kHz mono float32 PCM via ffmpeg, bypassing PyAV mismatches."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(audio_path),
                "-f",
                "f32le",
                "-ac",
                "1",
                "-ar",
                "16000",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        if proc.stdout:
            return np.frombuffer(proc.stdout, dtype=np.float32).copy()
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    return None


def _transcribe_faster_whisper(
    audio_path: Path,
    *,
    model_size: str,
    device: str,
    compute_type: str,
    language: str | None,
) -> dict[str, Any]:
    model = _get_faster_whisper_model(model_size, device, compute_type)

    audio_arr = decode_audio_ffmpeg(audio_path)
    audio_input: np.ndarray | str = audio_arr if audio_arr is not None else str(audio_path)

    transcribe_kwargs: dict[str, Any] = {
        "word_timestamps": True,
        "vad_filter": False,
    }
    if language:
        transcribe_kwargs["language"] = language

    segments_iter, info = model.transcribe(audio_input, **transcribe_kwargs)

    segments_out: list[dict[str, Any]] = []
    words_out: list[dict[str, Any]] = []
    for seg in segments_iter:
        seg_words: list[dict[str, Any]] = []
        for w in seg.words or []:
            entry = {
                "word": str(w.word).strip(),
                "start": round(float(w.start), 3),
                "end": round(float(w.end), 3),
                "probability": round(float(getattr(w, "probability", 1.0)), 4),
            }
            seg_words.append(entry)
            words_out.append(entry)
        segments_out.append(
            {
                "id": seg.id,
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": str(seg.text).strip(),
                "words": seg_words,
            }
        )

    detected_lang = getattr(info, "language", None) or language or "en"
    return {
        "backend": "faster-whisper",
        "model_size": model_size,
        "language": detected_lang,
        "duration": round(float(getattr(info, "duration", 0.0)), 3),
        "segments": segments_out,
        "words": words_out,
    }


def _transcribe_openai_whisper(
    audio_path: Path,
    *,
    model_size: str,
    language: str | None,
) -> dict[str, Any]:
    import whisper  # type: ignore

    model = whisper.load_model(model_size)
    kwargs: dict[str, Any] = {"word_timestamps": True}
    if language:
        kwargs["language"] = language
    res = model.transcribe(str(audio_path), **kwargs)

    segments_out: list[dict[str, Any]] = []
    words_out: list[dict[str, Any]] = []
    for seg in res.get("segments", []):
        seg_words: list[dict[str, Any]] = []
        for w in seg.get("words", []):
            entry = {
                "word": str(w["word"]).strip(),
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
                "probability": round(float(w.get("probability", 1.0)), 4),
            }
            seg_words.append(entry)
            words_out.append(entry)
        segments_out.append(
            {
                "id": seg["id"],
                "start": round(float(seg["start"]), 3),
                "end": round(float(seg["end"]), 3),
                "text": str(seg["text"]).strip(),
                "words": seg_words,
            }
        )

    return {
        "backend": "openai-whisper",
        "model_size": model_size,
        "language": res.get("language") or language or "en",
        "duration": segments_out[-1]["end"] if segments_out else 0.0,
        "segments": segments_out,
        "words": words_out,
    }


def transcribe_words(
    audio_path: Path | str,
    *,
    model_size: str = "base",
    device: str = "cpu",
    compute_type: str = "int8",
    language: str | None = None,
    out_json: Path | str | None = None,
    out_srt: Path | str | None = None,
) -> dict[str, Any]:
    """Transcribe word-level timestamps using `faster-whisper` or `openai-whisper` fallback."""
    apath = Path(audio_path)
    if not apath.is_file():
        raise FileNotFoundError(f"Audio file not found: {apath}")

    norm_size = (model_size or "base").strip() or "base"
    norm_device = (device or "cpu").strip() or "cpu"
    norm_compute = (compute_type or "int8").strip() or "int8"
    norm_lang = language.strip() if isinstance(language, str) and language.strip() else None

    try:
        result = _transcribe_faster_whisper(
            apath,
            model_size=norm_size,
            device=norm_device,
            compute_type=norm_compute,
            language=norm_lang,
        )
    except (ImportError, RuntimeError, OSError):
        result = _transcribe_openai_whisper(
            apath,
            model_size=norm_size,
            language=norm_lang,
        )

    if out_json is not None:
        jpath = Path(out_json)
        jpath.parent.mkdir(parents=True, exist_ok=True)
        jpath.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    if out_srt is not None:
        spath = Path(out_srt)
        spath.parent.mkdir(parents=True, exist_ok=True)
        spath.write_text(build_srt_chunks(result["words"]), encoding="utf-8")

    return result


__all__ = [
    "build_srt_chunks",
    "decode_audio_ffmpeg",
    "format_srt_time",
    "transcribe_words",
]
