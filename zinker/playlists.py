"""Playlist catalog maintenance for Zinker (replaces the hand-edited, stale `playlists.json`).

* One playlist per comedy *track* (school life / friend roast / chaos comedy) instead of a fake serial.
* Membership counts/ids are RECOMPUTED from the episode list, so new episodes (EP22+) are never missing.
* Legacy playlist entries (already created on YouTube) are kept and keep their `youtube_playlist_id`.
* Public names/descriptions are scrubbed of character names and kid-targeted copy.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zinker.config import LEGACY_PLAYLIST_NAMES, SLOTS, SLOT_TIMES_IST, TRACK_PLAYLISTS, atomic_write_json
from zinker.name_scrub import scrub_text

_LEGACY_DESCRIPTION = (
    "Hand-drawn watercolour stickman comedy for Indian teens and college students: relatable skits, friend roasts and chaos."
)


def _status(ep: dict[str, Any]) -> str:
    return str(ep.get("status") or "pending").strip().lower()


def _ep_id(ep: dict[str, Any]) -> int:
    try:
        return int(ep.get("episode_id") or 0)
    except (TypeError, ValueError):
        return 0


def refresh_playlists_doc(doc: dict[str, Any] | None, episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Return an updated playlists catalog dict (never mutates `doc`)."""
    base = dict(doc or {})
    entries: list[dict[str, Any]] = [dict(p) for p in (base.get("playlists") or []) if isinstance(p, dict)]
    by_key = {str(p.get("key") or p.get("playlist_key") or ""): p for p in entries}

    # Ensure the 3 track playlists exist (without ever re-using a legacy name for a *new* playlist)
    for track, (slug, name, desc) in TRACK_PLAYLISTS.items():
        if slug not in by_key:
            entry = {
                "key": slug,
                "slug": slug,
                "series_key": track,
                "series": name,
                "playlist_name": name,
                "channel_name": base.get("channel_name") or "Zinker",
                "playlist_volume": 1,
                "slot": "all",
                "publish_times_ist": [SLOT_TIMES_IST[s] for s in SLOTS],
                "visual_mode": "zinker_v2",
                "description": desc,
                "privacy": "public",
            }
            entries.append(entry)
            by_key[slug] = entry

    for entry in entries:
        key = str(entry.get("key") or entry.get("playlist_key") or "")
        name = scrub_text(entry.get("playlist_name") or entry.get("title") or "")
        if name:
            entry["playlist_name"] = name
        desc = scrub_text(entry.get("description") or "")
        if not desc or "kid" in desc.lower() or "<20s" in desc:
            desc = _LEGACY_DESCRIPTION
        entry["description"] = desc
        members = [
            ep
            for ep in episodes
            if isinstance(ep, dict)
            and key
            and (str(ep.get("playlist_key") or "") == key or str(ep.get("playlist_slug") or "") == key)
        ]
        ids = sorted({_ep_id(ep) for ep in members if _ep_id(ep) > 0})
        entry["episode_ids"] = ids
        entry["episode_count"] = len(ids)
        entry["pending_count"] = sum(1 for ep in members if _status(ep) == "pending")
        entry["uploaded_count"] = sum(1 for ep in members if _status(ep) == "uploaded")
        # No serial numbering: playlists are ordered newest-first by the uploader.
        entry.pop("series_total", None)

    base["playlists"] = entries
    return base


def sync_playlists_file(path: Path | str, episodes: list[dict[str, Any]], *, write: bool = True) -> dict[str, Any]:
    """Refresh the catalog file from `episodes` (atomic write). Returns the new document."""
    p = Path(path)
    try:
        doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception:
        doc = {}
    new_doc = refresh_playlists_doc(doc if isinstance(doc, dict) else {}, episodes)
    if write and new_doc != doc:
        atomic_write_json(p, new_doc)
    return new_doc


def resolve_playlist_for_episode(ep: dict[str, Any]) -> tuple[str, str]:
    """Return `(slug, public_name)` for an episode. Legacy names keep resolving, new ones are per-track."""
    raw_name = str(ep.get("playlist_name") or "").strip()
    slug = str(ep.get("playlist_slug") or ep.get("playlist_key") or "")
    if raw_name in LEGACY_PLAYLIST_NAMES:
        return slug, raw_name
    name = scrub_text(raw_name)
    if name and slug:
        return slug, name
    track = str(ep.get("runtime_mode") or "")
    if track in TRACK_PLAYLISTS:
        return TRACK_PLAYLISTS[track][0], TRACK_PLAYLISTS[track][1]
    return slug, name


__all__ = ["refresh_playlists_doc", "resolve_playlist_for_episode", "sync_playlists_file"]
