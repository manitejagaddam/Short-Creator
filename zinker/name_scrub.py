"""Single source of truth for Zinker's "no character proper names" rule.

Public Zinker metadata (titles, descriptions, tags, captions, comments, playlist names)
must NEVER contain character proper names. Historically three divergent ban lists existed
(`metadata_builder._strip_names`, `story_engine._NAME_BAN_RE`, `insights_engine.BANNED_CHARACTER_NAMES`).
This module is the one superset list plus the matching rules.

Matching rules (context-aware so ordinary words survive):

* ``ALWAYS_BANNED`` names are unambiguous (``Zink``, role ids such as ``MainDoodle`` and common
  human first names). They are scrubbed in any letter case.
* ``AMBIGUOUS_WORD_NAMES`` (``Plum``, ``Boing``, ``Pebble``, ``Spark``, ``Zen``) are also normal
  English words ("a spark of joy", "zen mode", "plum jam", "BOING!"). They are treated as a
  character name only when written Capitalised (``Plum``) and not as an obvious ordinary-word
  usage ("Spark of joy", "Plum cake", "Zen garden"). Lower-case and ALL-CAPS sound-effect
  usages are left untouched. A capitalised possessive (``Plum's``) is always a character.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

ALWAYS_BANNED: tuple[str, ...] = (
    "Zink",
    "Zinks",
    "Zinky",
    "MainDoodle",
    "CalmFriend",
    "HyperFriend",
    "ChillFriend",
    "InventorFriend",
    # human first names that have shown up in LLM drafts / the legacy insights ban list
    "Tim",
    "Sarah",
    "Rohan",
    "Priya",
    "Aarav",
    "Meera",
    "Rahul",
    "Rohit",
    "Amit",
    "Neha",
    "Ananya",
    "Aditi",
    "Arjun",
    "Kabir",
    "Ishaan",
    "Riya",
    "Sneha",
    "Karan",
    "Vikram",
    "Pooja",
    "Ankit",
    "Anjali",
    "Kavya",
    "Aryan",
    "Siddharth",
    "Nikhil",
    "Sameer",
    "Divya",
)

AMBIGUOUS_WORD_NAMES: tuple[str, ...] = ("Plum", "Boing", "Pebble", "Spark", "Zen")

# Backward-compatible superset (what insights_engine.BANNED_CHARACTER_NAMES used to expose)
BANNED_CHARACTER_NAMES: tuple[str, ...] = (
    "Zink",
    "Plum",
    "Boing",
    "Pebble",
    "Spark",
    "Zen",
    "Tim",
    "Sarah",
    "Rohan",
    "Priya",
    "Aarav",
    "Meera",
    *[n for n in ALWAYS_BANNED if n not in {"Zink", "Tim", "Sarah", "Rohan", "Priya", "Aarav", "Meera"}],
)

# Words that follow a Capitalised ambiguous name when it is plainly the ordinary English word
# ("Spark of joy", "Plum cake", "Zen garden") even at the start of a sentence.
_ORDINARY_FOLLOWERS: dict[str, frozenset[str]] = {
    "spark": frozenset({"of", "plug", "plugs", "joy"}),
    "plum": frozenset({"cake", "jam", "pudding", "tomato", "tomatoes", "sauce", "tree", "juice", "wine", "pie", "chutney"}),
    "pebble": frozenset({"beach", "path", "bed", "stone", "stones"}),
    "zen": frozenset({"garden", "mode", "master", "like", "moment", "moments", "vibes", "vibe", "state", "monk", "of"}),
    "boing": frozenset(),
}

_ROLE_REPLACEMENT = "my friend"

_PROMPT_CONTROL_RE = re.compile(
    r"(?:ignore\s+(?:all|any|the\s+)?(?:previous|prior|above)\s+instructions?|"
    r"disregard\s+(?:all|any|the\s+)?(?:previous|prior|above)\s+instructions?|"
    r"override\s+(?:system|all)\s+(?:rules?|instructions?)|"
    r"<\|?(?:im_start|im_end|system|assistant|developer|user)\|?>|"
    r"(?:^|\s)(?:system|developer|assistant)\s*:)",
    flags=re.IGNORECASE,
)


def sanitize_prompt_data(
    text: Any,
    *,
    role_fallback: str = _ROLE_REPLACEMENT,
    max_len: int = 400,
) -> str:
    """Clean untrusted user/comment/external text before embedding as delimited LLM data."""
    raw = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or ""))
    cleaned = _PROMPT_CONTROL_RE.sub(" ", raw)
    cleaned = scrub_text(cleaned, role_fallback, collapse_ws=True)
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned

_APOS = "['\u2019]"
_ALWAYS_RE = re.compile(
    r"\b(?:" + "|".join(sorted((re.escape(n) for n in ALWAYS_BANNED), key=len, reverse=True)) + r")(?P<poss>" + _APOS + r"s)?\b",
    flags=re.IGNORECASE,
)
_AMBIG_RE = re.compile(
    r"\b(?P<name>" + "|".join(AMBIGUOUS_WORD_NAMES) + r")(?P<poss>" + _APOS + r"s)?\b",
    flags=re.IGNORECASE,
)
_NEXT_WORD_RE = re.compile(r"\s+([A-Za-z]+)")


def _is_character_usage(text: str, m: re.Match[str]) -> bool:
    """Decide whether an ambiguous-word match is a character name (True) or an ordinary word."""
    token = m.group("name")
    low = token.lower()
    if token.islower():
        # Lower-case word ("a spark of joy", "plum jam") -> ordinary English word, not a character name.
        return False
    if m.group("poss"):
        return True  # Capitalised or ALL-CAPS possessive ("Plum's", "PLUM'S") is always a character

    end = m.end("name")
    nm = _NEXT_WORD_RE.match(text, end)
    next_word = nm.group(1).lower() if nm else ""
    return next_word not in _ORDINARY_FOLLOWERS.get(low, frozenset())


def _replace_ambiguous(text: str, role: str) -> str:
    def _sub(m: re.Match[str]) -> str:
        if not _is_character_usage(text, m):
            return m.group(0)
        return f"{role}'s" if m.group("poss") else role

    return _AMBIG_RE.sub(_sub, text)


def find_names(text: Any) -> list[str]:
    """Return the character-name tokens found in `text` (context-aware); empty list if clean."""
    raw = str(text or "")
    if not raw:
        return []
    hits = [m.group(0) for m in _ALWAYS_RE.finditer(raw)]
    hits.extend(m.group(0) for m in _AMBIG_RE.finditer(raw) if _is_character_usage(raw, m))
    return hits


def has_name(text: Any) -> bool:
    return bool(find_names(text))


def scrub_text(text: Any, role_fallback: str = _ROLE_REPLACEMENT, *, collapse_ws: bool = True) -> str:
    """Replace character proper names with `role_fallback` (default "my friend").

    Possessives become ``"<role>'s"``. If `role_fallback` is empty the name is simply removed.
    """
    raw = str(text or "")
    if not raw:
        return ""
    role = role_fallback if role_fallback is not None else _ROLE_REPLACEMENT
    role_poss = f"{role}'s" if role else ""

    def _always(m: re.Match[str]) -> str:
        return role_poss if m.group("poss") else role

    out = _ALWAYS_RE.sub(_always, raw)
    out = _replace_ambiguous(out, role)
    if collapse_ws:
        out = re.sub(r"[ \t]{2,}", " ", out)
        if not role:
            out = re.sub(r" +([,.!?;:])", r"\1", out)
        out = out.strip()
    return out


def scrub_multiline(text: Any, role_fallback: str = _ROLE_REPLACEMENT) -> str:
    """Scrub each line independently (keeps line breaks for descriptions/captions)."""
    return "\n".join(scrub_text(line, role_fallback) for line in str(text or "").splitlines()).strip()


def scrub_list(items: Iterable[Any] | None, role_fallback: str = _ROLE_REPLACEMENT) -> list[str]:
    out: list[str] = []
    for item in items or []:
        cleaned = scrub_text(item, role_fallback)
        if cleaned:
            out.append(cleaned)
    return out


class NameLeakError(ValueError):
    """Raised by `assert_nameless` when a public field still contains a character name."""


_PUBLIC_TEXT_KEYS = (
    "youtube_title",
    "youtube_description",
    "instagram_caption",
    "facebook_caption",
    "youtube_comment_cta",
    "comment_cta",
    "playlist_name",
    "title",
    "description",
    "caption",
    "hook",
)
_PUBLIC_LIST_KEYS = ("youtube_tags", "hashtags", "tags")


def assert_nameless(meta: Mapping[str, Any], *, keys: Iterable[str] | None = None) -> None:
    """Raise `NameLeakError` if any public metadata field (title/description/tags/captions/...) holds a name."""
    problems: list[str] = []
    text_keys = tuple(keys) if keys is not None else _PUBLIC_TEXT_KEYS
    for key in text_keys:
        val = meta.get(key)
        if isinstance(val, str) and val:
            hits = find_names(val)
            if hits:
                problems.append(f"{key}: {sorted(set(h.lower() for h in hits))}")
    for key in _PUBLIC_LIST_KEYS:
        val = meta.get(key)
        if isinstance(val, (list, tuple)):
            for item in val:
                hits = find_names(item)
                if hits:
                    problems.append(f"{key}: {sorted(set(h.lower() for h in hits))}")
                    break
    if problems:
        raise NameLeakError("Character name leaked into public metadata -> " + "; ".join(problems))


def scrub_metadata_dict(meta: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `meta` with every public text/list field scrubbed (non-public keys untouched)."""
    out = dict(meta)
    for key in _PUBLIC_TEXT_KEYS:
        val = out.get(key)
        if isinstance(val, str) and val:
            out[key] = scrub_multiline(val)
    for key in _PUBLIC_LIST_KEYS:
        val = out.get(key)
        if isinstance(val, (list, tuple)):
            out[key] = scrub_list(val)
    return out


