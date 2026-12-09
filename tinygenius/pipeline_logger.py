"""Structured logging & JSONL event tracking with automatic secret redaction.

Outputs under `logs/`:
  - logs/daily_runner_YYYY-MM-DD.log
  - logs/pipeline_events.jsonl
  - logs/ep_<ID>_<slot>.log (per-episode detailed logs)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Iterator

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

ROOT_DIR = Path(__file__).resolve().parent
LOGS_DIR = ROOT_DIR / "logs"
EVENTS_JSONL = LOGS_DIR / "pipeline_events.jsonl"

SENSITIVE_ENV_VARS = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ELEVENLABS_API_KEY",
    "META_ACCESS_TOKEN",
    "CLOUDINARY_URL",
    "HF_TOKEN",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_ACCESS_KEY_ID",
    "KLING_ACCESS_KEY",
    "KLING_SECRET_KEY",
    "SUPABASE_SECRET_KEY",
    "SUPABASE_ADMIN_PASSWORD",
    "GROQ_API_KEY",
    "CLOUDFLARE_API_TOKEN",
)

SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"sk-[0-9A-Za-z_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"hf_[0-9A-Za-z]{16,}"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
    (re.compile(r"(?i)(Bearer\s+)[0-9A-Za-z\._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(access_token=|refresh_token=|client_secret=|api_key=)[^\s&\"']+"), r"\1[REDACTED]"),
]


def get_ist_now() -> dt.datetime:
    tz_name = os.getenv("TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo(tz_name))
        except Exception:
            pass
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


def today_str() -> str:
    return get_ist_now().date().isoformat()


def redact_text(text: str) -> str:
    out = text
    for env_key in SENSITIVE_ENV_VARS:
        val = os.getenv(env_key, "").strip()
        if len(val) >= 6:
            out = out.replace(val, f"[REDACTED_{env_key}]")
    for pat, repl in SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def redact_value(val: Any) -> Any:
    if isinstance(val, str):
        return redact_text(val)
    if isinstance(val, dict):
        return {
            k: (
                "[REDACTED]"
                if (not isinstance(v, (bool, int, float)) and any(s in str(k).lower() for s in ("secret", "token", "password", "api_key")))
                else redact_value(v)
            )
            for k, v in val.items()
        }
    if isinstance(val, (list, tuple)):
        return [redact_value(v) for v in val]
    return val


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return redact_text(rendered)


def get_logger(
    name: str = "pipeline",
    episode_id: int | None = None,
    slot: str | None = None,
    log_to_console: bool = False,
) -> logging.Logger:
    """Return a logger writing cleanly to daily log and optional per-episode log."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = f".ep_{episode_id}_{slot}" if episode_id is not None and slot else ""
    logger = logging.getLogger(f"kids_shorts.{name}{suffix}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    fmt = _RedactingFormatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    daily_path = LOGS_DIR / f"daily_runner_{today_str()}.log"
    fh_daily = logging.FileHandler(daily_path, encoding="utf-8")
    fh_daily.setFormatter(fmt)
    logger.addHandler(fh_daily)

    if episode_id is not None and slot:
        ep_path = LOGS_DIR / f"ep_{int(episode_id)}_{slot}.log"
        fh_ep = logging.FileHandler(ep_path, encoding="utf-8")
        fh_ep.setFormatter(fmt)
        logger.addHandler(fh_ep)

    if log_to_console:
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        logger.addHandler(ch)

    return logger


def log_event(
    event_type: str,
    episode_id: int | None = None,
    slot: str | None = None,
    status: str = "info",
    details: dict[str, Any] | str | None = None,
    duration_sec: float | None = None,
) -> dict[str, Any]:
    """Append a redacted structured event to logs/pipeline_events.jsonl."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    entry: dict[str, Any] = {
        "timestamp": get_ist_now().isoformat(timespec="seconds"),
        "event_type": event_type,
        "episode_id": episode_id,
        "slot": slot,
        "status": status,
    }
    if duration_sec is not None:
        entry["duration_sec"] = round(float(duration_sec), 3)
    if details is not None:
        entry["details"] = redact_value(details)

    with open(EVENTS_JSONL, "a", encoding="utf-8") as jf:
        jf.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if not event_type.startswith("supabase.") and event_type != "preflight.check":
        try:
            from tinygenius.uploaders.supabase_store import can_write, insert_pipeline_run

            if can_write():
                insert_pipeline_run(entry)
        except Exception:
            pass
    return entry


@contextlib.contextmanager
def stage_timer(
    stage_name: str,
    logger: logging.Logger | None = None,
    episode_id: int | None = None,
    slot: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Measure stage runtime and record start/finish/error events safely."""
    meta: dict[str, Any] = {}
    t0 = time.monotonic()
    if logger:
        logger.info("START %s", stage_name)
    try:
        yield meta
    except Exception as exc:
        elapsed = time.monotonic() - t0
        if logger:
            logger.error("FAILED %s (%.2fs): %s", stage_name, elapsed, exc)
        log_event(
            event_type=stage_name,
            episode_id=episode_id,
            slot=slot,
            status="error",
            details={"error": str(exc), **meta},
            duration_sec=elapsed,
        )
        raise
    else:
        elapsed = time.monotonic() - t0
        if logger:
            logger.info("DONE %s (%.2fs) %s", stage_name, elapsed, meta if meta else "")
        log_event(
            event_type=stage_name,
            episode_id=episode_id,
            slot=slot,
            status="ok",
            details=meta or None,
            duration_sec=elapsed,
        )


def read_recent_events(limit: int = 20) -> list[dict[str, Any]]:
    if not EVENTS_JSONL.exists():
        return []
    lines = EVENTS_JSONL.read_text(encoding="utf-8").splitlines()
    out: list[dict[str, Any]] = []
    for raw in lines[-limit:]:
        raw = raw.strip()
        if not raw:
            continue
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return out


def list_log_files() -> list[Path]:
    if not LOGS_DIR.exists():
        return []
    return sorted(LOGS_DIR.iterdir(), key=lambda p: p.name)
