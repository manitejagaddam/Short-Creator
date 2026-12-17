"""Channel-isolated scripts manifest (`scripts.json`) sync and hydration helpers.

Each channel maintains its own `scripts.json` file (configured via `ChannelPaths.scripts_file`)
containing one entry per episode with five ordered fields:
  1. `story`: full generated story / premise object (including `episode_id` and `full_story`)
  2. `transcript`: complete spoken transcript (`\n`-joined scene narrations or recovered Whisper/SRT text)
  3. `script`: scene-by-scene script list (`null` until prepared)
  4. `video_generated`: boolean indicating whether the video has been rendered/generated
  5. `video_title`: generated video title when `video_generated` is true, else `null`
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from core.config import ChannelConfig


def _get_zinker_scrubber() -> Callable[[str], str]:
    try:
        from zinker.name_scrub import scrub_text

        return scrub_text
    except Exception:
        return lambda text: str(text or "")


def is_video_generated(ep: Mapping[str, Any]) -> bool:
    """Return True if the episode already has a generated/published video."""
    status = str(ep.get("status") or "pending").strip().lower()
    if status in {"generated", "scheduled", "uploaded"}:
        return True
    if ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"):
        return True
    if ep.get("storage_video_url") or ep.get("visual_verified"):
        return True
    return False


def has_prepared_script(ep: Mapping[str, Any], creative_plugin: str) -> bool:
    """Return True if `ep` has a pre-generated script ready for video rendering."""
    plugin = str(creative_plugin or "").strip().lower()
    if plugin == "zinker":
        so = ep.get("story_override")
        return (isinstance(so, Mapping) and bool(so.get("scenes"))) or bool(ep.get("custom_storyline"))
    if plugin == "tiny_genius":
        sc = ep.get("script_override")
        return isinstance(sc, list) and len(sc) > 0
    return bool(ep.get("script_override")) or bool(ep.get("story_override"))


def _clean_text(val: Any, scrub_fn: Callable[[str], str] | None = None) -> str | None:
    text = str(val or "").strip()
    if not text:
        return None
    return scrub_fn(text) if scrub_fn else text


def _normalize_transcript_spacing(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned


def _parse_srt_text(srt_path: Path) -> str | None:
    if not srt_path.is_file():
        return None
    try:
        lines: list[str] = []
        for raw in srt_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.isdigit() or "-->" in line:
                continue
            lines.append(line)
        text = _normalize_transcript_spacing(" ".join(lines))
        return text or None
    except Exception:
        return None


def _parse_whisper_json_text(json_path: Path) -> str | None:
    if not json_path.is_file():
        return None
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        words = data.get("words") if isinstance(data, Mapping) else None
        if isinstance(words, list) and words:
            tokens = [str(w.get("word") or "").strip() for w in words if isinstance(w, Mapping)]
            text = _normalize_transcript_spacing(" ".join(t for t in tokens if t))
            if text:
                return text
        segments = data.get("segments") if isinstance(data, Mapping) else None
        if isinstance(segments, list) and segments:
            parts = [str(s.get("text") or "").strip() for s in segments if isinstance(s, Mapping)]
            text = _normalize_transcript_spacing(" ".join(p for p in parts if p))
            if text:
                return text
    except Exception:
        pass
    return None


def _recover_local_transcript(
    ep: Mapping[str, Any],
    cfg: ChannelConfig | None,
    scrub_fn: Callable[[str], str] | None = None,
) -> str | None:
    """Recover spoken transcript from local Whisper JSON or SRT cache when script is absent."""
    if cfg is None:
        return None
    raw_id = ep.get("episode_id")
    if raw_id is None:
        return None
    try:
        ep_id = int(raw_id)
    except (TypeError, ValueError):
        return None

    plugin = str(cfg.creative_plugin or "").strip().lower()
    recovered: str | None = None

    if plugin == "zinker":
        candidates = (
            cfg.paths.logs_dir / f"ep_{ep_id:02d}_keyframes" / f"ep_{ep_id:02d}.srt",
            cfg.paths.logs_dir / f"ep_{ep_id}_keyframes" / f"ep_{ep_id}.srt",
        )
        for cand in candidates:
            recovered = _parse_srt_text(cand)
            if recovered:
                break
    else:
        audio_dir = cfg.paths.root / "episodes" / f"ep_{ep_id}" / "audio"
        recovered = _parse_whisper_json_text(audio_dir / "whisper_words.json")
        if not recovered:
            recovered = _parse_srt_text(audio_dir / "whisper_words.srt")

    if recovered and scrub_fn:
        recovered = scrub_fn(recovered)
    return recovered or None


def _scene_narration_lines(
    scenes: list[dict[str, Any]] | None,
    scrub_fn: Callable[[str], str] | None = None,
) -> list[str]:
    if not scenes:
        return []
    out: list[str] = []
    for sc in scenes:
        if not isinstance(sc, Mapping):
            continue
        narr = str(sc.get("narration") or "").strip()
        if not narr:
            continue
        out.append(scrub_fn(narr) if scrub_fn else narr)
    return out


def build_script_entry(
    ep: Mapping[str, Any],
    creative_plugin: str,
    *,
    cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Build one ordered `{story, transcript, script, video_generated, video_title}` entry."""
    plugin = str(creative_plugin or "").strip().lower()
    scrub_fn = _get_zinker_scrubber() if plugin == "zinker" else None
    ep_id = ep.get("episode_id")
    norm_id = int(ep_id) if ep_id is not None else None

    if plugin == "zinker":
        so = ep.get("story_override") if isinstance(ep.get("story_override"), Mapping) else {}
        raw_scenes = so.get("scenes") if isinstance(so.get("scenes"), list) and so.get("scenes") else None
        script_val = copy.deepcopy(raw_scenes) if raw_scenes else None
        lines = _scene_narration_lines(raw_scenes, scrub_fn)
        transcript = "\n".join(lines) if lines else _recover_local_transcript(ep, cfg, scrub_fn)
        full_story = " ".join(lines) if lines else transcript

        story: dict[str, Any] = {
            "episode_id": norm_id,
            "episode_code": _clean_text(ep.get("episode_code")),
            "genre": _clean_text(ep.get("genre")),
            "runtime_mode": _clean_text(so.get("runtime_mode") or ep.get("runtime_mode")),
            "title": _clean_text(so.get("title") or ep.get("title"), scrub_fn),
            "hook": _clean_text(so.get("hook") or ep.get("hook") or ep.get("hook_line"), scrub_fn),
            "hook_framework": _clean_text(so.get("hook_framework") or ep.get("hook_framework"), scrub_fn),
            "end_card_text": _clean_text(so.get("end_card_text") or ep.get("end_card_text"), scrub_fn),
            "problem": _clean_text(ep.get("problem"), scrub_fn),
            "escalation": [
                cleaned
                for item in (ep.get("escalation") or [])
                if (cleaned := _clean_text(item, scrub_fn))
            ],
            "twist": _clean_text(ep.get("twist"), scrub_fn),
            "lesson": _clean_text(so.get("lesson") or ep.get("lesson"), scrub_fn),
            "comment_cta": _clean_text(so.get("comment_cta") or ep.get("comment_cta"), scrub_fn),
            "next_tease": _clean_text(so.get("next_tease") or ep.get("next_tease"), scrub_fn),
        }
        critic = so.get("critic_score") if so.get("critic_score") is not None else ep.get("critic_score")
        if critic is not None:
            story["critic_score"] = critic
        story["full_story"] = full_story
    else:
        raw_scenes = ep.get("script_override") if isinstance(ep.get("script_override"), list) and ep.get("script_override") else None
        script_val = copy.deepcopy(raw_scenes) if raw_scenes else None
        lines = _scene_narration_lines(raw_scenes)
        transcript = "\n".join(lines) if lines else _recover_local_transcript(ep, cfg)
        full_story = " ".join(lines) if lines else transcript

        story = {
            "episode_id": norm_id,
            "title": _clean_text(ep.get("title")),
            "series": _clean_text(ep.get("series")),
            "series_key": _clean_text(ep.get("series_key")),
        }
        if ep.get("topic_category"):
            story["topic_category"] = _clean_text(ep.get("topic_category"))
        story["hook"] = _clean_text(ep.get("hook"))
        story["takeaway"] = _clean_text(ep.get("takeaway"))
        story["visual_idea"] = _clean_text(ep.get("visual_idea"))
        if ep.get("quiz_question"):
            story["quiz_question"] = _clean_text(ep.get("quiz_question"))
        story["full_story"] = full_story

    generated = is_video_generated(ep)
    raw_vid_title = _clean_text(ep.get("youtube_title") or ep.get("title"), scrub_fn)
    video_title = raw_vid_title if generated else None

    return {
        "story": story,
        "transcript": transcript,
        "script": script_val,
        "video_generated": generated,
        "video_title": video_title,
    }


