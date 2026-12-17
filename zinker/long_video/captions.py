from pathlib import Path
from typing import Any

from zinker.cinema_renderer import _group_karaoke_chunks, _sanitize_display_text


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000.0)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def write_long_srt(
    word_timings: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    timings: list[dict[str, Any]],
    srt_path: Path | str,
) -> Path:
    """Write standard UTF-8 SubRip (.srt) captions for YouTube 16:9 upload."""
    out_path = Path(srt_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    chunks = _group_karaoke_chunks(word_timings, scenes, timings)

    # Merge tiny adjacent chunks within the same scene up to ~6 words / 42 chars for clean CC reading
    cues: list[dict[str, Any]] = []
    for ch in chunks:
        txt = _sanitize_display_text(" ".join(str(w.get("word") or "").strip() for w in ch.get("words") or [])).strip()
        if not txt:
            continue
        st = max(0.0, float(ch["start"]))
        en = max(st + 0.12, float(ch["end"]))
        sid = ch.get("scene_id")
        if (
            cues
            and cues[-1]["scene_id"] == sid
            and (st - cues[-1]["end"]) <= 0.25
            and len(cues[-1]["text"]) + 1 + len(txt) <= 42
            and len((cues[-1]["text"] + " " + txt).split()) <= 7
        ):
            cues[-1]["text"] = f"{cues[-1]['text']} {txt}"
            cues[-1]["end"] = max(cues[-1]["end"], en)
        else:
            cues.append({"start": st, "end": en, "scene_id": sid, "text": txt})

    lines: list[str] = []
    prev_end = 0.0
    for idx, cue in enumerate(cues, start=1):
        st = max(prev_end, float(cue["start"]))
        en = max(st + 0.10, float(cue["end"]))
        prev_end = en
        lines.append(f"{idx}\n{_fmt_srt_ts(st)} --> {_fmt_srt_ts(en)}\n{cue['text']}\n")

    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out_path
