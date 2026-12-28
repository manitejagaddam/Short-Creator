"""Resolve the logical publishing day and bound repeated long-topic deferrals."""

import datetime as dt
import os
import re
from typing import Any

from core.scheduling.dates import resolve_target_date

_MAX_COOLDOWN_RECORDS = 60


def resolve_logical_date(runner) -> dt.date:
    raw = (os.environ.get("TARGET_DATE") or os.environ.get("INPUT_DATE") or "").strip()
    if raw:
        try:
            return resolve_target_date(raw)
        except ValueError:
            # Long drafts also accept timestamps saved by older runners.
            try:
                return dt.date.fromisoformat(raw[:10])
            except ValueError:
                pass
    return runner.now().date()


def _sanitize_topic_key(raw: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(raw or "").lower()).strip()
    return text[:80] if text else "unknown"


def sanitize_reason_code(raw: Any, default: str = "deferred") -> str:
    text = re.sub(r"[^a-z0-9_:]", "", str(raw or "").lower()).strip()
    return text[:48] if text else default


def active_cooldown_keys(state: dict[str, Any], target_date_iso: str) -> list[str]:
    rows = state.get("deferred_topics")
    if not isinstance(rows, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("target_date") or "") != target_date_iso:
            continue
        key = _sanitize_topic_key(row.get("topic_key"))
        if key != "unknown" and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def record_deferred_topic(
    state: dict[str, Any],
    *,
    topic_key: Any,
    target_date_iso: str,
    reason_code: Any,
    default_reason: str = "deferred",
) -> dict[str, Any]:
    safe_key = _sanitize_topic_key(topic_key)
    safe_reason = sanitize_reason_code(reason_code, default_reason)
    rows = state.get("deferred_topics")
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        if (
            isinstance(row, dict)
            and str(row.get("topic_key") or "") == safe_key
            and str(row.get("target_date") or "") == target_date_iso
        ):
            row["reason_code"] = safe_reason
            row["attempts"] = int(row.get("attempts") or 0) + 1
            state["deferred_topics"] = rows[-_MAX_COOLDOWN_RECORDS:]
            return dict(row)
    entry = {
        "topic_key": safe_key,
        "target_date": target_date_iso,
        "reason_code": safe_reason,
        "attempts": 1,
    }
    rows.append(entry)
    state["deferred_topics"] = rows[-_MAX_COOLDOWN_RECORDS:]
    return dict(entry)