def build_scripts_manifest(cfg: ChannelConfig, state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Convert `state['episodes']` into the ordered `scripts.json` list."""
    episodes = state.get("episodes") or []
    return [
        build_script_entry(ep, cfg.creative_plugin, cfg=cfg)
        for ep in episodes
        if isinstance(ep, Mapping)
    ]


def load_scripts_manifest(scripts_file: Path) -> list[dict[str, Any]]:
    """Read `scripts.json` if present, returning an empty list on missing/invalid files."""
    if not scripts_file.is_file():
        return []
    try:
        data = json.loads(scripts_file.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception:
        pass
    return []


def _apply_transcript_line_edits(
    script_scenes: list[dict[str, Any]],
    transcript_raw: Any,
    existing_scenes: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """If the user edited `transcript` lines directly (with matching scene count), reflect them onto `script_scenes`."""
    out = copy.deepcopy(script_scenes)
    if not isinstance(transcript_raw, str) or not transcript_raw.strip():
        return out
    t_lines = [ln.strip() for ln in transcript_raw.splitlines() if ln.strip()]
    if len(t_lines) != len(out):
        return out
    script_lines = [str(sc.get("narration") or "").strip() if isinstance(sc, Mapping) else "" for sc in out]
    if t_lines == script_lines:
        return out
    existing_lines = (
        [str(sc.get("narration") or "").strip() if isinstance(sc, Mapping) else "" for sc in existing_scenes]
        if isinstance(existing_scenes, list)
        else []
    )
    # Apply `transcript` edits when `script` wasn't independently edited away from `existing_scenes`.
    if not existing_lines or script_lines == existing_lines:
        for idx, line in enumerate(t_lines):
            if isinstance(out[idx], dict):
                out[idx]["narration"] = line
    return out


def hydrate_episodes_from_scripts_file(cfg: ChannelConfig, state: dict[str, Any]) -> list[int]:
    """Hydrate pending episodes in `state` from `cfg.paths.scripts_file`.

    Only updates episodes whose status is `pending` so already-generated/uploaded episodes
    are never altered. Returns the list of hydrated episode IDs.
    """
    entries = load_scripts_manifest(cfg.paths.scripts_file)
    if not entries:
        return []

    by_id: dict[int, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for entry in entries:
        story = entry.get("story") if isinstance(entry.get("story"), Mapping) else {}
        raw_id = story.get("episode_id") if story.get("episode_id") is not None else entry.get("episode_id")
        if raw_id is not None:
            try:
                by_id[int(raw_id)] = entry
            except (TypeError, ValueError):
                pass
        raw_title = str(story.get("title") or entry.get("video_title") or "").strip().lower()
        if raw_title and raw_title not in by_title:
            by_title[raw_title] = entry

    plugin = str(cfg.creative_plugin or "").strip().lower()
    hydrated_ids: list[int] = []

    for ep in state.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        if str(ep.get("status") or "pending").strip().lower() != "pending":
            continue

        ep_id = ep.get("episode_id")
        entry = by_id.get(int(ep_id)) if ep_id is not None else None
        if entry is None and ep_id is None:
            ep_title = str(ep.get("title") or "").strip().lower()
            if ep_title:
                entry = by_title.get(ep_title)
        if entry is None:
            continue

        raw_script = entry.get("script")
        if not isinstance(raw_script, list) or not raw_script:
            continue

        story = entry.get("story") if isinstance(entry.get("story"), Mapping) else {}
        changed = False

        if plugin == "zinker":
            existing_so = ep.get("story_override") if isinstance(ep.get("story_override"), dict) else {}
            existing_scenes = existing_so.get("scenes") if isinstance(existing_so.get("scenes"), list) else None
            script_scenes = _apply_transcript_line_edits(raw_script, entry.get("transcript"), existing_scenes)
            try:
                from zinker.name_scrub import scrub_text as _zinker_scrub  # type: ignore

                for sc in script_scenes:
                    if isinstance(sc, dict) and isinstance(sc.get("narration"), str):
                        sc["narration"] = _zinker_scrub(sc["narration"])
            except Exception:
                pass

            new_so: dict[str, Any] = dict(existing_so)
            for k in (
                "title",
                "hook",
                "hook_framework",
                "end_card_text",
                "lesson",
                "comment_cta",
                "next_tease",
                "runtime_mode",
                "critic_score",
            ):
                if story.get(k) is not None and not new_so.get(k):
                    new_so[k] = story[k]
            if not new_so.get("hook_framework") and ep.get("hook_framework"):
                new_so["hook_framework"] = ep["hook_framework"]
            if not new_so.get("end_card_text") and ep.get("end_card_text"):
                new_so["end_card_text"] = ep["end_card_text"]
            if not new_so.get("title") and ep.get("title"):
                new_so["title"] = ep["title"]
            if not new_so.get("hook"):
                first_narr = str((script_scenes[0] if isinstance(script_scenes[0], Mapping) else {}).get("narration") or "").strip()
                new_so["hook"] = first_narr or ep.get("hook") or ep.get("hook_line") or ""
            new_so["scenes"] = script_scenes
            if existing_so != new_so:
                ep["story_override"] = new_so
                changed = True
            if new_so.get("hook") and not ep.get("hook"):
                ep["hook"] = new_so["hook"]
                changed = True
            if new_so.get("hook_framework") and not ep.get("hook_framework"):
                ep["hook_framework"] = new_so["hook_framework"]
                changed = True
        else:
            existing_scenes = ep.get("script_override") if isinstance(ep.get("script_override"), list) else None
            script_scenes = _apply_transcript_line_edits(raw_script, entry.get("transcript"), existing_scenes)
            if existing_scenes != script_scenes:
                ep["script_override"] = script_scenes
                changed = True
            first_narr = str((script_scenes[0] if isinstance(script_scenes[0], Mapping) else {}).get("narration") or "").strip()
            if first_narr and (
                not str(ep.get("hook") or "").strip()
                or (existing_scenes is not None and existing_scenes != script_scenes)
            ):
                if str(ep.get("hook") or "").strip() != first_narr:
                    ep["hook"] = first_narr
                    changed = True
            for k in ("title", "takeaway", "visual_idea", "quiz_question"):
                if story.get(k) and not ep.get(k):
                    ep[k] = story[k]
                    changed = True

        if changed:
            ep["creator_locked"] = True
            ep.pop("creator_pending", None)
            from core.shared.util import channel_now as _channel_now

            ep["updated_at"] = _channel_now(cfg.timezone).isoformat(timespec="seconds")
            if ep_id is not None:
                hydrated_ids.append(int(ep_id))

    return hydrated_ids


def sync_scripts_file(cfg: ChannelConfig, state: Mapping[str, Any]) -> Path:
    """Atomically write `cfg.paths.scripts_file` from `state`."""
    from core.shared.util import atomic_write_json

    scripts_file = cfg.paths.scripts_file
    payload = build_scripts_manifest(cfg, state)
    return atomic_write_json(scripts_file, payload, indent=2, ensure_ascii=False)


__all__ = [
    "build_script_entry",
    "build_scripts_manifest",
    "has_prepared_script",
    "hydrate_episodes_from_scripts_file",
    "is_video_generated",
    "load_scripts_manifest",
    "sync_scripts_file",
]
