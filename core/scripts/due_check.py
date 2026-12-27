#!/usr/bin/env python3
"""Lightweight "is anything due?" gate for scheduled `run_catchup` runs (stdlib only).

Used by `.github/workflows/_channel_pipeline.yml` BEFORE the virtualenv / Playwright / apt
steps so a scheduled tick with nothing to publish costs seconds instead of minutes.

It mirrors the selection rules of `BasePipelineRunner.run_catchup` closely enough to be a safe
pre-filter (it errs on the side of "due"):

* episode `scheduled_date` <= today (channel timezone) and status != "uploaded";
* its publish time (episode `publish_time_ist`, else the slot time from channel.yaml) is within
  20 minutes from now (the runner's catch-up horizon);
* quarantined episodes and episodes waiting for the YouTube quota reset are skipped.

Imports nothing from `core` (so `python core/scripts/due_check.py` needs no installed packages).
PyYAML is used when importable, otherwise a tiny indentation-based reader covers the few keys
needed from channel.yaml.

Exit codes: 0 = something is due (or the check could not decide -> fail open),
            10 = nothing due.  A one-line JSON summary is printed to stdout.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[2]
HORIZON_MINUTES = 20
EXIT_DUE = 0
EXIT_NOT_DUE = 10


def _scalar(raw: str) -> Any:
    text = raw.split(" #", 1)[0].strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def _mini_yaml(text: str) -> dict[str, Any]:
    """Parse nested `key: value` mappings (no lists/anchors) -- enough for channel.yaml lookups."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(-1, root)]
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or line.lstrip().startswith("- "):
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = re.match(r"^\s*([A-Za-z0-9_\-\.]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        key, rest = m.group(1), m.group(2)
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if rest.strip() == "" or rest.strip().startswith("#"):
            child: dict[str, Any] = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(rest)
    return root


def load_channel_yaml(channel: str, repo_root: Path) -> dict[str, Any]:
    path = repo_root / "core" / "channels" / channel / "channel.yaml"
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        if isinstance(data, dict):
            return data
    except ImportError:
        pass
    return _mini_yaml(text)


def _tz(name: str) -> dt.tzinfo:
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name or "Asia/Kolkata")
        except Exception:
            pass
    return dt.timezone(dt.timedelta(hours=5, minutes=30))


def _bool_val(raw: Any, default: bool = True) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _parse_iso(raw: Any) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        norm = text.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", norm):
            norm = f"{norm[:-2]}:{norm[-2:]}"
        parsed = dt.datetime.fromisoformat(norm)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


_TARGET_ALIASES: dict[str, str] = {
    "yt": "yt",
    "youtube": "yt",
    "ig": "ig",
    "instagram": "ig",
    "fb": "fb",
    "facebook": "fb",
}


def _effective_targets(
    ep: dict[str, Any],
    configured_targets: set[str] | None = None,
    fb_upload_mode: str = "standalone",
) -> set[str]:
    configured = set(configured_targets) if configured_targets else {"yt"}
    raw_ep = ep.get("upload_targets")
    if isinstance(raw_ep, (list, tuple, set)) and raw_ep:
        ep_set = {
            _TARGET_ALIASES.get(str(t).strip().lower(), str(t).strip().lower())
            for t in raw_ep
            if str(t).strip()
        }
        targets = configured & ep_set if configured else ep_set
    elif isinstance(raw_ep, str) and raw_ep.strip():
        ep_set = {
            _TARGET_ALIASES.get(t.strip().lower(), t.strip().lower())
            for t in raw_ep.split(",")
            if t.strip()
        }
        targets = configured & ep_set if configured else ep_set
    else:
        targets = configured
    if str(fb_upload_mode or "standalone").strip().lower() in {"off", "disabled", "ig_crosspost"}:
        targets.discard("fb")
    return targets


def needs_crosspost(ep, targets):
    """Finishing an existing YouTube upload never consumes another YouTube slot."""
    return bool(ep.get("youtube_url") and "yt" in targets and (
        ("ig" in targets and not (ep.get("ig_media_id") or ep.get("instagram_url")))
        or ("fb" in targets and not ep.get("facebook_url"))
    ))


