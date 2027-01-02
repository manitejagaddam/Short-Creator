"""Process-local synchronization and atomic snapshots for daily provider usage.

Workers in the same process share a lock per checkpoint path. Independent cloud
jobs still reconcile their operation journals through the shared quota store.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import Any, Callable
from weakref import WeakValueDictionary

from core.shared.spend import baseline
from core.shared.util import atomic_write_json

KEEP_DAYS = 7
_locks = WeakValueDictionary()
_registry_lock = threading.Lock()


def _lock_for(path: Path):
    key = path.resolve()
    with _registry_lock:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


class DailyLedger:
    """Provider subclasses own their reset calendar and spending rules."""

    def __init__(
        self,
        path: Path | str,
        daily_limit: int,
        *,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.path = Path(path)
        self.daily_limit = max(0, int(daily_limit))
        self._now_fn = now_fn
        self._lock = _lock_for(self.path)
        self._data: dict[str, Any] = {"version": 1, "days": {}}
        self._last_sig: tuple[int, int, int] | None = None
        self._load()

    def _now_utc(self) -> dt.datetime:
        now = self._now_fn() if self._now_fn else dt.datetime.now(dt.timezone.utc)
        if now.tzinfo is None:
            return now.replace(tzinfo=dt.timezone.utc)
        return now.astimezone(dt.timezone.utc)

    def date_key(self) -> str:
        raise NotImplementedError

    def _signature(self):
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise RuntimeError(
                "Quota ledger unreadable. Refusing to reset spend."
            ) from exc
        # Atomic replacement can leave both file size and timestamp unchanged.
        return stat.st_ino, stat.st_mtime_ns, stat.st_size

    def _load(self) -> None:
        with self._lock:
            self._load_unlocked()

    def _load_unlocked(self, signature=None) -> None:
        signature = signature or self._signature()
        if signature is None:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            days = raw["days"]
            for entry in days.values():
                baseline(entry)
        except Exception as exc:
            raise RuntimeError(
                "Quota ledger unreadable. Refusing to reset spend."
            ) from exc
        self._data = {"version": 1, "days": days}
        self._last_sig = signature

    def _reload_if_changed_unlocked(self) -> None:
        signature = self._signature()
        if signature is not None and signature != self._last_sig:
            self._load_unlocked(signature)

    def _prune(self) -> None:
        days = self._data["days"]
        for key in sorted(days)[:-KEEP_DAYS]:
            del days[key]

    def _save_unlocked(self) -> None:
        try:
            self._prune()
            atomic_write_json(self.path, self._data, indent=2, ensure_ascii=True)
            self._last_sig = self._signature()
        except Exception as exc:
            raise RuntimeError("Quota checkpoint failed") from exc

    def save(self) -> None:
        with self._lock:
            self._reload_if_changed_unlocked()
            self._save_unlocked()

    def used(self) -> int:
        with self._lock:
            self._reload_if_changed_unlocked()
            entry = self._data["days"].get(self.date_key(), {})
            return int(entry.get("used") or 0)

    def remaining(self) -> int:
        return max(0, self.daily_limit - self.used())
