"""Per-channel daily Cloudflare Workers AI neuron ledger (resets at 00:00 UTC).

Tracks estimated Cloudflare Workers AI neuron spend in `<data_dir>/cloudflare_ledger.json`
keyed by UTC date (keeping the last 7 days). Advisory accountant used alongside
`YouTubeQuotaLedger` so daily 3x Shorts always keep neuron priority before long-form
or optional scenes spend from the 10,000-neuron/day free allocation.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("core.cloudflare_ledger")

DEFAULT_NEURONS_PER_IMAGE = 260
DEFAULT_DAILY_NEURONS = 10000
KEEP_DAYS = 7


class CloudflareNeuronLedger:
    """Daily Cloudflare Workers AI neuron accountant persisted to JSON (UTC days)."""

    def __init__(
        self,
        path: Path | str,
        daily_limit: int = DEFAULT_DAILY_NEURONS,
        *,
        neurons_per_image: int = DEFAULT_NEURONS_PER_IMAGE,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.path = Path(path)
        self.daily_limit = max(0, int(daily_limit))
        self.neurons_per_image = max(1, int(neurons_per_image))
        self._now_fn = now_fn
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {"version": 1, "days": {}}
        self._last_sig: tuple[int, int] | None = None
        self._load_unlocked()

    def _now_utc(self) -> dt.datetime:
        if self._now_fn is not None:
            now = self._now_fn()
            if now.tzinfo is None:
                return now.replace(tzinfo=dt.timezone.utc)
            return now.astimezone(dt.timezone.utc)
        return dt.datetime.now(dt.timezone.utc)

    def date_key(self) -> str:
        """UTC calendar date (YYYY-MM-DD) for Cloudflare's daily 10,000-neuron reset."""
        return self._now_utc().date().isoformat()

    def next_reset_utc(self) -> dt.datetime:
        """Next UTC midnight reset timestamp."""
        now = self._now_utc()
        nxt = now.date() + dt.timedelta(days=1)
        return dt.datetime(nxt.year, nxt.month, nxt.day, 0, 0, 0, tzinfo=dt.timezone.utc)

    def _load(self) -> None:
        with self._lock:
            self._load_unlocked()

    def _load_unlocked(self) -> None:
        try:
            if self.path.is_file():
                st = self.path.stat()
                sig = (int(st.st_mtime_ns), int(st.st_size))
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("days"), dict):
                    self._data = {"version": 1, "days": dict(raw["days"])}
                    self._last_sig = sig
        except Exception as exc:
            logger.warning("Cloudflare ledger unreadable (%s); starting empty: %s", self.path, exc)
            self._data = {"version": 1, "days": {}}

    def _reload_if_changed_unlocked(self) -> None:
        try:
            if not self.path.is_file():
                return
            st = self.path.stat()
            sig = (int(st.st_mtime_ns), int(st.st_size))
            if sig != self._last_sig:
                self._load_unlocked()
        except OSError:
            pass

    def _prune(self) -> None:
        days = self._data.setdefault("days", {})
        for key in sorted(days.keys())[:-KEEP_DAYS]:
            days.pop(key, None)

    def save(self) -> None:
        """Atomically persist ledger (best-effort; thread-safe; never raises)."""
        with self._lock:
            self._save_unlocked()

    def _save_unlocked(self) -> None:
        try:
            self._prune()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(self._data, indent=2, sort_keys=True) + "\n")
                os.replace(tmp_name, self.path)
                try:
                    st = self.path.stat()
                    self._last_sig = (int(st.st_mtime_ns), int(st.st_size))
                except OSError:
                    pass
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except Exception as exc:
            logger.warning("Could not save Cloudflare ledger %s: %s", self.path, exc)

    # ------------------------------------------------------------- accounting
    def _today(self) -> dict[str, Any]:
        days = self._data.setdefault("days", {})
        entry = days.setdefault(self.date_key(), {"used": 0, "images": 0, "calls": {}})
        entry.setdefault("used", 0)
        entry.setdefault("images", 0)
        entry.setdefault("calls", {})
        return entry

    def used(self) -> int:
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = (self._data.get("days") or {}).get(self.date_key()) or {}
            return int(entry.get("used") or 0)

    def images_today(self) -> int:
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = (self._data.get("days") or {}).get(self.date_key()) or {}
            return int(entry.get("images") or 0)

    def remaining(self) -> int:
        return max(0, self.daily_limit - self.used())

    def remaining_images(self, *, reserve_images: int = 0) -> int:
        """How many images fit in today's remaining budget after leaving `reserve_images` untouched."""
        reserve_neurons = max(0, int(reserve_images)) * self.neurons_per_image
        avail = max(0, self.remaining() - reserve_neurons)
        return avail // self.neurons_per_image

    def can_spend_images(self, count: int, *, reserve_images: int = 0) -> bool:
        return self.remaining_images(reserve_images=reserve_images) >= max(0, int(count))

    def reserve_image(
        self,
        units: int = 1,
        *,
        label: str = "image",
        reserve_images: int = 0,
        neurons: int | None = None,
    ) -> bool:
        """Atomically check and reserve `units` image slots under `self._lock`.

        Safe for parallel worker threads: avoids check-then-act races between
        `can_spend_images()` and `record_image()`. Call `refund_image()` if the
        subsequent image generation call fails before spending Cloudflare quota.
        """
        count = max(0, int(units))
        if count == 0:
            return True
        per_unit = max(1, int(neurons if neurons is not None else self.neurons_per_image))
        need_neurons = count * per_unit
        reserve_neurons = max(0, int(reserve_images)) * self.neurons_per_image
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = self._today()
            used_now = int(entry.get("used") or 0)
            avail = max(0, self.daily_limit - used_now - reserve_neurons)
            if avail < need_neurons:
                return False
            entry["used"] = used_now + need_neurons
            entry["images"] = int(entry.get("images") or 0) + count
            if label:
                calls = entry["calls"]
                calls[label] = int(calls.get(label) or 0) + count
            self._save_unlocked()
            return True

    def refund_image(
        self,
        units: int = 1,
        *,
        label: str = "image",
        neurons: int | None = None,
    ) -> int:
        """Atomically refund previously reserved `units` when rendering fails."""
        count = max(0, int(units))
        per_unit = max(1, int(neurons if neurons is not None else self.neurons_per_image))
        refund_neurons = count * per_unit
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = self._today()
            if count > 0:
                entry["used"] = max(0, int(entry.get("used") or 0) - refund_neurons)
                entry["images"] = max(0, int(entry.get("images") or 0) - count)
                if label:
                    calls = entry["calls"]
                    if label in calls:
                        rem_calls = max(0, int(calls.get(label) or 0) - count)
                        if rem_calls > 0:
                            calls[label] = rem_calls
                        else:
                            calls.pop(label, None)
                self._save_unlocked()
            return int(entry.get("used") or 0)

    def record_image(self, label: str = "image", *, neurons: int | None = None) -> int:
        spent = max(1, int(neurons if neurons is not None else self.neurons_per_image))
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = self._today()
            entry["used"] = int(entry.get("used") or 0) + spent
            entry["images"] = int(entry.get("images") or 0) + 1
            if label:
                calls = entry["calls"]
                calls[label] = int(calls.get(label) or 0) + 1
            self._save_unlocked()
            return int(entry["used"])

    def mark_exhausted(self, label: str = "cf_429_exhausted") -> int:
        """Align the ledger when Cloudflare returns HTTP 429 daily allocation exhausted."""
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = self._today()
            rem = max(0, self.daily_limit - int(entry.get("used") or 0))
            if rem > 0:
                entry["used"] = int(entry.get("used") or 0) + rem
                calls = entry["calls"]
                calls[label] = int(calls.get(label) or 0) + 1
                self._save_unlocked()
            return int(entry.get("used") or 0)

    def summary(self) -> str:
        return (
            f"Cloudflare AI {self.used()}/{self.daily_limit} neurons "
            f"({self.images_today()} imgs, UTC {self.date_key()}, ~{self.remaining_images()} imgs left)"
        )


__all__ = [
    "CloudflareNeuronLedger",
    "DEFAULT_DAILY_NEURONS",
    "DEFAULT_NEURONS_PER_IMAGE",
    "KEEP_DAYS",
]
