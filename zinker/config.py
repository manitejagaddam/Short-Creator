"""Configuration, isolated paths, and ZINKER_* env loader for Zinker Shorts."""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
ZINKER_ROOT = Path(__file__).resolve().parent

DATA_DIR = ZINKER_ROOT / "data"
OUTPUT_DIR = ZINKER_ROOT / "output"
CACHE_DIR = ZINKER_ROOT / "cache"
CREDENTIALS_DIR = ZINKER_ROOT / "credentials"
LOGS_DIR = ZINKER_ROOT / "logs"

V2_CACHE_DIR = CACHE_DIR
V2_LOGS_DIR = LOGS_DIR

SERIES_BIBLE_FILE = DATA_DIR / "series_bible.json"
PLAYLISTS_FILE = DATA_DIR / "playlists.json"
EPISODES_FILE = DATA_DIR / "stickman_episodes.json"

CHANNEL_NAME = "Zinker"
# Playlist key/slug are internal (output folder + catalog key) and are kept stable so existing
# renders and already-created YouTube playlists are never orphaned.
DEFAULT_PLAYLIST_KEY = "zinks_stickman_storytime"
DEFAULT_PLAYLIST_SLUG = "zinks_stickman_storytime"
# Public playlist name must be character-name free and not kid-targeted.
DEFAULT_PLAYLIST_NAME = "Zinker Comedy Shorts"
# Legacy public names that already exist on YouTube / in episode JSON. They are LOOKUP-ONLY aliases:
# never create or rename a playlist with these, but keep resolving episodes that already carry them.
LEGACY_PLAYLIST_NAMES = ("Zink's Stickman Storytime", "Zinker AI Storytime")

# One playlist per comedy track instead of a fake serial "Part X of 24" (episodes are standalone skits
# published out of order). key -> (slug, public name, public description)
TRACK_PLAYLISTS: dict[str, tuple[str, str, str]] = {
    "daily_short": (
        "zinker_school_life",
        "Zinker: School & College Life",
        "Relatable Indian school, college and everyday-life skits told as hand-drawn stickman comedy. New shorts every day.",
    ),
    "cringe_tease": (
        "zinker_friend_roast",
        "Zinker: Friend Roast & Cringe",
        "The friend who says one thing and does another, roasted in stickman comedy. Tag your friend.",
    ),
    "comedy_long": (
        "zinker_chaos_comedy",
        "Zinker: Chaos Comedy Skits",
        "Slow-burn chaos, bad decisions and big twists in watercolour stickman comedy.",
    ),
}

WIDTH = 1080
HEIGHT = 1920
FPS = 30
DAILY_QUOTA = 3
SLOTS = ["morning_0900", "afternoon_1430", "evening_2000"]
SLOT_TIMES_IST = {
    "morning_0900": "09:00",
    "afternoon_1430": "14:30",
    "evening_2000": "20:00",
}
DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_LAUNCH_START_DATE = "2026-12-08"

# Tiny Genius keys that must NEVER be silently reused by Zinker.
ISOLATED_TINY_GENIUS_KEYS = frozenset(
    {
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "YOUTUBE_CLIENT_SECRETS_FILE",
        "YOUTUBE_TOKEN_FILE",
        "YOUTUBE_CHANNEL_ID",
        "IG_USER_ID",
        "FB_PAGE_ID",
        "META_ACCESS_TOKEN",
        "PUBLIC_MEDIA_BASE_URL",
        "CLOUDINARY_URL",
        "S3_BUCKET",
        "S3_REGION",
        "S3_ENDPOINT_URL",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "SUPABASE_URL",
        "SUPABASE_KEY",
        "SUPABASE_ANON_KEY",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_SECRET_KEY",
        "SUPABASE_ADMIN_EMAIL",
        "ELEVENLABS_API_KEY",
        "OPENAI_API_KEY",
    }
)


