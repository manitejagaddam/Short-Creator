"""YouTube Series Playlist Manager — creates Tiny Genius Series playlists and orders episodes.

Delegates YouTube playlist synchronization to `core.uploaders.YouTubeChannelUploader`
while preserving catalog builders, continuity enrichment, and CLI flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.shared.youtube_core import extract_video_id  # noqa: E402
from core.uploaders import YouTubeChannelUploader  # noqa: E402
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.metadata_builder import resolve_series_continuity  # noqa: E402
from tinygenius.pipeline_logger import get_logger, log_event  # noqa: E402
from tinygenius.uploaders.playlist_replenisher import (  # noqa: E402
    _recompute_dates_and_orders,
    build_playlists_json_from_state,
)
from tinygenius.uploaders.youtube_uploader import (  # noqa: E402
    _load_client_config,
    _refresh_access_token,
    check_youtube_config,
    get_secrets_path,
    get_token_path,
)

EPISODES_FILE = ROOT_DIR / "data" / "episodes_status.json"
PLAYLISTS_FILE = ROOT_DIR / "data" / "playlists.json"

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


def _get_yt_uploader() -> YouTubeChannelUploader:
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return YouTubeChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def build_playlists_catalog(
    episodes_path: Path = EPISODES_FILE,
    playlists_path: Path = PLAYLISTS_FILE,
) -> dict[str, Any]:
    """Recompute chronological sequence & playlist_order dynamically across all active/recurring playlists."""
    state = json.loads(episodes_path.read_text(encoding="utf-8"))
    _recompute_dates_and_orders(state)
    episodes_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return build_playlists_json_from_state(state, playlists_path=playlists_path)


def _get_yt_access_token() -> str:
    load_env()
    cfg_rep = check_youtube_config()
    if not cfg_rep["ready_to_upload"]:
        raise RuntimeError("YouTube OAuth not configured: " + "; ".join(cfg_rep["errors"]))
    if not cfg_rep.get("has_playlist_scope"):
        raise RuntimeError(
            "YouTube token missing playlist scope (`youtube.force-ssl`). "
            "Run `python -m tinygenius.uploaders.youtube_uploader --auth` once to grant playlist management."
        )
    _, cfg = _load_client_config(get_secrets_path())
    return _refresh_access_token(cfg, get_token_path())


def sync_all_playlists() -> dict[str, Any]:
    """Create all Tiny Genius Series playlists on YouTube and add uploaded videos in order."""
    logger = get_logger("youtube_playlist_manager")
    catalog = build_playlists_catalog()
    state = json.loads(EPISODES_FILE.read_text(encoding="utf-8"))
    episodes = state.get("episodes", [])

    yt = _get_yt_uploader()
    res = yt.sync_playlists(episodes, catalog, logger=logger)

    EPISODES_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    PLAYLISTS_FILE.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary = {
        "playlists_total": len(catalog["playlists"]),
        "created": res["created"],
        "videos_added": res["added_videos"],
    }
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
    target_pl_name = str(ep.get("playlist_name") or ep.get("series") or "")
    target_pl = next(
        (p for p in catalog["playlists"] if p["playlist_name"] == target_pl_name or p["series"] == ep.get("series")),
        None,
    )
    if not target_pl:
        return None

    yt = _get_yt_uploader()
    ep_copy = dict(ep)
    if target_pl.get("youtube_playlist_id") and not ep_copy.get("youtube_playlist_id"):
        ep_copy["youtube_playlist_id"] = target_pl["youtube_playlist_id"]

    pl_id = yt.ensure_playlist_and_add(
        ep_copy,
        video_id=video_id,
        playlist_name=target_pl["playlist_name"],
        playlist_description=str(target_pl.get("description") or ""),
        privacy=str(target_pl.get("privacy") or "public"),
    )
    if not pl_id:
        return None

    if target_pl.get("youtube_playlist_id") != pl_id:
        target_pl["youtube_playlist_id"] = pl_id
        target_pl["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={pl_id}"
        PLAYLISTS_FILE.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    ep["youtube_playlist_id"] = pl_id
    ep["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={pl_id}"
    cont = resolve_series_continuity(ep)
    if cont.get("continuity_badge"):
        ep.setdefault("series_badge", cont["continuity_badge"])
    if cont.get("total_parts"):
        ep.setdefault("series_total", cont["total_parts"])
    if cont.get("next_tease") and not ep.get("next_tease"):
        ep["next_tease"] = cont["next_tease"]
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
