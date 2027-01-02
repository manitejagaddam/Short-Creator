"""Small dependency-free helpers shared across `core` (time, slugs, redaction, plugin lookup).

These used to be copy-pasted in `core.runner`, `core.telemetry`, and
`core.storage`; those modules re-export the old private names for backward compatibility.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

# Single source of truth for the Meta Graph API version used by every Reels/insights call.
# Kept at v21.0: several insights metrics used by core.telemetry (e.g. IG `impressions`,
# FB page/video insights) changed or were retired in later versions, so bumping is not
# version-agnostic. Meta transparently routes calls on expired versions to the oldest live
# one, so change this constant (only) after re-validating the insight metric names.
GRAPH_API_VERSION = "v21.0"
GRAPH_API_BASE = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

IST_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_\-]{16,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"hf_[0-9A-Za-z]{16,}"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"EAA[0-9A-Za-z]{12,}"), "[REDACTED_META_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
    (re.compile(r"(?i)(Bearer\s+)[0-9A-Za-z\._\-]{12,}"), r"\1[REDACTED]"),
)

# Superset that also scrubs `access_token=...`-style query/body parameters (used by telemetry).
SECRET_PATTERNS_WITH_PARAMS: tuple[tuple[re.Pattern[str], str], ...] = SECRET_PATTERNS + (
    (
        re.compile(r"(?i)(access_token=|refresh_token=|client_secret=|api_key=|key=)[^\s&\"']+"),
        r"\1[REDACTED]",
    ),
)


def apply_secret_patterns(
    text: str,
    patterns: tuple[tuple[re.Pattern[str], str], ...] = SECRET_PATTERNS,
) -> str:
    """Apply a redaction pattern table to `text`."""
    out = str(text or "")
    for pat, repl in patterns:
        out = pat.sub(repl, out)
    return out


def redact_text_with_secrets(
    text: str,
    secrets_list: list[str] | tuple[str, ...] | None = None,
    patterns: tuple[tuple[re.Pattern[str], str], ...] = SECRET_PATTERNS,
) -> str:
    """Redact literal secret values and regex secret patterns from `text`."""
    out = str(text or "")
    for secret in secrets_list or ():
        s = str(secret or "").strip()
        if len(s) >= 6 and s in out:
            out = out.replace(s, "[REDACTED]")
    return apply_secret_patterns(out, patterns)


def redact_obj(
    obj: Any,
    secrets_list: list[str] | tuple[str, ...] | None = None,
    patterns: tuple[tuple[re.Pattern[str], str], ...] = SECRET_PATTERNS,
) -> Any:
    """Recursively redact secrets inside nested JSON-like values before serialization."""
    if isinstance(obj, str):
        return redact_text_with_secrets(obj, secrets_list, patterns)
    if isinstance(obj, dict):
        return {
            (
                redact_text_with_secrets(k, secrets_list, patterns)
                if isinstance(k, str)
                else k
            ): redact_obj(v, secrets_list, patterns)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_obj(v, secrets_list, patterns) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(v, secrets_list, patterns) for v in obj)
    return obj


def atomic_write_text(path: Path | str, content: str, *, encoding: str = "utf-8") -> Path:
    """Atomically write `content` to `path` using a unique temp file in the target directory."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(
    path: Path | str,
    data: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    trailing_newline: bool = True,
) -> Path:
    """Atomically serialize `data` as JSON to `path`."""
    text = json.dumps(data, indent=indent, ensure_ascii=ensure_ascii)
    if trailing_newline:
        text += "\n"
    return atomic_write_text(path, text, encoding="utf-8")


def channel_now(timezone_name: str = "Asia/Kolkata") -> dt.datetime:
    """Return timezone-aware now for `timezone_name` (IST fallback if tzdata is unavailable)."""
    tz_clean = (timezone_name or "Asia/Kolkata").strip() or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo(tz_clean))
        except Exception:
            pass
    return dt.datetime.now(IST_TZ)


