"""Show delivery outcomes separately from the GitHub job exit code."""

import datetime as dt
import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ALLOWED_PLATFORMS = ("youtube", "instagram", "facebook")
DEFAULT_REQUIRED_PLATFORMS = ("youtube", "instagram")


def resolve_target_date(raw=None, *, now=None):
    """Resolve and validate the logical IST target date (YYYY-MM-DD)."""
    if raw is None:
        raw = os.getenv("TARGET_DATE") or os.getenv("INPUT_DATE") or ""
    if isinstance(raw, dt.datetime):
        return raw.astimezone(IST).date() if raw.tzinfo else raw.date()
    if isinstance(raw, dt.date):
        return raw
    text = str(raw).strip()
    if not text:
        current = now if now is not None else dt.datetime.now(IST)
        if current.tzinfo is not None:
            return current.astimezone(IST).date()
        return current.date()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("Invalid target_date: expected YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise ValueError("Invalid target_date: expected YYYY-MM-DD") from None


def normalize_required_platforms(raw=None):
    """Normalize allowlisted receipt platform names."""
    if raw is None:
        return DEFAULT_REQUIRED_PLATFORMS
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    result = []
    for item in items:
        name = str(item or "").strip().lower()
        if not name:
            continue
        if name not in ALLOWED_PLATFORMS:
            raise ValueError("Unsupported platform in required_platforms")
        if name not in result:
            result.append(name)
    return tuple(result) if result else DEFAULT_REQUIRED_PLATFORMS


def _safe_episode_id(value):
    text = str(value if value is not None else "").strip()
    return text if text.isascii() and text.isdecimal() else "none"


def _safe_slot(value):
    text = str(value or "").strip()
    return text if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", text) else "unknown"


def _stamp_on_date(stamp, target):
    if not stamp:
        return False
    try:
        value = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return False
    return bool(value.tzinfo and value.astimezone(IST).date() == target)


def receipts_today(episodes, day):
    target = resolve_target_date(day)
    urls = set()
    for ep in episodes:
        if not ep.get("youtube_url"):
            continue
        stamp = (
            ep.get("youtube_scheduled_at")
            or ep.get("youtube_uploaded_at")
            or ep.get("last_uploaded_at")
        )
        if _stamp_on_date(stamp, target):
            urls.add(ep["youtube_url"])
    return len(urls)


def receipt_status(ep, day, required_platforms=DEFAULT_REQUIRED_PLATFORMS):
    """Return strictly boolean/metadata delivery status for one episode on day."""
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    has_yt_url = bool(str(ep.get("youtube_url") or "").strip())
    on_target_date = str(ep.get("scheduled_date") or "")[:10] == target.isoformat()
    # Keep receipts_today() strictly date-scoped for daily quota reporting while
    # accepting cross-day / duplicate-guarded YouTube receipts for this episode.
    yt_ok = bool(receipts_today([ep], target)) or (
        has_yt_url and (on_target_date or _stamp_on_date(ep.get("last_uploaded_at"), target))
    )
    flags = {
        "youtube": yt_ok,
        "instagram": bool(ep.get("instagram_url") or ep.get("ig_media_id")),
        "facebook": bool(
            ep.get("facebook_url") or ep.get("fb_video_id") or ep.get("fb_post_id")
        ),
    }
    status_ok = ep.get("status") in ("uploaded", "scheduled")
    missing = [name for name in required if not flags[name]]
    return {
        "youtube": flags["youtube"],
        "instagram": flags["instagram"],
        "facebook": flags["facebook"],
        "status_ok": status_ok,
        "required": required,
        "missing": missing,
        "delivered": status_ok and not missing,
    }


def fully_delivered(ep, day):
    return receipt_status(ep, day, DEFAULT_REQUIRED_PLATFORMS)["delivered"]


def _format_receipt_flags(status, required):
    parts = [f"{name}={status[name]}" for name in required]
    parts.append(f"status_ok={status['status_ok']}")
    return ", ".join(parts)


def find_delivered_row(rows, day, slot, episode_id="", *, required_platforms=DEFAULT_REQUIRED_PLATFORMS):
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    for row in rows:
        if episode_id and str(row.get("episode_id")) != str(episode_id):
            continue
        if slot != "all" and row.get("slot") != slot:
            continue
        status = receipt_status(row, target, required)
        if status["delivered"]:
            return row, status
    return None, None


def require_delivery(
    rows,
    day,
    slot,
    episode_id="",
    *,
    required_platforms=DEFAULT_REQUIRED_PLATFORMS,
):
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    candidates = []
    for row in rows:
        if episode_id and str(row.get("episode_id")) != str(episode_id):
            continue
        if slot != "all" and row.get("slot") != slot:
            continue
        status = receipt_status(row, target, required)
        if status["delivered"]:
            return
        candidates.append((row, status))

    safe_slot = _safe_slot(slot)
    if not candidates:
        safe_ep = _safe_episode_id(episode_id)
        missing_str = ", ".join(required)
        flags = ", ".join(f"{name}=False" for name in required)
        raise RuntimeError(
            f"Missing platform receipt(s): {missing_str} "
            f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
            f"target_date={target.isoformat()}, {flags}, matched=False). "
            "Check private channel diagnostics."
        )

    target_iso = target.isoformat()
    has_on_date = any(
        str(row.get("scheduled_date") or "")[:10] == target_iso
        for row, _ in candidates
    )
    has_today_yt = any(status["youtube"] for _, status in candidates)
    if not episode_id and slot != "all" and not has_on_date and not has_today_yt:
        missing_str = ", ".join(required)
        flags = ", ".join(f"{name}=False" for name in required)
        raise RuntimeError(
            f"Missing platform receipt(s): {missing_str} "
            f"(outcome=receipt_missing, episode_id=none, slot={safe_slot}, "
            f"target_date={target_iso}, {flags}, matched=False). "
            "Check private channel diagnostics."
        )

    def _rank(item):
        row, status = item
        on_date = str(row.get("scheduled_date") or "")[:10] == target_iso
        any_receipt = any(status[name] for name in required)
        return (on_date, status["youtube"], any_receipt, status["status_ok"])

    best_row, best_status = max(candidates, key=_rank)
    safe_ep = _safe_episode_id(best_row.get("episode_id") if episode_id == "" else episode_id)
    flags = _format_receipt_flags(best_status, required)
    if best_status["missing"]:
        missing_str = ", ".join(best_status["missing"])
        raise RuntimeError(
            f"Missing platform receipt(s): {missing_str} "
            f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
            f"target_date={target_iso}, {flags}). "
            "Check private channel diagnostics."
        )
    raise RuntimeError(
        "Incomplete delivery status "
        f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
        f"target_date={target_iso}, {flags}). "
        "Check private channel diagnostics."
    )


def report(channel, day, root=Path(".")):
    target = resolve_target_date(day)
    tiny = channel == "tiny_genius"
    folder = root / ("tinygenius" if tiny else "zinker") / "data"

    def read(name):
        path = folder / (name + ".json")
        return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    shorts = read("episodes_status" if tiny else "stickman_episodes")["episodes"]
    longs = read("long_episodes").get("episodes", [])
    today = target.isoformat()
    pending = [
        e
        for e in shorts
        if e.get("scheduled_date") == today and not e.get("youtube_url")
    ]
    blocked = [str(int(e["episode_id"])) for e in pending if e.get("status") == "pending" and not (e.get("script_override") or e.get("story_override"))]
    regular = [e for e in shorts if e.get("slot") != "bonus_2300"]
    unresolved = [
        f"{kind} #{int(ep['episode_id'])} {platform}"
        for kind, rows in (("Short", shorts), ("Long", longs)) for ep in rows
        for platform, op in ep.get("upload_operations", {}).items()
        if platform in ALLOWED_PLATFORMS and not ep.get(platform + "_url")
        and op.get("status") in ("pending", "confirmed")
    ]
    incomplete = []
    for ep in shorts:
        if ep.get("scheduled_date") != today:
            continue
        status = receipt_status(ep, target, DEFAULT_REQUIRED_PLATFORMS)
        if not status["delivered"] and (status["youtube"] or status["instagram"]):
            missing = ",".join(status["missing"]) or "status"
            incomplete.append(f"#{_safe_episode_id(ep.get('episode_id'))} missing {missing}")
    entries = [
        f"### {channel} delivery for {today} IST",
        f"- YouTube Shorts receipts today {receipts_today(regular, target)}/{4 if tiny else 3}",
        f"- Uploads needing reconciliation {', '.join(unresolved) or 'none'}",
        f"- Partial platform receipts {', '.join(incomplete) or 'none'}",
        f"- Today's generated Shorts awaiting YouTube {sum(e.get('status') == 'generated' for e in pending)}",
        f"- Missing prepared story {', '.join(blocked) or 'none'}",
        f"- Long video receipts today {receipts_today(longs, target)}",
        f"- Active long videos {sum(e.get('status') != 'uploaded' and not e.get('quarantined') for e in longs)}",
    ]
    return "\n".join(entries)


if __name__ == "__main__":
    message = report(os.environ["INPUT_CHANNEL"], resolve_target_date())
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
            print(message, file=out)
