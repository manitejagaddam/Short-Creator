"""Shared playlist- and title-aware output path helpers for local disk & cloud storage."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

TG_DIR = Path(__file__).resolve().parent
REPO_ROOT = TG_DIR.parent
ROOT_DIR = REPO_ROOT

SERIES_FOLDER_MAP: dict[str, str] = {
    "devotional_stories": "01_sacred_devi_maa_and_indian_god_stories",
    "indian_history_wonders": "02_indian_history_legends_and_world_wonders",
    "animals_inventions": "03_amazing_animals_and_cool_inventions",
    "science_mysteries": "04_science_and_everyday_mysteries",
    "space_cosmos": "05_space_and_cosmic_adventures",
    "magical_math": "06_magical_mathematics_and_brain_tricks",
}


def _slugify(text: str, max_len: int = 56, fallback: str = "story") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    if not cleaned:
        return fallback
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rstrip("_")
    if "_" in cut:
        cut = cut.rsplit("_", 1)[0] or cut
    return cut or cleaned[:max_len]


def infer_series_key(ep: dict[str, Any]) -> str:
    explicit = str(ep.get("series_key") or "").strip().lower()
    if explicit in SERIES_FOLDER_MAP:
        return explicit
    text = f"{ep.get('series', '')} {ep.get('playlist_name', '')} {ep.get('slot', '')}".lower()
    if "devotional" in text or "devi" in text or "god" in text or "slot_1" in text:
        return "devotional_stories"
    if "history" in text or "harappa" in text or "wonder" in text or "slot_2" in text or "morning" in text:
        return "indian_history_wonders"
    if "animal" in text or "invention" in text or "slot_3" in text:
        return "animals_inventions"
    if "science" in text or "slot_4" in text or "afternoon" in text:
        return "science_mysteries"
    if "space" in text or "cosmos" in text or "slot_5" in text:
        return "space_cosmos"
    if "math" in text or "slot_6" in text:
        return "magical_math"
    return explicit or "general_stories"


def playlist_folder_name(ep: dict[str, Any]) -> str:
    skey = infer_series_key(ep)
    base = SERIES_FOLDER_MAP.get(skey) or _slugify(
        str(ep.get("playlist_name") or ep.get("series") or skey),
        max_len=48,
        fallback="playlist",
    )
    vol = int(ep.get("playlist_volume") or 1)
    return f"{base}/vol_{vol}" if vol > 1 else base


def episode_filename_stem(ep: dict[str, Any]) -> str:
    ep_id = int(ep.get("episode_id", 0))
    title = str(ep.get("title") or ep.get("youtube_title") or ep.get("slot") or "episode")
    title = re.sub(r"#shorts\b", "", title, flags=re.IGNORECASE).strip()
    title_slug = _slugify(title, max_len=56, fallback=str(ep.get("slot") or "episode"))
    return f"ep_{ep_id:02d}_{title_slug}"


def episode_media_rel(ep: dict[str, Any], kind: str = "video") -> str:
    folder = playlist_folder_name(ep)
    stem = episode_filename_stem(ep)
    suffix = "_poster.png" if kind == "poster" else ".mp4"
    return f"tinygenius/output/{folder}/{stem}{suffix}"


def storage_object_key(ep: dict[str, Any], kind: str = "video") -> str:
    folder = playlist_folder_name(ep)
    stem = episode_filename_stem(ep)
    if kind == "poster":
        return f"posters/{folder}/{stem}_poster.png"
    return f"episodes/{folder}/{stem}.mp4"


def resolve_episode_media_rel(
    ep: dict[str, Any],
    kind: str = "video",
    root_dir: Path = REPO_ROOT,
) -> str:
    """Return existing local path (repo-root relative) if found, otherwise canonical path."""
    ep_id = int(ep.get("episode_id", 0))
    slot = str(ep.get("slot") or "morning")
    suffix = "_poster.png" if kind == "poster" else ".mp4"
    field = "poster_path" if kind == "poster" else "video_path"

    canonical = episode_media_rel(ep, kind=kind)
    recorded = str(ep.get(field) or "").replace("\\", "/").strip()
    legacy_tg = f"tinygenius/output/ep_{ep_id:02d}_{slot}{suffix}"
    legacy_root = f"output/ep_{ep_id:02d}_{slot}{suffix}"

    candidates: list[str] = [canonical]
    if recorded:
        candidates.append(recorded)
        if recorded.startswith("output/"):
            candidates.append(f"tinygenius/{recorded}")
    candidates.extend([legacy_tg, legacy_root])

    root_resolved = Path(root_dir).resolve()
    for candidate in candidates:
        if not candidate:
            continue
        if (root_resolved / candidate).is_file():
            if root_resolved == TG_DIR.resolve() and not candidate.startswith("tinygenius/"):
                return f"tinygenius/{candidate}"
            return candidate
        if (REPO_ROOT / candidate).is_file():
            return candidate
        if candidate.startswith("output/") and (TG_DIR / candidate).is_file():
            return f"tinygenius/{candidate}"
    if recorded.startswith("output/"):
        return f"tinygenius/{recorded}"
    return recorded or canonical
