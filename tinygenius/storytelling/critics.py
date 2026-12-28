"""Offline editorial checks for Telugu and Tenglish scripts, captions and metadata."""

from __future__ import annotations

import re
from typing import Any

from tinygenius.editorial_defaults import SCRIPT_SPEC

_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_TELUGU_COMBINING_RE = re.compile(r"[\u0C00-\u0C04\u0C3C-\u0C56\u0C62-\u0C63\u0C4D]")
_WORD_TOKEN_RE = re.compile(r"[\u0C00-\u0C7FA-Za-z0-9']+")
_ALPHA_WORD_RE = re.compile(r"[\u0C00-\u0C7FA-Za-z]+")


def _tokenize_words(text: str, *, include_digits: bool = True) -> list[str]:
    """Tokenize Telugu Unicode (\\u0C00-\\u0C7F) and Tenglish/English words."""
    pat = _WORD_TOKEN_RE if include_digits else _ALPHA_WORD_RE
    return [tok for tok in pat.findall(str(text or "")) if tok.strip("'")]


def _has_telugu_script(text: str) -> bool:
    """Return True when `text` contains at least one Telugu Unicode character."""
    return bool(_TELUGU_CHAR_RE.search(str(text or "")))


def _word_visual_len(word: str) -> int:
    """Character length adjusted for Telugu combining marks/virama so Telugu words aren't inflated."""
    if _has_telugu_script(word):
        stripped = _TELUGU_COMBINING_RE.sub("", word)
        return max(1, len(stripped))
    return len(word)


_SLOW_OPENERS = (
    "hey ",
    "hello ",
    "hi ",
    "welcome",
    "today we",
    "in this video",
    "did you know guys",
    "namaskaram",
    "namaste",
    "hello pillalu",
    "hi pillalu",
    "pillalu eroju",
    "ee roju manam",
    "eroju manam",
    "ee video lo",
    "e video lo",
    "ee short lo",
    "manam ee video",
    "నమస్కారం",
    "హలో పిల్లలు",
    "హాయ్ పిల్లలు",
    "ఈ రోజు మనం",
    "ఈరోజు మనం",
    "ఈ వీడియోలో",
    "ఈ షార్ట్ లో",
    "స్వాగతం",
)


def _eval_zero_sec_hook(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
    banned: list[str],
) -> tuple[float, list[str], dict[str, Any]]:
    hook_text = str((scenes[0].get("narration") if scenes else "") or ep.get("hook") or "").strip()
    sub_hook = str((scenes[0].get("subtitle_tenglish") if scenes else "") or "").strip()
    words = _tokenize_words(hook_text)
    max_words = int(cfg.get("max_words", 18))
    hook_low = hook_text.lower()
    sub_low = sub_hook.lower()
    combined_low = f"{hook_low} {sub_low}".strip()
    cliche_hits = [p for p in banned if p.lower() in combined_low] + [
        o.strip() for o in _SLOW_OPENERS if hook_low.startswith(o) or sub_low.startswith(o)
    ]
    score = 100.0
    findings: list[str] = []
    if not words:
        return 0.0, ["Missing 0.0s hook narration"], {"hook_words": 0, "max_words": max_words}
    if len(words) > max_words:
        over = len(words) - max_words
        score -= min(35.0, over * 4.5)
        findings.append(f"Hook has {len(words)} words (target <= {max_words})")
    if cliche_hits:
        score -= 40.0
        findings.append(f"Slow/cliche opener detected: {', '.join(dict.fromkeys(cliche_hits))[:60]}")
    if not any(ch in combined_low for ch in ("?", "!", "—")) and not re.search(r"\d", combined_low):
        score -= 10.0
        findings.append("Add contrast, a number, or '?' / '!' tension in Scene 1")
    has_q = ("?" in hook_text) or ("?" in sub_hook)
    narrated = bool(scenes and scenes[0].get("speaker") == "Narrator")
    if not has_q and not narrated:
        score -= 35.0
        findings.append("Scene 1 MUST open by asking a direct curiosity question ending with '?'")
    if not findings:
        findings.append(f"Punchy 0.0s hook ({len(words)}/{max_words} words, cliche-free)")
    return (
        max(0.0, round(score, 1)),
        findings,
        {"hook_words": len(words), "max_words": max_words, "has_question": has_q},
    )


_DRY_DEF_RE = re.compile(r"^(?:a|an|the)\s+[a-z][a-z\s-]{2,28}\s+is\s+(?:a|an|the)\b", re.IGNORECASE)
_VISUAL_FLUFF_RE = re.compile(
    r"\b(?:purple-gold|pink-blue|golden glow|warm glow|neon lights|tiny yellow lights|pastel background|bright colors)\b",
    re.IGNORECASE,
)


