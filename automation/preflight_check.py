"""Comprehensive preflight health & catalog order check for Tiny Genius 2x/day pipeline.

Never prints or logs API keys, OAuth tokens, or client secrets.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import requests
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.content_brain import (  # noqa: E402
    BRAIN_PATH,
    EXPLAINER_SERIES_KEYS,
    STORYTELLING_SERIES_KEYS,
    build_script_brain_context,
    build_visual_brain_context,
    load_brain,
    validate_brain,
)
from demo_short.pipeline_logger import log_event  # noqa: E402
from demo_short.tts_providers import GeminiTTSProvider, is_free_tier_only  # noqa: E402
from uploaders.facebook_uploader import check_facebook_config  # noqa: E402
from uploaders.instagram_uploader import _parse_cloudinary_url, check_instagram_config  # noqa: E402
from uploaders.youtube_uploader import check_youtube_config  # noqa: E402


def _record(results: list[tuple[str, str, str]], name: str, passed: bool, detail: str, warn_only: bool = False) -> None:
    status = "PASS" if passed else ("WARN" if warn_only else "FAIL")
    results.append((status, name, detail))
    print(f"[{status}] {name}: {detail}")


def check_catalog_and_metadata(results: list[tuple[str, str, str]]) -> None:
    data_path = ROOT_DIR / "data" / "episodes_status.json"
    if not data_path.exists():
        _record(results, "episodes_status.json", False, "Missing data/episodes_status.json")
        return

    data = json.loads(data_path.read_text(encoding="utf-8"))
    eps = data.get("episodes", [])
    errors: list[str] = []

    if len(eps) < 60:
        errors.append(f"Expected >= 60 episodes, found {len(eps)}")

    launch_start = dt.date.fromisoformat(str(data.get("launch_start_date", "2026-12-07")))
    seen_ids: set[int] = set()
    valid_slots = {
        "morning",
        "afternoon",
        "slot_1_0730",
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
        if not yt_title or len(yt_title) > 75 or not yt_title.lower().endswith("#shorts"):
            errors.append(f"Ep {ep_id}: invalid youtube_title (len={len(yt_title)})")

        yt_tags = ep.get("youtube_tags", [])
        if not isinstance(yt_tags, list) or len(yt_tags) < 4:
            errors.append(f"Ep {ep_id}: youtube_tags count={len(yt_tags) if isinstance(yt_tags, list) else 'invalid'} (expected >= 4)")
        elif len(",".join(str(t) for t in yt_tags)) > 460:
            errors.append(f"Ep {ep_id}: youtube_tags joined length > 460")

    if len(seen_ids) != len(eps):
        errors.append(f"Unique episode_ids={len(seen_ids)} (expected {len(eps)})")

    _record(
        results,
        "Catalog & Metadata Audit",
        len(errors) == 0,
        f"{len(eps)} episodes across 6 daily tracks, seq 1..{len(eps)}, valid dates/weeks/metadata"
        if not errors
        else "; ".join(errors[:5]),
    )


def check_series_playlists(results: list[tuple[str, str, str]]) -> None:
    pl_file = ROOT_DIR / "data" / "playlists.json"
    ep_file = ROOT_DIR / "data" / "episodes_status.json"
    if not pl_file.is_file():
        _record(results, "Series Playlists Catalog", False, "Missing data/playlists.json (run youtube_playlist_manager.py --check)")
        return
    try:
        pl_data = json.loads(pl_file.read_text(encoding="utf-8"))
        ep_data = json.loads(ep_file.read_text(encoding="utf-8"))
        playlists = pl_data.get("playlists", [])
        episodes = ep_data.get("episodes", [])
        errors: list[str] = []
        if len(playlists) < 6:
            errors.append(f"playlists={len(playlists)} (expected >= 6)")
        total_mapped = sum(int(p.get("episode_count", 0)) for p in playlists)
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
            f"{len(playlists)} active playlists, {total_mapped}/{len(episodes)} episodes ordered cleanly in data/playlists.json"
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
        "All 3 Tiny Genius PNGs verified (1024x1024 logo/icon, 340x86 RGBA watermark)" if not missing_or_bad else "; ".join(missing_or_bad),
    )


def check_demo_video(results: list[tuple[str, str, str]]) -> None:
    mp4 = ROOT_DIR / "demo_short.mp4"
    if not mp4.exists():
        aryabhata = ROOT_DIR / "output" / "02_indian_history_legends_and_world_wonders" / "ep_02_how_ancient_india_gave_the_world_zero_aryabhata.mp4"
        if aryabhata.is_file():
            mp4 = aryabhata
        else:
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
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,width,height", "-of", "json", str(mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    v = [s for s in streams if s.get("codec_type") == "video"]
    a = [s for s in streams if s.get("codec_type") == "audio"]
    dur = float(info.get("format", {}).get("duration", 0.0))
    ok = bool(v and a and v[0].get("width") == 1080 and v[0].get("height") == 1920 and 24.0 <= dur <= 60.0)
    detail = f"{mp4.relative_to(ROOT_DIR).as_posix()}: {v[0].get('width')}x{v[0].get('height')} {v[0].get('codec_name')}+{a[0].get('codec_name')}, {dur:.2f}s" if (v and a) else "Missing streams"
    _record(results, "Rendered Sample MP4", ok, detail)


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


def check_env_and_gemini(results: list[tuple[str, str, str]]) -> None:
    free_only = is_free_tier_only()
    gem = GeminiTTSProvider()
    launch = os.getenv("LAUNCH_START_DATE", "").strip()
    ok = free_only and gem.is_configured() and gem.model == "gemini-3.8-flash-tts" and gem.voice == "Kore" and launch == "2026-12-07"
    _record(
        results,
        "Free-Tier & Gemini TTS",
        ok,
        f"FREE_TIER_ONLY={free_only}, GEMINI_API_KEY={'set' if gem.is_configured() else 'missing'}, model={gem.model}, voice={gem.voice}, LAUNCH_START_DATE={launch}",
    )
    has_groq = bool(os.getenv("GROQ_API_KEY", "").strip())
    has_cf = bool(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()) and bool(os.getenv("CLOUDFLARE_API_TOKEN", "").strip())
    _record(
        results,
        "Hybrid AI Engines (Groq + Cloudflare)",
        has_groq and has_cf,
        f"GROQ_API_KEY={'set' if has_groq else 'missing'} ({os.getenv('GROQ_TEXT_MODEL', 'openai/gpt-oss-120b')}), Cloudflare AI={'set' if has_cf else 'missing'} ({os.getenv('CLOUDFLARE_IMAGE_MODEL', '@cf/black-forest-labs/flux-1-schnell')})",
        warn_only=not (has_groq and has_cf),
    )


def check_youtube_and_instagram_live(results: list[tuple[str, str, str]]) -> None:
    yt_rep = check_youtube_config()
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
        else "Token lacks youtube.force-ssl scope — run `python uploaders/youtube_uploader.py --auth` once then `--sync`",
        warn_only=not yt_rep.get("has_playlist_scope"),
    )

    ig_rep = check_instagram_config()
    _record(
        results,
        "Instagram Config",
        ig_rep["ready_to_upload"],
        f"hosting_mode={ig_rep['hosting_mode']}, ready_to_upload={ig_rep['ready_to_upload']}"
        if ig_rep["ready_to_upload"]
        else "; ".join(ig_rep["errors"]),
    )

    # Live Cloudinary ping (no secrets printed)
    c_raw = os.getenv("CLOUDINARY_URL", "").strip()
    if c_raw:
        try:
            cfg = _parse_cloudinary_url(c_raw)
            resp = requests.get(
                f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/ping",
                auth=(cfg["api_key"], cfg["api_secret"]),
                timeout=15,
            )
            _record(results, "Cloudinary Live Ping", resp.ok, f"HTTP {resp.status_code} ({resp.json().get('status', 'ok')})" if resp.ok else f"HTTP {resp.status_code}")
        except Exception as exc:
            _record(results, "Cloudinary Live Ping", False, f"Ping error: {exc}")

    # Live IG Graph API profile check (returns id/username only, never token)
    ig_user = os.getenv("IG_USER_ID", "").strip()
    ig_tok = os.getenv("META_ACCESS_TOKEN", "").strip()
    if ig_user and ig_tok:
        try:
            resp = requests.get(
                f"https://graph.facebook.com/v21.0/{ig_user}",
                params={"fields": "id,username", "access_token": ig_tok},
                timeout=15,
            )
            if resp.ok:
                prof = resp.json()
                _record(results, "Instagram Live Profile", True, f"Connected @{prof.get('username', 'unknown')} (id={prof.get('id')})")
            else:
                err_msg = resp.json().get("error", {}).get("message", resp.text[:150])
                _record(results, "Instagram Live Profile", False, f"HTTP {resp.status_code}: {err_msg}")
        except Exception as exc:
            _record(results, "Instagram Live Profile", False, f"Profile check error: {exc}")


    # Live Facebook Page Reels readiness check (no tokens printed)
    fb_rep = check_facebook_config(verify_live=True)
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
        _record(results, "Content Brain", False, f"Invalid JSON in data/content_brain.json: {exc}")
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


def check_supabase_backend(results: list[tuple[str, str, str]]) -> None:
    try:
        from uploaders.supabase_store import check_supabase_health

        rep = check_supabase_health()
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


def check_token_health_alerts(results: list[tuple[str, str, str]]) -> None:
    """Surface Meta/YouTube/Cloudflare/Gemini expiry & quota alerts without failing preflight."""
    try:
        from uploaders.token_health import run_token_health_check

        rep = run_token_health_check(verify_live=True, persist=False)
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
    results: list[tuple[str, str, str]] = []
    check_catalog_and_metadata(results)
    check_series_playlists(results)
    check_content_brain(results)
    check_brand_assets(results)
    check_demo_video(results)
    check_local_tools(results)
    check_env_and_gemini(results)
    check_youtube_and_instagram_live(results)
    check_supabase_backend(results)
    check_token_health_alerts(results)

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
