"""Channel-isolated Supabase Storage GC and snapshot-vs-relational sync checker.

Dry-run by default: lists orphaned `pipeline-private/state/*` blobs (preserving
`current`, `previous`, and blobs newer than `--min-age-hours`), plus expired
`diagnostics/*` and `artwork/*` objects older than `--retention-days`. Deletes
only when `--apply` is explicitly supplied.

Strictly isolated per channel: reads only `STATE_SUPABASE_URL` /
`STATE_SUPABASE_SECRET_KEY` (or the selected channel's own config locally when
not running in GitHub Actions) and never prints URLs, keys, or tokens.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any

from core.ci.cloud_state import BUCKET, CHANNELS, STATE, connection
from core.ci.runtime_snapshot import tracker_files
from core.shared.supabase_rest import paginated_get, request_with_retry

EPISODE_TABLES: dict[str, str] = {
    "tiny_genius": "episodes",
    "zinker": "zinker_episodes",
}

_STATE_BLOB_RE = re.compile(r"^state/[0-9a-f]{32}/[0-9]{4}\.bin$")
_MAX_LISTED_KEYS = 50
_DELETE_CHUNK_SIZE = 50
_MAX_LIST_DEPTH = 6


def _parse_timestamp(entry: dict[str, Any]) -> datetime | None:
    """Parse Supabase Storage ISO timestamp, returning None if missing/invalid."""
    for field in ("updated_at", "created_at"):
        raw = entry.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        text = raw.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _entry_size(entry: dict[str, Any]) -> int:
    meta = entry.get("metadata")
    if isinstance(meta, dict):
        raw = meta.get("size")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return max(0, int(raw))
    return 0


def _is_folder(entry: dict[str, Any]) -> bool:
    return entry.get("id") is None and entry.get("metadata") is None


def list_storage_prefix(
    db: Any,
    prefix: str,
    *,
    page_size: int = 1000,
    timeout: int | float | tuple[float, float] = (10, 60),
    _depth: int = 0,
) -> list[dict[str, Any]]:
    """Recursively list objects under `prefix` in `pipeline-private`."""
    if _depth > _MAX_LIST_DEPTH:
        return []
    clean = prefix.strip("/")
    step = max(1, int(page_size))
    offset = 0
    results: list[dict[str, Any]] = []
    endpoint = f"{db.url}/storage/v1/object/list/{BUCKET}"
    session = getattr(db, "http", None)

    while True:
        payload = {
            "prefix": clean,
            "limit": step,
            "offset": offset,
            "sortBy": {"column": "name", "order": "asc"},
        }
        resp = request_with_retry(
            "POST",
            endpoint,
            session=session,
            idempotent=True,
            timeout=timeout,
            allow_redirects=False,
            json=payload,
        )
        if not resp.ok:
            raise RuntimeError(f"Storage list failed: HTTP {resp.status_code}")
        entries = resp.json()
        if not isinstance(entries, list):
            raise RuntimeError("Storage list returned non-list JSON")
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip("/")
            if not name or ".." in name or name == ".emptyFolderPlaceholder":
                continue
            full_key = f"{clean}/{name}" if clean else name
            if _is_folder(entry):
                results.extend(
                    list_storage_prefix(
                        db,
                        full_key,
                        page_size=step,
                        timeout=timeout,
                        _depth=_depth + 1,
                    )
                )
            else:
                results.append(
                    {
                        "key": full_key,
                        "updated_at": entry.get("updated_at"),
                        "created_at": entry.get("created_at"),
                        "size": _entry_size(entry),
                    }
                )
        if not entries or len(entries) < step:
            break
        offset += len(entries)

    return results


def _protected_state_keys(head: dict[str, Any]) -> set[str]:
    protected: set[str] = set()
    for slot in ("current", "previous"):
        info = head.get(slot)
        if isinstance(info, dict):
            for key in info.get("keys") or ():
                if isinstance(key, str) and key.strip():
                    protected.add(key.strip().lstrip("/"))
    return protected


def _summarize_selection(
    keys: list[str],
    size_map: dict[str, int],
    *,
    total_objects: int,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ordered = sorted(keys)
    info: dict[str, Any] = {
        "total_objects": total_objects,
        "selected_count": len(ordered),
        "selected_bytes": sum(size_map.get(k, 0) for k in ordered),
        "selected_keys": ordered[:_MAX_LISTED_KEYS],
    }
    if len(ordered) > _MAX_LISTED_KEYS:
        info["keys_truncated"] = True
    if extra:
        info.update(extra)
    return info


def select_gc_targets(
    head: dict[str, Any],
    state_objects: list[dict[str, Any]],
    diagnostics_objects: list[dict[str, Any]],
    artwork_objects: list[dict[str, Any]],
    *,
    now: datetime,
    min_age_hours: float = 24.0,
    retention_days: float = 30.0,
) -> tuple[list[str], dict[str, Any]]:
    """Select orphaned `state/` blobs and expired `diagnostics/` + `artwork/` objects."""
    now_utc = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    min_age = timedelta(hours=max(0.0, float(min_age_hours)))
    max_age = timedelta(days=max(0.0, float(retention_days)))

    protected = _protected_state_keys(head)
    current_keys = (head.get("current") or {}).get("keys") if isinstance(head.get("current"), dict) else None
    has_current = bool(current_keys)

    state_selected: list[str] = []
    state_sizes: dict[str, int] = {}
    protected_seen = 0
    recent_kept = 0
    unknown_ts_kept = 0
    for obj in state_objects:
        key = str(obj.get("key") or "").lstrip("/")
        state_sizes[key] = int(obj.get("size") or 0)
        if not has_current:
            continue
        if key in protected:
            protected_seen += 1
            continue
        if not _STATE_BLOB_RE.fullmatch(key):
            continue
        ts = _parse_timestamp(obj)
        if ts is None:
            unknown_ts_kept += 1
            continue
        if (now_utc - ts) < min_age:
            recent_kept += 1
            continue
        state_selected.append(key)

    def _select_expired(prefix: str, objects: list[dict[str, Any]]) -> tuple[list[str], dict[str, int], int]:
        selected: list[str] = []
        sizes: dict[str, int] = {}
        skipped_ts = 0
        for obj in objects:
            key = str(obj.get("key") or "").lstrip("/")
            sizes[key] = int(obj.get("size") or 0)
            if not key.startswith(prefix) or ".." in key:
                continue
            ts = _parse_timestamp(obj)
            if ts is None:
                skipped_ts += 1
                continue
            if (now_utc - ts) >= max_age:
                selected.append(key)
        return selected, sizes, skipped_ts

    diag_selected, diag_sizes, diag_unknown_ts = _select_expired("diagnostics/", diagnostics_objects)
    art_selected, art_sizes, art_unknown_ts = _select_expired("artwork/", artwork_objects)

    all_selected = sorted(set(state_selected + diag_selected + art_selected))
    state_extra: dict[str, Any] = {
        "protected_count": protected_seen,
        "kept_recent_count": recent_kept,
        "kept_unknown_ts_count": unknown_ts_kept,
    }
    if not has_current:
        state_extra["refused_reason"] = "missing_current_pointer"

    sections = {
        "state": _summarize_selection(
            state_selected,
            state_sizes,
            total_objects=len(state_objects),
            extra=state_extra,
        ),
        "diagnostics": _summarize_selection(
            diag_selected,
            diag_sizes,
            total_objects=len(diagnostics_objects),
            extra={"kept_unknown_ts_count": diag_unknown_ts},
        ),
        "artwork": _summarize_selection(
            art_selected,
            art_sizes,
            total_objects=len(artwork_objects),
            extra={"kept_unknown_ts_count": art_unknown_ts},
        ),
    }
    return all_selected, sections


def check_sync(db: Any, head: dict[str, Any]) -> dict[str, Any]:
    """Compare relational episodes table against `pipeline-runtime-v1` snapshot tracker."""
    table = EPISODE_TABLES[db.channel]
    values = tracker_files(db, head["current"])
    snap_rows = json.loads(base64.b64decode(values[db.tracker]))["episodes"]
    snap_by_id: dict[int, str] = {}
    for row in snap_rows:
        eid = int(row["episode_id"])
        snap_by_id[eid] = str(row.get("status") or "").strip().lower()

    session = getattr(db, "http", None)
    headers = dict(getattr(session, "headers", {}) or {})
    db_rows = paginated_get(
        f"{db.url}/rest/v1/{table}",
        headers=headers,
        params={
            "select": "episode_id,status",
            "order": "episode_id.asc",
        },
        timeout=20,
        session=session,
    )
    db_by_id: dict[int, str] = {}
    for row in db_rows:
        raw_eid = row.get("episode_id")
        if raw_eid is None or isinstance(raw_eid, bool):
            continue
        db_by_id[int(raw_eid)] = str(row.get("status") or "").strip().lower()

    orphan_db_ids = sorted(set(db_by_id) - set(snap_by_id))
    missing_db_ids = sorted(set(snap_by_id) - set(db_by_id))
    status_mismatches = [
        {
            "episode_id": eid,
            "snapshot_status": snap_by_id[eid],
            "db_status": db_by_id[eid],
        }
        for eid in sorted(set(snap_by_id) & set(db_by_id))
        if snap_by_id[eid] != db_by_id[eid]
    ]
    in_sync = not orphan_db_ids and not missing_db_ids and not status_mismatches
    return {
        "table": table,
        "snapshot_count": len(snap_by_id),
        "db_count": len(db_by_id),
        "orphan_db_count": len(orphan_db_ids),
        "orphan_db_ids": orphan_db_ids[:_MAX_LISTED_KEYS],
        "missing_db_count": len(missing_db_ids),
        "missing_db_ids": missing_db_ids[:_MAX_LISTED_KEYS],
        "status_mismatch_count": len(status_mismatches),
        "status_mismatches": status_mismatches[:_MAX_LISTED_KEYS],
        "in_sync": in_sync,
    }


def run_gc(
    db: Any,
    *,
    apply: bool = False,
    check_sync_flag: bool = False,
    min_age_hours: float = 24.0,
    retention_days: float = 30.0,
    now: datetime | None = None,
    list_fn=list_storage_prefix,
) -> dict[str, Any]:
    """Run dry-run or apply GC (and optional sync check) for a single channel."""
    current_time = now or datetime.now(timezone.utc)
    head = db.read(STATE)
    state_objects = list_fn(db, "state/")
    diagnostics_objects = list_fn(db, "diagnostics/")
    artwork_objects = list_fn(db, "artwork/")

    to_delete, sections = select_gc_targets(
        head,
        state_objects,
        diagnostics_objects,
        artwork_objects,
        now=current_time,
        min_age_hours=min_age_hours,
        retention_days=retention_days,
    )

    deleted_count = 0
    failed_chunks = 0
    if apply and to_delete:
        protected = _protected_state_keys(head)
        safe_targets = [k for k in to_delete if k not in protected]
        for i in range(0, len(safe_targets), _DELETE_CHUNK_SIZE):
            chunk = safe_targets[i : i + _DELETE_CHUNK_SIZE]
            try:
                db.request(
                    "DELETE",
                    f"/storage/v1/object/{BUCKET}",
                    json={"prefixes": chunk},
                )
                deleted_count += len(chunk)
            except Exception:
                failed_chunks += 1

    summary: dict[str, Any] = {
        "channel": db.channel,
        "mode": "apply" if apply else "dry-run",
        "min_age_hours": float(min_age_hours),
        "retention_days": float(retention_days),
        "candidate_count": len(to_delete),
        "deleted_count": deleted_count,
        "failed_chunks": failed_chunks,
        **sections,
    }
    if check_sync_flag:
        summary["sync"] = check_sync(db, head)
    return summary


def format_summary_text(summary: dict[str, Any]) -> str:
    """Format a concise, secret-free human-readable GC summary."""
    lines = [
        f"channel={summary['channel']} mode={summary['mode']} "
        f"candidates={summary['candidate_count']} deleted={summary['deleted_count']} "
        f"failed_chunks={summary['failed_chunks']}"
    ]
    for bucket in ("state", "diagnostics", "artwork"):
        sec = summary[bucket]
        lines.append(
            f"  {bucket}: total={sec['total_objects']} selected={sec['selected_count']} "
            f"bytes={sec['selected_bytes']}"
        )
    if "sync" in summary:
        sync = summary["sync"]
        lines.append(
            f"  sync({sync['table']}): in_sync={sync['in_sync']} "
            f"snapshot={sync['snapshot_count']} db={sync['db_count']} "
            f"orphans={sync['orphan_db_count']} missing={sync['missing_db_count']} "
            f"status_mismatches={sync['status_mismatch_count']}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Channel-isolated Supabase Storage GC and sync parity check. "
            "Requires STATE_SUPABASE_URL/STATE_SUPABASE_SECRET_KEY matching --channel in CI."
        )
    )
    parser.add_argument("--channel", required=True, choices=tuple(CHANNELS))
    parser.add_argument("--apply", action="store_true", help="Delete selected objects (default: dry-run)")
    parser.add_argument(
        "--check-sync",
        action="store_true",
        help="Verify episodes table vs pipeline-runtime-v1 parity; exit non-zero on drift",
    )
    parser.add_argument("--min-age-hours", type=float, default=24.0)
    parser.add_argument("--retention-days", type=float, default=30.0)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    opts = parser.parse_args(argv)

    db = connection(opts.channel, shared=False)
    summary = run_gc(
        db,
        apply=opts.apply,
        check_sync_flag=opts.check_sync,
        min_age_hours=opts.min_age_hours,
        retention_days=opts.retention_days,
    )
    if opts.format == "text":
        print(format_summary_text(summary))
    else:
        print(json.dumps(summary, indent=2, sort_keys=True))

    if summary["failed_chunks"] > 0:
        return 1
    if opts.check_sync and not summary.get("sync", {}).get("in_sync", False):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
