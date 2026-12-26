"""Telugu word alignment and kinetic subtitle card timing."""

from __future__ import annotations

import difflib
import os
import re
import unicodedata
from typing import Any

import numpy as np

from core.shared.stage_timing import timed
from tinygenius.render_video import render_subtitle_cards_batch

_TELUGU_SCRIPT_RE = re.compile(r"[\u0C00-\u0C7F]")

_SPLIT_DASH_RE = re.compile(r"(?<=\S)[—–\-/]+(?=\S)")


def _norm_tok(tok: str) -> str:
    norm = unicodedata.normalize("NFC", str(tok).lower())
    return re.sub(r"[^a-z0-9\u0C00-\u0C7F]", "", norm)


def _split_script_tokens_for_wb(script_text: str) -> list[str]:
    """Split script text on whitespace and intra-word dashes/slashes (matching Edge-TTS WordBoundary)."""
    tokens: list[str] = []
    for raw in str(script_text or "").split():
        parts = [p for p in _SPLIT_DASH_RE.split(raw) if p]
        tokens.extend(parts if parts else [raw])
    return tokens


def align_boundaries_to_script(
    boundaries: list[dict[str, Any]],
    script_text: str,
    *,
    min_ratio: float = 0.85,
) -> list[dict[str, Any]] | None:
    """Attach script punctuation to Edge-TTS WordBoundary timings; None if the two token streams disagree."""
    if not boundaries:
        return None
    script_tokens = _split_script_tokens_for_wb(script_text)
    a = [_norm_tok(t) for t in script_tokens]
    b = [_norm_tok(w.get("word", "")) for w in boundaries]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    matched = sum(blk.size for blk in sm.get_matching_blocks())
    if matched / max(1, len(a)) < min_ratio or matched / max(1, len(b)) < min_ratio:
        return None
    words = [dict(w) for w in boundaries]
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            words[blk.b + k]["word"] = script_tokens[blk.a + k]
    return words


def _scene_start_word_indices(words: list[dict[str, Any]], scenes: list[dict[str, Any]]) -> list[int]:
    """Index in `words` of each scene's first spoken word (aligned by text, proportional only as last resort)."""
    if not words or not scenes:
        return [0] * len(scenes)
    n_w = len(words)

    if all("scene_id" in w for w in words):
        by_sid: dict[int, int] = {}
        for idx, w in enumerate(words):
            sid = int(w["scene_id"])
            if sid not in by_sid:
                by_sid[sid] = idx
        if any(int(s.get("id") or i + 1) in by_sid for i, s in enumerate(scenes)):
            out_sid: list[int] = []
            for i, s in enumerate(scenes):
                sid = int(s.get("id") or i + 1)
                if sid in by_sid:
                    out_sid.append(by_sid[sid])
                else:
                    out_sid.append(out_sid[-1] + 1 if out_sid and out_sid[-1] + 1 < n_w else (out_sid[-1] if out_sid else 0))
            for i in range(1, len(out_sid)):
                out_sid[i] = max(out_sid[i], out_sid[i - 1] + 1) if out_sid[i - 1] + 1 < n_w else out_sid[i - 1]
            return out_sid

    w_norm = [_norm_tok(w.get("word", "")) for w in words]

    def _align_field(field: str) -> tuple[float, list[int]]:
        scene_tokens = [str(s.get(field, "") or "").split() for s in scenes]
        flat = [_norm_tok(t) for toks in scene_tokens for t in toks]
        if not any(flat):
            return -1.0, []
        starts_flat: list[int] = []
        cum = 0
        for toks in scene_tokens:
            starts_flat.append(cum)
            cum += len(toks)
        sm = difflib.SequenceMatcher(None, flat, w_norm, autojunk=False)
        amap: dict[int, int] = {}
        matched = 0
        for blk in sm.get_matching_blocks():
            matched += blk.size
            for k in range(blk.size):
                amap[blk.a + k] = blk.b + k

        out: list[int] = []
        total = max(1, len(flat))
        for si, st in enumerate(starts_flat):
            end = starts_flat[si + 1] if si + 1 < len(starts_flat) else len(flat)
            idx = next((amap[j] for j in range(st, end) if j in amap), None)
            if idx is None:
                idx = int(round(st / total * n_w))
            out.append(max(0, min(n_w - 1, idx)))
        for i in range(1, len(out)):  # strictly increasing
            out[i] = max(out[i], out[i - 1] + 1) if out[i - 1] + 1 < n_w else out[i - 1]
        return matched / max(1, len(flat)), out

    score_narr, out_narr = _align_field("narration")
    score_ten, out_ten = _align_field("subtitle_tenglish")
    if score_ten > score_narr and out_ten:
        return out_ten
    if out_narr:
        return out_narr
    return [min(n_w - 1, int(round(i / max(1, len(scenes)) * n_w))) for i in range(len(scenes))]