def _eval_caption_pop_rhythm(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    # Targets come from SCRIPT_SPEC (single source of truth) so stale stored/cloud brain values cannot drift.
    scene_range = list(SCRIPT_SPEC["words_per_scene"])
    total_range = list(SCRIPT_SPEC["total_words"])
    min_sc = int(SCRIPT_SPEC.get("min_scenes", 7))
    tgt_lo, tgt_hi = (int(x) for x in SCRIPT_SPEC.get("target_scenes", (10, 12)))
    min_s, max_s = (int(scene_range[0]), int(scene_range[1])) if len(scenes) >= tgt_lo else (3, 16)
    min_t, max_t = int(total_range[0]), int(total_range[1])

    if ep.get("format") == "long":
        min_sc, tgt_lo, tgt_hi = 20, 20, 36
        min_s, max_s, min_t, max_t = 8, 36, 350, 800

    if scenes:
        counts = [len(_tokenize_words(str(s.get("narration", "")))) for s in scenes]
        total_words = sum(counts)
        avg_scene = round(total_words / max(1, len(counts)), 1)
    else:
        sample = f"{ep.get('hook', '')} {ep.get('takeaway', '')}".strip()
        counts = [len(_tokenize_words(sample))]
        total_words = counts[0]
        avg_scene = float(total_words)

    score = 100.0
    findings: list[str] = []
    if scenes:
        if len(scenes) < min_sc or len(scenes) > tgt_hi:
            score -= 25.0
            findings.append(f"{len(scenes)} scenes (min {min_sc}, target {tgt_lo}-{tgt_hi})")
        if total_words < min_t or total_words > max_t:
            diff = (min_t - total_words) if total_words < min_t else (total_words - max_t)
            score -= min(35.0, diff * 1.4)
            findings.append(f"Total script {total_words}w (target {min_t}-{max_t}w)")
        out_of_band = sum(1 for c in counts if c < min_s or c > max_s)
        if out_of_band:
            score -= min(28.0, out_of_band * 6.0)
            findings.append(f"{out_of_band}/{len(counts)} scenes outside {min_s}-{max_s} words")
        if len(counts) >= tgt_lo:
            if min(counts) > 5 and (max(counts) - min(counts)) < 3:
                score -= 14.0
                findings.append(
                    "Every scene has almost the same word count — add a crisp 3-5 word punch/suspense beat for story rhythm"
                )
        elif len(counts) >= 5 and min(counts) > 7 and (max(counts) - min(counts)) < 4:
            score -= 14.0
            findings.append(
                "Every scene has almost the same word count — add a crisp 3-5 word punch/suspense beat for story rhythm"
            )
        if len(scenes) >= 2 and _DRY_DEF_RE.match(str(scenes[1].get("narration", "")).strip()):
            score -= 14.0
            findings.append(
                "Scene 2 opens like a textbook definition ('A ... is a ...') — start action or mystery instead"
            )
        vis_leaks = [
            int(s.get("id", idx))
            for idx, s in enumerate(scenes, start=1)
            if _VISUAL_FLUFF_RE.search(str(s.get("narration", "")))
        ]
        if vis_leaks:
            score -= min(20.0, len(vis_leaks) * 10.0)
            findings.append(
                f"Scene(s) {vis_leaks} read visual color descriptions aloud instead of telling the story"
            )
    else:
        if total_words < 12:
            score -= 20.0
            findings.append(f"Metadata sample {total_words}w is brief; expand hook/takeaway cues")
    if not findings:
        findings.append(
            f"Dynamic storytelling cadence ({total_words}w across {len(scenes) or 1} scenes, range {min(counts)}-{max(counts)}w/scene)"
        )
    return (
        max(0.0, round(score, 1)),
        findings,
        {"total_words": total_words, "avg_scene_words": avg_scene, "scene_count": len(scenes)},
    )


_HEAVY_JARGON_WORDS = frozenset(
    {
        "extraordinary",
        "simultaneously",
        "simultaneous",
        "phenomenon",
        "phenomena",
        "electromagnetic",
        "catastrophic",
        "photosynthesis",
        "gravitational",
        "unprecedented",
        "consequently",
        "furthermore",
        "nevertheless",
        "significantly",
        "approximately",
        "quintessential",
        "thermodynamics",
        "equilibrium",
        "hypothesis",
        "perpendicular",
        "bioluminescent",
        "characteristic",
        "characteristics",
        "comprehension",
        "accomplishment",
        "infrastructure",
        "sophisticated",
        "methodology",
        "exponentially",
        "circumstance",
        "circumstances",
        "demonstrate",
        "demonstrated",
        "demonstrating",
        "fundamental",
        "substantial",
        "acceleration",
        "precipitation",
        "archaeological",
        "constellation",
        "incomprehensible",
        "misunderstanding",
        "philosophical",
        "psychological",
    }
)


_TELUGU_HEAVY_JARGON_WORDS = frozenset(
    {
        "అసాధారణమైన",
        "విద్యుదయస్కాంత",
        "కిరణజన్య",
        "పర్యవసానంగా",
        "అనూహ్యమైన",
        "విశ్లేషణాత్మక",
    }
)


def _is_telugu_context(ep: dict[str, Any], scenes: list[dict[str, Any]], text: str) -> bool:
    """True when episode/scenes are Telugu Unicode or Tenglish mode."""
    if _has_telugu_script(text):
        return True
    if any(str(s.get("subtitle_tenglish") or "").strip() for s in scenes):
        return True
    return str(ep.get("tts_lang") or "").strip().lower().startswith("te")


def _missing_subtitle_tenglish_ids(scenes: list[dict[str, Any]]) -> list[int]:
    """Return 1-based scene ids whose Telugu Unicode narration lacks non-empty `subtitle_tenglish`."""
    missing: list[int] = []
    for idx, sc in enumerate(scenes, start=1):
        narr = str(sc.get("narration", ""))
        if _has_telugu_script(narr) and not str(sc.get("subtitle_tenglish") or "").strip():
            missing.append(int(sc.get("id", idx)))
    return missing


def _find_complex_words(text: str, *, min_chars: int = 12, telugu_mode: bool = False) -> list[str]:
    """Return unique formal textbook jargon (or >=12-letter English multi-syllable words when not in Telugu/Tenglish mode)."""
    seen: set[str] = set()
    hits: list[str] = []
    for word in _tokenize_words(text, include_digits=False):
        low = word.lower()
        if low in seen:
            continue
        is_heavy = low in _HEAVY_JARGON_WORDS or word in _TELUGU_HEAVY_JARGON_WORDS
        is_long_multi = (
            not telugu_mode
            and not _has_telugu_script(word)
            and len(low) >= min_chars
            and len(re.findall(r"[aeiouy]+", low)) >= 3
        )
        if is_heavy or is_long_multi:
            seen.add(low)
            hits.append(word)
    return hits


def _eval_age_clarity(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    text = (
        " ".join(str(s.get("narration", "")) for s in scenes)
        if scenes
        else f"{ep.get('hook', '')} {ep.get('takeaway', '')}"
    )
    sub_text = " ".join(
        str(s.get("subtitle_tenglish", "")) for s in scenes if str(s.get("subtitle_tenglish") or "").strip()
    )
    words = _tokenize_words(text, include_digits=False)
    sub_words = _tokenize_words(sub_text, include_digits=False) if sub_text else []
    max_avg = float(cfg.get("max_avg_word_len", 5.6))
    if not words:
        return 0.0, ["No narration words to evaluate age clarity"], {"avg_word_len": 0.0}

    telugu_mode = _is_telugu_context(ep, scenes, text)
    eff_lengths = [_word_visual_len(w) for w in words]
    avg_len = round(sum(eff_lengths) / len(words), 2)
    long_threshold = 15 if telugu_mode else 12
    long_words = [w for w, ln in zip(words, eff_lengths) if ln >= long_threshold]

    score = 100.0
    findings: list[str] = []
    eff_max_avg = (max_avg + 1.1) if telugu_mode else max_avg
    if avg_len > eff_max_avg:
        score -= min(35.0, (avg_len - eff_max_avg) * 28.0)
        findings.append(f"Avg word length {avg_len} chars (target <= {round(eff_max_avg, 2)})")
    if len(long_words) > 2:
        score -= min(25.0, (len(long_words) - 2) * 7.0)
        findings.append(
            f"{len(long_words)} overly long words (>={long_threshold} chars): {', '.join(long_words[:3])}"
        )

    missing_sub_ids = _missing_subtitle_tenglish_ids(scenes) if scenes else []
    if missing_sub_ids:
        score -= min(45.0, 20.0 + len(missing_sub_ids) * 6.0)
        findings.append(
            f"Scene(s) {missing_sub_ids} have Telugu narration without non-empty subtitle_tenglish"
        )

    sub_avg_len = round(sum(len(w) for w in sub_words) / len(sub_words), 2) if sub_words else None
    if sub_avg_len is not None and sub_avg_len > max(max_avg + 1.4, 7.0):
        score -= min(20.0, (sub_avg_len - max(max_avg + 1.4, 7.0)) * 20.0)
        findings.append(f"subtitle_tenglish avg word length {sub_avg_len} chars is dense for kids")

    if not findings:
        sub_note = f", subtitle_tenglish avg {sub_avg_len} chars" if sub_avg_len is not None else ""
        findings.append(f"Kid-clear vocabulary for ages 4-10 (avg {avg_len} chars/word{sub_note})")
    return (
        max(0.0, round(score, 1)),
        findings,
        {
            "avg_word_len": avg_len,
            "complex_words": len(long_words),
            "subtitle_tenglish_avg_len": sub_avg_len,
            "missing_subtitle_tenglish": missing_sub_ids,
        },
    )


def _eval_simple_words(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    text = (
        " ".join(str(s.get("narration", "")) for s in scenes)
        if scenes
        else f"{ep.get('hook', '')} {ep.get('takeaway', '')}"
    )
    sub_text = " ".join(
        str(s.get("subtitle_tenglish", "")) for s in scenes if str(s.get("subtitle_tenglish") or "").strip()
    )
    words = _tokenize_words(text, include_digits=False)
    if not words:
        return (
            0.0,
            ["No narration words to evaluate simple everyday vocabulary"],
            {"complex_words": [], "complex_count": 0},
        )
    min_chars = int(cfg.get("min_word_chars", 12))
    telugu_mode = _is_telugu_context(ep, scenes, text)
    combined = f"{text} {sub_text}".strip()
    complex_hits = _find_complex_words(combined, min_chars=min_chars, telugu_mode=telugu_mode)
    score = 100.0
    findings: list[str] = []
    if complex_hits:
        score -= min(100.0, len(complex_hits) * 18.0)
        findings.append(
            f"Replace complex/jargon words with everyday kid-friendly words: {', '.join(complex_hits[:5])}"
        )
    else:
        findings.append("Everyday kid-friendly vocabulary clean (zero heavy textbook jargon)")
    return (
        max(0.0, round(score, 1)),
        findings,
        {
            "complex_words": complex_hits,
            "complex_count": len(complex_hits),
            "telugu_mode": telugu_mode,
        },
    )


def _eval_open_curiosity_loop(
    ep: dict[str, Any],
    scenes: list[dict[str, Any]],
) -> tuple[float, list[str], dict[str, Any]]:
    last_sid = int(scenes[-1].get("id", len(scenes))) if scenes else int(SCRIPT_SPEC["scenes"])
    closing = str((scenes[-1].get("narration") if scenes else "") or ep.get("takeaway") or "").strip()
    sub_closing = str((scenes[-1].get("subtitle_tenglish") if scenes else "") or "").strip()
    low = f"{closing} {sub_closing}".lower()
    has_q = ("?" in closing) or ("?" in sub_closing)
    dead_end = any(
        p in low for p in ("like and subscribe", "thanks for watching", "bye bye", "subscribe cheyandi")
    )
    score = 100.0
    findings: list[str] = []
    if not closing:
        return 0.0, [f"Missing Scene {last_sid} closing / takeaway"], {"has_question": False}
    if not has_q and not (scenes and scenes[-1].get("speaker") == "Narrator"):
        score -= 28.0
        findings.append("Closing line lacks an open '?' curiosity question")
    if dead_end:
        score -= 30.0
        findings.append("Replace dead-end signoff with a curiosity prompt")
    if not findings:
        findings.append(f"Scene {last_sid} closes without a signoff")
    return max(0.0, round(score, 1)), findings, {"has_question": has_q}


def _eval_seo_hygiene(
    ep: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[float, list[str], dict[str, Any]]:
    yt_title = str(ep.get("youtube_title") or ep.get("title") or "").strip()
    tags = ep.get("youtube_tags") if isinstance(ep.get("youtube_tags"), list) else []
    max_chars = int(cfg.get("max_title_chars", 75))
    max_bytes = int(cfg.get("max_tags_bytes", 460))
    min_tags = int(cfg.get("min_tags_count", 4))
    joined_bytes = len(",".join(str(t).strip() for t in tags).encode("utf-8"))

    score = 100.0
    findings: list[str] = []
    if not yt_title:
        score -= 40.0
        findings.append("Missing youtube_title")
    else:
        if len(yt_title) > max_chars + 8:
            score -= 25.0
            findings.append(f"youtube_title {len(yt_title)}/{max_chars} chars (over limit)")
    if len(tags) < min_tags:
        score -= 22.0
        findings.append(f"Only {len(tags)} youtube_tags (need >= {min_tags})")
    if joined_bytes > max_bytes:
        score -= 25.0
        findings.append(f"youtube_tags {joined_bytes}/{max_bytes}B (over limit)")
    if not findings:
        findings.append(
            f"SEO clean: {len(yt_title)}/{max_chars}ch title, {len(tags)} tags ({joined_bytes}/{max_bytes}B)"
        )
    return (
        max(0.0, round(score, 1)),
        findings,
        {
            "title_chars": len(yt_title),
            "tags_count": len(tags),
            "tags_bytes": joined_bytes,
        },
    )
