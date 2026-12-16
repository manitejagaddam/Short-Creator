"""Local Command Center HTTP & REST API server for Tiny Genius Shorts & Reels.

Delegates HTTP serving, byte-range `/media/...` streaming, episode/playlist/brain/
settings/log/job endpoints to `core.dashboard.BaseDashboardApp` while preserving
Tiny Genius `:8787` API routes, poster generation, playlist replenishment, and
Windows scheduler support.

Usage:
    python -m tinygenius.dashboard.server --port 8787
    python -m tinygenius.dashboard.server --port 8787 --no-browser
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
WEB_DIST_DIR = ROOT_DIR / "web" / "dist"
DATA_FILE = ROOT_DIR / "data" / "episodes_status.json"
PLAYLISTS_FILE = ROOT_DIR / "data" / "playlists.json"
BRAIN_FILE = ROOT_DIR / "data" / "content_brain.json"
ENV_FILE = ROOT_DIR / ".env"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.dashboard import BaseDashboardApp  # noqa: E402
from core.plugins import get_plugin  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from tinygenius.content_brain import (  # noqa: E402
    EXPLAINER_SERIES_KEYS,
    STORYTELLING_SERIES_KEYS,
    resolve_series_key,
)
from tinygenius.daily_runner import get_tg_runner, load_env  # noqa: E402
from tinygenius.metadata_builder import BRAND_NAME, INSTAGRAM_HANDLE  # noqa: E402
from tinygenius.output_paths import resolve_episode_media_rel  # noqa: E402
from tinygenius.uploaders.youtube_playlist_manager import build_playlists_catalog  # noqa: E402

ALLOWED_SETTINGS_KEYS = (
    "FREE_TIER_ONLY",
    "TTS_PROVIDER",
    "EDGE_TTS_VOICE",
    "GEMINI_TTS_VOICE",
    "VISUAL_PROVIDER",
    "YOUTUBE_DEFAULT_PRIVACY",
    "LAUNCH_START_DATE",
    "TIMEZONE",
)


def _parse_strict_bool(val: Any, field: str = "use_mascot") -> bool:
    """Parse boolean strictly so non-empty strings like `'false'` are never coerced to True."""
    if isinstance(val, bool):
        return val
    if isinstance(val, int) and val in (0, 1):
        return bool(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in ("true", "1", "yes", "on"):
            return True
        if norm in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"{field} must be a boolean")


def _get_scheduler_status() -> dict[str, Any]:
    ps_script = ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"
    if not ps_script.exists():
        return {"available": False, "installed_count": 0, "tasks": [], "raw_output": "Script not found"}
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Status"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        raw = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        tasks: list[dict[str, str]] = []
        for line in raw.splitlines():
            m = re.match(r"^(TinyGenius_\S+)\s+State=(\S+)\s*(.*)$", line.strip())
            if m:
                tasks.append({"name": m.group(1), "state": m.group(2), "details": m.group(3).strip()})
        installed_count = sum(1 for t in tasks if t["state"].lower() != "notinstalled")
        return {
            "available": res.returncode == 0,
            "installed_count": installed_count,
            "tasks": tasks,
            "raw_output": raw.strip(),
        }
    except Exception as exc:
        return {"available": False, "installed_count": 0, "tasks": [], "raw_output": str(exc)}


class TinyGeniusDashboardApp(BaseDashboardApp):
    """Tiny Genius Command Center server delegating core plumbing to `BaseDashboardApp`."""

    def allowed_media_dirs(self) -> tuple[Path, ...]:
        return (
            self.cfg.paths.output_dir,
            ROOT_DIR / "assets" / "brand",
            ROOT_DIR / "custom_scenes",
            ROOT_DIR / "output",
        )

    def allowed_settings_keys(self) -> tuple[str, ...]:
        return ALLOWED_SETTINGS_KEYS

    def enrich_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        out = super().enrich_episode(ep)
        ep_id = int(ep.get("episode_id") or 0)
        video_rel = resolve_episode_media_rel(ep, "video", self.repo_root).replace("\\", "/")
        poster_rel = resolve_episode_media_rel(ep, "poster", self.repo_root).replace("\\", "/")
        video_exists = (self.repo_root / video_rel).is_file()
        poster_exists = (self.repo_root / poster_rel).is_file()
        custom_dir = ROOT_DIR / "custom_scenes" / f"ep_{ep_id}"
        custom_scenes_count = len(list(custom_dir.glob("scene_*.png"))) if custom_dir.is_dir() else 0

        out["video_rel"] = video_rel
        out["video_exists"] = video_exists
        out["video_url"] = f"/media/{video_rel}" if video_exists else None
        out["poster_rel"] = poster_rel
        out["poster_exists"] = poster_exists
        out["poster_url"] = f"/media/{poster_rel}" if poster_exists else None
        out["custom_scenes_count"] = custom_scenes_count
        return out

    def load_playlists_payload(self, fetch_live_yt: bool = False) -> dict[str, Any]:
        if not self.cfg.paths.playlists_file.is_file():
            build_playlists_catalog(
                episodes_path=self.cfg.paths.episodes_file,
                playlists_path=self.cfg.paths.playlists_file,
            )
        return super().load_playlists_payload(fetch_live_yt=fetch_live_yt)

    def update_episode(self, episode_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        clean_payload = dict(payload)
        if "youtube_title" in clean_payload:
            yt_t = str(clean_payload["youtube_title"]).strip()
            yt_t_visible = yt_t.replace("\ufe0f", "").replace("\u200d", "")
            if len(yt_t_visible) > 75:
                raise ValueError(f"youtube_title exceeds 75 chars ({len(yt_t_visible)} chars)")
        if "youtube_tags" in clean_payload:
            val = clean_payload["youtube_tags"]
            if isinstance(val, str):
                tags = [t.strip() for t in val.split(",") if t.strip()]
            elif isinstance(val, list):
                tags = [str(t).strip() for t in val if str(t).strip()]
            else:
                raise ValueError("youtube_tags must be a list or comma-separated string")
            joined_bytes = len(",".join(tags).encode("utf-8"))
            if joined_bytes > 460:
                raise ValueError(f"youtube_tags joined length exceeds 460 UTF-8 bytes ({joined_bytes} bytes)")

        if "use_mascot" in clean_payload:
            clean_payload["use_mascot"] = _parse_strict_bool(clean_payload["use_mascot"], "use_mascot")

        if any(k in clean_payload for k in ("use_mascot", "series_key", "series", "visual_mode")):
            state = self.load_episodes_state()
            existing = next(
                (ep for ep in state.get("episodes") or [] if int(ep.get("episode_id", -1)) == episode_id),
                None,
            )
            if existing is None:
                raise KeyError(f"Episode {episode_id} not found")
            merged = {**existing, **clean_payload}
            skey = resolve_series_key(merged)
            eff_mascot = _parse_strict_bool(merged.get("use_mascot", False), "use_mascot")
            if skey in STORYTELLING_SERIES_KEYS and eff_mascot:
                raise ValueError(f"Storytelling series '{skey}' must keep use_mascot=false")
            if skey in EXPLAINER_SERIES_KEYS and not eff_mascot:
                raise ValueError(f"Explainer series '{skey}' must keep use_mascot=true")

        return super().update_episode(episode_id, clean_payload)

    def build_overview(self) -> dict[str, Any]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            base_fut = pool.submit(super().build_overview)
            sched_fut = pool.submit(_get_scheduler_status)
            overview = base_fut.result(timeout=15)
            scheduler_status = sched_fut.result(timeout=12)

        pl_by_series = {
            p.get("series"): p
            for p in (overview.get("playlists") or [])
            if isinstance(p, dict) and p.get("series")
        }
        for sb in overview.get("series") or []:
            pl_info = pl_by_series.get(sb.get("series"), {})
            sb.setdefault("publish_time_ist", pl_info.get("publish_time_ist") or "")
            sb.setdefault("visual_mode", pl_info.get("visual_mode") or "storybook_ai")
            sb.setdefault("use_mascot", bool(pl_info.get("use_mascot", False)))

        overview["brand_name"] = BRAND_NAME
        overview["instagram_handle"] = INSTAGRAM_HANDLE
        overview["scheduler"] = scheduler_status
        overview.setdefault("env_keys", {})["has_hf_token"] = bool(self.cfg.setting("HF_TOKEN", ""))
        return overview

    def launch_action_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "").strip()
        if action not in {
            "generate_poster",
            "replenish_playlists",
            "scheduler_install",
            "scheduler_uninstall",
        }:
            return super().launch_action_job(payload)

        job_id = uuid.uuid4().hex[:12]
        py = sys.executable
        cmd: list[str] | None = None
        if action == "replenish_playlists":
            cmd = [py, "-m", "tinygenius.daily_runner", "--replenish-playlists"]
        elif action == "scheduler_install":
            cmd = [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"),
                "-Install",
            ]
        elif action == "scheduler_uninstall":
            cmd = [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"),
                "-Uninstall",
            ]

        job: dict[str, Any] = {
            "job_id": job_id,
            "action": action,
            "params": json.loads(self.redact(json.dumps(payload, ensure_ascii=False))),
            "command": " ".join(cmd) if cmd else f"internal:{action}",
            "status": "running",
            "exit_code": None,
            "started_at": self.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "error": None,
            "result": None,
            "output_lines": [],
        }
        self.record_job(job)

        def _worker() -> None:
            try:
                if action == "generate_poster":
                    ep_id = int(payload["episode_id"])
                    st = self.load_episodes_state()
                    ep_match = next(
                        (e for e in st.get("episodes", []) if int(e.get("episode_id", -1)) == ep_id),
                        None,
                    )
                    if ep_match is None:
                        raise KeyError(f"Episode {ep_id} not found")
                    self.append_job_output(
                        job_id,
                        f"Generating 1080x1920 cover poster for Ep {ep_id} [{ep_match.get('slot')}]...",
                    )
                    poster_path = self.plugin.generate_poster(ep_match, force=True)  # type: ignore[attr-defined]
                    rel_poster = poster_path.relative_to(self.repo_root).as_posix()
                    st2 = self.load_episodes_state()
                    ep2 = next(
                        (e for e in st2.get("episodes", []) if int(e.get("episode_id", -1)) == ep_id),
                        None,
                    )
                    if ep2 is not None:
                        ep2["poster_path"] = rel_poster
                        ep2["updated_at"] = self.now().isoformat(timespec="seconds")
                        self.save_episodes_state(st2)
                    self.append_job_output(job_id, f"Saved poster: {rel_poster}")
                    self.log_event(
                        "dashboard.generate_poster",
                        episode_id=ep_id,
                        slot=ep_match.get("slot"),
                        status="ok",
                        details={"poster_path": rel_poster},
                    )
                    self.finish_job(job_id, 0, result_extra={"poster_path": rel_poster})
                    return

                assert cmd is not None
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.repo_root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                if proc.stdout is not None:
                    for line in proc.stdout:
                        self.append_job_output(job_id, line)
                rc = proc.wait()
                self.finish_job(job_id, rc)
            except Exception as exc:
                self.append_job_output(job_id, f"[error] {exc}")
                self.finish_job(job_id, 1, error=str(exc))

        threading.Thread(target=_worker, name=f"tg-job-{job_id}", daemon=True).start()
        with self.jobs_lock:
            snap = self.snapshot_job(self.jobs[job_id])
        return {"ok": True, "job_id": job_id, "job": snap}


def create_app(port: int = 8787) -> TinyGeniusDashboardApp:
    """Create the `TinyGeniusDashboardApp` bound to `core/channels/tiny_genius/channel.yaml`."""
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    plugin = get_plugin(cfg.creative_plugin, cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    store = ChannelSupabaseStore(cfg)
    return TinyGeniusDashboardApp(
        cfg=cfg,
        plugin=plugin,
        runner_factory=get_tg_runner,
        web_dist_dir=WEB_DIST_DIR,
        port=port,
        store=store,
        lock=lock,
        repo_root=REPO_ROOT,
    )


_APP_SINGLETON: TinyGeniusDashboardApp | None = None


def _default_app() -> TinyGeniusDashboardApp:
    global _APP_SINGLETON
    if _APP_SINGLETON is None:
        _APP_SINGLETON = create_app()
    return _APP_SINGLETON


def _enrich_episode(ep: dict[str, Any]) -> dict[str, Any]:
    return _default_app().enrich_episode(ep)


def _load_playlists_payload() -> dict[str, Any]:
    return _default_app().load_playlists_payload()


def _load_brain_payload() -> dict[str, Any]:
    return _default_app().load_brain_payload()


def _save_brain_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return _default_app().save_brain_payload(payload)


def _build_overview() -> dict[str, Any]:
    return _default_app().build_overview()


def _update_episode(episode_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    return _default_app().update_episode(episode_id, payload)


def _swap_episodes(ep_a_id: int, ep_b_id: int) -> dict[str, Any]:
    return _default_app().swap_episodes(ep_a_id, ep_b_id)


def _update_settings(payload: dict[str, Any]) -> dict[str, str]:
    return _default_app().update_settings(payload)


def _launch_action_job(payload: dict[str, Any]) -> dict[str, Any]:
    return _default_app().launch_action_job(payload)


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius Command Center local HTTP server.")
    parser.add_argument("--port", type=int, default=8787, help="Port to bind on 127.0.0.1 (default: 8787)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()

    app = create_app(port=args.port)
    app.serve_forever(open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
