"""Reusable brain-generated & cached SVG object library for Zinker Stickman Storytime.

Stores and reuses kid-safe, `#FCFBF7`-haloed `#111318`-ink SVG animals and stage
objects under `stickman/assets/objects/<slug>.svg` with metadata in
`stickman/assets/objects/catalog.json`.

On cache miss, optionally queries the isolated Zinker brain LLM
(`ZINKER_GROQ_API_KEY`, fallback `ZINKER_GEMINI_API_KEY`) to synthesize a clean
reusable SVG `<g>` centered at `(0, 0)`, sanitizes it strictly, and persists it
to disk so every subsequent story reuses it without extra LLM calls.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

from stickman.config import STICKMAN_ROOT, get_zinker_setting, load_zinker_env

ASSETS_OBJECTS_DIR = STICKMAN_ROOT / "assets" / "objects"
CATALOG_PATH = ASSETS_OBJECTS_DIR / "catalog.json"

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

INK = "#111318"
CREAM = "#FCFBF7"

_OBJECT_ALIASES: dict[str, str] = {
    "bunny": "rabbit",
    "hare": "rabbit",
    "duckling": "duck",
    "dog": "puppy",
    "doggy": "puppy",
    "cat": "kitten",
    "kitty": "kitten",
    "bluebird": "bird",
    "chick": "bird",
    "pillow": "cushion",
    "soft_cushion": "cushion",
    "stump": "tree_stump",
    "log": "tree_stump",
    "spaceship": "rocket",
    "lamp": "lantern",
    "bullhorn": "megaphone",
    "can": "watering_can",
}

_SAFE_TAGS = frozenset({
    "g",
    "path",
    "circle",
    "ellipse",
    "rect",
    "polygon",
    "polyline",
    "line",
})

_UNSAFE_TAG_RE = re.compile(
    r"<\s*(script|style|foreignobject|iframe|object|embed|image|use|audio|video|animate|set)\b[^>]*>.*?</\s*\1\s*>|"
    r"<\s*(script|style|foreignobject|iframe|object|embed|image|use|audio|video|animate|set)\b[^>]*/>",
    re.IGNORECASE | re.DOTALL,
)
_ON_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_URI_ATTR_RE = re.compile(r"(?:javascript|data|vbscript)\s*:", re.IGNORECASE)
_ANY_TAG_RE = re.compile(r"<(/?)([a-zA-Z0-9:_-]+)([^>]*)>", re.DOTALL)

_MEMORY_CACHE: dict[str, str] = {}


def _halo_wrap(body_svg: str, halo_paths: list[str]) -> str:
    halo = "".join(
        f'<path d="{d}" fill="{CREAM}" stroke="{CREAM}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>'
        for d in halo_paths
    )
    return f'<g class="zinker-obj"><g>{halo}</g><g>{body_svg}</g></g>'


# 20 clean, expressive, kid-safe SVG templates centered at (0, 0)
_SEED_TEMPLATES: dict[str, tuple[str, str]] = {
    "duck": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="0" cy="-22" rx="28" ry="20" fill="#FFE066" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="18" cy="-46" r="15" fill="#FFE066" stroke="{INK}" stroke-width="6.5"/>'
            f'<polygon points="30,-48 44,-43 30,-38" fill="#FF9F43" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<circle cx="22" cy="-49" r="3.2" fill="{INK}"/>'
            f'<path d="M -8 -26 Q 4 -18 -6 -10" fill="none" stroke="{INK}" stroke-width="5" stroke-linecap="round"/>'
            f'<path d="M -8 -2 L -8 6 M 8 -2 L 8 6" stroke="#FF9F43" stroke-width="5.5" stroke-linecap="round"/>',
            ["M -28 -22 A 28 20 0 1 0 28 -22 A 28 20 0 1 0 -28 -22 Z", "M 3 -46 A 15 15 0 1 0 33 -46 A 15 15 0 1 0 3 -46 Z"],
        ),
    ),
    "rabbit": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="-10" cy="-74" rx="7" ry="20" fill="#FFFFFF" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="10" cy="-74" rx="7" ry="20" fill="#FFFFFF" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="-10" cy="-74" rx="3" ry="12" fill="#FFB8C6"/>'
            f'<ellipse cx="10" cy="-74" rx="3" ry="12" fill="#FFB8C6"/>'
            f'<ellipse cx="0" cy="-22" rx="22" ry="22" fill="#FFFFFF" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="0" cy="-48" r="17" fill="#FFFFFF" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="-6" cy="-50" r="3" fill="{INK}"/><circle cx="6" cy="-50" r="3" fill="{INK}"/>'
            f'<path d="M -4 -42 Q 0 -38 4 -42" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
            f'<circle cx="-22" cy="-16" r="7" fill="#FFFFFF" stroke="{INK}" stroke-width="5.5"/>',
            ["M -22 -22 A 22 22 0 1 0 22 -22 A 22 22 0 1 0 -22 -22 Z", "M -17 -48 A 17 17 0 1 0 17 -48 A 17 17 0 1 0 -17 -48 Z"],
        ),
    ),
    "frog": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="0" cy="-18" rx="28" ry="18" fill="#7ED957" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="-13" cy="-37" r="9" fill="#7ED957" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="13" cy="-37" r="9" fill="#7ED957" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="-13" cy="-38" r="3.5" fill="{INK}"/><circle cx="13" cy="-38" r="3.5" fill="{INK}"/>'
            f'<path d="M -14 -16 Q 0 -6 14 -16" fill="none" stroke="{INK}" stroke-width="5" stroke-linecap="round"/>'
            f'<path d="M -26 -6 L -34 2 M 26 -6 L 34 2" stroke="{INK}" stroke-width="6" stroke-linecap="round"/>',
            ["M -28 -18 A 28 18 0 1 0 28 -18 A 28 18 0 1 0 -28 -18 Z"],
        ),
    ),
    "puppy": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="-2" cy="-18" rx="24" ry="16" fill="#F4C089" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="14" cy="-42" r="17" fill="#F4C089" stroke="{INK}" stroke-width="6.5"/>'
            f'<ellipse cx="2" cy="-38" rx="6" ry="12" fill="#C9874D" stroke="{INK}" stroke-width="5"/>'
            f'<ellipse cx="26" cy="-38" rx="6" ry="12" fill="#C9874D" stroke="{INK}" stroke-width="5"/>'
            f'<circle cx="10" cy="-45" r="3" fill="{INK}"/><circle cx="21" cy="-45" r="3" fill="{INK}"/>'
            f'<circle cx="16" cy="-38" r="3.5" fill="{INK}"/>'
            f'<path d="M -26 -24 Q -36 -38 -30 -44" fill="none" stroke="{INK}" stroke-width="6" stroke-linecap="round"/>'
            f'<path d="M -14 -4 L -14 4 M 10 -4 L 10 4" stroke="{INK}" stroke-width="6" stroke-linecap="round"/>',
            ["M -26 -18 A 24 16 0 1 0 22 -18 A 24 16 0 1 0 -26 -18 Z", "M -3 -42 A 17 17 0 1 0 31 -42 A 17 17 0 1 0 -3 -42 Z"],
        ),
    ),
    "kitten": (
        "animal",
        _halo_wrap(
            f'<polygon points="-16,-56 -8,-74 0,-58" fill="#FFD1B3" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<polygon points="4,-58 14,-74 20,-56" fill="#FFD1B3" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<ellipse cx="-2" cy="-18" rx="21" ry="16" fill="#FFD1B3" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="4" cy="-44" r="16" fill="#FFD1B3" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="-1" cy="-46" r="2.8" fill="{INK}"/><circle cx="10" cy="-46" r="2.8" fill="{INK}"/>'
            f'<path d="M 1 -38 Q 4.5 -35 8 -38" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
            f'<path d="M -22 -18 Q -38 -32 -32 -46" fill="none" stroke="{INK}" stroke-width="6" stroke-linecap="round"/>',
            ["M -23 -18 A 21 16 0 1 0 19 -18 A 21 16 0 1 0 -23 -18 Z", "M -12 -44 A 16 16 0 1 0 20 -44 A 16 16 0 1 0 -12 -44 Z"],
        ),
    ),
    "bird": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="0" cy="-18" rx="20" ry="15" fill="#74C7F7" stroke="{INK}" stroke-width="6.5"/>'
            f'<path d="M -18 -20 L -34 -28 L -28 -14 Z" fill="#52B2EB" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<polygon points="18,-22 30,-17 18,-12" fill="#FFD166" stroke="{INK}" stroke-width="5" stroke-linejoin="round"/>'
            f'<circle cx="10" cy="-22" r="3" fill="{INK}"/>'
            f'<path d="M -6 -22 Q 4 -34 10 -20" fill="#A9E0FF" stroke="{INK}" stroke-width="5" stroke-linecap="round"/>',
            ["M -20 -18 A 20 15 0 1 0 20 -18 A 20 15 0 1 0 -20 -18 Z"],
        ),
    ),
    "butterfly": (
        "animal",
        _halo_wrap(
            f'<ellipse cx="-18" cy="-16" rx="18" ry="14" fill="#FFB3C6" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="18" cy="-16" rx="18" ry="14" fill="#FFB3C6" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="-14" cy="4" rx="13" ry="11" fill="#BDE0FE" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="14" cy="4" rx="13" ry="11" fill="#BDE0FE" stroke="{INK}" stroke-width="6"/>'
            f'<rect x="-4" y="-22" width="8" height="34" rx="4" fill="{INK}"/>'
            f'<path d="M -2 -22 Q -10 -34 -16 -32 M 2 -22 Q 10 -34 16 -32" fill="none" stroke="{INK}" stroke-width="4.5" stroke-linecap="round"/>',
            ["M -36 -16 A 18 14 0 1 0 0 -16 A 18 14 0 1 0 36 -16 A 18 14 0 1 0 0 -16 Z"],
        ),
    ),
    "ant": (
        "animal",
        _halo_wrap(
            f'<circle cx="-22" cy="-12" r="11" fill="#D97757" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="0" cy="-14" r="9" fill="#D97757" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="20" cy="-18" r="11" fill="#D97757" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="24" cy="-21" r="2.6" fill="{INK}"/>'
            f'<path d="M 22 -28 Q 28 -38 34 -36 M 16 -28 Q 18 -38 24 -38" fill="none" stroke="{INK}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<path d="M -8 -6 L -14 4 M 0 -6 L 0 4 M 8 -6 L 14 4" stroke="{INK}" stroke-width="5" stroke-linecap="round"/>',
            ["M -33 -12 A 11 11 0 1 0 -11 -12 A 11 11 0 1 0 -33 -12 Z", "M 9 -18 A 11 11 0 1 0 31 -18 A 11 11 0 1 0 9 -18 Z"],
        ),
    ),
    "squirrel": (
        "animal",
        _halo_wrap(
            f'<path d="M -12 -10 Q -44 -20 -38 -54 Q -32 -76 -12 -64 Q -4 -52 -14 -32" fill="#D48C56" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<ellipse cx="2" cy="-18" rx="16" ry="17" fill="#E3A472" stroke="{INK}" stroke-width="6.5"/>'
            f'<circle cx="8" cy="-42" r="14" fill="#E3A472" stroke="{INK}" stroke-width="6.5"/>'
            f'<polygon points="2,-54 6,-64 11,-54" fill="#E3A472" stroke="{INK}" stroke-width="5"/>'
            f'<circle cx="13" cy="-44" r="2.8" fill="{INK}"/>',
            ["M -38 -54 Q -44 -20 -12 -10 L 18 -18 A 16 17 0 1 0 -6 -38 Z"],
        ),
    ),
    "turtle": (
        "animal",
        _halo_wrap(
            f'<path d="M -28 -8 A 28 24 0 0 1 28 -8 Z" fill="#63B76C" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<circle cx="34" cy="-16" r="10" fill="#9AE08E" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="37" cy="-18" r="2.6" fill="{INK}"/>'
            f'<path d="M -16 -6 L -16 4 M 16 -6 L 16 4" stroke="#9AE08E" stroke-width="6.5" stroke-linecap="round"/>'
            f'<path d="M -12 -22 L 0 -10 L 12 -22" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>',
            ["M -28 -8 A 28 24 0 0 1 28 -8 Z"],
        ),
    ),
    "kite": (
        "object",
        _halo_wrap(
            f'<polygon points="0,-46 32,-6 0,34 -32,-6" fill="#74C7F7" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<line x1="0" y1="-46" x2="0" y2="34" stroke="{INK}" stroke-width="4.5"/>'
            f'<line x1="-32" y1="-6" x2="32" y2="-6" stroke="{INK}" stroke-width="4.5"/>'
            f'<path d="M 0 34 Q -14 50 4 64 Q 16 74 0 86" fill="none" stroke="{INK}" stroke-width="4.5" stroke-linecap="round"/>',
            ["M 0 -46 L 32 -6 L 0 34 L -32 -6 Z"],
        ),
    ),
    "cushion": (
        "object",
        _halo_wrap(
            f'<rect x="-48" y="-26" width="96" height="32" rx="16" fill="#FFA987" stroke="{INK}" stroke-width="7"/>'
            f'<path d="M -28 -18 Q 0 -10 28 -18" fill="none" stroke="#FFFFFF" stroke-width="4" stroke-linecap="round" opacity="0.75"/>'
            f'<circle cx="-46" cy="-10" r="6" fill="#FF7B54" stroke="{INK}" stroke-width="4.5"/>'
            f'<circle cx="46" cy="-10" r="6" fill="#FF7B54" stroke="{INK}" stroke-width="4.5"/>',
            ["M -32 -26 H 32 A 16 16 0 0 1 48 -10 A 16 16 0 0 1 32 6 H -32 A 16 16 0 0 1 -48 -10 A 16 16 0 0 1 -32 -26 Z"],
        ),
    ),
    "balloon": (
        "object",
        _halo_wrap(
            f'<ellipse cx="0" cy="-42" rx="26" ry="32" fill="#FF8FA3" stroke="{INK}" stroke-width="6.5"/>'
            f'<path d="M -10 -58 Q -16 -46 -12 -36" fill="none" stroke="#FFFFFF" stroke-width="4.5" stroke-linecap="round"/>'
            f'<polygon points="-5,-10 5,-10 0,-3" fill="#FF8FA3" stroke="{INK}" stroke-width="4.5" stroke-linejoin="round"/>'
            f'<path d="M 0 -3 Q -8 18 4 36 Q 10 48 0 60" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>',
            ["M -26 -42 A 26 32 0 1 0 26 -42 A 26 32 0 1 0 -26 -42 Z"],
        ),
    ),
    "skateboard": (
        "object",
        _halo_wrap(
            f'<rect x="-46" y="-18" width="92" height="12" rx="6" fill="#70D6FF" stroke="{INK}" stroke-width="6"/>'
            f'<circle cx="-26" cy="-2" r="7" fill="#FFE066" stroke="{INK}" stroke-width="5"/>'
            f'<circle cx="26" cy="-2" r="7" fill="#FFE066" stroke="{INK}" stroke-width="5"/>',
            ["M -46 -18 H 46 V -6 H -46 Z"],
        ),
    ),
    "rocket": (
        "object",
        _halo_wrap(
            f'<path d="M -18 -20 L -28 2 L -14 -4 Z" fill="#FF6B6B" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<path d="M 18 -20 L 28 2 L 14 -4 Z" fill="#FF6B6B" stroke="{INK}" stroke-width="5.5" stroke-linejoin="round"/>'
            f'<path d="M 0 -64 Q 24 -34 18 0 L -18 0 Q -24 -34 0 -64 Z" fill="#FFFFFF" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<circle cx="0" cy="-28" r="9" fill="#8ECAE6" stroke="{INK}" stroke-width="5"/>',
            ["M 0 -64 Q 24 -34 18 0 L -18 0 Q -24 -34 0 -64 Z"],
        ),
    ),
    "lantern": (
        "object",
        _halo_wrap(
            f'<path d="M -10 -52 A 10 10 0 0 1 10 -52" fill="none" stroke="{INK}" stroke-width="5" stroke-linecap="round"/>'
            f'<rect x="-18" y="-44" width="36" height="40" rx="8" fill="#FFE680" stroke="{INK}" stroke-width="6.5"/>'
            f'<rect x="-22" y="-48" width="44" height="8" rx="4" fill="#4A4E69" stroke="{INK}" stroke-width="5"/>'
            f'<rect x="-22" y="-6" width="44" height="8" rx="4" fill="#4A4E69" stroke="{INK}" stroke-width="5"/>',
            ["M -22 -48 H 22 V 2 H -22 Z"],
        ),
    ),
    "megaphone": (
        "object",
        _halo_wrap(
            f'<polygon points="-24,-22 24,-38 24,2 -24,-12" fill="#FFD166" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<line x1="-14" y1="-12" x2="-18" y2="6" stroke="{INK}" stroke-width="7" stroke-linecap="round"/>'
            f'<ellipse cx="24" cy="-18" rx="5" ry="20" fill="#FF9F43" stroke="{INK}" stroke-width="5"/>',
            ["M -24 -22 L 24 -38 L 24 2 L -24 -12 Z"],
        ),
    ),
    "watering_can": (
        "object",
        _halo_wrap(
            f'<rect x="-22" y="-36" width="40" height="34" rx="6" fill="#8ECAE6" stroke="{INK}" stroke-width="6.5"/>'
            f'<path d="M 18 -14 L 42 -32" stroke="{INK}" stroke-width="7" stroke-linecap="round"/>'
            f'<ellipse cx="44" cy="-34" rx="6" ry="9" fill="#FFE066" stroke="{INK}" stroke-width="5"/>'
            f'<path d="M -22 -30 Q -36 -30 -36 -18 Q -36 -8 -22 -8" fill="none" stroke="{INK}" stroke-width="6" stroke-linecap="round"/>',
            ["M -22 -36 H 18 V -2 H -22 Z"],
        ),
    ),
    "tree_stump": (
        "object",
        _halo_wrap(
            f'<path d="M -34 2 L -26 -38 L 26 -38 L 34 2 Q 0 8 -34 2 Z" fill="#C69268" stroke="{INK}" stroke-width="6.5" stroke-linejoin="round"/>'
            f'<ellipse cx="0" cy="-38" rx="26" ry="9" fill="#F2D3B3" stroke="{INK}" stroke-width="6"/>'
            f'<ellipse cx="0" cy="-38" rx="13" ry="4.5" fill="none" stroke="#C69268" stroke-width="3.5"/>',
            ["M -34 2 L -26 -38 L 26 -38 L 34 2 Z"],
        ),
    ),
    "rainbow": (
        "object",
        _halo_wrap(
            f'<path d="M -90 0 A 90 90 0 0 1 90 0" fill="none" stroke="#FF8FA3" stroke-width="12" stroke-linecap="round"/>'
            f'<path d="M -76 0 A 76 76 0 0 1 76 0" fill="none" stroke="#FFE066" stroke-width="12" stroke-linecap="round"/>'
            f'<path d="M -62 0 A 62 62 0 0 1 62 0" fill="none" stroke="#8CE99A" stroke-width="12" stroke-linecap="round"/>'
            f'<path d="M -48 0 A 48 48 0 0 1 48 0" fill="none" stroke="#74C7F7" stroke-width="12" stroke-linecap="round"/>',
            ["M -90 0 A 90 90 0 0 1 90 0"],
        ),
    ),
}


def normalize_object_slug(name: str | None) -> str:
    raw = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if not raw:
        return ""
    return _OBJECT_ALIASES.get(raw, raw)


def _load_catalog() -> dict[str, Any]:
    if CATALOG_PATH.is_file():
        try:
            data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("objects"), dict):
                return data
        except Exception:
            pass
    return {"version": 1, "objects": {}}


def _save_catalog(data: dict[str, Any]) -> None:
    ASSETS_OBJECTS_DIR.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sanitize_svg_fragment(raw_svg: str) -> str:
    """Strip unsafe SVG tags/attributes and enforce safe geometric `<g>` markup."""
    if not raw_svg or not isinstance(raw_svg, str):
        return ""
    cleaned = raw_svg.strip()
    if "```" in cleaned:
        cleaned = re.sub(r"```[a-zA-Z]*\s*", "", cleaned).replace("```", "").strip()

    # Extract `<g>...</g>` if wrapped inside `<svg>...</svg>`
    svg_inner = re.search(r"<svg\b[^>]*>(.*)</svg>", cleaned, re.IGNORECASE | re.DOTALL)
    if svg_inner:
        cleaned = svg_inner.group(1).strip()

    cleaned = _UNSAFE_TAG_RE.sub("", cleaned)
    cleaned = _ON_ATTR_RE.sub("", cleaned)
    if _URI_ATTR_RE.search(cleaned):
        cleaned = _URI_ATTR_RE.sub("blocked:", cleaned)

    out_parts: list[str] = []
    pos = 0
    for m in _ANY_TAG_RE.finditer(cleaned):
        if m.start() > pos:
            # Drop arbitrary text nodes inside geometric SVG
            pass
        slash, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if tag in _SAFE_TAGS:
            safe_attrs = _ON_ATTR_RE.sub("", attrs)
            out_parts.append(f"<{slash}{tag}{safe_attrs}>")
        pos = m.end()

    result = "".join(out_parts).strip()
    if not result:
        return ""
    if not result.lower().startswith("<g"):
        result = f"<g>{result}</g>"
    return result


def ensure_seeded_objects() -> dict[str, Any]:
    """Ensure all 20 built-in animal/object SVG files and `catalog.json` exist on disk."""
    ASSETS_OBJECTS_DIR.mkdir(parents=True, exist_ok=True)
    catalog = _load_catalog()
    objects_meta: dict[str, Any] = catalog.setdefault("objects", {})
    changed = False

    for slug, (category, svg_markup) in _SEED_TEMPLATES.items():
        svg_path = ASSETS_OBJECTS_DIR / f"{slug}.svg"
        if not svg_path.is_file() or svg_path.stat().st_size == 0:
            svg_path.write_text(svg_markup + "\n", encoding="utf-8")
        if slug not in objects_meta:
            objects_meta[slug] = {
                "slug": slug,
                "category": category,
                "file": f"{slug}.svg",
                "source": "seed",
                "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            }
            changed = True
        _MEMORY_CACHE.setdefault(slug, svg_markup)

    if changed or not CATALOG_PATH.is_file():
        _save_catalog(catalog)
    return catalog


def list_cached_objects() -> list[str]:
    """Return sorted list of all reusable object slugs currently cached on disk."""
    catalog = ensure_seeded_objects()
    disk_slugs = {p.stem for p in ASSETS_OBJECTS_DIR.glob("*.svg") if p.is_file()}
    return sorted(disk_slugs | set(catalog.get("objects", {}).keys()))


def _call_groq_svg(prompt: str, groq_key: str) -> str:
    """Request sanitized SVG `<g>` from Groq LLM with low reasoning effort for gpt-oss models."""
    import requests

    model = get_zinker_setting("ZINKER_GROQ_MODEL", DEFAULT_GROQ_MODEL) or DEFAULT_GROQ_MODEL
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You output ONLY valid clean SVG <g>...</g> markup."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.35,
        "max_tokens": 2400,
    }
    if "gpt-oss" in model.lower():
        payload["reasoning_effort"] = "low"

    resp = requests.post(
        GROQ_API_URL,
        headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=25,
    )
    if resp.status_code == 200:
        content = (((resp.json().get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        return sanitize_svg_fragment(content)
    return ""


def _synthesize_svg_with_llm(slug: str, scene_context: str = "") -> str:
    """Ask isolated Zinker brain LLM (`ZINKER_GROQ_API_KEY` / `ZINKER_GEMINI_API_KEY`) for SVG `<g>`."""
    load_zinker_env()
    groq_key = get_zinker_setting("ZINKER_GROQ_API_KEY", "")
    gemini_key = get_zinker_setting("ZINKER_GEMINI_API_KEY", "")
    if not groq_key and not gemini_key:
        return ""

    prompt = (
        f"Create a cute, kid-safe 2D storybook vector illustration for `{slug}` "
        f"(context: {scene_context or 'children stickman story'}). "
        f"Return ONLY a single SVG <g>...</g> centered around x=0 with bottom resting near y=0 "
        f"(width <= 120, height <= 120, y in [-110, 10]). "
        f"Use ONLY <g>, <path>, <circle>, <ellipse>, <rect>, <polygon>, <polyline>, <line>. "
        f"Use warm pastel fills, #FCFBF7 outer halo or clean #111318 ink strokes (stroke-width='6'). "
        f"No text, no <svg> wrapper, no <script>, no markdown."
    )

    try:
        import requests

        if groq_key:
            safe = _call_groq_svg(prompt, groq_key)
            if safe:
                return safe

        if gemini_key:
            g_model = get_zinker_setting("ZINKER_GEMINI_TEXT_MODEL", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={gemini_key}"
            resp = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=18,
            )
            if resp.status_code == 200:
                cands = resp.json().get("candidates") or []
                parts = (((cands[0] if cands else {}).get("content") or {}).get("parts")) or []
                text = "".join(str(p.get("text") or "") for p in parts)
                safe = sanitize_svg_fragment(text)
                if safe:
                    return safe
    except Exception:
        return ""

    return ""


def resolve_stage_object(
    name: str,
    *,
    allow_llm: bool = True,
    scene_context: str = "",
) -> str:
    """Resolve a reusable animal or stage object SVG `<g>` by slug, caching LLM hits permanently."""
    slug = normalize_object_slug(name)
    if not slug:
        return ""

    if slug in _MEMORY_CACHE:
        return _MEMORY_CACHE[slug]

    ensure_seeded_objects()
    svg_path = ASSETS_OBJECTS_DIR / f"{slug}.svg"
    if svg_path.is_file() and svg_path.stat().st_size > 0:
        safe = sanitize_svg_fragment(svg_path.read_text(encoding="utf-8"))
        if safe:
            _MEMORY_CACHE[slug] = safe
            return safe

    if not allow_llm:
        return ""

    generated = _synthesize_svg_with_llm(slug, scene_context=scene_context)
    if not generated:
        return ""

    ASSETS_OBJECTS_DIR.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(generated + "\n", encoding="utf-8")
    catalog = _load_catalog()
    catalog.setdefault("objects", {})[slug] = {
        "slug": slug,
        "category": "llm_generated",
        "file": f"{slug}.svg",
        "source": "llm",
        "scene_context": scene_context[:140],
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    _save_catalog(catalog)
    _MEMORY_CACHE[slug] = generated
    return generated