def _parse_env_stdlib(env_path: Path) -> None:
    """Zero-dependency .env parser with override=False semantics."""
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


def load_zinker_env() -> Path | None:
    """Load `zinker/.env` if present, else root `.env`, with `override=False`."""
    zinker_env = ZINKER_ROOT / ".env"
    root_env = REPO_ROOT / ".env"
    target = zinker_env if zinker_env.exists() else (root_env if root_env.exists() else None)
    if target is None:
        return None
    try:
        from dotenv import load_dotenv

        load_dotenv(target, override=False)
    except ImportError:
        _parse_env_stdlib(target)
    return target


def get_zinker_setting(key: str, default: str = "") -> str:
    """Read a Zinker setting strictly from `ZINKER_*` / `STICKMAN_*` env vars.

    Never falls back to Tiny Genius credentials or API keys (`GROQ_API_KEY`,
    `GEMINI_API_KEY`, `YOUTUBE_*`, `IG_USER_ID`, `META_ACCESS_TOKEN`,
    `SUPABASE_*`, etc.).
    """
    norm = str(key or "").strip()
    if not norm:
        return default

    if norm.startswith(("ZINKER_", "STICKMAN_")):
        env_key = norm
    else:
        env_key = f"ZINKER_{norm}"

    raw = os.environ.get(env_key)
    if raw is None:
        return default
    cleaned = raw.strip()
    return cleaned if cleaned else default


def slugify(text: str, max_len: int = 56, fallback: str = "episode") -> str:
    """Create a filesystem-safe lowercase ASCII slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    if not cleaned:
        return fallback
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rstrip("_")
    if "_" in cut:
        cut = cut.rsplit("_", 1)[0] or cut
    return cut or cleaned[:max_len]


def episode_video_rel(ep: dict[str, Any]) -> str:
    """Return canonical relative MP4 path under `zinker/output/`."""
    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    playlist_raw = (
        ep.get("playlist_slug")
        or ep.get("playlist_key")
        or ep.get("playlist_name")
        or DEFAULT_PLAYLIST_SLUG
    )
    playlist_slug = slugify(str(playlist_raw), max_len=48, fallback=DEFAULT_PLAYLIST_SLUG)
    title_slug = slugify(str(ep.get("title") or ""), max_len=56, fallback=f"ep_{ep_id:02d}")
    return f"zinker/output/{playlist_slug}/ep_{ep_id:02d}_{title_slug}.mp4"


def episode_v2_video_rel(ep: dict[str, Any]) -> str:
    """Return canonical relative MP4 path under `zinker/output/`."""
    return episode_video_rel(ep)


def ensure_zinker_dirs() -> None:
    """Ensure isolated Zinker runtime directories exist."""
    for directory in (DATA_DIR, OUTPUT_DIR, CACHE_DIR, CREDENTIALS_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def ensure_v2_dirs() -> None:
    """Backward-compatible alias for `ensure_zinker_dirs()`."""
    ensure_zinker_dirs()


def resolve_zinker_path(raw_path: str) -> Path:
    """Resolve a path from ZINKER_* config relative to REPO_ROOT if relative."""
    p = Path(raw_path)
    if p.is_absolute():
        return p
    return (REPO_ROOT / p).resolve()


def get_ist_now() -> dt.datetime:
    """Return current timezone-aware datetime in IST (or configured ZINKER_TIMEZONE)."""
    tz_name = get_zinker_setting("ZINKER_TIMEZONE", DEFAULT_TIMEZONE)
    return dt.datetime.now(ZoneInfo(tz_name))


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


def load_series_bible(path: Path = SERIES_BIBLE_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_playlists(path: Path = PLAYLISTS_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# Story fields that are identical for every episode and therefore stored once per file
# (top-level `story_defaults`) instead of ~9KB per `story_override`.
_STORY_DEFAULT_KEYS = ("world_style", "character_bible_prompt")


def compact_episodes_state(state: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `state` with repeated story-level style blobs hoisted into `story_defaults`."""
    out = copy.deepcopy(state)
    episodes = out.get("episodes") if isinstance(out.get("episodes"), list) else []
    defaults: dict[str, str] = dict(out.get("story_defaults") or {})
    # Learn defaults from the most frequent value per key
    for key in _STORY_DEFAULT_KEYS:
        counts: dict[str, int] = {}
        for ep in episodes:
            story = ep.get("story_override") if isinstance(ep, dict) else None
            val = story.get(key) if isinstance(story, dict) else None
            if isinstance(val, str) and val:
                counts[val] = counts.get(val, 0) + 1
        if counts and key not in defaults:
            defaults[key] = max(counts.items(), key=lambda kv: kv[1])[0]
    for ep in episodes:
        story = ep.get("story_override") if isinstance(ep, dict) else None
        if not isinstance(story, dict):
            continue
        for key, default_val in defaults.items():
            if story.get(key) == default_val:
                story.pop(key, None)
    if defaults:
        out["story_defaults"] = defaults
    return out


