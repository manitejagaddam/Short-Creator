"""Read-only helpers around Zinker's Content Brain, series bible and episode history.

Used by the script prompt builder, the queue auto-extender and the critic:

* `load_brain` / `load_bible` - tolerant JSON loaders (never raise)
* `hook_frameworks` - brain frameworks merged with built-in opener-style defaults, so hooks are not
  all "Why does ...?" questions
* `episode_digest` / `recent_openers` - last-N titles + first spoken lines for "do not repeat" lists
* `near_duplicate` - normalised token / bigram overlap used to reject repeated premises
* `critic_rubric` - min pass score / regen attempts / weights from the brain
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from zinker.config import DATA_DIR, EPISODES_FILE, SERIES_BIBLE_FILE

BRAIN_FILE = DATA_DIR / "content_brain.json"

# Opener styles that complement the brain's structural frameworks. Merged in when the brain file
# does not define them yet (the shipped content_brain.json also contains them).
DEFAULT_HOOK_FRAMEWORKS: dict[str, dict[str, Any]] = {
    "daily_relatable_snap": {
        "label": "Relatable Snap",
        "formula": "Open mid-trouble on a situation every Indian student knows, in the first 8 words. A question is allowed but never the only option.",
        "example": "Teacher says 'homework out' and my bag has become a black hole.",
        "best_for": ["daily_life_relatable"],
        "enabled": True,
    },
    "confession": {
        "label": "Confession",
        "formula": "Narrator-told admission of an embarrassing but universal habit ('He swore he had never once...', 'She told everyone she was fine...').",
        "example": "He promised he was two minutes away while still wearing his pyjamas.",
        "best_for": ["daily_life_relatable", "cringe_tease"],
        "enabled": True,
    },
    "pov_scene": {
        "label": "POV Scene",
        "formula": "Start with 'POV:' then the exact painful/funny moment, present tense.",
        "example": "POV: the teacher says 'you, last bench, come solve it'.",
        "best_for": ["daily_life_relatable", "cringe_tease", "comedy_slapstick"],
        "enabled": True,
    },
    "contradiction": {
        "label": "Contradiction",
        "formula": "State a confident claim and immediately undercut it ('He said he studied nothing. He scored 98.').",
        "example": "Everyone swears they studied nothing, and somehow the topper cried at 94.",
        "best_for": ["cringe_tease", "daily_life_relatable"],
        "enabled": True,
    },
    "number_hook": {
        "label": "Number Hook",
        "formula": "Lead with a specific, slightly absurd number ('7 alarms', '97/100 vs 36/100', '11 unread messages').",
        "example": "Seven alarms, one snooze button, zero chance of waking up.",
        "best_for": ["daily_life_relatable", "comedy_slapstick"],
        "enabled": True,
    },
    "cliffhanger_open": {
        "label": "Cliffhanger Open",
        "formula": "Start at the worst possible second, before the cause is explained ('The bill landed and every phone died at once.').",
        "example": "The bill landed on the table, and three phones lost network together.",
        "best_for": ["comedy_slapstick", "cringe_tease"],
        "enabled": True,
    },
    "statement_snap": {
        "label": "Bold Statement",
        "formula": "A short, flat, confident declaration of an unfair truth. No question mark needed.",
        "example": "Every group has one friend who owes everyone money and remembers everyone else's.",
        "best_for": ["cringe_tease", "daily_life_relatable"],
        "enabled": True,
    },
    "dialogue_open": {
        "label": "Dialogue Open",
        "formula": "Start inside a line of dialogue, as if the viewer walked in mid-argument.",
        "example": "'I will pay you back tomorrow,' he said, for the ninth tomorrow in a row.",
        "best_for": ["cringe_tease", "comedy_slapstick"],
        "enabled": True,
    },
    "contrast_gag": {
        "label": "Split Contrast Gag",
        "formula": "Put two opposite reactions side by side in the same beat (dramatic panic vs deadpan victory).",
        "example": "Class topper cries over 97/100 while the back bench dances over 36.",
        "best_for": ["comedy_slapstick", "daily_life_relatable", "cringe_tease"],
        "enabled": True,
    },
    "friend_roast_snap": {
        "label": "Friendly Cringe & Roast",
        "formula": "Spotlight a fake-confident habit every best friend has, expose it playfully, make people tag that friend.",
        "example": "Typing 'I'm right outside' while still under the blanket at 9:05.",
        "best_for": ["cringe_tease", "daily_life_relatable"],
        "enabled": True,
    },
    "rule_of_three_twist": {
        "label": "Rule of Three Escalation",
        "formula": "Try something twice with rising absurdity, pause on a reaction, flip on the third.",
        "example": "A pillow flies out, then a duck, and the homework was in the front pocket.",
        "best_for": ["comedy_slapstick"],
        "enabled": True,
    },
    "wonder_flip": {
        "label": "Wonder-Flip Twist",
        "formula": "Turn an accidental goof into an unexpected clever win or a warm punchline.",
        "example": "The upside-down umbrella becomes a rescue raft.",
        "best_for": ["comedy_slapstick", "daily_life_relatable"],
        "enabled": True,
    },
}

DEFAULT_BANNED_CLICHES: tuple[str, ...] = (
    "hello friends",
    "welcome back to our channel",
    "today we are going to",
    "in this video",
    "don't forget to like and subscribe",
    "have you ever noticed",
    "tag a friend who",
    "moral of the story",
    "let's dive in",
)

TRACK_KEYS = ("daily_short", "cringe_tease", "comedy_long")
TRACK_TO_SERIES = {
    "daily_short": "daily_life_relatable",
    "cringe_tease": "cringe_tease",
    "comedy_long": "comedy_slapstick",
}

_STOP = frozenset(
    "a an the and or but of to in on at for with from by as is are was were be been being it its this that these those "
    "you your yours my me we our us they their them he she his her him i when why what who how do does did doing done "
    "just still every always never one more most so than then there here up out into over".split()
)


def _load_json(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def load_brain(cfg: Any | None = None) -> dict[str, Any]:
    path = getattr(getattr(cfg, "paths", None), "content_brain_file", None) or BRAIN_FILE
    data = _load_json(Path(path), {})
    return data if isinstance(data, dict) else {}


def load_bible(cfg: Any | None = None) -> dict[str, Any]:
    data_dir = getattr(getattr(cfg, "paths", None), "data_dir", None)
    path = (Path(data_dir) / "series_bible.json") if data_dir else SERIES_BIBLE_FILE
    data = _load_json(path, {})
    return data if isinstance(data, dict) else {}


def load_episodes_doc(cfg: Any | None = None) -> dict[str, Any]:
    path = getattr(getattr(cfg, "paths", None), "episodes_file", None) or EPISODES_FILE
    data = _load_json(Path(path), {})
    return data if isinstance(data, dict) else {}


def hook_frameworks(brain: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Brain frameworks (authoritative, incl. analytics) + defaults for any style missing from the brain."""
    merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in DEFAULT_HOOK_FRAMEWORKS.items()}
    raw = (brain or {}).get("hook_frameworks")
    if isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, dict):
                base = merged.get(key, {})
                base.update({k: v for k, v in val.items()})
                merged[key] = base
    return {k: v for k, v in merged.items() if v.get("enabled", True)}


