"""Per-channel daily YouTube Data API quota ledger (resets at midnight Pacific time).

The ledger is a tiny JSON file (`<channel data dir>/quota_ledger.json`) keyed by the
America/Los_Angeles date, keeping only the last ~7 days::

    {"version": 1, "days": {"2026-12-13": {"used": 3400, "calls": {"upload": 2, ...}}}}

It is advisory (the YouTube console is the source of truth): the runner uses it to avoid
starting uploads that would exceed `quotas.youtube_units_day` and to skip optional calls
(captions, thumbnails, starter comment, playlist insert) when they would eat into the budget
reserved for still-due uploads.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from core.shared.util import next_pacific_midnight, pacific_now

logger = logging.getLogger("core.quota")

# Official per-call quota costs (YouTube Data API v3).
COST_TABLE: dict[str, int] = {
    "upload": 1600,  # videos.insert
    "caption": 400,  # captions.insert
    "thumbnail": 50,  # thumbnails.set
    "comment": 50,  # commentThreads.insert
    "playlist_insert": 50,  # playlistItems.insert
    "playlist_create": 50,  # playlists.insert
    "video_update": 50,  # videos.update
    "list": 1,  # *.list reads
}
# Extra per-episode units to hold back for cheap reads (channels.list lock check, playlist lists).
READ_MARGIN_UNITS = 5
KEEP_DAYS = 7


class YouTubeQuotaLedger:
    """Daily YouTube quota accountant persisted to JSON (Pacific-time days)."""

    def __init__(
        self,
        path: Path | str,
        daily_limit: int = 10000,
        *,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.path = Path(path)
        self.daily_limit = max(0, int(daily_limit))
        self._now_fn = now_fn
        self._data: dict[str, Any] = {"version": 1, "days": {}}
        self._load()

    # ------------------------------------------------------------------ time
    def _now_utc(self) -> dt.datetime:
        if self._now_fn is not None:
            now = self._now_fn()
            if now.tzinfo is None:
                now = now.replace(tzinfo=dt.timezone.utc)
            return now.astimezone(dt.timezone.utc)
        return dt.datetime.now(dt.timezone.utc)

    def date_key(self) -> str:
        """Pacific-time calendar date (YYYY-MM-DD) that the quota currently counts against."""
        return pacific_now(self._now_utc()).date().isoformat()

    def next_reset_utc(self) -> dt.datetime:
        """Next quota reset instant (next Pacific midnight) as aware UTC."""
        return next_pacific_midnight(self._now_utc())

    # --------------------------------------------------------------- storage
    def _load(self) -> None:
        try:
            if self.path.is_file():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("days"), dict):
                    self._data = {"version": 1, "days": dict(raw["days"])}
        except Exception as exc:
            logger.warning("Quota ledger unreadable (%s); starting empty: %s", self.path, exc)
            self._data = {"version": 1, "days": {}}

    def _prune(self) -> None:
        days = self._data.setdefault("days", {})
        for key in sorted(days.keys())[:-KEEP_DAYS]:
            days.pop(key, None)

    def save(self) -> None:
        """Atomically persist the ledger (best-effort; never raises)."""
        try:
            self._prune()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as exc:
            logger.warning("Could not save quota ledger %s: %s", self.path, exc)

    # ------------------------------------------------------------- accounting
    def _today(self) -> dict[str, Any]:
        days = self._data.setdefault("days", {})
        entry = days.setdefault(self.date_key(), {"used": 0, "calls": {}})
        entry.setdefault("used", 0)
        entry.setdefault("calls", {})
        return entry

    def used(self) -> int:
        """Units recorded against the current Pacific day."""
        entry = (self._data.get("days") or {}).get(self.date_key()) or {}
        return int(entry.get("used") or 0)

    def remaining(self) -> int:
        """Units left today (never negative)."""
        return max(0, self.daily_limit - self.used())

    def can_spend(self, units: int, optional: bool = True, *, reserve: int = 0) -> bool:
        """Return True if `units` fit in today's budget.

        Required calls (`optional=False`, e.g. the 1600-unit upload) only need the units
        themselves. Optional calls must additionally leave `reserve` units untouched (units
        held back for required uploads of other still-due episodes).
        """
        need = max(0, int(units))
        if optional:
            need += max(0, int(reserve))
        return self.remaining() >= need

    def record(self, units: int, label: str = "") -> int:
        """Record actual spend (persisted immediately). Returns units used today."""
        spent = max(0, int(units))
        if spent == 0:
            return self.used()
        entry = self._today()
        entry["used"] = int(entry.get("used") or 0) + spent
        if label:
            calls = entry["calls"]
            calls[label] = int(calls.get(label) or 0) + 1
        self.save()
        return int(entry["used"])

    def summary(self) -> str:
        return (
            f"YouTube quota {self.used()}/{self.daily_limit} units used "
            f"(PT {self.date_key()}, {self.remaining()} left)"
        )


__all__ = ["COST_TABLE", "KEEP_DAYS", "READ_MARGIN_UNITS", "YouTubeQuotaLedger"]