def _map_scene_words_to_tenglish(
    sc_words: list[dict[str, Any]],
    tenglish_text: str,
    *,
    fallback_start: float,
    fallback_end: float,
    scene_id: int | None = None,
) -> list[dict[str, Any]]:
    """Map spoken word timings for one scene onto Romanized `subtitle_tenglish` tokens.

    Pairs 1:1 when token counts match; otherwise distributes the scene's spoken `[start, end]`
    span proportionally by alphanumeric character weight.
    """
    t_toks = str(tenglish_text or "").split()
    if not t_toks:
        return [
            {**w, **({"scene_id": scene_id} if scene_id is not None else {})}
            for w in sc_words
        ]

    if sc_words and len(t_toks) == len(sc_words):
        mapped: list[dict[str, Any]] = []
        for tok, w in zip(t_toks, sc_words):
            item: dict[str, Any] = {
                "word": tok,
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
                "tenglish_mapped": True,
            }
            if scene_id is not None:
                item["scene_id"] = scene_id
            mapped.append(item)
        return mapped

    if sc_words:
        span_start = float(sc_words[0]["start"])
        span_end = max(span_start + 0.05, float(sc_words[-1]["end"]))
    else:
        span_start = float(fallback_start)
        span_end = max(span_start + 0.05, float(fallback_end))

    weights = [max(1, len(re.sub(r"[^a-zA-Z0-9\u0C00-\u0C7F]", "", tok))) for tok in t_toks]
    total_w = max(1, sum(weights))
    span_dur = max(0.05, span_end - span_start)
    cur_t = span_start
    mapped = []
    for tok, wt in zip(t_toks, weights):
        dur = span_dur * (wt / total_w)
        nxt_t = min(span_end, cur_t + dur)
        item = {
            "word": tok,
            "start": round(cur_t, 3),
            "end": round(max(cur_t + 0.02, nxt_t), 3),
            "tenglish_mapped": True,
        }
        if scene_id is not None:
            item["scene_id"] = scene_id
        mapped.append(item)
        cur_t = nxt_t
    if mapped:
        mapped[-1]["end"] = round(span_end, 3)
    return mapped


def scene_boundaries_from_words(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
) -> list[float]:
    """Scene cut times (len = n_scenes + 1) snapped to the natural pause between the last/first words of neighbours."""
    n = len(scenes)
    if not words:
        return [round(i * total_dur / n, 3) for i in range(n + 1)]
    starts = _scene_start_word_indices(words, scenes)
    bounds = [0.0]
    for w_idx in starts[1:]:
        if w_idx <= 0:
            cut = float(words[0]["start"])
        else:
            cut = (float(words[w_idx - 1]["end"]) + float(words[w_idx]["start"])) / 2.0
        bounds.append(cut)
    bounds.append(total_dur)
    min_len = 0.9
    for i in range(1, n):  # enforce monotonic + minimum scene length
        bounds[i] = max(bounds[i], bounds[i - 1] + min_len)
    for i in range(n - 1, 0, -1):
        bounds[i] = min(bounds[i], bounds[i + 1] - min_len)
    return [round(max(0.0, b), 3) for b in bounds]


