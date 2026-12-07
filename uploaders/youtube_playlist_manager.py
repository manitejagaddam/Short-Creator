"""YouTube Series Playlist Manager — creates 6 Tiny Genius Series playlists and orders episodes.

Uses YouTube Data API v3 (`playlists.list`, `playlists.insert`, `playlistItems.list`,
`playlistItems.insert`, `playlistItems.update`). Requires `youtube.force-ssl` (or `youtube`)
scope in `credentials/youtube_token.json` — re-run `python uploaders/youtube_uploader.py --auth`
if your existing token only has `youtube.upload`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402
from uploaders.youtube_uploader import (  # noqa: E402
    _load_client_config,
    _refresh_access_token,
    check_youtube_config,
    get_secrets_path,
    get_token_path,
)

EPISODES_FILE = ROOT_DIR / "data" / "episodes_status.json"
PLAYLISTS_FILE = ROOT_DIR / "data" / "playlists.json"
YT_API_BASE = "https://www.googleapis.com/youtube/v3"

SERIES_PLAYLIST_META: dict[str, dict[str, str]] = {
    "Series 1: Indian History, Culture & Legends": {
        "key": "indian_history",
        "playlist_name": "Tiny Genius: Indian History, Culture & Legends",
        "description": (
            "Explore ancient India's greatest stories, inventions, brave queens, wise fables, "
            "and architectural wonders in 45-second educational Shorts for curious kids and families!"
        ),
    },
    "Series 2: Space & Cosmic Adventures": {
        "key": "space_cosmos",
        "playlist_name": "Tiny Genius: Space & Cosmic Adventures",
        "description": (
            "Blast off across the Moon, planets, stars, and Chandrayaan-3 with fun, bite-sized "
            "space science Shorts for curious young explorers!"
        ),
    },
    "Series 3: Amazing Animals & Wild Nature": {
        "key": "animals_nature",
        "playlist_name": "Tiny Genius: Amazing Animals & Wild Nature",
        "description": (
            "Discover wild superpowers of octopuses, honeybees, penguins, geckos, and nature's "
            "most surprising creatures in 45-second Tiny Genius Shorts!"
        ),
    },
    "Series 4: Cool Inventions & Genius Makers": {
        "key": "cool_inventions",
        "playlist_name": "Tiny Genius: Cool Inventions & Genius Makers",
        "description": (
            "How did Velcro, popsicles, airplanes, magnets, and bubble wrap get invented? "
            "Fun invention stories for curious kids and parents!"
        ),
    },
    "Series 5: Human Body & Everyday Science": {
        "key": "body_science",
        "playlist_name": "Tiny Genius: Human Body & Everyday Science",
        "description": (
            "Why do tummies growl, onions make us cry, and skies turn blue? "
            "Bite-sized everyday science answers for curious minds!"
        ),
    },
    "Series 6: World Wonders & Ancient Civilizations": {
        "key": "world_wonders",
        "playlist_name": "Tiny Genius: World Wonders & Ancient Civilizations",
        "description": (
            "Travel around the world to see the Pyramids, Petra, Machu Picchu, Angkor Wat, "
            "and Terracotta Warriors in 45-second Tiny Genius Shorts!"
        ),
    },
}


def build_playlists_catalog(episodes_path: Path = EPISODES_FILE, playlists_path: Path = PLAYLISTS_FILE) -> dict[str, Any]:
    """Assign `playlist_name`, `playlist_order`, and build `data/playlists.json` in exact series order."""
    state = json.loads(episodes_path.read_text(encoding="utf-8"))
    episodes = state.get("episodes", [])
    existing_ids: dict[str, str | None] = {}
    if playlists_path.exists():
        try:
            old = json.loads(playlists_path.read_text(encoding="utf-8"))
            for pl in old.get("playlists", []):
                existing_ids[pl.get("series", "")] = pl.get("youtube_playlist_id")
        except Exception:
            pass

    # Group episodes in chronological sequence_no order per series
    ordered_eps = sorted(episodes, key=lambda e: (int(e.get("sequence_no") or 999), int(e.get("day", 0))))
    by_series: dict[str, list[dict[str, Any]]] = {}
    for ep in ordered_eps:
        s = str(ep.get("series", "")).strip()
        by_series.setdefault(s, []).append(ep)

    playlists_out: list[dict[str, Any]] = []
    for series_name, meta in SERIES_PLAYLIST_META.items():
        group = by_series.get(series_name, [])
        yt_pl_id = existing_ids.get(series_name)
        ep_ids: list[int] = []
        for idx, ep in enumerate(group, start=1):
            ep["playlist_name"] = meta["playlist_name"]
            ep["playlist_order"] = idx
            if yt_pl_id and not ep.get("youtube_playlist_id"):
                ep["youtube_playlist_id"] = yt_pl_id
            elif "youtube_playlist_id" not in ep:
                ep["youtube_playlist_id"] = yt_pl_id
            ep_ids.append(int(ep["episode_id"]))

        playlists_out.append(
            {
                "key": meta["key"],
                "series": series_name,
                "playlist_name": meta["playlist_name"],
                "description": meta["description"],
                "privacy": "public",
                "youtube_playlist_id": yt_pl_id,
                "youtube_playlist_url": f"https://www.youtube.com/playlist?list={yt_pl_id}" if yt_pl_id else None,
                "episode_count": len(ep_ids),
                "episode_ids": ep_ids,
            }
        )

    episodes_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    catalog = {"playlists": playlists_out}
    playlists_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return catalog


def extract_video_id(youtube_url: str | None) -> str | None:
    if not youtube_url:
        return None
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", str(youtube_url))
    return m.group(1) if m else None


def _get_yt_access_token() -> str:
    load_env()
    cfg_rep = check_youtube_config()
    if not cfg_rep["ready_to_upload"]:
        raise RuntimeError("YouTube OAuth not configured: " + "; ".join(cfg_rep["errors"]))
    if not cfg_rep.get("has_playlist_scope"):
        raise RuntimeError(
            "YouTube token missing playlist scope (`youtube.force-ssl`). "
            "Run `python uploaders/youtube_uploader.py --auth` once to grant playlist management."
        )
    _, cfg = _load_client_config(get_secrets_path())
    return _refresh_access_token(cfg, get_token_path())


def _list_my_playlists(access_token: str) -> dict[str, str]:
    title_to_id: dict[str, str] = {}
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        r = requests.get(
            f"{YT_API_BASE}/playlists",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if not r.ok:
            raise RuntimeError(f"YouTube playlists.list failed ({r.status_code}): {r.text[:300]}")
        data = r.json()
        for item in data.get("items", []):
            title = item.get("snippet", {}).get("title", "").strip()
            if title:
                title_to_id[title] = item["id"]
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return title_to_id


def _create_playlist(access_token: str, title: str, description: str, privacy: str = "public") -> str:
    r = requests.post(
        f"{YT_API_BASE}/playlists",
        params={"part": "snippet,status"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={
            "snippet": {"title": title[:150], "description": description[:5000]},
            "status": {"privacyStatus": privacy},
        },
        timeout=20,
    )
    if not r.ok:
        raise RuntimeError(f"YouTube playlists.insert failed ({r.status_code}): {r.text[:300]}")
    return str(r.json()["id"])


def _list_playlist_videos(access_token: str, playlist_id: str) -> dict[str, dict[str, Any]]:
    items_by_vid: dict[str, dict[str, Any]] = {}
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {"part": "snippet", "playlistId": playlist_id, "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        r = requests.get(
            f"{YT_API_BASE}/playlistItems",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if not r.ok:
            raise RuntimeError(f"YouTube playlistItems.list failed ({r.status_code}): {r.text[:300]}")
        data = r.json()
        for item in data.get("items", []):
            sn = item.get("snippet", {})
            vid = sn.get("resourceId", {}).get("videoId")
            if vid:
                items_by_vid[vid] = {"item_id": item["id"], "position": sn.get("position", 0)}
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return items_by_vid


def _insert_into_playlist(access_token: str, playlist_id: str, video_id: str, position: int | None = None) -> None:
    snippet: dict[str, Any] = {
        "playlistId": playlist_id,
        "resourceId": {"kind": "youtube#video", "videoId": video_id},
    }
    if position is not None:
        snippet["position"] = max(0, int(position))
    r = requests.post(
        f"{YT_API_BASE}/playlistItems",
        params={"part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={"snippet": snippet},
        timeout=20,
    )
    if not r.ok:
        raise RuntimeError(f"YouTube playlistItems.insert failed ({r.status_code}): {r.text[:300]}")


def sync_all_playlists() -> dict[str, Any]:
    """Create all 6 Tiny Genius Series playlists on YouTube and add uploaded videos in order."""
    logger = get_logger("youtube_playlist_manager")
    catalog = build_playlists_catalog()
    access_token = _get_yt_access_token()
    existing = _list_my_playlists(access_token)

    state = json.loads(EPISODES_FILE.read_text(encoding="utf-8"))
    ep_map = {int(ep["episode_id"]): ep for ep in state.get("episodes", [])}

    created_count = 0
    added_videos = 0

    for pl in catalog["playlists"]:
        pname = pl["playlist_name"]
        pl_id = pl.get("youtube_playlist_id") or existing.get(pname)
        if not pl_id:
            pl_id = _create_playlist(access_token, pname, pl["description"], privacy=pl.get("privacy", "public"))
            created_count += 1
            logger.info("Created YouTube playlist '%s' (%s)", pname, pl_id)

        pl["youtube_playlist_id"] = pl_id
        pl["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={pl_id}"

        existing_items = _list_playlist_videos(access_token, pl_id)
        for ep_id in pl["episode_ids"]:
            ep = ep_map.get(ep_id)
            if not ep:
                continue
            ep["youtube_playlist_id"] = pl_id
            vid = extract_video_id(ep.get("youtube_url"))
            if vid and vid not in existing_items:
                pos = min(len(existing_items), max(0, int(ep.get("playlist_order", 1)) - 1))
                _insert_into_playlist(access_token, pl_id, vid, position=pos)
                existing_items[vid] = {"position": pos}
                added_videos += 1
                logger.info("Added Ep %s (%s) to playlist '%s' at pos %s", ep_id, vid, pname, pos)

    EPISODES_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    PLAYLISTS_FILE.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary = {"playlists_total": len(catalog["playlists"]), "created": created_count, "videos_added": added_videos}
    log_event("youtube.playlists_sync", status="ok", details=summary)
    return summary


def ensure_video_in_series_playlist(ep: dict[str, Any], video_id: str) -> str | None:
    """Called automatically after uploading a YouTube Short to place it in its Series playlist."""
    logger = get_logger("youtube_playlist_manager", episode_id=ep.get("episode_id"), slot=ep.get("slot"))
    cfg_rep = check_youtube_config()
    if not cfg_rep.get("has_playlist_scope"):
        logger.warning("Skipping auto-playlist add: token lacks `youtube.force-ssl` scope (re-run --auth).")
        return None

    catalog = build_playlists_catalog()
    series_name = str(ep.get("series", ""))
    target_pl = next((p for p in catalog["playlists"] if p["series"] == series_name), None)
    if not target_pl:
        return None

    access_token = _get_yt_access_token()
    pl_id = target_pl.get("youtube_playlist_id")
    if not pl_id:
        existing = _list_my_playlists(access_token)
        pl_id = existing.get(target_pl["playlist_name"])
        if not pl_id:
            pl_id = _create_playlist(access_token, target_pl["playlist_name"], target_pl["description"])
        target_pl["youtube_playlist_id"] = pl_id
        target_pl["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={pl_id}"
        PLAYLISTS_FILE.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    existing_items = _list_playlist_videos(access_token, pl_id)
    if video_id not in existing_items:
        pos = min(len(existing_items), max(0, int(ep.get("playlist_order", 1)) - 1))
        _insert_into_playlist(access_token, pl_id, video_id, position=pos)
        logger.info("Added %s to playlist '%s' (%s)", video_id, target_pl["playlist_name"], pl_id)
    ep["youtube_playlist_id"] = pl_id
    return pl_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius YouTube Series Playlist Manager.")
    parser.add_argument("--build-catalog", action="store_true", help="Assign series playlist order into episodes_status.json and playlists.json")
    parser.add_argument("--check", action="store_true", help="Check playlist scope and local playlists.json status")
    parser.add_argument("--sync", action="store_true", help="Create missing YouTube Series playlists and insert uploaded videos in order")
    args = parser.parse_args()

    if args.build_catalog:
        cat = build_playlists_catalog()
        print(json.dumps({"playlists": [(p["playlist_name"], p["episode_count"]) for p in cat["playlists"]]}, indent=2))
        return

    if args.check:
        cat = build_playlists_catalog()
        yt_rep = check_youtube_config()
        print(
            json.dumps(
                {
                    "has_playlist_scope": yt_rep.get("has_playlist_scope", False),
                    "ready_to_upload": yt_rep.get("ready_to_upload", False),
                    "playlists_defined": len(cat["playlists"]),
                    "playlists": [
                        {
                            "playlist_name": p["playlist_name"],
                            "episode_count": p["episode_count"],
                            "youtube_playlist_id": p["youtube_playlist_id"],
                        }
                        for p in cat["playlists"]
                    ],
                },
                indent=2,
            )
        )
        return

    if args.sync:
        res = sync_all_playlists()
        print(json.dumps(res, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
