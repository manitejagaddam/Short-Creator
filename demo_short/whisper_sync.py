"""Transcribe audio with faster-whisper (or openai-whisper fallback) for word-level subtitle sync.

Default input:  demo_short/assets/audio/full_audio.wav
Default output: demo_short/assets/audio/whisper_words.json
                demo_short/assets/audio/whisper_words.srt
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

BASE_DIR = Path(__file__).resolve().parent
AUDIO_DIR = BASE_DIR / "assets" / "audio"
DEFAULT_AUDIO = AUDIO_DIR / "full_audio.wav"
DEFAULT_JSON = AUDIO_DIR / "whisper_words.json"
DEFAULT_SRT = AUDIO_DIR / "whisper_words.srt"


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _build_srt_chunks(words: list[dict[str, Any]], max_words: int = 4) -> str:
    """Group word timestamps into readable 3-4 word Shorts/Reels subtitle chunks."""
    chunks: list[tuple[float, float, str]] = []
    buf: list[dict[str, Any]] = []
    for w in words:
        buf.append(w)
        text = w["word"].strip()
        ends_phrase = text.endswith((".", "!", "?", ","))
        if len(buf) >= max_words or (ends_phrase and len(buf) >= 2):
            chunks.append((buf[0]["start"], buf[-1]["end"], " ".join(x["word"].strip() for x in buf)))
            buf = []
    if buf:
        chunks.append((buf[0]["start"], buf[-1]["end"], " ".join(x["word"].strip() for x in buf)))

    lines: list[str] = []
    for idx, (start, end, txt) in enumerate(chunks, start=1):
        lines.append(f"{idx}")
        lines.append(f"{_format_srt_time(start)} --> {_format_srt_time(max(start + 0.12, end))}")
        lines.append(txt)
        lines.append("")
    return "\n".join(lines)


def _decode_audio_ffmpeg(audio_path: Path) -> np.ndarray | None:
    """Decode audio to 16kHz mono float32 PCM via ffmpeg, bypassing PyAV metadata_errors mismatches."""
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


def _transcribe_faster_whisper(audio_path: Path, model_size: str, device: str, compute_type: str) -> dict[str, Any]:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    audio_input: np.ndarray | str = _decode_audio_ffmpeg(audio_path)
    if audio_input is None:
        audio_input = str(audio_path)

    segments_iter, info = model.transcribe(
        audio_input,
        language="en",
        word_timestamps=True,
        vad_filter=False,
    )

    segments_out: list[dict[str, Any]] = []
    words_out: list[dict[str, Any]] = []
    for seg in segments_iter:
        seg_words: list[dict[str, Any]] = []
        for w in seg.words or []:
            entry = {
                "word": w.word.strip(),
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
                "text": seg.text.strip(),
                "words": seg_words,
            }
        )

    return {
        "backend": "faster-whisper",
        "model_size": model_size,
        "language": getattr(info, "language", "en"),
        "duration": round(float(getattr(info, "duration", 0.0)), 3),
        "segments": segments_out,
        "words": words_out,
    }


def _transcribe_openai_whisper(audio_path: Path, model_size: str) -> dict[str, Any]:
    import whisper  # type: ignore

    model = whisper.load_model(model_size)
    res = model.transcribe(str(audio_path), language="en", word_timestamps=True)
    segments_out: list[dict[str, Any]] = []
    words_out: list[dict[str, Any]] = []
    for seg in res.get("segments", []):
        seg_words: list[dict[str, Any]] = []
        for w in seg.get("words", []):
            entry = {
                "word": w["word"].strip(),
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
                "text": seg["text"].strip(),
                "words": seg_words,
            }
        )
    return {
        "backend": "openai-whisper",
        "model_size": model_size,
        "language": res.get("language", "en"),
        "duration": segments_out[-1]["end"] if segments_out else 0.0,
        "segments": segments_out,
        "words": words_out,
    }


def transcribe_word_timestamps(
    audio_path: Path = DEFAULT_AUDIO,
    out_json: Path = DEFAULT_JSON,
    out_srt: Path = DEFAULT_SRT,
    model_size: str | None = None,
) -> dict[str, Any]:
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    size = (model_size or os.getenv("WHISPER_MODEL_SIZE", "base")).strip()
    device = os.getenv("WHISPER_DEVICE", "cpu").strip()
    compute_type = os.getenv("WHISPER_COMPUTE_TYPE", "int8").strip()

    try:
        result = _transcribe_faster_whisper(audio_path, size, device, compute_type)
    except ImportError:
        result = _transcribe_openai_whisper(audio_path, size)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    out_srt.write_text(_build_srt_chunks(result["words"]), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate word-level subtitle timestamps using Whisper.")
    parser.add_argument("--audio", type=Path, default=DEFAULT_AUDIO, help="Input WAV/MP3 audio path")
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON, help="Output JSON path")
    parser.add_argument("--out-srt", type=Path, default=DEFAULT_SRT, help="Output SRT path")
    parser.add_argument("--model", type=str, default=None, help="Whisper model size (tiny/base/small)")
    args = parser.parse_args()

    res = transcribe_word_timestamps(args.audio, args.out_json, args.out_srt, args.model)
    print(
        f"Transcribed {len(res['words'])} words across {len(res['segments'])} segments "
        f"({res['duration']}s) using {res['backend']} ({res['model_size']})."
    )
    print(f"Wrote {args.out_json} and {args.out_srt}")


if __name__ == "__main__":
    main()
