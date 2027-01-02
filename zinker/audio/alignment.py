"""Align Zinker's canonical captions to the isolated speech track."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from core.monitoring.stages import timed
from core.shared.whisper_align import decode_audio_ffmpeg as _shared_decode_whisper_16k
from core.shared.whisper_align import transcribe_words
from zinker.config import get_whisper_settings

if TYPE_CHECKING:
    from core.config import ChannelConfig


_CAPTION_PROPER_FIXES: dict[str, str] = {
    "buoying": "bouncing",
}
_CAPTION_WORD_RE = re.compile(r"^([^A-Za-z0-9]*)([A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*)([^A-Za-z0-9]*)$")


# --- Whisper Alignment (runs ONLY on voice_wav_path, zero hallucinations) ---


def _decode_whisper_16k(audio_path: Path) -> np.ndarray | None:
    return _shared_decode_whisper_16k(audio_path)


@timed("alignment")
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


def _interpolate_whisper_timeline(
    u: float, win_start: float, win_end: float, sc_whisper: list[dict[str, Any]]
) -> float:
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


@timed("subtitles")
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
                    {
                        "word": tok,
                        "start": round(ws, 3),
                        "end": round(we, 3),
                        "scene_id": sid,
                        "probability": 1.0,
                    }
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
                {
                    "word": tok,
                    "start": round(ws, 3),
                    "end": round(we_disp, 3),
                    "scene_id": sid,
                    "probability": 1.0,
                }
            )
            prev_end = we_disp

    return word_timings
