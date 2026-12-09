"""Configuration, isolated paths, and ZINKER_* settings for Zinker V2."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from stickman.config import (
    CHANNEL_NAME,
    DAILY_QUOTA,
    DATA_DIR,
    DEFAULT_PLAYLIST_KEY,
    DEFAULT_PLAYLIST_NAME,
    DEFAULT_PLAYLIST_SLUG,
    DEFAULT_TIMEZONE,
    EPISODES_FILE,
    ISOLATED_TINY_GENIUS_KEYS,
    LOGS_DIR,
    PLAYLISTS_FILE,
    REPO_ROOT,
    SERIES_BIBLE_FILE,
    SLOTS,
    SLOT_TIMES_IST,
    get_ist_now,
    get_zinker_setting,
    load_episodes_state,
    load_playlists,
    load_series_bible,
    load_zinker_env,
    resolve_zinker_path,
    save_episodes_state,
    slugify,
)

__all__ = [
    "BIBLE_FILE",
    "CHANNEL_NAME",
    "DAILY_QUOTA",
    "DATA_DIR",
    "DEFAULT_PLAYLIST_KEY",
    "DEFAULT_PLAYLIST_NAME",
    "DEFAULT_PLAYLIST_SLUG",
    "DEFAULT_TIMEZONE",
    "EPISODES_FILE",
    "FPS",
    "HEIGHT",
    "ISOLATED_TINY_GENIUS_KEYS",
    "LOGS_DIR",
    "PLAYLISTS_FILE",
    "REPO_ROOT",
    "SERIES_BIBLE_FILE",
    "SLOTS",
    "SLOT_TIMES_IST",
    "V2_CACHE_DIR",
    "V2_LOGS_DIR",
    "V2_OUTPUT_DIR",
    "V2_ROOT",
    "WIDTH",
    "ensure_v2_dirs",
    "episode_v2_video_rel",
    "get_ist_now",
    "get_whisper_settings",
    "get_zinker_setting",
    "load_episodes_state",
    "load_playlists",
    "load_series_bible",
    "load_zinker_env",
    "resolve_zinker_path",
    "save_episodes_state",
    "slugify",
]

# Canonical alias expected by V2 modules.
BIBLE_FILE = SERIES_BIBLE_FILE

V2_ROOT = Path(__file__).resolve().parent
V2_OUTPUT_DIR = REPO_ROOT / "zinker_v2" / "output"
V2_CACHE_DIR = REPO_ROOT / "zinker_v2" / "cache"
V2_LOGS_DIR = V2_ROOT / "logs"

# Ensure exact 1080x1920 @ 30fps constants are anchored explicitly.
WIDTH = 1080
HEIGHT = 1920
FPS = 30


def ensure_v2_dirs() -> None:
    """Ensure Zinker V2 output, cache, and log directories exist."""
    for directory in (V2_OUTPUT_DIR, V2_CACHE_DIR, V2_LOGS_DIR, DATA_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def episode_v2_video_rel(ep: dict[str, Any]) -> str:
    """Return canonical relative MP4 path under `zinker_v2/output/`."""
    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    playlist_raw = (
        ep.get("playlist_slug")
        or ep.get("playlist_key")
        or ep.get("playlist_name")
        or DEFAULT_PLAYLIST_SLUG
    )
    playlist_slug = slugify(str(playlist_raw), max_len=48, fallback=DEFAULT_PLAYLIST_SLUG)
    title_slug = slugify(str(ep.get("title") or ""), max_len=56, fallback=f"ep_{ep_id:02d}")
    return f"zinker_v2/output/{playlist_slug}/ep_{ep_id:02d}_{title_slug}.mp4"


def get_whisper_settings() -> dict[str, str]:
    """Load `ZINKER_WHISPER_*` / `WHISPER_*` settings after `load_zinker_env()`."""
    load_zinker_env()
    backend = (
        get_zinker_setting("ZINKER_WHISPER_BACKEND")
        or os.getenv("WHISPER_BACKEND", "")
        or "faster-whisper"
    ).strip()
    model_size = (
        get_zinker_setting("ZINKER_WHISPER_MODEL_SIZE")
        or os.getenv("WHISPER_MODEL_SIZE", "")
        or "base"
    ).strip()
    device = (
        get_zinker_setting("ZINKER_WHISPER_DEVICE")
        or os.getenv("WHISPER_DEVICE", "")
        or "auto"
    ).strip()
    compute_type = (
        get_zinker_setting("ZINKER_WHISPER_COMPUTE_TYPE")
        or os.getenv("WHISPER_COMPUTE_TYPE", "")
        or "int8"
    ).strip()
    return {
        "backend": backend,
        "model_size": model_size,
        "device": device,
        "compute_type": compute_type,
    }


__all__ = [
    "BIBLE_FILE",
    "CHANNEL_NAME",
    "DAILY_QUOTA",
    "DATA_DIR",
    "DEFAULT_PLAYLIST_KEY",
    "DEFAULT_PLAYLIST_NAME",
    "DEFAULT_PLAYLIST_SLUG",
    "DEFAULT_TIMEZONE",
    "EPISODES_FILE",
    "FPS",
    "HEIGHT",
    "ISOLATED_TINY_GENIUS_KEYS",
    "LOGS_DIR",
    "PLAYLISTS_FILE",
    "REPO_ROOT",
    "SERIES_BIBLE_FILE",
    "SLOTS",
    "SLOT_TIMES_IST",
    "V2_CACHE_DIR",
    "V2_LOGS_DIR",
    "V2_OUTPUT_DIR",
    "V2_ROOT",
    "WIDTH",
    "ensure_v2_dirs",
    "episode_v2_video_rel",
    "get_ist_now",
    "get_whisper_settings",
    "get_zinker_setting",
    "load_episodes_state",
    "load_playlists",
    "load_series_bible",
    "load_zinker_env",
    "resolve_zinker_path",
    "save_episodes_state",
    "slugify",
]
