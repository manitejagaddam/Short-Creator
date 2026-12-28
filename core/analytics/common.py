from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from core.config import ChannelConfig
from core.shared.util import SECRET_PATTERNS_WITH_PARAMS as _SECRET_PATTERNS, parse_iso_dt as _parse_iso_dt
from core.shared.youtube_core import (
    YT_API_BASE,
)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = f"{YT_API_BASE}/channels"
YT_ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
CLOUDFLARE_GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
CLOUDFLARE_VERIFY_URL = "https://api.cloudflare.com/client/v4/user/tokens/verify"

EST_NEURONS_PER_SCENE = 200
EST_SCENES_PER_EPISODE = 10

US_ET_TZ = dt.timezone(dt.timedelta(hours=-5))
US_PT_TZ = dt.timezone(dt.timedelta(hours=-8))

_CHANNEL_YT_AUTH_COMMANDS: dict[str, str] = {
    "tiny_genius": "python tinygenius/uploaders/youtube_uploader.py --auth",
    "zinker": "python -m zinker.uploaders.youtube_stickman --auth",
}


def _youtube_reauth_command(channel: str | ChannelConfig | None) -> str:
    """Return the exact per-channel `--auth` CLI command for re-granting YouTube OAuth scopes."""
    slug = channel.slug if isinstance(channel, ChannelConfig) else str(channel or "").strip().lower()
    return _CHANNEL_YT_AUTH_COMMANDS.get(
        slug,
        "python tinygenius/uploaders/youtube_uploader.py --auth",
    )

def _load_json_safe(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json_atomic(path: Path, payload: Any) -> None:
    from core.shared.util import atomic_write_json

    atomic_write_json(path, payload, indent=2, ensure_ascii=False)


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact explicit secret values and known API token patterns."""
    out = str(text or "")
    for secret in extra_secrets or []:
        s = str(secret or "").strip()
        if len(s) >= 6:
            out = out.replace(s, "[REDACTED]")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _redact_obj(val: Any, extra_secrets: list[str] | None = None) -> Any:
    if isinstance(val, str):
        return redact_secrets(val, extra_secrets)
    if isinstance(val, dict):
        cleaned: dict[str, Any] = {}
        for k, v in val.items():
            kl = str(k).lower()
            if not isinstance(v, (bool, int, float)) and any(
                s in kl
                for s in ("secret", "access_token", "refresh_token", "password", "api_key", "cloudinary_url")
            ):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _redact_obj(v, extra_secrets)
        return cleaned
    if isinstance(val, list):
        return [_redact_obj(item, extra_secrets) for item in val]
    return val


def _cfg_secret_values(cfg: ChannelConfig) -> list[str]:
    vals: list[str] = []
    for k, v in cfg.env.items():
        if any(tag in k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL")):
            s = str(v or "").strip()
            if len(s) >= 6:
                vals.append(s)
    return vals


def _iter_recent_jsonl_events(log_paths: list[Path] | None, hours: int = 24) -> list[dict[str, Any]]:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    events: list[dict[str, Any]] = []
    for path in log_paths or []:
        if not path.is_file():
            continue
        try:
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                ts = _parse_iso_dt(obj.get("timestamp"))
                if ts is None or ts.astimezone(dt.timezone.utc) >= cutoff:
                    events.append(obj)
        except Exception:
            continue
    return events


def clamp_avg_view_pct(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = round(float(val), 2)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(999.99, num))
