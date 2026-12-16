"""Tiny Genius CreativePlugin implementation.

Wraps Tiny Genius's isolated 7-12 scene educational/devotional pipeline:
  - `tinygenius.content_brain`: Mascot OFF on Series 1-3, Mascot ON on Series 4-6
  - `tinygenius.episode_generator`: marimba/flute BGM, SparkleField, hybrid 3rd-party/FLUX/Gemini
  - `tinygenius.poster_generator`: 1080x1920 + 1:1 crop cover posters & QA
  - `tinygenius.metadata_builder`: Telugu/Tenglish hooks, Visual Credits, family quiz CTAs

Supplies credentials and settings strictly from `ChannelConfig` (`cfg.setting`,
`cfg.get_llm_config()`), never reading or mixing Zinker rules or keys.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig
from core.plugins.base import CreativePlugin
from core.shared import youtube_core as _yt_core
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.llm_router import LLMClient
from core.storage import ChannelSupabaseStore
from core.telemetry import BaseAnalyticsCollector, TokenHealthMonitor
from core.trends import generate_tiny_genius_trend_concept
from tinygenius.content_brain import (
    EXPLAINER_SERIES_KEYS,
    STORYTELLING_SERIES_KEYS,
    build_script_brain_context,
    build_visual_brain_context,
    classify_hook_framework,
    critique_and_upgrade_script,
    load_brain,
    parse_strict_bool,
    resolve_series_key,
    save_brain,
    tune_brain_from_analytics,
    validate_brain,
)
from tinygenius.episode_generator import EpisodePostponeError, _llm_generate_script, generate_episode
from tinygenius.llm_router import using_llm_config
from tinygenius.metadata_builder import build_upload_metadata
from tinygenius.output_paths import episode_media_rel, resolve_episode_media_rel
from tinygenius.poster_generator import ensure_episode_poster, verify_poster_qa
from tinygenius.tts_providers import normalize_edge_lang

_LOG = logging.getLogger("tinygenius.plugin")


def _token_has_analytics_scope(token_path: Path) -> bool:
    """Check whether Tiny Genius's cached YouTube OAuth token includes `yt-analytics.readonly`."""
    fn = getattr(_yt_core, "token_has_analytics_scope", None)
    if callable(fn):
        return bool(fn(token_path))
    try:
        tok = json.loads(Path(token_path).read_text(encoding="utf-8"))
        raw_scopes = tok.get("scopes")
        if isinstance(raw_scopes, list):
            return any("yt-analytics.readonly" in str(s) for s in raw_scopes)
        return "yt-analytics.readonly" in str(tok.get("scope") or "")
    except Exception:
        return False