def expand_episodes_state(state: dict[str, Any]) -> dict[str, Any]:
    """Backward-compatible read: re-inflate hoisted story fields; old-format files pass through untouched."""
    defaults = state.get("story_defaults")
    if not isinstance(defaults, dict) or not defaults:
        return state
    state.pop("story_defaults", None)
    for ep in state.get("episodes") or []:
        story = ep.get("story_override") if isinstance(ep, dict) else None
        if not isinstance(story, dict):
            continue
        for key, val in defaults.items():
            if key not in story:
                story[key] = val
    return state


_EPISODES_STATE_LOCK = threading.RLock()


def load_episodes_state(path: Path = EPISODES_FILE) -> dict[str, Any]:
    with _EPISODES_STATE_LOCK:
        return expand_episodes_state(json.loads(Path(path).read_text(encoding="utf-8")))


def atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON via temp file + `os.replace` so readers never see a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_episodes_state(state: dict[str, Any], path: Path = EPISODES_FILE) -> None:
    """Atomically persist episode state (compacting repeated `world_style`/`character_bible_prompt`)."""
    with _EPISODES_STATE_LOCK:
        atomic_write_json(path, compact_episodes_state(state))


def update_episodes_state(mutator: Any, path: Path = EPISODES_FILE) -> dict[str, Any]:
    """Thread-safe locked read-modify-write cycle on Zinker's episodes state."""
    with _EPISODES_STATE_LOCK:
        state = load_episodes_state(path)
        mutator(state)
        save_episodes_state(state, path)
        return state


__all__ = [
    "CACHE_DIR",
    "CHANNEL_NAME",
    "CREDENTIALS_DIR",
    "DAILY_QUOTA",
    "DATA_DIR",
    "DEFAULT_LAUNCH_START_DATE",
    "DEFAULT_PLAYLIST_KEY",
    "DEFAULT_PLAYLIST_NAME",
    "DEFAULT_PLAYLIST_SLUG",
    "DEFAULT_TIMEZONE",
    "LEGACY_PLAYLIST_NAMES",
    "TRACK_PLAYLISTS",
    "atomic_write_json",
    "compact_episodes_state",
    "expand_episodes_state",
    "EPISODES_FILE",
    "FPS",
    "HEIGHT",
    "ISOLATED_TINY_GENIUS_KEYS",
    "LOGS_DIR",
    "OUTPUT_DIR",
    "PLAYLISTS_FILE",
    "REPO_ROOT",
    "SERIES_BIBLE_FILE",
    "SLOTS",
    "SLOT_TIMES_IST",
    "V2_CACHE_DIR",
    "V2_LOGS_DIR",
    "WIDTH",
    "ZINKER_ROOT",
    "ensure_v2_dirs",
    "ensure_zinker_dirs",
    "episode_v2_video_rel",
    "episode_video_rel",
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
    "update_episodes_state",
]