def _slot_due_by_horizon(today: dt.date, tz: dt.tzinfo, time_str: str, horizon: dt.datetime) -> bool:
    try:
        hh, mm = str(time_str or "").split(":", 1)
        pub = dt.datetime(today.year, today.month, today.day, int(hh), int(mm[:2]), tzinfo=tz)
    except (ValueError, AttributeError):
        return True
    return pub <= horizon


def uploads_done_today(
    state: dict[str, Any],
    *,
    now: dt.datetime,
    launch_start: dt.date | None,
    upload_targets: set[str] | list[str] | tuple[str, ...] | None = None,
    fb_upload_mode: str = "standalone",
) -> int:
    """Count episodes uploaded today in the channel timezone (mirrors SchedulingMixin)."""
    today = now.date()
    today_iso = today.isoformat()
    tz = now.tzinfo or dt.timezone.utc
    configured: set[str] = set()
    if upload_targets:
        configured = {
            _TARGET_ALIASES.get(str(t).strip().lower(), str(t).strip().lower())
            for t in upload_targets
            if str(t).strip()
        }
    count = 0
    youtube_receipts: set[str] = set()
    for ep in state.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        ep_status = str(ep.get("status") or "").strip().lower()
        raw_date = str(ep.get("scheduled_date") or "").strip()
        sched: dt.date | None = None
        try:
            if raw_date:
                sched = dt.date.fromisoformat(raw_date[:10])
            elif launch_start is not None:
                sched = launch_start + dt.timedelta(days=max(1, int(ep.get("day") or 1)) - 1)
        except (ValueError, TypeError):
            sched = None
        if ep_status == "scheduled" and sched is not None and sched.isoformat() != today_iso:
            continue
        has_url = bool(ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"))
        is_uploaded = ep_status == "uploaded"
        if not (has_url or is_uploaded):
            continue
        timestamp = ep.get("last_uploaded_at")
        if "yt" in _effective_targets(ep, configured or None, fb_upload_mode):
            url = str(ep.get("youtube_url") or "").strip()
            if not url or url in youtube_receipts:
                continue
            timestamp = ep.get("youtube_scheduled_at") or ep.get("youtube_uploaded_at") or timestamp
        else:
            url = ""
        ts = _parse_iso(timestamp)
        if ts is not None:
            if ts.astimezone(tz).date() != today:
                continue
        elif sched is None or sched.isoformat() != today_iso:
            continue
        if url:
            youtube_receipts.add(url)
        count += 1
    return count


def due_episode_ids(
    state: dict[str, Any],
    *,
    now: dt.datetime,
    slot_times: dict[str, str],
    launch_start: dt.date | None,
) -> list[int]:
    """Return ids of episodes `run_catchup` would select right now."""
    today = now.date()
    horizon = now + dt.timedelta(minutes=HORIZON_MINUTES)
    tz = now.tzinfo or dt.timezone.utc
    due: list[int] = []
    for ep in state.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        if str(ep.get("status") or "pending").strip().lower() == "uploaded":
            continue
        if ep.get("quarantined") or ep.get("slot") == "bonus_2300":
            continue
        blocked = None if ep.get("youtube_url") else _parse_iso(ep.get("quota_blocked_until"))
        if blocked is not None and dt.datetime.now(dt.timezone.utc) < blocked:
            continue

        raw_date = str(ep.get("scheduled_date") or "").strip()
        try:
            if raw_date:
                sched = dt.date.fromisoformat(raw_date[:10])
            elif launch_start is not None:
                sched = launch_start + dt.timedelta(days=max(1, int(ep.get("day") or 1)) - 1)
            else:
                raise ValueError("no schedule date")
        except (ValueError, TypeError):
            due.append(int(ep.get("episode_id") or 0))  # cannot decide -> let the runner look
            continue
        if sched > today:
            continue

        time_str = str(ep.get("publish_time_ist") or "").strip() or slot_times.get(str(ep.get("slot") or ""), "")
        try:
            hh, mm = time_str.split(":", 1)
            pub = dt.datetime(sched.year, sched.month, sched.day, int(hh), int(mm[:2]), tzinfo=tz)
        except (ValueError, AttributeError):
            pub = dt.datetime(sched.year, sched.month, sched.day, 9, 0, tzinfo=tz)
        if pub > horizon:
            continue
        due.append(int(ep.get("episode_id") or 0))
    return due


def _has_due_supabase_reschedule(
    cfg: dict[str, Any],
    *,
    today_iso: str,
) -> bool:
    """Lightweight stdlib check for pending/generated episodes rescheduled in Supabase <= today."""
    supa_url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    supa_key = (os.environ.get("SUPABASE_SECRET_KEY") or "").strip()
    if not supa_url or not supa_key:
        return False
    supa_cfg = cfg.get("supabase") if isinstance(cfg.get("supabase"), dict) else {}
    table = str(supa_cfg.get("episodes_table") or "episodes").strip() or "episodes"
    qs = urllib.parse.urlencode(
        {
            "select": "episode_id",
            "status": "in.(pending,generated)",
            "scheduled_date": f"lte.{today_iso}",
            "limit": "1",
        }
    )
    req = urllib.request.Request(
        f"{supa_url}/rest/v1/{table}?{qs}",
        headers={
            "apikey": supa_key,
            "Authorization": f"Bearer {supa_key}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
            return isinstance(rows, list) and len(rows) > 0
    except Exception:
        return False


def check(channel: str, repo_root: Path, now_override: str | None = None) -> tuple[bool, dict[str, Any]]:
    cfg = load_channel_yaml(channel, repo_root)
    tz = _tz(str(cfg.get("timezone") or "Asia/Kolkata"))
    now = _parse_iso(now_override) if now_override else dt.datetime.now(tz)
    now = (now or dt.datetime.now(tz)).astimezone(tz)

    paths = cfg.get("paths") or {}
    ep_rel = str(paths.get("episodes_file") or "")
    if not ep_rel:
        return True, {"due": True, "reason": "no episodes_file in channel.yaml (fail-open)"}
    ep_path = Path(ep_rel)
    if not ep_path.is_absolute():
        ep_path = repo_root / ep_rel
    if not ep_path.is_file():
        return True, {"due": True, "reason": f"episodes file missing: {ep_rel} (fail-open)"}

    state = json.loads(ep_path.read_text(encoding="utf-8"))
    slot_times = {
        str(k): str((v or {}).get("time_ist") or (v or {}).get("publish_time_ist") or "")
        for k, v in (cfg.get("slots") or {}).items()
        if isinstance(v, dict)
    }
    extra = cfg.get("extra") if isinstance(cfg.get("extra"), dict) else {}
    raw_backlog_slots = extra.get("backlog_slots")
    if isinstance(raw_backlog_slots, dict):
        for bk_slot, bk_time in raw_backlog_slots.items():
            slot_times.setdefault(str(bk_slot), str(bk_time or "").strip())
    env_prefix = str(cfg.get("env_prefix") or "")
    launch_override = (
        (os.environ.get(f"{env_prefix}LAUNCH_START_DATE") if env_prefix else "")
        or os.environ.get("LAUNCH_START_DATE")
        or ""
    ).strip()
    launch_raw = (launch_override or str(state.get("launch_start_date") or cfg.get("launch_start_date") or "")).strip()
    try:
        launch_start = dt.date.fromisoformat(launch_raw) if launch_raw else None
    except ValueError:
        launch_start = None

    enforce_quota = _bool_val(extra.get("enforce_daily_quota"), True)
    try:
        daily_quota = max(0, int(cfg.get("daily_quota") or 0))
    except (ValueError, TypeError):
        daily_quota = 0
    try:
        backlog_extra = max(0, int(extra.get("backlog_extra_per_day") or 0))
    except (ValueError, TypeError):
        backlog_extra = 0

    ids = due_episode_ids(state, now=now, slot_times=slot_times, launch_start=launch_start)
    due_gen_backlog = 0
    if backlog_extra > 0 and daily_quota > 0:
        today_iso = now.date().isoformat()
        due_id_set = set(ids)
        for ep in state.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            eid = int(ep.get("episode_id") or 0)
            if str(ep.get("status") or "").strip().lower() != "generated":
                continue
            ep_sched = str(ep.get("scheduled_date") or "").strip()[:10]
            if eid in due_id_set or (ep_sched and ep_sched <= today_iso):
                due_gen_backlog += 1
    effective_quota = (
        daily_quota + min(backlog_extra, due_gen_backlog)
        if daily_quota > 0 and backlog_extra > 0
        else daily_quota
    )
    raw_targets = cfg.get("upload_targets")
    upload_targets = raw_targets if isinstance(raw_targets, (list, tuple, set)) and raw_targets else None
    fb_upload_mode = str(extra.get("fb_upload_mode") or "standalone")
    done_today = uploads_done_today(
        state,
        now=now,
        launch_start=launch_start,
        upload_targets=upload_targets,
        fb_upload_mode=fb_upload_mode,
    )
    if enforce_quota and effective_quota > 0 and done_today >= effective_quota:
        configured = {_TARGET_ALIASES.get(t, t) for t in (upload_targets or [])}
        partial = [ep["episode_id"] for ep in state.get("episodes", [])
                   if isinstance(ep, dict) and ep.get("episode_id") in ids
                   and needs_crosspost(ep, _effective_targets(ep, configured, fb_upload_mode))]
        if partial:
            return True, {"due": True, "reason": "crosspost_pending",
                          "due_episode_ids": partial, "due_count": len(partial)}
        return False, {
            "due": False,
            "channel": channel,
            "now": now.isoformat(timespec="seconds"),
            "uploads_today": done_today,
            "daily_quota": daily_quota,
            "effective_daily_quota": effective_quota,
            "reason": "daily_quota_reached",
            "due_episode_ids": [],
            "due_count": 0,
        }

    if not ids and _bool_val(extra.get("daily_topics"), False) and (not launch_start or now.date() >= launch_start):
        horizon = now + dt.timedelta(minutes=HORIZON_MINUTES)
        booked = {ep.get("slot") for ep in state["episodes"] if ep.get("scheduled_date") == now.date().isoformat()}
        missing = [
            slot
            for slot in cfg["slots"]
            if slot not in booked and _slot_due_by_horizon(now.date(), tz, slot_times.get(slot, ""), horizon)
        ]
        if missing:
            return True, {"due": True, "reason": "missing_daily_topics", "slots": missing, "due_count": len(missing)}
    if not ids and _has_due_supabase_reschedule(cfg, today_iso=now.date().isoformat()):
        return True, {
            "due": True,
            "channel": channel,
            "now": now.isoformat(timespec="seconds"),
            "uploads_today": done_today,
            "daily_quota": daily_quota,
            "effective_daily_quota": effective_quota,
            "due_episode_ids": [],
            "due_count": 1,
            "reason": "supabase_studio_reschedule_due",
        }
    return bool(ids), {
        "due": bool(ids),
        "channel": channel,
        "now": now.isoformat(timespec="seconds"),
        "uploads_today": done_today,
        "daily_quota": daily_quota,
        "effective_daily_quota": effective_quota,
        "due_episode_ids": ids[:20],
        "due_count": len(ids),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Is any episode due for run_catchup right now?")
    parser.add_argument("--channel", required=True)
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--now", default=None, help="ISO timestamp override (testing)")
    args = parser.parse_args(argv)
    try:
        is_due, info = check(args.channel, Path(args.repo_root), args.now)
    except Exception as exc:  # never block the pipeline on a gate bug
        print(json.dumps({"due": True, "reason": f"gate error (fail-open): {exc}"}))
        return EXIT_DUE
    print(json.dumps(info))
    return EXIT_DUE if is_due else EXIT_NOT_DUE


if __name__ == "__main__":
    sys.exit(main())