def parse_iso_dt(raw: Any) -> dt.datetime | None:
    """Parse ISO-8601 (incl. `Z`, `+0530`, bare dates) into an aware datetime; None on failure."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return dt.datetime.fromisoformat(f"{text}T00:00:00+00:00")
        norm = text.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", norm):
            norm = f"{norm[:-2]}:{norm[-2:]}"
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


def slugify(text: str, max_len: int = 48, fallback: str = "story") -> str:
    """Lowercase `a-z0-9_` slug capped at `max_len`, or `fallback` when empty."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    if not cleaned:
        return fallback
    return cleaned[:max_len].strip("_") or fallback


def filename_slug(text: str, max_len: int = 56, fallback: str = "episode") -> str:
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


def resolve_plugin_class(plugin_name: str):
    """Lazily resolve a registered `CreativePlugin` subclass (import deferred to avoid cycles)."""
    from core.plugins import resolve_plugin_class as _resolve

    return _resolve(plugin_name)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """Date of the n-th (1-based) `weekday` (Mon=0) in `month`."""
    first = dt.date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + dt.timedelta(days=offset + 7 * (n - 1))


def pacific_now(now_utc: dt.datetime | None = None) -> dt.datetime:
    """Return current America/Los_Angeles time (YouTube quota resets at midnight Pacific).

    Uses `zoneinfo` when tzdata is available, otherwise applies the US DST rule
    (second Sunday of March 02:00 -> first Sunday of November 02:00 local).
    """
    base = now_utc or dt.datetime.now(dt.timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=dt.timezone.utc)
    if ZoneInfo is not None:
        try:
            return base.astimezone(ZoneInfo("America/Los_Angeles"))
        except Exception:
            pass
    year = base.astimezone(dt.timezone(dt.timedelta(hours=-8))).year
    start_local = dt.datetime.combine(_nth_weekday(year, 3, 6, 2), dt.time(2, 0))
    end_local = dt.datetime.combine(_nth_weekday(year, 11, 6, 1), dt.time(2, 0))
    # DST starts at 02:00 PST (= 10:00 UTC) and ends at 02:00 PDT (= 09:00 UTC).
    start_utc = (start_local + dt.timedelta(hours=8)).replace(tzinfo=dt.timezone.utc)
    end_utc = (end_local + dt.timedelta(hours=7)).replace(tzinfo=dt.timezone.utc)
    offset = -7 if start_utc <= base < end_utc else -8
    return base.astimezone(dt.timezone(dt.timedelta(hours=offset)))


def next_pacific_midnight(now_utc: dt.datetime | None = None) -> dt.datetime:
    """Return the next Pacific-time midnight as an aware UTC datetime (quota reset instant)."""
    pt = pacific_now(now_utc)
    next_day = (pt + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    if pt.tzinfo is not None and getattr(pt.tzinfo, "key", None):
        # ZoneInfo: replace() on wall-clock keeps correct DST offset for the new date.
        return next_day.astimezone(dt.timezone.utc)
    # Fixed-offset fallback: recompute offset for the target date.
    probe = pacific_now(next_day.astimezone(dt.timezone.utc) + dt.timedelta(hours=12))
    off = probe.utcoffset() or dt.timedelta(hours=-8)
    return (next_day.replace(tzinfo=dt.timezone(off))).astimezone(dt.timezone.utc)


def read_optional_json_object(path: Path) -> dict[str, Any]:
    """Read optional metadata, returning an empty mapping for absent or invalid input."""
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


__all__ = [
    "read_optional_json_object",
    "GRAPH_API_BASE",
    "GRAPH_API_VERSION",
    "IST_TZ",
    "SECRET_PATTERNS",
    "SECRET_PATTERNS_WITH_PARAMS",
    "apply_secret_patterns",
    "atomic_write_json",
    "atomic_write_text",
    "channel_now",
    "next_pacific_midnight",
    "pacific_now",
    "parse_iso_dt",
    "redact_obj",
    "redact_text_with_secrets",
    "resolve_plugin_class",
    "slugify",
]
