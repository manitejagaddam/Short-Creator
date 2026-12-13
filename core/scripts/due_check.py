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
import re
import sys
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
        if ep.get("quarantined"):
            continue
        blocked = _parse_iso(ep.get("quota_blocked_until"))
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
    launch_raw = str(state.get("launch_start_date") or cfg.get("launch_start_date") or "").strip()
    try:
        launch_start = dt.date.fromisoformat(launch_raw) if launch_raw else None
    except ValueError:
        launch_start = None

    ids = due_episode_ids(state, now=now, slot_times=slot_times, launch_start=launch_start)
    return bool(ids), {
        "due": bool(ids),
        "channel": channel,
        "now": now.isoformat(timespec="seconds"),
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