def banned_cliches(brain: dict[str, Any] | None) -> list[str]:
    out: list[str] = []
    for item in list((brain or {}).get("banned_cliches") or []) + list(DEFAULT_BANNED_CLICHES):
        txt = str(item).strip()
        if txt and txt.lower() not in {o.lower() for o in out}:
            out.append(txt)
    return out


def winning_patterns(brain: dict[str, Any] | None, limit: int = 8) -> list[str]:
    pats = [str(p).strip() for p in ((brain or {}).get("winning_patterns") or []) if str(p).strip()]
    return pats[:limit]


def critic_rubric(brain: dict[str, Any] | None) -> dict[str, Any]:
    """Return `{min_pass_score, max_regen_attempts, weights}` honouring the brain's `critic_rubric`."""
    raw = (brain or {}).get("critic_rubric") if isinstance((brain or {}).get("critic_rubric"), dict) else {}
    try:
        min_pass = int(raw.get("min_pass_score", 84))
    except (TypeError, ValueError):
        min_pass = 84
    try:
        max_regen = int(raw.get("max_regen_attempts", 1))
    except (TypeError, ValueError):
        max_regen = 1
    weights = raw.get("weights") if isinstance(raw.get("weights"), dict) else {}
    return {
        "min_pass_score": max(0, min(100, min_pass)),
        "max_regen_attempts": max(0, min(3, max_regen)),
        "weights": {str(k): float(v) for k, v in weights.items() if isinstance(v, (int, float))},
    }


# ---------------------------------------------------------------------------
# Episode history + near-duplicate detection
# ---------------------------------------------------------------------------