class TinyGeniusPlugin(CreativePlugin):
    """Creative plugin for Tiny Genius educational & devotional Kids Shorts."""

    def __init__(self, cfg: ChannelConfig) -> None:
        super().__init__(cfg)

    def run_long_step(self, runner, **kwargs):
        from tinygenius.long_runner import run_long_step
        return run_long_step(runner, **kwargs)

    def get_cloudflare_ledger(self) -> CloudflareNeuronLedger:
        """Return Tiny Genius's isolated daily Cloudflare Workers AI neuron ledger."""
        return CloudflareNeuronLedger(
            self.cfg.paths.data_dir / "cloudflare_ledger.json",
            daily_limit=self.cfg.quotas.cloudflare_neurons_day,
            neurons_per_image=getattr(self.cfg.quotas, "cloudflare_neurons_per_image", 200),
        )

    @staticmethod
    def _voice_matches_lang(voice: str, lang: str | None) -> bool:
        if not voice or not lang:
            return True
        v_low = voice.strip().lower()
        l_prefix = normalize_edge_lang(lang).lower() + "-"
        if re.match(r"^[a-z]{2}-[a-z]{2}-", v_low):
            return v_low.startswith(l_prefix)
        return True

    def _effective_language(self, ep: dict[str, Any]) -> str | None:
        raw = str(
            ep.get("tts_lang")
            or self.cfg.setting("EDGE_TTS_LANG", "")
            or self.cfg.extra.get("tts_lang", "")
        ).strip()
        return normalize_edge_lang(raw) if raw else None

    def _effective_voice(self, ep: dict[str, Any], lang: str | None = None) -> str:
        ep_voice = str(ep.get("tts_voice") or "").strip()
        if ep_voice:
            return ep_voice
        eff_lang = lang or self._effective_language(ep)
        env_voice = str(self.cfg.setting("EDGE_TTS_VOICE", "") or "").strip()
        if env_voice and self._voice_matches_lang(env_voice, eff_lang):
            return env_voice
        extra_voice = str(self.cfg.extra.get("edge_tts_voice", "") or "").strip()
        if extra_voice and self._voice_matches_lang(extra_voice, eff_lang):
            return extra_voice
        return ""

    def _effective_tts_provider(self, ep: dict[str, Any]) -> str:
        return str(
            ep.get("tts_provider")
            or self.cfg.setting("TTS_PROVIDER", "")
            or self.cfg.extra.get("tts_provider", "")
        ).strip()

    def _apply_tts_defaults(self, target: dict[str, Any], source_ep: dict[str, Any]) -> str | None:
        """Populate `tts_lang`, `tts_voice`, and `tts_provider` from episode -> env -> channel.yaml."""
        lang = self._effective_language(target)
        if lang and not target.get("tts_lang"):
            target["tts_lang"] = lang
        eff_voice = self._effective_voice(target, lang=lang)
        if eff_voice and not target.get("tts_voice"):
            target["tts_voice"] = eff_voice
            if not source_ep.get("tts_voice"):
                target["_channel_default_voice"] = eff_voice
        eff_provider = self._effective_tts_provider(target)
        if eff_provider and not target.get("tts_provider"):
            target["tts_provider"] = eff_provider
        eff_sub_style = str(
            target.get("subtitle_style")
            or self.cfg.setting("SUBTITLE_STYLE", "")
            or self.cfg.extra.get("subtitle_style", "")
        ).strip()
        if eff_sub_style and not target.get("subtitle_style"):
            target["subtitle_style"] = eff_sub_style
        return lang

    def generate_episode_media(
        self,
        ep: dict[str, Any],
        *,
        force: bool = False,
    ) -> tuple[Path, dict[str, Any]]:
        """Render the 1080x1920 Tiny Genius Short MP4 and optional cover poster."""
        work_ep = dict(ep)
        lang = self._apply_tts_defaults(work_ep, ep)

        llm_cfg = self.cfg.get_llm_config()
        try:
            with using_llm_config(llm_cfg):
                video_path = generate_episode(work_ep)
        except EpisodePostponeError:
            raise

        for key in (
            "llm_source", "critic_score", "visual_source", "hook_framework", "hook",
            "quiz_question", "script_keywords", "guess_prompt", "cheat_sheet",
            "bgm_preset", "script_override", "tts_lang",
            "subtitle_style", "media_attributions",
        ):
            if key in work_ep and work_ep[key]:
                ep[key] = work_ep[key]

        poster_path: Path | None = None
        poster_qa: dict[str, Any] | None = None
        if self.cfg.extra.get("auto_poster", False):
            try:
                poster_path = self.generate_poster(ep, force=force)
                poster_qa = verify_poster_qa(poster_path, ep)
            except Exception:
                poster_path = None

        ctx: dict[str, Any] = {
            "channel": self.cfg.slug,
            "series_key": resolve_series_key(ep),
            "use_mascot": parse_strict_bool(ep.get("use_mascot"), default=False),
            "llm_source": ep.get("llm_source"),
            "critic_score": ep.get("critic_score"),
            "visual_source": ep.get("visual_source"),
            "hook_framework": ep.get("hook_framework"),
            "media_attributions": ep.get("media_attributions") or [],
            "cloudflare_ledger": self.get_cloudflare_ledger().summary(),
            "poster_path": str(poster_path) if poster_path else None,
            "poster_qa": poster_qa,
        }
        return Path(video_path), ctx

    def prepare_episode_script(
        self,
        ep: dict[str, Any],
        *,
        force: bool = False,
    ) -> bool:
        """Pre-generate and critic-upgrade a 7-12 scene Tiny Genius script onto a pending episode."""
        status = str(ep.get("status") or "pending").strip().lower()
        if status != "pending":
            return False
        if not force and isinstance(ep.get("script_override"), list) and 7 <= len(ep["script_override"]) <= 12:
            return False

        brain = load_brain(self.cfg.paths.content_brain_file)
        if validate_brain(brain):
            return False

        skey = resolve_series_key(ep, brain)
        expected_mascot = skey in EXPLAINER_SERIES_KEYS
        if skey in STORYTELLING_SERIES_KEYS and parse_strict_bool(ep.get("use_mascot"), default=False):
            return False
        if skey in EXPLAINER_SERIES_KEYS and "use_mascot" in ep and not parse_strict_bool(ep.get("use_mascot"), default=False):
            return False

        directive = (brain.get("series_directives") or {}).get(skey, {})
        if parse_strict_bool(directive.get("use_mascot"), expected_mascot) != expected_mascot:
            return False

        work_ep = dict(ep)
        lang = self._apply_tts_defaults(work_ep, ep)
        work_ep["series_key"] = skey
        work_ep["use_mascot"] = expected_mascot
        work_ep["visual_mode"] = str(
            work_ep.get("visual_mode") or ("explainer_mascot" if expected_mascot else "storybook_ai")
        )

        # Today's context block (trends + grounded search, cached per day, never raises).
        try:
            from tinygenius.queue_planner import gather_daily_context, render_context_block

            with using_llm_config(self.cfg.get_llm_config()):
                work_ep["daily_context_block"] = render_context_block(gather_daily_context(self.cfg))
        except Exception as ctx_exc:  # best effort
            _LOG.debug("daily context unavailable for script prompt: %s", ctx_exc)

        with using_llm_config(self.cfg.get_llm_config()):
            llm_scenes, llm_src = _llm_generate_script(work_ep)
            if not isinstance(llm_scenes, list) or not (7 <= len(llm_scenes) <= 12):
                return False
            scenes, brain_meta = critique_and_upgrade_script(work_ep, llm_scenes, brain=brain)

        if not isinstance(scenes, list) or not (7 <= len(scenes) <= 12):
            return False

        mascot_eval = (
            (brain_meta.get("micro_critics") or {}).get("critics", {}).get("visual_mascot_framing", {})
        )
        if mascot_eval.get("status") == "fail":
            return False

        ep["use_mascot"] = expected_mascot
        ep["visual_mode"] = work_ep["visual_mode"]
        if lang and not ep.get("tts_lang"):
            ep["tts_lang"] = lang
        ep["script_override"] = scenes
        new_hook = str(scenes[0].get("narration") or ep.get("hook") or "").strip()
        if new_hook != str(ep.get("hook") or "").strip():
            # Prefilled captions were built from the old hook; force the metadata builder to rebuild them.
            for stale_meta in ("youtube_description", "instagram_caption", "facebook_caption"):
                ep.pop(stale_meta, None)
        ep["hook"] = new_hook
        for carry in ("quiz_question", "script_keywords", "guess_prompt", "cheat_sheet"):
            if work_ep.get(carry):
                ep[carry] = work_ep[carry]
        resolved_hf = classify_hook_framework(
            {**work_ep, "hook": ep["hook"], "script_override": scenes},
            brain=brain,
        )
        if (
            (not resolved_hf or resolved_hf in {"other", "general", "direct_statement"})
            and str(ep.get("sunday_target_hook") or "").strip()
        ):
            resolved_hf = str(ep["sunday_target_hook"]).strip()
        if resolved_hf and not str(ep.get("hook_framework") or "").strip():
            ep["hook_framework"] = resolved_hf
        ep["critic_score"] = brain_meta.get("overall_score")
        ep["llm_source"] = str(
            llm_src if llm_src and llm_src != "none" else (brain_meta.get("source") or "none")
        )
        return True

    def generate_poster(self, ep: dict[str, Any], *, force: bool = False) -> Path:
        """Ensure or regenerate a 1080x1920 Tiny Genius cover poster."""
        poster_path = ensure_episode_poster(ep, force=force)
        try:
            ep["poster_path"] = poster_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        except ValueError:
            ep["poster_path"] = str(poster_path)
        return poster_path

    def build_metadata(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build Tiny Genius YouTube/IG/FB metadata + family quiz comment CTA."""
        meta = build_upload_metadata(ep)
        if "comment_cta" not in meta:
            meta["comment_cta"] = str(meta.get("youtube_comment_cta") or "").strip()
        return meta

    def verify_creative_gates(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any],
    ) -> tuple[bool, str]:
        """Enforce Tiny Genius mascot gating (OFF Series 1-3, ON Series 4-6), brain, and poster QA."""
        brain = load_brain(self.cfg.paths.content_brain_file)
        brain_errors = validate_brain(brain)
        if brain_errors:
            return False, f"Content Brain invalid: {'; '.join(brain_errors[:3])}"

        skey = resolve_series_key(ep, brain)
        expected_mascot = skey in EXPLAINER_SERIES_KEYS
        if skey in STORYTELLING_SERIES_KEYS and parse_strict_bool(ep.get("use_mascot"), default=False):
            return False, f"Storytelling series '{skey}' must keep Lady Mascot OFF"
        if skey in EXPLAINER_SERIES_KEYS and (
            "use_mascot" not in ep or not parse_strict_bool(ep.get("use_mascot"), default=False)
        ):
            return False, f"Explainer series '{skey}' must explicitly keep Lady Mascot ON"

        directive = (brain.get("series_directives") or {}).get(skey, {})
        if parse_strict_bool(directive.get("use_mascot"), expected_mascot) != expected_mascot:
            return False, f"Series directive '{skey}' violated mascot policy"

        poster_arg: Path | None = None
        raw_poster = str((creative_ctx or {}).get("poster_path") or ep.get("poster_path") or "").strip()
        if raw_poster:
            p = Path(raw_poster)
            if p.is_file():
                poster_arg = p
            else:
                for base in (REPO_ROOT, self.cfg.paths.root):
                    cand = base / raw_poster
                    if cand.is_file():
                        poster_arg = cand
                        break

        qa = verify_poster_qa(poster_arg, ep)
        if not qa.get("passed", False):
            return False, f"Poster/safe-zone QA failed: {qa}"

        return True, f"Tiny Genius QA OK (series={skey}, mascot={'ON' if expected_mascot else 'OFF'})"

    def preflight_checks(self, results: dict[str, Any]) -> None:
        """Append Tiny Genius creative, Content Brain, brand asset, and AI quota checks."""
        checks = results.setdefault("checks", [])

        def _rec(name: str, ok: bool, detail: str, warn_only: bool = False) -> None:
            status = "PASS" if ok else ("WARN" if warn_only else "FAIL")
            checks.append({"name": name, "status": status, "detail": detail})
            print(f"[{status}] {name}: {detail}")

        # 1. Playlists catalog check
        pl_file = self.cfg.paths.playlists_file
        ep_file = self.cfg.paths.episodes_file
        if not pl_file.is_file():
            _rec("Series Playlists Catalog", False, f"Missing {pl_file}")
        else:
            try:
                pl_data = json.loads(pl_file.read_text(encoding="utf-8"))
                ep_data = json.loads(ep_file.read_text(encoding="utf-8")) if ep_file.is_file() else {}
                playlists = pl_data.get("playlists", [])
                episodes = ep_data.get("episodes", [])
                total_mapped = sum(
                    int(p.get("episode_count") or len(p.get("episode_ids") or []))
                    for p in playlists
                )
                ok_pl = len(playlists) >= 6 and total_mapped == len(episodes)
                _rec(
                    "Series Playlists Catalog",
                    ok_pl,
                    f"{len(playlists)} active playlists, {total_mapped}/{len(episodes)} episodes ordered",
                )
            except Exception as exc:
                _rec("Series Playlists Catalog", False, f"Invalid playlists catalog: {exc}")

        # 2. Content Brain check
        bpath = self.cfg.paths.content_brain_file
        if not bpath.is_file():
            _rec("Content Brain", False, f"Missing {bpath}")
        else:
            brain = load_brain(bpath)
            b_errors = validate_brain(brain)
            if not b_errors:
                s_ctx = build_script_brain_context({"series_key": "devotional_stories"}, brain)
                v_ctx = build_visual_brain_context({"series_key": "science_mysteries"}, brain)
                if not s_ctx.strip() or not v_ctx.strip():
                    b_errors.append("Context builders returned empty guidance")
            directives = brain.get("series_directives", {})
            off_count = sum(1 for k in STORYTELLING_SERIES_KEYS if directives.get(k, {}).get("use_mascot") is False)
            on_count = sum(1 for k in EXPLAINER_SERIES_KEYS if directives.get(k, {}).get("use_mascot") is True)
            _rec(
                "Content Brain",
                len(b_errors) == 0,
                f"v{brain.get('version')} ({brain.get('active_strategy')}), 6 series directives "
                f"(Mascot OFF={off_count}/3 stories, ON={on_count}/3 explainers)"
                if not b_errors
                else "; ".join(b_errors[:4]),
            )

        # 3. Brand Assets check
        brand_dir = self.cfg.paths.root / "assets" / "brand"
        if not brand_dir.is_dir():
            brand_dir = REPO_ROOT / "tinygenius" / "assets" / "brand"
        expected_brand = {
            "tiny_genius_logo.png": (1024, 1024),
            "tiny_genius_avatar_icon.png": (1024, 1024),
            "tiny_genius_watermark.png": (340, 86),
        }
        bad_brand: list[str] = []
        for fname, exp_size in expected_brand.items():
            p = brand_dir / fname
            if not p.is_file():
                bad_brand.append(f"missing {fname}")
                continue
            with Image.open(p) as im:
                if im.size != exp_size:
                    bad_brand.append(f"{fname} size={im.size} (expected {exp_size})")
        _rec(
            "Brand Assets",
            not bad_brand,
            "All 3 Tiny Genius PNGs verified (1024x1024 logo/icon, 340x86 RGBA watermark)"
            if not bad_brand
            else "; ".join(bad_brand),
        )

        # 4. Local Media Toolchain extras (faster_whisper + playwright)
        missing_tools: list[str] = []
        for exe in ("ffmpeg", "ffprobe"):
            if not shutil.which(exe):
                missing_tools.append(exe)
        for mod in ("faster_whisper", "playwright"):
            try:
                __import__(mod)
            except Exception as exc:
                missing_tools.append(f"{mod} ({exc})")
        _rec(
            "Creative Media Toolchain",
            not missing_tools,
            "ffmpeg, ffprobe, faster_whisper, playwright available"
            if not missing_tools
            else "Missing: " + ", ".join(missing_tools),
        )

        # 5. Free-tier AI & TTS config strictly via ChannelConfig
        llm_cfg = self.cfg.get_llm_config()
        free_only = self.cfg.setting("FREE_TIER_ONLY", "true").lower() in {"1", "true", "yes"}
        gem_key = llm_cfg.gemini_api_key
        gem_model = self.cfg.setting("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
        gem_voice = self.cfg.setting("GEMINI_TTS_VOICE", "Kore")
        launch = self.cfg.setting("LAUNCH_START_DATE", self.cfg.launch_start_date)
        _rec(
            "Free-Tier & Gemini TTS",
            bool(free_only and gem_key and launch),
            f"FREE_TIER_ONLY={free_only}, GEMINI_API_KEY={'set' if gem_key else 'missing'}, "
            f"model={gem_model}, voice={gem_voice}, LAUNCH_START_DATE={launch}",
        )

        has_groq = bool(llm_cfg.groq_api_key)
        has_cf = bool(self.cfg.setting("CLOUDFLARE_ACCOUNT_ID")) and bool(self.cfg.setting("CLOUDFLARE_API_TOKEN"))
        cf_ledger = self.get_cloudflare_ledger()
        _rec(
            "Hybrid AI Engines (Groq + Cloudflare)",
            has_groq and has_cf,
            f"GROQ_API_KEY={'set' if has_groq else 'missing'} ({llm_cfg.groq_model}), "
            f"Cloudflare AI={'set' if has_cf else 'missing'} [{cf_ledger.summary()}]",
            warn_only=not (has_groq and has_cf),
        )

        # 6. Token & Quota Health (offline-safe in generic preflight, non-blocking)
        try:
            lock = ChannelLockValidator(self.cfg, [self.cfg], repo_root=REPO_ROOT)
            mon = TokenHealthMonitor(self.cfg, lock, ChannelSupabaseStore(self.cfg))
            rep = mon.check(verify_live=False, persist=False)
            alerts = rep.get("alerts") or []
            _rec(
                "Token & Quota Health",
                len(alerts) == 0,
                "0 alerts" if not alerts else f"{len(alerts)} alert(s): {alerts[0].get('message', '')[:120]}",
                warn_only=True,
            )
        except Exception as exc:
            _rec("Token & Quota Health", False, f"Probe error: {exc}", warn_only=True)

        # 7. YouTube Analytics OAuth scope (non-blocking)
        tok_path = self.cfg.resolve_youtube_token_path(REPO_ROOT)
        has_analytics_scope = _token_has_analytics_scope(tok_path)
        results["has_analytics_scope"] = has_analytics_scope
        _rec(
            "YouTube Analytics Scope",
            has_analytics_scope,
            "yt-analytics.readonly granted"
            if has_analytics_scope
            else (
                "Missing yt-analytics.readonly scope (run python tinygenius/uploaders/youtube_uploader.py --auth to enable retention stats)"
                if tok_path.is_file()
                else f"Missing YouTube OAuth token file: {tok_path.name}"
            ),
            warn_only=True,
        )

    def sync_insights(self, verify_live: bool = True) -> dict[str, Any]:
        """Collect Tiny Genius analytics and tune Content Brain preserving Mascot OFF/ON rules."""
        collector = BaseAnalyticsCollector(self.cfg, self, ChannelSupabaseStore(self.cfg))
        summary = collector.collect(dry_run=not verify_live, sync_supabase=bool(verify_live))

        insights_path = self.cfg.paths.insights_history_file
        if insights_path.is_file():
            ins = json.loads(insights_path.read_text(encoding="utf-8"))
            rows: list[dict[str, Any]] = []
            for v in (ins.get("youtube") or {}).get("videos") or []:
                if v.get("episode_id") is not None:
                    rows.append({**v, "platform": "youtube"})
            for m in (ins.get("instagram") or {}).get("media") or []:
                if m.get("episode_id") is not None:
                    rows.append(
                        {
                            "episode_id": m["episode_id"],
                            "platform": "instagram",
                            "views": max(
                                int(m.get("views") or 0),
                                int(m.get("plays") or 0),
                                int(m.get("reach") or 0),
                            ),
                            "likes": int(m.get("likes") or 0),
                            "comments": int(m.get("comments") or 0),
                            "avg_view_percentage": m.get("avg_view_percentage"),
                        }
                    )
            for fv in (ins.get("facebook") or {}).get("videos") or []:
                if fv.get("episode_id") is not None:
                    rows.append({**fv, "platform": "facebook"})
            tuned = tune_brain_from_analytics(
                rows,
                save=bool(verify_live),
                path=self.cfg.paths.content_brain_file,
            )
            tuning_blob = (tuned.get("brain") or {}).get("analytics_tuning") or {}
            summary["top_hooks"] = list(tuning_blob.get("top_hooks") or [])
            summary["top_series"] = list(tuning_blob.get("top_series") or [])
            summary["tuning_min_samples"] = tuning_blob.get("min_samples")
        return summary

    def extra_editable_fields(self) -> set[str]:
        """Return additional Tiny Genius episode fields editable through Studio API."""
        return {"series", "series_key", "visual_mode", "use_mascot", "playlist_name", "playlist_key", "topic_category"}

    def classify_episode_analytics(self, ep: dict[str, Any]) -> tuple[str, str]:
        """Classify Tiny Genius episode by `(series_key, hook_framework)`."""
        brain = load_brain(self.cfg.paths.content_brain_file)
        return resolve_series_key(ep, brain), classify_hook_framework(ep, brain)

    def resolve_media_path(self, ep: dict[str, Any]) -> Path | None:
        """Resolve local Tiny Genius MP4 via playlist-aware output paths."""
        rel = resolve_episode_media_rel(ep, "video", REPO_ROOT)
        for base in (REPO_ROOT, self.cfg.paths.root):
            cand = (base / rel).resolve()
            if cand.is_file():
                return cand
        canonical = (REPO_ROOT / episode_media_rel(ep, "video")).resolve()
        if canonical.is_file():
            return canonical
        return super().resolve_media_path(ep)

    def prepare_cover_media(
        self,
        ep: dict[str, Any],
        video_path: Path,
        creative_ctx: dict[str, Any] | None = None,
    ) -> Path | None:
        """Return existing or generated 1080x1920 poster cover (safe-zone verified) for IG/YT."""
        raw = str((creative_ctx or {}).get("poster_path") or ep.get("poster_path") or "").strip()
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
            for base in (REPO_ROOT, self.cfg.paths.root):
                cand = base / raw
                if cand.is_file():
                    return cand
        try:
            return self.generate_poster(ep, force=False)
        except Exception:
            return None

    def resolve_caption_srt(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any] | None = None,
    ) -> tuple[Path, str, str] | None:
        """Locate Tiny Genius episode Whisper SRT subtitle track if available locally."""
        ep_id = int(ep.get("episode_id") or 0)
        candidates: list[Path] = []
        raw_srt = str((creative_ctx or {}).get("srt_path") or ep.get("srt_path") or "").strip()
        if raw_srt:
            candidates.append(Path(raw_srt))
        if ep_id > 0:
            candidates.append(
                self.cfg.paths.root / "episodes" / f"ep_{ep_id}" / "audio" / "whisper_words.srt"
            )
            candidates.append(
                REPO_ROOT / "tinygenius" / "episodes" / f"ep_{ep_id}" / "audio" / "whisper_words.srt"
            )
        lang_full = self._effective_language(ep) or "en"
        lang = str(lang_full).split("-")[0]
        label = "Telugu" if lang == "te" else ("English" if lang == "en" else lang_full)
        for p in candidates:
            if p.is_file() and p.stat().st_size > 10:
                return p, lang, label
        return None

    @staticmethod
    def _is_weak_tg_hook(hook_text: str) -> bool:
        h = str(hook_text or "").strip()
        if not h or "?" not in h:
            return True
        if re.match(
            r"^(long ago|in ancient|have you ever|did you know|once upon|today we|"
            r"namaskaram|hello pillalu|ee roju manam|ee video lo|oka roju|chala kalam|"
            r"ఒకప్పుడు|చాలా కాలం|నమస్కారం|హలో పిల్లలు|ఈ రోజు మనం)\b",
            h,
            re.I,
        ):
            return True
        return len(h.split()) > 18

    def apply_sunday_decisions(
        self,
        episodes: list[dict[str, Any]],
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        dry_run: bool = False,
        max_pending: int = 12,
        max_hook_rewrites: int = 3,
    ) -> dict[str, Any]:
        """Steer upcoming pending Tiny Genius episodes & Content Brain from Sunday analytics."""
        bpath = self.cfg.paths.content_brain_file
        brain = load_brain(bpath)
        tuning = brain.get("analytics_tuning") or {}
        top_series = list(tuning.get("top_series") or (insights or {}).get("top_series") or [])
        top_hooks = list(tuning.get("top_hooks") or (insights or {}).get("top_hooks") or [])
        series_ranking = list(tuning.get("series_ranking") or [])
        sampled_ranking = [s for s in series_ranking if isinstance(s, dict) and not s.get("insufficient_data")]
        weak_series = {
            str(s.get("key"))
            for s in sampled_ranking[-2:]
            if s.get("key") and s.get("key") not in top_series[:2]
        } if len(sampled_ranking) >= 4 else set()

        raw_comments = (engagement or {}).get("youtube_comments") or []
        comment_themes = [
            str(c.get("text") or "").strip()[:140]
            for c in raw_comments
            if isinstance(c, dict) and str(c.get("text") or "").strip()
        ][:3]

        top_s_lbl = top_series[0] if top_series else "space_cosmos"
        top_h_lbl = top_hooks[0] if top_hooks else "curiosity_gap"
        note_parts = [
            f"Sunday Brain: lead with '{top_h_lbl}' hook (0.0s sensory/number '?'), winning series '{top_s_lbl}', Grade-5/6 words, <=0.22s pauses."
        ]
        if comment_themes:
            note_parts.append(f"Audience comment cue: {comment_themes[0][:90]}")
        guidance_note = " ".join(note_parts)[:240]

        pending_eps = [
            ep
            for ep in episodes
            if isinstance(ep, dict) and str(ep.get("status") or "pending").strip().lower() == "pending"
        ]
        pending_eps.sort(
            key=lambda e: (
                str(e.get("scheduled_date") or "9999-99-99"),
                str(e.get("publish_time_ist") or "99:99"),
                int(e.get("episode_id") or 0),
            )
        )
        targets = pending_eps[:max_pending]

        annotated_ids: list[int] = []
        rewritten_ids: list[int] = []
        llm_client = LLMClient(self.cfg.get_llm_config())
        hooks_cfg = brain.get("hook_frameworks") or {}
        directives = brain.get("series_directives") or {}

        for ep in targets:
            eid = int(ep.get("episode_id") or 0)
            skey = resolve_series_key(ep, brain)
            pref = (directives.get(skey) or {}).get("hook_preference") or []
            target_hook_key = str(pref[0] if pref else top_h_lbl)
            changed = False
            if ep.get("dynamic_insights_note") != guidance_note:
                if not dry_run:
                    ep["dynamic_insights_note"] = guidance_note
                changed = True
            if ep.get("sunday_target_hook") != target_hook_key:
                if not dry_run:
                    ep["sunday_target_hook"] = target_hook_key
                changed = True
            if changed:
                annotated_ids.append(eid)

            has_script = isinstance(ep.get("script_override"), list) and len(ep["script_override"]) >= 7
            cur_hook = str(ep.get("hook") or "").strip()
            needs_hook_upgrade = (not has_script) and (
                skey in weak_series or self._is_weak_tg_hook(cur_hook)
            )
            if (
                not dry_run
                and needs_hook_upgrade
                and len(rewritten_ids) < max_hook_rewrites
                and (llm_client.config.groq_api_key or llm_client.config.gemini_api_key)
            ):
                formula = str((hooks_cfg.get(target_hook_key) or {}).get("formula") or "")
                prompt = (
                    f"Rewrite ONE scroll-stopping 0-second kids Shorts hook (8-14 words, Grade-5/6 simple words, MUST end with '?').\n"
                    f"Title: {ep.get('title')}\nCore Fact: {ep.get('takeaway')}\n"
                    f"Current weak hook: {cur_hook}\nTarget Hook Style ({target_hook_key}): {formula}\n"
                    f"Banned openers: Long ago, In ancient, Have you ever, Did you know, Once upon.\n"
                    f'Return ONLY JSON: {{"hook": "..."}}'
                )
                parsed, _ = llm_client.generate_json(
                    prompt,
                    system_prompt="You write punchy kid-friendly educational Shorts hooks. Return only valid JSON.",
                    timeout=25,
                    max_tokens=160,
                    temperature=0.7,
                    expect_type=dict,
                )
                new_hook = str((parsed or {}).get("hook") or "").strip()
                if new_hook and "?" in new_hook and 5 <= len(new_hook.split()) <= 18 and not self._is_weak_tg_hook(new_hook):
                    ep["hook"] = new_hook
                    rewritten_ids.append(eid)

        if not dry_run:
            ins_sum = brain.setdefault("insights_summary", {})
            if comment_themes:
                ins_sum["comment_themes"] = comment_themes
            ins_sum["sunday_decisions"] = {
                "top_series": top_series[:3],
                "top_hooks": top_hooks[:3],
                "weak_series": sorted(weak_series),
                "annotated_count": len(annotated_ids),
                "rewritten_hook_count": len(rewritten_ids),
            }
            if not validate_brain(brain):
                save_brain(brain, path=bpath)

        return {
            "ok": True,
            "dry_run": dry_run,
            "top_series": top_series[:3],
            "top_hooks": top_hooks[:3],
            "weak_series": sorted(weak_series),
            "annotated_episode_ids": annotated_ids,
            "rewritten_hook_ids": rewritten_ids,
            "comment_themes": comment_themes,
        }

    def replenish_queue(
        self,
        state: dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Top up the pending queue so each upcoming IST day has 1 tech + 1 god + 1 free episode (daily_quota=3).

        Mutates `state["episodes"]` in place (appending LLM-written pending episodes and re-dating catalog
        overflow) and returns a summary such as `{"added": N, "rescheduled": M, ...}`. Never raises: any
        LLM/network failure results in a skipped gap, not a placeholder episode.
        """
        from tinygenius.queue_planner import replenish_daily_queue

        try:
            with using_llm_config(self.cfg.get_llm_config()):
                summary = replenish_daily_queue(state, self.cfg, dry_run=dry_run)
        except Exception as exc:  # pragma: no cover - defensive, core must keep running
            _LOG.warning("replenish_queue failed: %s", exc)
            return {"ok": False, "added": 0, "dry_run": dry_run, "error": str(exc)[:300]}

        if not dry_run and (summary.get("added") or summary.get("rescheduled") or summary.get("classified")):
            try:
                from tinygenius.uploaders.playlist_replenisher import build_playlists_json_from_state

                catalog = build_playlists_json_from_state(state, playlists_path=self.cfg.paths.playlists_file)
                store = ChannelSupabaseStore(self.cfg)
                if store.can_write():
                    store.upsert_playlists(catalog.get("playlists", []))
            except Exception as exc:
                _LOG.warning("Playlist catalog refresh after replenish skipped: %s", exc)
        return summary

    def generate_daily_trend_episode(
        self,
        episodes: list[dict[str, Any]],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Inject a kid-safe Space/ISRO/Science/Animal live trend into 1 upcoming pending episode."""
        from tinygenius.queue_planner import TitleIndex, _kid_safe_text

        brain = load_brain(self.cfg.paths.content_brain_file)
        blocked_series = {"devotional_stories", "indian_history_wonders"}
        pending = [
            ep
            for ep in episodes
            if isinstance(ep, dict)
            and str(ep.get("status") or "pending").strip().lower() == "pending"
            and not (isinstance(ep.get("script_override"), list) and len(ep["script_override"]) >= 7)
            and resolve_series_key(ep, brain) not in blocked_series
        ]
        if not pending:
            return {
                "ok": False,
                "dry_run": dry_run,
                "updated": False,
                "reason": "no_unscripted_non_devotional_pending_episode",
            }

        preferred_series = {"space_cosmos", "science_mysteries", "animals_inventions"}

        def _sort_key(ep: dict[str, Any]) -> tuple[int, str, str, int]:
            skey = resolve_series_key(ep, brain)
            is_non_pref = 0 if skey in preferred_series else 1
            return (
                is_non_pref,
                str(ep.get("scheduled_date") or "9999-99-99"),
                str(ep.get("publish_time_ist") or "99:99"),
                int(ep.get("episode_id") or 999999),
            )

        target_ep = min(pending, key=_sort_key)
        ep_id = int(target_ep.get("episode_id") or 0)
        skey = resolve_series_key(target_ep, brain)
        expected_mascot = skey in EXPLAINER_SERIES_KEYS

        concept = generate_tiny_genius_trend_concept(self.cfg, series_hint=skey)
        trend_blob = " ".join(
            str(concept.get(k) or "")
            for k in ("title", "hook", "takeaway", "trend_headline", "verified_fact")
        )
        if not _kid_safe_text(trend_blob):
            return {
                "ok": False,
                "channel": self.cfg.slug,
                "dry_run": dry_run,
                "updated": False,
                "target_episode_id": ep_id,
                "reason": "trend_rejected_kid_safety",
            }

        title_candidate = str(concept.get("title") or "").strip()
        other_titles = [
            str(e.get("title") or "")
            for e in episodes
            if isinstance(e, dict) and int(e.get("episode_id") or 0) != ep_id
        ]
        if title_candidate and TitleIndex(other_titles).is_duplicate(title_candidate):
            return {
                "ok": False,
                "channel": self.cfg.slug,
                "dry_run": dry_run,
                "updated": False,
                "target_episode_id": ep_id,
                "reason": "trend_rejected_duplicate_title",
            }

        eff_lang = str(concept.get("tts_lang") or self._effective_language(target_ep) or "").strip()
        eff_voice = str(concept.get("tts_voice") or self._effective_voice(target_ep) or "").strip()
        trend_note = (
            f"Kids Trend Spotlight ({concept.get('trend_source', 'live')}): "
            f"{concept.get('verified_fact', '')}"
        )[:220]

        if not dry_run:
            draft_ep = dict(target_ep)
            draft_ep["title"] = title_candidate or str(draft_ep.get("title") or "")
            draft_ep["hook"] = str(concept.get("hook") or draft_ep.get("hook") or "")
            draft_ep["takeaway"] = str(concept.get("takeaway") or draft_ep.get("takeaway") or "")
            draft_ep["visual_idea"] = str(concept.get("visual_idea") or draft_ep.get("visual_idea") or "")
            draft_ep["trend_topic"] = str(concept.get("trend_headline") or draft_ep["title"])
            draft_ep["trend_source"] = str(concept.get("trend_source") or "live_trends")
            draft_ep["dynamic_insights_note"] = trend_note
            draft_ep["use_mascot"] = expected_mascot
            if eff_lang:
                draft_ep["tts_lang"] = eff_lang
            if concept.get("tts_voice"):
                draft_ep["tts_voice"] = str(concept["tts_voice"]).strip()
            for stale_meta in ("youtube_title", "youtube_description", "instagram_caption", "facebook_caption"):
                draft_ep.pop(stale_meta, None)
            if not self.prepare_episode_script(draft_ep, force=True):
                return {
                    "ok": False,
                    "channel": self.cfg.slug,
                    "dry_run": dry_run,
                    "updated": False,
                    "target_episode_id": ep_id,
                    "reason": "prepare_episode_script_failed",
                }
            target_ep.clear()
            target_ep.update(draft_ep)

        return {
            "ok": True,
            "channel": self.cfg.slug,
            "dry_run": dry_run,
            "updated": not dry_run,
            "episode_id": ep_id,
            "series_key": skey,
            "use_mascot": expected_mascot,
            "tts_lang": eff_lang or None,
            "tts_voice": eff_voice or None,
            "title": target_ep.get("title") if not dry_run else concept.get("title"),
            "hook": target_ep.get("hook") if not dry_run else concept.get("hook"),
            "trend_headline": concept.get("trend_headline"),
            "trend_source": concept.get("trend_source"),
            "llm_source": target_ep.get("llm_source") if not dry_run else concept.get("llm_source"),
            "episode": target_ep,
        }


__all__ = ["TinyGeniusPlugin"]
