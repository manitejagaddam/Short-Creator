"""Identify, recover and stage rendered scene images between daily batches."""

import re
import shutil
from pathlib import Path
from typing import Any

from core.long_helpers import next_scenes_batch

_STAGE_PNG_SID_RE = re.compile(r"^s0*(\d+)_", re.IGNORECASE)
_WORK_PNG_SID_RE = re.compile(r"^scene_0*(\d+)\.png$", re.IGNORECASE)


def _story_scene_ids(story: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    for idx, sc in enumerate(story.get("scenes") or [], start=1):
        if isinstance(sc, dict) and sc.get("id") is not None:
            try:
                ids.append(int(sc["id"]))
                continue
            except (TypeError, ValueError):
                pass
        ids.append(idx)
    return ids


def _all_ai_scenes_done(ep: dict[str, Any]) -> bool:
    story = ep.get("story_override")
    if not isinstance(story, dict) or not (story.get("scenes") or []):
        return False
    return not next_scenes_batch(ep, 10**6, force=True)


def _mirror_workdir_pngs_to_stage_dir(work_dir: Path, stage_dir: Path) -> None:
    """Ensure any scene PNGs written into `work_dir` also exist in `stage_dir` (mock-safe)."""
    if not work_dir.is_dir():
        return
    stage_dir.mkdir(parents=True, exist_ok=True)
    existing_sids: set[int] = set()
    for p in stage_dir.glob("*.png"):
        m = _STAGE_PNG_SID_RE.match(p.name)
        if m and p.stat().st_size > 0:
            existing_sids.add(int(m.group(1)))
    for wp in sorted(work_dir.glob("scene_*.png")):
        if not wp.is_file() or wp.stat().st_size <= 0:
            continue
        m = _WORK_PNG_SID_RE.match(wp.name)
        if not m:
            continue
        sid = int(m.group(1))
        if sid not in existing_sids:
            dst = stage_dir / f"s{sid:02d}_staged.png"
            shutil.copyfile(wp, dst)
            existing_sids.add(sid)


def _scan_stage_dir_scenes(stage_dir: Path, valid_scene_ids: set[int] | list[int]) -> dict[int, Path]:
    """Return `{scene_id: path}` for valid scene PNGs present in `stage_dir`."""
    allowed = {int(s) for s in valid_scene_ids}
    found: dict[int, Path] = {}
    if not stage_dir.is_dir():
        return found
    for png in sorted(stage_dir.glob("*.png")):
        if not png.is_file() or png.stat().st_size <= 0:
            continue
        m = _STAGE_PNG_SID_RE.match(png.name)
        if not m:
            continue
        sid = int(m.group(1))
        if (not allowed or sid in allowed) and sid not in found:
            found[sid] = png
    return found