_SUBTITLE_STOPWORDS = frozenset({
    "about", "after", "again", "around", "because", "before", "being", "between",
    "could", "every", "first", "inside", "little", "other", "really", "since",
    "still", "their", "there", "these", "thing", "things", "those", "through",
    "under", "until", "where", "which", "while", "would",
    "oka", "ani", "kani", "mari", "nundi", "lo", "ki", "ku", "tho", "ela",
    "enduku", "mana", "ante", "kooda", "kuda", "inka", "ikkada", "akkada",
    "undi", "unna", "unnayi", "valla", "kosam", "gurunchi", "gurinchi",
})


def _subtitle_highlights(tokens: list[str]) -> list[str]:
    return [
        cw for cw in tokens
        if any(ch.isdigit() for ch in cw) or (len(cw) >= 4 and cw.lower() not in _SUBTITLE_STOPWORDS)
    ][:1]


def _resolve_subtitle_style(ep: dict[str, Any] | None = None) -> str:
    raw = str((ep or {}).get("subtitle_style") or os.getenv("SUBTITLE_STYLE") or "tenglish").strip().lower()
    if raw in {"telugu", "te", "unicode", "telugu_unicode"}:
        return "telugu"
    return "tenglish"


def _compute_scene_timeline(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
    scene_bounds: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Compute per-scene start/end/duration dicts from explicit bounds or word timings."""
    if isinstance(scene_bounds, list) and len(scene_bounds) == len(scenes) + 1:
        bounds = [round(max(0.0, min(total_dur, float(b))), 3) for b in scene_bounds]
        bounds[0] = 0.0
        bounds[-1] = round(total_dur, 3)
        for i in range(1, len(scenes)):
            bounds[i] = max(bounds[i], bounds[i - 1] + 0.85)
        for i in range(len(scenes) - 1, 0, -1):
            bounds[i] = min(bounds[i], bounds[i + 1] - 0.85)
    else:
        bounds = scene_boundaries_from_words(words, scenes, total_dur)
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "start": bounds[i],
            "end": bounds[i + 1],
            "duration": round(max(0.2, bounds[i + 1] - bounds[i]), 3),
        }
        for i, s in enumerate(scenes)
    ]


def _remap_tenglish_words_to_telugu(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Remap Tenglish-mapped word timings onto Telugu Unicode `narration` tokens per scene."""
    by_sid: dict[int, list[dict[str, Any]]] = {}
    for w in words:
        sid_val = int(w.get("scene_id") or 0)
        if sid_val:
            by_sid.setdefault(sid_val, []).append(w)
    te_words: list[dict[str, Any]] = []
    for i, s in enumerate(scenes):
        sid_val = int(s.get("id") or i + 1)
        sc_slice = by_sid.get(sid_val, [])
        te_words.extend(
            _map_scene_words_to_tenglish(
                sc_slice,
                str(s.get("narration") or ""),
                fallback_start=timeline[i]["start"],
                fallback_end=timeline[i]["end"],
                scene_id=sid_val,
            )
        )
    return te_words


@timed("subtitles")
def _build_kinetic_subtitles_from_words(
    words: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    total_dur: float,
    *,
    scene_bounds: list[float] | None = None,
    subtitle_style: str = "tenglish",
) -> tuple[list[dict[str, Any]], list[tuple[float, float, np.ndarray]]]:
    """Exact scene boundaries (explicit or from word timings) + snappy 1-2 word pop-up subtitles."""
    use_telugu_subs = subtitle_style == "telugu"
    timeline = _compute_scene_timeline(words, scenes, total_dur, scene_bounds=scene_bounds)

    if not words:
        raw_specs: list[tuple[float, float, str, list[str]]] = []
        for i, s in enumerate(scenes):
            caption_text = (
                str(s.get("narration") or "").strip()
                if use_telugu_subs
                else str(s.get("subtitle_tenglish") or s.get("narration") or "").strip()
            )
            toks = caption_text.split()
            chunks = [" ".join(toks[j : j + 3]) for j in range(0, len(toks), 3)]
            seg = timeline[i]["duration"]
            cs = seg / max(1, len(chunks))
            for j, ch in enumerate(chunks):
                cleaned = [tok.strip(".,!?\"'—–-:;“”‘’…") for tok in ch.split()]
                raw_specs.append((timeline[i]["start"] + j * cs, timeline[i]["start"] + (j + 1) * cs, ch, _subtitle_highlights(cleaned)))
        rendered = render_subtitle_cards_batch([(txt, hl) for _, _, txt, hl in raw_specs])
        return timeline, [(st, en, card) for (st, en, _, _), card in zip(raw_specs, rendered)]

    has_tenglish = any(str(s.get("subtitle_tenglish") or "").strip() for s in scenes)
    render_words = words
    if use_telugu_subs and any(bool(w.get("tenglish_mapped")) for w in words):
        # Remap word timings onto Telugu Unicode `narration` tokens per scene when `subtitle_style == "telugu"`.
        te_words = _remap_tenglish_words_to_telugu(words, scenes, timeline)
        if te_words:
            render_words = te_words
    elif not use_telugu_subs and has_tenglish and not all(bool(w.get("tenglish_mapped")) for w in words):
        has_telugu_words = any(_TELUGU_SCRIPT_RE.search(str(w.get("word") or "")) for w in words)
        starts = _scene_start_word_indices(words, scenes)
        mapped_all: list[dict[str, Any]] = []
        for i, s in enumerate(scenes):
            st_idx = starts[i]
            en_idx = starts[i + 1] if i + 1 < len(starts) else len(words)
            sc_slice = words[st_idx:en_idx] if en_idx > st_idx else []
            sub_ten = str(s.get("subtitle_tenglish") or "").strip()
            if sub_ten:
                mapped_all.extend(
                    _map_scene_words_to_tenglish(
                        sc_slice,
                        sub_ten,
                        fallback_start=timeline[i]["start"],
                        fallback_end=timeline[i]["end"],
                        scene_id=int(s.get("id") or i + 1),
                    )
                )
            elif sc_slice and not has_telugu_words:
                mapped_all.extend(sc_slice)
            else:
                mapped_all.extend(
                    _map_scene_words_to_tenglish(
                        sc_slice,
                        str(s.get("narration") or ""),
                        fallback_start=timeline[i]["start"],
                        fallback_end=timeline[i]["end"],
                        scene_id=int(s.get("id") or i + 1),
                    )
                )
        if mapped_all:
            render_words = mapped_all

    card_specs: list[tuple[float, float, str, list[str]]] = []
    idx = 0
    n_w = len(render_words)
    while idx < n_w:
        grp = render_words[idx : idx + 2]
        for k, w in enumerate(grp):
            if any(p in str(w["word"]) for p in (".", "!", "?", "—")):
                grp = grp[: k + 1]
                break
        text = " ".join(str(w["word"]).strip() for w in grp).strip()
        if text:
            cleaned = [str(w["word"]).strip(".,!?\"'—–-:;“”‘’…") for w in grp]
            highlights = _subtitle_highlights(cleaned)
            start_t = max(0.0, float(grp[0]["start"]) - 0.04)
            end_t = min(total_dur, float(grp[-1]["end"]) + 0.12)
            card_specs.append((start_t, end_t, text, highlights))
        idx += len(grp)
    rendered_cards = render_subtitle_cards_batch([(txt, hl) for _, _, txt, hl in card_specs])
    sub_cards: list[tuple[float, float, np.ndarray]] = [
        (st, en, card) for (st, en, _, _), card in zip(card_specs, rendered_cards)
    ]
    # Prevent consecutive subtitle cards from overlapping and delaying the next pop-in.
    for i in range(len(sub_cards) - 1):
        st, en, card = sub_cards[i]
        nxt_st = sub_cards[i + 1][0]
        if en > nxt_st - 0.01:
            sub_cards[i] = (st, max(st + 0.08, nxt_st - 0.01), card)
    return timeline, sub_cards



# ----------------------------------------------------------------------------------------------
# Audio helpers: trim offsets, smooth ducking, loudness
# ----------------------------------------------------------------------------------------------
