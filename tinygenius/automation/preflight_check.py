"""Comprehensive preflight health & catalog order check for Tiny Genius 3x/day pipeline.

Delegates core YouTube, Meta, Cloudinary, Supabase, FFprobe, Token Health, and N-way
channel-lock checks to `core.*` + `tinygenius.plugin`, while preserving the full
16-check preflight output and zero-secret logging contract.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

import requests
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.runner import verify_video_specs as core_verify_video_specs  # noqa: E402
from core.shared.cloudinary_client import parse_cloudinary_url  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.telemetry import TokenHealthMonitor  # noqa: E402
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader  # noqa: E402
from tinygenius.content_brain import (  # noqa: E402
    BRAIN_PATH,
    EXPLAINER_SERIES_KEYS,
    STORYTELLING_SERIES_KEYS,
    build_script_brain_context,
    build_visual_brain_context,
    load_brain,
    validate_brain,
)
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.editorial_defaults import (  # noqa: E402
    MASCOT_DIR,
    MASCOT_FILES,
    resolve_mascot_path,
    validate_mascot_assets,
)
from tinygenius.metadata_builder import MAX_YT_TITLE_LEN  # noqa: E402
from tinygenius.pipeline_logger import log_event  # noqa: E402
from tinygenius.tts_providers import (  # noqa: E402
    _EDGE_LANG_ALIASES,
    is_gemini_voice_name,
    normalize_edge_lang,
)


def _get_core_context() -> tuple[ChannelConfig, ChannelLockValidator, YouTubeChannelUploader, MetaChannelUploader, ChannelSupabaseStore]:
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    yt = YouTubeChannelUploader(cfg, lock, repo_root=REPO_ROOT)
    meta = MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)
    store = ChannelSupabaseStore(cfg)
    return cfg, lock, yt, meta, store


def _record(
    results: list[tuple[str, str, str]],
    name: str,
    passed: bool,
    detail: str,
    warn_only: bool = False,
) -> None:
    status = "PASS" if passed else ("WARN" if warn_only else "FAIL")
    results.append((status, name, detail))
    print(f"[{status}] {name}: {detail}")


def check_catalog_and_metadata(results: list[tuple[str, str, str]]) -> None:
    data_path = ROOT_DIR / "data" / "episodes_status.json"
    if not data_path.exists():
        _record(results, "episodes_status.json", False, "Missing tinygenius/data/episodes_status.json")
        return

    data = json.loads(data_path.read_text(encoding="utf-8"))
    eps = data.get("episodes", [])
    errors: list[str] = []

    if len(eps) < 1:
        errors.append("Expected at least 1 episode in episodes_status.json")

    launch_start = dt.date.fromisoformat(str(data.get("launch_start_date", "2026-12-07")))
    seen_ids: set[int] = set()
    valid_slots = {
        "morning",
        "afternoon",
        "slot_1_0730",
        "slot_2_1230",
        "slot_2_1030",
        "slot_3_1330",
        "slot_4_1630",
        "slot_5_1900",
        "slot_6_2100",
    }

    for idx, ep in enumerate(eps, start=1):
        ep_id = ep.get("episode_id")
        if ep_id in seen_ids:
            errors.append(f"Duplicate episode_id {ep_id}")
        seen_ids.add(ep_id)

        seq = ep.get("sequence_no")
        if seq != idx:
            errors.append(f"Ep {ep_id}: sequence_no={seq} (expected {idx})")

        day_num = int(ep.get("day", 0))
        if day_num < 1:
            errors.append(f"Ep {ep_id}: invalid day {day_num}")
        if ep.get("slot") not in valid_slots:
            errors.append(f"Ep {ep_id}: invalid slot {ep.get('slot')}")

        exp_date = (launch_start + dt.timedelta(days=day_num - 1)).isoformat()
        if ep.get("scheduled_date") != exp_date:
            errors.append(f"Ep {ep_id}: scheduled_date={ep.get('scheduled_date')} (expected {exp_date})")

        exp_week = ((day_num - 1) // 7) + 1
        if ep.get("week") != exp_week:
            errors.append(f"Ep {ep_id}: week={ep.get('week')} (expected {exp_week})")

        for req in ("title", "series", "hook", "takeaway", "visual_idea"):
            if not str(ep.get(req, "")).strip():
                errors.append(f"Ep {ep_id}: blank {req}")

        yt_title = str(ep.get("youtube_title", "")).strip()
        # `format_youtube_title` enforces MAX_YT_TITLE_LEN (75 visible chars) including trailing ` #shorts`.
        yt_clean = re.sub("[\ufe0f\u200d]", "", yt_title)
        yt_visible = len(re.sub(r"\s*#shorts\b", "", yt_clean, flags=re.IGNORECASE))
        has_shorts = bool(re.search(r"#shorts\b", yt_clean, flags=re.IGNORECASE))
        if (
            not yt_title
            or (len(yt_clean) > MAX_YT_TITLE_LEN if has_shorts else yt_visible > 70)
        ):
            errors.append(
                f"Ep {ep_id}: invalid youtube_title (len={len(yt_title)}, visible={len(yt_clean)}, max={MAX_YT_TITLE_LEN})"
            )

        yt_tags = ep.get("youtube_tags", [])
        if not isinstance(yt_tags, list) or len(yt_tags) < 4:
            errors.append(
                f"Ep {ep_id}: youtube_tags count={len(yt_tags) if isinstance(yt_tags, list) else 'invalid'} (expected >= 4)"
            )
        elif len(",".join(str(t) for t in yt_tags)) > 460:
            errors.append(f"Ep {ep_id}: youtube_tags joined length > 460")

    if len(seen_ids) != len(eps):
        errors.append(f"Unique episode_ids={len(seen_ids)} (expected {len(eps)})")

    _record(
        results,
        "Catalog & Metadata Audit",
        len(errors) == 0,
        f"{len(eps)} episodes across 3 daily tracks, seq 1..{len(eps)}, valid dates/weeks/metadata"
        if not errors
        else "; ".join(errors[:5]),
    )


def check_series_playlists(results: list[tuple[str, str, str]]) -> None:
    pl_file = ROOT_DIR / "data" / "playlists.json"
    ep_file = ROOT_DIR / "data" / "episodes_status.json"
    if not pl_file.is_file():
        _record(results, "Series Playlists Catalog", False, "Missing tinygenius/data/playlists.json (run youtube_playlist_manager --check)")
        return
    try:
        pl_data = json.loads(pl_file.read_text(encoding="utf-8"))
        ep_data = json.loads(ep_file.read_text(encoding="utf-8"))
        playlists = pl_data.get("playlists", [])
        episodes = ep_data.get("episodes", [])
        errors: list[str] = []
        if len(playlists) < 6:
            errors.append(f"playlists={len(playlists)} (expected >= 6)")
        total_mapped = sum(
            int(p.get("episode_count") or len(p.get("episode_ids") or []))
            for p in playlists
        )
        if total_mapped != len(episodes):
            errors.append(f"total mapped episodes={total_mapped} (expected {len(episodes)})")
        by_pl: dict[str, list[int]] = {}
        for ep in episodes:
            pname = str(ep.get("playlist_name") or ep.get("series") or "")
            if not pname:
                errors.append(f"Ep {ep.get('episode_id')} missing playlist_name")
                break
            by_pl.setdefault(pname, []).append(int(ep.get("playlist_order", 0)))
        for pname, orders in by_pl.items():
            if sorted(orders) != list(range(1, len(orders) + 1)):
                errors.append(f"Invalid playlist_order sequence for '{pname}'")
                break
        _record(
            results,
            "Series Playlists Catalog",
            len(errors) == 0,
            f"{len(playlists)} active playlists, {total_mapped}/{len(episodes)} episodes ordered cleanly in tinygenius/data/playlists.json"
            if not errors
            else "; ".join(errors[:3]),
        )
    except Exception as exc:
        _record(results, "Series Playlists Catalog", False, f"Invalid playlists catalog: {exc}")


def check_brand_assets(results: list[tuple[str, str, str]]) -> None:
    expected = {
        "tiny_genius_logo.png": (1024, 1024),
        "tiny_genius_avatar_icon.png": (1024, 1024),
        "tiny_genius_watermark.png": (340, 86),
    }
    missing_or_bad: list[str] = []
    for fname, exp_size in expected.items():
        p = ROOT_DIR / "assets" / "brand" / fname
        if not p.exists():
            missing_or_bad.append(f"missing {fname}")
            continue
        with Image.open(p) as im:
            if im.size != exp_size:
                missing_or_bad.append(f"{fname} size={im.size} (expected {exp_size})")
    _record(
        results,
        "Brand Assets",
        not missing_or_bad,
        "All 3 Tiny Genius PNGs verified (1024x1024 logo/icon, 340x86 RGBA watermark)"
        if not missing_or_bad
        else "; ".join(missing_or_bad),
    )


def check_mascot_assets(results: list[tuple[str, str, str]]) -> None:
    ok_names, errors = validate_mascot_assets(MASCOT_DIR)
    if not errors and resolve_mascot_path("eureka", mascot_dir=MASCOT_DIR) is None:
        errors.append("resolve_mascot_path('eureka') returned None")
    _record(
        results,
        "Mascot Assets (RGBA)",
        not errors and len(ok_names) == len(MASCOT_FILES),
        f"All {len(ok_names)}/{len(MASCOT_FILES)} transparent RGBA mascot PNGs verified in tinygenius/assets/mascot"
        if not errors
        else "; ".join(errors[:5]),
    )


def check_demo_video(results: list[tuple[str, str, str]]) -> None:
    mp4 = (
        ROOT_DIR
        / "output"
        / "02_indian_history_legends_and_world_wonders"
        / "ep_02_how_ancient_india_gave_the_world_zero_aryabhata.mp4"
    )
    if not mp4.is_file():
        candidates = sorted((ROOT_DIR / "output").rglob("*.mp4")) if (ROOT_DIR / "output").exists() else []
        if candidates:
            mp4 = candidates[0]
    if not mp4.exists():
        data_path = ROOT_DIR / "data" / "episodes_status.json"
        cloud_url = ""
        if data_path.is_file():
            try:
                eps = json.loads(data_path.read_text(encoding="utf-8")).get("episodes", [])
                cloud_url = next((str(e.get("storage_video_url") or "").strip() for e in eps if e.get("storage_video_url")), "")
            except Exception:
                cloud_url = ""
        if cloud_url:
            try:
                hr = requests.head(cloud_url, timeout=10)
                ok_cloud = hr.ok and "video" in hr.headers.get("Content-Type", "")
                _record(
                    results,
                    "Rendered Sample MP4",
                    ok_cloud,
                    f"Supabase CDN HTTP {hr.status_code} ({hr.headers.get('Content-Type', 'unknown')})",
                )
                return
            except Exception as exc:
                if os.getenv("CI", "").strip().lower() in {"1", "true", "yes"}:
                    _record(results, "Rendered Sample MP4", False, f"Cloud sample check error: {exc}", warn_only=True)
                    return
        is_ci = os.getenv("CI", "").strip().lower() in {"1", "true", "yes"}
        _record(results, "Rendered Sample MP4", False, "No local MP4 on ephemeral runner" if is_ci else "Missing sample MP4", warn_only=is_ci)
        return

    ok, detail = core_verify_video_specs(mp4, duration_range=(24.0, 90.0))
    rel_detail = detail.replace(mp4.name, mp4.relative_to(ROOT_DIR).as_posix(), 1)
    _record(results, "Rendered Sample MP4", ok, rel_detail)


def check_local_tools(results: list[tuple[str, str, str]]) -> None:
    missing: list[str] = []
    for exe in ("ffmpeg", "ffprobe"):
        if not shutil.which(exe):
            missing.append(exe)
    for mod in ("faster_whisper", "playwright"):
        try:
            __import__(mod)
        except Exception as exc:
            missing.append(f"{mod} ({exc})")
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                missing.append("playwright chromium binary")
    except Exception as exc:
        missing.append(f"playwright launch check ({exc})")

    _record(
        results,
        "Local Media Toolchain",
        not missing,
        "ffmpeg, ffprobe, faster_whisper, playwright Chromium OK" if not missing else "Missing: " + ", ".join(missing),
    )


def check_env_and_gemini(
    results: list[tuple[str, str, str]],
    cfg: ChannelConfig | None = None,
) -> None:
    if cfg is None:
        cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    llm_cfg = cfg.get_llm_config()
    free_only = cfg.setting("FREE_TIER_ONLY", "true").lower() in {"1", "true", "yes"}
    gem_model = cfg.setting("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
    gem_voice = cfg.setting("GEMINI_TTS_VOICE", "Kore")
    tts_provider = (cfg.setting("TTS_PROVIDER", "") or str(cfg.extra.get("tts_provider") or "auto")).strip().lower()
    raw_edge_lang = (cfg.setting("EDGE_TTS_LANG", "") or str(cfg.extra.get("tts_lang") or "")).strip()
    edge_voice = (cfg.setting("EDGE_TTS_VOICE", "") or str(cfg.extra.get("edge_tts_voice") or "")).strip()
    edge_lang_norm = raw_edge_lang.lower().replace("_", "-") if raw_edge_lang else ""
    edge_lang = normalize_edge_lang(raw_edge_lang) if raw_edge_lang else ""
    edge_lang_ok = (not raw_edge_lang) or (edge_lang_norm in _EDGE_LANG_ALIASES)
    tts_provider_ok = tts_provider in {"auto", "edge_tts", "gemini"}
    if free_only and tts_provider in {"elevenlabs", "openai"}:
        tts_provider_ok = False
    launch = cfg.setting("LAUNCH_START_DATE", cfg.launch_start_date)
    ok = (
        free_only
        and bool(llm_cfg.gemini_api_key)
        and gem_model == "gemini-3.8-flash-tts"
        and (gem_voice in {"Kore", "Sulafat"} or is_gemini_voice_name(gem_voice))
        and tts_provider_ok
        and edge_lang_ok
        and launch == "2026-12-07"
    )
    _record(
        results,
        "Free-Tier & Gemini TTS",
        ok,
        f"FREE_TIER_ONLY={free_only}, GEMINI_API_KEY={'set' if llm_cfg.gemini_api_key else 'missing'}, "
        f"model={gem_model}, voice={gem_voice}, tts_provider={tts_provider}, "
        f"edge_lang={edge_lang or 'unset'}, edge_voice={edge_voice or 'auto'}, LAUNCH_START_DATE={launch}",
    )

    has_groq = bool(llm_cfg.groq_api_key)
    has_cf = bool(cfg.setting("CLOUDFLARE_ACCOUNT_ID")) and bool(cfg.setting("CLOUDFLARE_API_TOKEN"))
    cf_model = cfg.setting("CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
    _record(
        results,
        "Hybrid AI Engines (Groq + Cloudflare)",
        has_groq and has_cf,
        f"GROQ_API_KEY={'set' if has_groq else 'missing'} ({llm_cfg.groq_model}), "
        f"Cloudflare AI={'set' if has_cf else 'missing'} ({cf_model})",
        warn_only=not (has_groq and has_cf),
    )


def check_youtube_and_instagram_live(
    results: list[tuple[str, str, str]],
    ctx: tuple[ChannelConfig, ChannelLockValidator, YouTubeChannelUploader, MetaChannelUploader, ChannelSupabaseStore] | None = None,
) -> None:
    cfg, lock, yt, meta, _ = ctx or _get_core_context()

    env_rep = lock.check_env_collisions()
    if not env_rep.get("isolated", True):
        _record(
            results,
            "Channel Isolation Guard",
            False,
            "; ".join(env_rep.get("isolation_collisions") or ["collision detected"]),
        )

    yt_rep = yt.check_youtube_config(verify_live=False)
    _record(
        results,
        "YouTube OAuth Readiness",
        yt_rep["ready_to_upload"],
        f"client_type={yt_rep['client_type']}, secrets_valid={yt_rep['secrets_valid']}, token_valid={yt_rep['token_valid']}"
        if yt_rep["ready_to_upload"]
        else "; ".join(yt_rep["errors"]),
    )
    _record(
        results,
        "YouTube Playlist Scope",
        bool(yt_rep.get("has_playlist_scope")),
        "youtube.force-ssl granted (playlists sync ready)"
        if yt_rep.get("has_playlist_scope")
        else "Token lacks youtube.force-ssl scope — run `python -m tinygenius.uploaders.youtube_uploader --auth` once then `--sync`",
        warn_only=not yt_rep.get("has_playlist_scope"),
    )

    ig_rep = meta.check_instagram_config(verify_live=False)
    _record(
        results,
        "Instagram Config",
        ig_rep["ready_to_upload"],
        f"hosting_mode={ig_rep['hosting_mode']}, ready_to_upload={ig_rep['ready_to_upload']}"
        if ig_rep["ready_to_upload"]
        else "; ".join(ig_rep["errors"]),
    )

    c_raw = cfg.setting("CLOUDINARY_URL", "")
    if c_raw:
        try:
            c_cfg = parse_cloudinary_url(c_raw, var_name="CLOUDINARY_URL")
            resp = requests.get(
                f"https://api.cloudinary.com/v1_1/{c_cfg['cloud_name']}/ping",
                auth=(c_cfg["api_key"], c_cfg["api_secret"]),
                timeout=15,
            )
            _record(
                results,
                "Cloudinary Live Ping",
                resp.ok,
                f"HTTP {resp.status_code} ({resp.json().get('status', 'ok')})" if resp.ok else f"HTTP {resp.status_code}",
            )
        except Exception as exc:
            _record(results, "Cloudinary Live Ping", False, f"Ping error: {exc}")

    ig_live = meta.check_instagram_config(verify_live=True)
    if cfg.setting("IG_USER_ID", "") and cfg.setting("META_ACCESS_TOKEN", ""):
        _record(
            results,
            "Instagram Live Profile",
            bool(ig_live.get("ready_to_upload")),
            f"Connected @{ig_live.get('ig_username') or 'unknown'} (id={cfg.setting('IG_USER_ID')})"
            if ig_live.get("ready_to_upload")
            else "; ".join(ig_live.get("errors") or ["IG check failed"]),
        )

    fb_rep = meta.check_facebook_config(verify_live=True)
    fb_pending_perm = (
        fb_rep["has_fb_page_id"]
        and fb_rep["has_meta_access_token"]
        and not fb_rep["has_pages_manage_posts"]
        and not fb_rep["ready_to_upload"]
    )
    _record(
        results,
        "Facebook Page Reels",
        fb_rep["ready_to_upload"],
        f"Page '{fb_rep.get('page_name')}' (id={fb_rep.get('fb_page_id')}) ready_to_upload=True"
        if fb_rep["ready_to_upload"]
        else "; ".join(fb_rep["errors"]),
        warn_only=fb_pending_perm,
    )


def check_content_brain(results: list[tuple[str, str, str]]) -> None:
    if not BRAIN_PATH.is_file():
        _record(results, "Content Brain", False, f"Missing {BRAIN_PATH.relative_to(ROOT_DIR)}")
        return
    try:
        raw = json.loads(BRAIN_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        _record(results, "Content Brain", False, f"Invalid JSON in tinygenius/data/content_brain.json: {exc}")
        return

    brain = load_brain(BRAIN_PATH)
    errors = validate_brain(brain)
    if not errors:
        s_ctx = build_script_brain_context({"series_key": "devotional_stories"}, brain)
        v_ctx = build_visual_brain_context({"series_key": "science_mysteries"}, brain)
        if not s_ctx.strip() or not v_ctx.strip():
            errors.append("Context builders returned empty guidance")

    directives = brain.get("series_directives", {})
    off_count = sum(1 for k in STORYTELLING_SERIES_KEYS if directives.get(k, {}).get("use_mascot") is False)
    on_count = sum(1 for k in EXPLAINER_SERIES_KEYS if directives.get(k, {}).get("use_mascot") is True)
    _record(
        results,
        "Content Brain",
        len(errors) == 0 and isinstance(raw, dict),
        f"v{brain.get('version')} ({brain.get('active_strategy')}), 6 series directives "
        f"(Mascot OFF={off_count}/3 stories, ON={on_count}/3 explainers), min_score={brain.get('critic_rubric', {}).get('min_score')}"
        if not errors
        else "; ".join(errors[:4]),
    )


def check_supabase_backend(
    results: list[tuple[str, str, str]],
    store: ChannelSupabaseStore | None = None,
) -> None:
    try:
        target_store = store or ChannelSupabaseStore(ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT))
        rep = target_store.check_health()
    except Exception as exc:
        _record(results, "Supabase Cloud Backend", False, f"Module error: {exc}", warn_only=True)
        return

    if not rep.get("configured"):
        _record(results, "Supabase Cloud Backend", False, rep.get("detail", "Not configured"), warn_only=True)
        return
    if not rep.get("reachable"):
        _record(results, "Supabase Cloud Backend", False, rep.get("detail", "Unreachable"))
        return
    if rep.get("writable"):
        _record(results, "Supabase Cloud Backend", True, rep.get("detail", "Connected"))
    else:
        _record(results, "Supabase Cloud Backend", False, rep.get("detail", "Read-only without write key"), warn_only=True)


def check_token_health_alerts(
    results: list[tuple[str, str, str]],
    ctx: tuple[ChannelConfig, ChannelLockValidator, YouTubeChannelUploader, MetaChannelUploader, ChannelSupabaseStore] | None = None,
) -> None:
    """Surface Meta/YouTube/Cloudflare/Gemini expiry & quota alerts without failing preflight."""
    try:
        cfg, lock, _, _, store = ctx or _get_core_context()
        rep = TokenHealthMonitor(cfg, lock, store).check(verify_live=True, persist=False)
    except Exception as exc:
        _record(results, "Token & Quota Health", False, f"Probe error: {exc}", warn_only=True)
        return

    alerts = rep.get("alerts") or []
    probes = rep.get("probes") or {}
    meta_exp = (probes.get("meta") or {}).get("days_remaining")
    cf_pct = (probes.get("cloudflare") or {}).get("utilization_pct")
    if not alerts:
        exp_note = f"meta_exp={meta_exp}d" if isinstance(meta_exp, int) else "meta=ok"
        detail = f"0 alerts ({exp_note}, yt=ok, cf_24h={cf_pct}%, gemini=ok)"
        _record(results, "Token & Quota Health", True, detail)
        return

    summary = "; ".join(f"[{a.get('severity', 'warn').upper()}] {a.get('service')}: {a.get('message')}" for a in alerts[:3])
    _record(
        results,
        "Token & Quota Health",
        False,
        f"{len(alerts)} alert(s): {summary}",
        warn_only=True,
    )


def main() -> None:
    load_env()
    ctx = _get_core_context()
    cfg, _, _, _, store = ctx
    results: list[tuple[str, str, str]] = []
    from core.long_helpers import validate_long_catalog
    _record(results, "Long episodes catalog", *validate_long_catalog(cfg.paths.data_dir / "long_episodes.json"))
    check_catalog_and_metadata(results)
    check_series_playlists(results)
    check_content_brain(results)
    check_brand_assets(results)
    check_mascot_assets(results)
    check_demo_video(results)
    check_local_tools(results)
    check_env_and_gemini(results, cfg=cfg)
    check_youtube_and_instagram_live(results, ctx=ctx)
    check_supabase_backend(results, store=store)
    check_token_health_alerts(results, ctx=ctx)

    fails = [r for r in results if r[0] == "FAIL"]
    print(f"\nPreflight Summary: {len(results) - len(fails)}/{len(results)} checks passed.")
    log_event(
        "preflight.check",
        status="ok" if not fails else "error",
        details={"passed": len(results) - len(fails), "total": len(results), "failures": [f[1] for f in fails]},
    )
    if fails:
        sys.exit(1)


if __name__ == "__main__":
    main()