def _first_spoken_line(ep: dict[str, Any]) -> str:
    story = ep.get("story_override")
    if isinstance(story, dict):
        scenes = story.get("scenes")
        if isinstance(scenes, list) and scenes and isinstance(scenes[0], dict):
            line = str(scenes[0].get("narration") or "").strip()
            if line:
                return line
        if story.get("hook"):
            return str(story["hook"]).strip()
    return str(ep.get("hook") or ep.get("hook_line") or "").strip()


def episode_digest(episodes: list[dict[str, Any]], n: int = 40) -> list[dict[str, Any]]:
    """Last `n` episodes (by episode_id) as `{id, title, opener, framework, track}` (all ids if fewer)."""
    rows: list[dict[str, Any]] = []
    for ep in episodes or []:
        if not isinstance(ep, dict):
            continue
        try:
            eid = int(ep.get("episode_id") or 0)
        except (TypeError, ValueError):
            continue
        title = str(ep.get("title") or "").strip()
        if not title:
            continue
        rows.append(
            {
                "id": eid,
                "title": title,
                "opener": _first_spoken_line(ep),
                "framework": str(ep.get("hook_framework") or ""),
                "track": str(ep.get("runtime_mode") or ""),
                "status": str(ep.get("status") or ""),
            }
        )
    rows.sort(key=lambda r: r["id"])
    return rows[-max(1, n):]


def recent_openers(episodes: list[dict[str, Any]], n: int = 15) -> list[str]:
    return [r["opener"] for r in episode_digest(episodes, n) if r["opener"]]


def tokens(text: Any) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("’", "'").replace("'", ""))
    out: list[str] = []
    for t in toks:
        if t in _STOP or len(t) < 2:
            continue
        if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def _bigrams(toks: list[str]) -> set[tuple[str, str]]:
    return set(zip(toks, toks[1:]))


def similarity(a: Any, b: Any) -> float:
    """0..1 overlap score: max of token Jaccard, bigram Jaccard and subset containment."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    inter = len(sa & sb)
    jac = inter / max(1, len(sa | sb))
    contain = inter / max(1, min(len(sa), len(sb))) if min(len(sa), len(sb)) >= 3 else 0.0
    ba, bb = _bigrams(ta), _bigrams(tb)
    bj = len(ba & bb) / max(1, len(ba | bb)) if ba and bb else 0.0
    return max(jac, bj * 1.2, contain * 0.9)


def near_duplicate(
    candidate: Any,
    existing: list[Any],
    *,
    threshold: float = 0.62,
) -> tuple[bool, float, str]:
    """Return `(is_dup, best_score, matched_text)` against every text in `existing`."""
    best = 0.0
    best_txt = ""
    for old in existing:
        sc = similarity(candidate, old)
        if sc > best:
            best, best_txt = sc, str(old)
    return best >= threshold, round(best, 3), best_txt


def bible_digest(bible: dict[str, Any] | None, max_chars: int = 1800) -> str:
    """Compact human-readable bible summary for prompts (never includes character proper names)."""
    b = bible or {}
    lines: list[str] = []
    for key in ("positioning", "audience", "tone", "logline"):
        val = b.get(key)
        if isinstance(val, str) and val.strip():
            lines.append(f"{key.title()}: {val.strip()}")
    chars = b.get("characters")
    if isinstance(chars, list):
        parts = []
        for c in chars:
            if not isinstance(c, dict):
                continue
            role = c.get("role_id") or c.get("archetype") or ""
            pers = c.get("personality") or ""
            if role and pers:
                parts.append(f"{role}: {pers}")
        if parts:
            lines.append("Recurring cast (roles, never names): " + " | ".join(parts))
    for key in ("comedy_rules", "content_rules", "settings_bank"):
        val = b.get(key)
        if isinstance(val, list) and val:
            lines.append(f"{key.replace('_', ' ').title()}: " + "; ".join(str(v) for v in val[:12]))
    text = "\n".join(lines)
    from zinker.name_scrub import scrub_multiline

    text = scrub_multiline(text)
    return text[:max_chars]


__all__ = [
    "BRAIN_FILE",
    "DEFAULT_HOOK_FRAMEWORKS",
    "TRACK_KEYS",
    "TRACK_TO_SERIES",
    "banned_cliches",
    "bible_digest",
    "critic_rubric",
    "episode_digest",
    "hook_frameworks",
    "load_bible",
    "load_brain",
    "load_episodes_doc",
    "near_duplicate",
    "recent_openers",
    "similarity",
    "tokens",
    "winning_patterns",
]
