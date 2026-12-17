from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from core.shared.quota_ledger import COST_TABLE
from core.shared.util import (
    atomic_write_json,
)

_TARGET_ALIASES: dict[str, str] = {
    "yt": "yt",
    "youtube": "yt",
    "ig": "ig",
    "instagram": "ig",
    "fb": "fb",
    "facebook": "fb",
}
_YT_COMMENT_PROMO_LINE_RE = re.compile(
    r"^\s*(?:[▶▸►]\uFE0F?\s*)?(?:full\s+series\s+playlist\b|playlist\s*:|next\s+up\b|"
    r"series\s+finale\b|part\s+\d+\s+of\s+\d+\b|saveable\s+30-sec\s+fact\s*$|"
    r"telugu\s*&\s*tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?\s*$)",
    re.I,
)
_YT_COMMENT_INLINE_BLOAT_RE = re.compile(
    r"(?:next\s+up\s*\(part\s+\d+\s+of\s+\d+\)[^\n]*|"
    r"\[\s*part\s+\d+(?:\s+of\s+\d+)?\s*\]|\(\s*part\s+\d+(?:\s+of\s+\d+)?\s*\)|"
    r"\bpart\s+\d+\s+of\s+\d+\b|"
    r"(?:[▶▸►]\uFE0F?\s*)?full\s+series\s+playlist\s*:\s*\S*|"
    r"https?://\S+|"
    r"saveable\s+30-sec\s+fact\s*[:\-—|•]*\s*|"
    r"parent/teacher\s+prompt\s*[:\-—]*\s*|"
    r"telugu\s*&\s*tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?)",
    re.I,
)


def _sanitize_yt_starter_comment(text: str | None) -> str | None:
    """Return a single-line clean question/CTA for YouTube comments (never multi-line promo walls)."""
    if not text:
        return None
    for raw_line in str(text).splitlines():
        if _YT_COMMENT_PROMO_LINE_RE.match(raw_line):
            continue
        cleaned = _YT_COMMENT_INLINE_BLOAT_RE.sub("", raw_line)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t|•-")
        if cleaned:
            return cleaned
    return None


def verify_video_specs(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (10.0, 60.0),
    expected_size: tuple[int, int] | None = (1080, 1920),
) -> tuple[bool, str]:
    """Run ffprobe to verify resolution (`expected_size`), H.264+AAC codecs, and duration bounds."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return False, f"Video file missing: {vpath}"

    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(vpath),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        err = (res.stderr or "").strip()[:200]
        return False, f"ffprobe failed: {err or f'exit {res.returncode}'}"

    try:
        info = json.loads(res.stdout or "{}")
    except Exception as exc:
        return False, f"ffprobe returned invalid JSON: {exc}"

    streams = info.get("streams") or []
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not v_streams or not a_streams:
        return False, "Missing video or audio stream"

    w = int(v_streams[0].get("width") or 0)
    h = int(v_streams[0].get("height") or 0)
    vcodec = str(v_streams[0].get("codec_name") or "").lower()
    acodec = str(a_streams[0].get("codec_name") or "").lower()
    dur = float((info.get("format") or {}).get("duration") or 0.0)

    if expected_size is not None:
        exp_w, exp_h = int(expected_size[0]), int(expected_size[1])
        if (w, h) != (exp_w, exp_h):
            return False, f"Invalid resolution {w}x{h} (expected {exp_w}x{exp_h})"
    if vcodec not in {"h264", "avc1"}:
        return False, f"Invalid video codec {vcodec or 'unknown'} (expected h264)"
    if acodec != "aac":
        return False, f"Invalid audio codec {acodec or 'unknown'} (expected aac)"

    min_dur, max_dur = float(duration_range[0]), float(duration_range[1])
    if not (min_dur <= dur <= max_dur):
        label = "Shorts window" if expected_size == (1080, 1920) else "window"
        return False, f"Duration {dur:.2f}s outside {min_dur:.1f}-{max_dur:.1f}s {label}"

    return True, f"Verified {vpath.name}: {w}x{h} {vcodec}+{acodec}, {dur:.2f}s"


def _extract_video_id(url: str | None) -> str:
    raw = str(url or "").strip()
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else ""


class PublishingMixin:
    def _claimed_youtube_ids(self) -> set[str]:
        ids: set[str] = set()
        for item in (self._state_ref or {}).get("episodes") or []:
            if isinstance(item, dict) and item.get("youtube_url"):
                vid = _extract_video_id(item.get("youtube_url"))
                if vid:
                    ids.add(vid)
        return ids

    def _find_existing_youtube_upload(self, ep: dict[str, Any], title: str) -> dict[str, str] | None:
        """Duplicate guard (1 quota unit): same-title upload in the last 72h not claimed by another episode."""
        finder = getattr(self.yt, "find_recent_upload_by_title", None)
        if not callable(finder):
            return None
        try:
            found = finder(title, exclude_video_ids=self._claimed_youtube_ids())
            if self.cfg.resolved_youtube_channel_id:
                self.quota.record(COST_TABLE["list"], "list")
            return found
        except Exception as exc:
            self._get_logger().warning("Duplicate-upload lookup skipped for Ep %s: %s", ep.get("episode_id"), exc)
            return None
    def _persist_synced_playlists(self, entries: list[dict[str, Any]]) -> None:
        """Persist updated playlist IDs/URLs to playlists_file and Supabase playlists table."""
        if not entries:
            return
        pfile = self.cfg.paths.playlists_file
        try:
            if pfile.is_file():
                existing = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    existing["playlists"] = entries
                    payload: Any = existing
                else:
                    payload = entries
            else:
                payload = {"playlists": entries}
            with self._state_lock:
                atomic_write_json(pfile, payload, indent=2, ensure_ascii=False)
        except Exception as exc:
            self._get_logger().warning("Could not persist playlists file %s: %s", pfile, exc)

        if self.store.can_write():
            try:
                self.store.upsert_playlists(entries)
            except Exception as exc:
                self._get_logger().warning("Could not upsert synced playlists to Supabase: %s", exc)