# Episode-level overrides and public prose fields that core/runner.py publishes or syncs to Supabase.
EPISODE_OVERRIDE_TEXT_FIELDS = (
    "youtube_title",
    "youtube_description",
    "instagram_caption",
    "facebook_caption",
    "youtube_comment_cta",
    "comment_cta",
    "playlist_name",
    "title",
    "hook",
    "hook_line",
    "problem",
    "twist",
    "lesson",
    "next_tease",
)


def scrub_episode_overrides(ep: dict[str, Any]) -> list[str]:
    """Scrub public override and prose fields on an episode dict IN PLACE; return the list of fields changed."""
    changed: list[str] = []
    for key in EPISODE_OVERRIDE_TEXT_FIELDS:
        val = ep.get(key)
        if isinstance(val, str) and val:
            cleaned = scrub_multiline(val)
            if cleaned != val:
                ep[key] = cleaned
                changed.append(key)
    for list_key in ("youtube_tags", "escalation"):
        items = ep.get(list_key)
        if isinstance(items, list) and items:
            cleaned_items = scrub_list(items)
            if cleaned_items != [str(t) for t in items]:
                ep[list_key] = cleaned_items
                changed.append(list_key)
    return changed


__all__ = [
    "ALWAYS_BANNED",
    "AMBIGUOUS_WORD_NAMES",
    "BANNED_CHARACTER_NAMES",
    "EPISODE_OVERRIDE_TEXT_FIELDS",
    "NameLeakError",
    "assert_nameless",
    "find_names",
    "has_name",
    "sanitize_prompt_data",
    "scrub_episode_overrides",
    "scrub_list",
    "scrub_metadata_dict",
    "scrub_multiline",
    "scrub_text",
]
