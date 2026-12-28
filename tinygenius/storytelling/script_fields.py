"""Parse short script payloads and normalize the quiz and summary fields."""

from __future__ import annotations

import os
import re
from typing import Any

from tinygenius.tts_providers import normalize_edge_lang

_PART_BLOAT_RE = re.compile(
    r"(?:\[\s*Part\s+\d+\s+of\s+\d+\s*\]|\(\s*Part\s+\d+\s+of\s+\d+\s*\)|\bPart\s+\d+\s+of\s+\d+\b)",
    re.IGNORECASE,
)


def _clip_at_word_boundary(text: str, max_len: int) -> str:
    cleaned = _PART_BLOAT_RE.sub("", str(text or "")).replace("#shorts", "").replace("#Shorts", "")
    cleaned = re.sub(r"[*_`]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t\r\n,;:-–—|•")
    if len(cleaned) <= max_len:
        return cleaned
    words = cleaned.split()
    out: list[str] = []
    cur_len = 0
    for w in words:
        add_len = len(w) + (1 if out else 0)
        if cur_len + add_len > max_len:
            break
        out.append(w)
        cur_len += add_len
    if out:
        return " ".join(out).rstrip(" ,;:-–—|•")
    return cleaned[:max_len].rstrip(" ,;:-–—|•")


def _build_fallback_cheat_sheet(ep: dict[str, Any]) -> dict[str, Any]:
    """Deterministically build a saveable 2-3 bullet (<=38 chars each) cheat-sheet from `title` + `takeaway`."""
    raw_title = str(ep.get("title") or ep.get("youtube_title") or "Quick Recap").strip()
    title = _clip_at_word_boundary(raw_title, 42) or "Quick Recap"

    takeaway = str(ep.get("takeaway") or "").strip()
    takeaway_clean = _PART_BLOAT_RE.sub("", takeaway)
    takeaway_clean = re.sub(r"[*_`]+", "", takeaway_clean)
    takeaway_clean = re.sub(r"\s+", " ", takeaway_clean).strip()

    raw_clauses = [
        c.strip(" ,;:-–—|•") for c in re.split(r"[.!?]+|[;—–]+|,\s+", takeaway_clean) if c.strip(" ,;:-–—|•")
    ]
    bullets: list[str] = []
    for clause in raw_clauses:
        if len(clause) <= 38:
            if len(clause) >= 8:
                bullets.append(clause)
        else:
            words = clause.split()
            cur: list[str] = []
            cur_len = 0
            for w in words:
                add_len = len(w) + (1 if cur else 0)
                if cur and cur_len + add_len > 38:
                    chunk = " ".join(cur).strip(" ,;:-–—")
                    if len(chunk) >= 8:
                        bullets.append(chunk)
                    cur = [w]
                    cur_len = len(w)
                else:
                    cur.append(w)
                    cur_len += add_len
                if len(bullets) >= 3:
                    break
            if cur and len(bullets) < 3:
                chunk = _clip_at_word_boundary(" ".join(cur), 38)
                if len(chunk) >= 8:
                    bullets.append(chunk)
        if len(bullets) >= 3:
            break

    if len(bullets) < 2:
        hook_fallback = _clip_at_word_boundary(str(ep.get("hook") or ""), 38)
        if len(hook_fallback) >= 8 and hook_fallback.lower() not in {b.lower() for b in bullets}:
            bullets.append(hook_fallback)
    if len(bullets) < 2:
        title_bullet = _clip_at_word_boundary(raw_title, 38)
        if len(title_bullet) >= 8 and title_bullet.lower() not in {b.lower() for b in bullets}:
            bullets.append(title_bullet)
    if not bullets:
        bullets = ["Save this short for quick recap!"]
    if len(bullets) == 1:
        bullets.append("Share with friends & family!")

    return {
        "title": title,
        "bullets": [_clip_at_word_boundary(b, 38) for b in bullets[:3] if _clip_at_word_boundary(b, 38)],
    }


def _normalize_cheat_sheet(raw: Any, ep: dict[str, Any]) -> dict[str, Any]:
    """Validate/normalize LLM `cheat_sheet` (`<=38 char` bullets) with deterministic fallback."""
    fallback = _build_fallback_cheat_sheet(ep)
    if not isinstance(raw, dict):
        return fallback
    title = _clip_at_word_boundary(str(raw.get("title") or ""), 44) or fallback["title"]
    raw_bullets = raw.get("bullets")
    bullets: list[str] = []
    if isinstance(raw_bullets, (list, tuple)):
        for item in raw_bullets:
            b = _clip_at_word_boundary(str(item or ""), 38)
            if len(b) >= 4 and b.lower() not in {x.lower() for x in bullets}:
                bullets.append(b)
            if len(bullets) >= 3:
                break
    if len(bullets) < 2:
        for fb in fallback["bullets"]:
            if fb.lower() not in {x.lower() for x in bullets}:
                bullets.append(fb)
            if len(bullets) >= 2:
                break
    return {"title": title, "bullets": bullets[:3]}


def _resolve_guess_prompt(ep: dict[str, Any], raw: Any = None) -> str:
    candidate = _clip_at_word_boundary(str(raw or ep.get("guess_prompt") or ""), 64)
    if len(candidate) >= 6:
        return candidate
    raw_lang = str(ep.get("tts_lang") or os.getenv("EDGE_TTS_LANG") or "te-IN").strip()
    if normalize_edge_lang(raw_lang) == "te-IN":
        return "A na B na? Munduga guess cheyandi!"
    return "A or B? Guess before the reveal!"


def _parse_script_payload(parsed: Any) -> tuple[list[Any] | None, dict[str, Any]]:
    """Accept a 7-12 scene JSON array (legacy) or `{"scenes": [...], "quiz_question": ..., "keywords": [...], "guess_prompt": ..., "cheat_sheet": {...}}`."""
    if isinstance(parsed, dict):
        scenes = parsed.get("scenes")
        extras = {k: parsed.get(k) for k in ("quiz_question", "keywords", "guess_prompt", "cheat_sheet")}
        return (scenes if isinstance(scenes, list) else None), extras
    if isinstance(parsed, list):
        return parsed, {}
    return None, {}
