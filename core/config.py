"""Channel configuration dataclasses, isolated `.env` loader, and YAML registry.

Strictly credential-isolated: each `ChannelConfig` loads its own `.env` file into
`cfg.env` without mutating global `os.environ`. Cross-channel keys never bleed across
channels.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from core.shared.llm_router import LLMConfig

REPO_ROOT = Path(__file__).resolve().parent.parent

_TARGET_ALIASES: dict[str, str] = {
    "yt": "yt",
    "youtube": "yt",
    "ig": "ig",
    "instagram": "ig",
    "fb": "fb",
    "facebook": "fb",
}


def resolve_repo_path(
    raw: str | Path | None,
    default_rel: str | Path,
    *,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Resolve `raw` (falling back to `default_rel`) relative to `repo_root` if relative."""
    text = str(raw if raw is not None else "").strip()
    target = Path(text) if text else Path(default_rel)
    if target.is_absolute():
        return target
    return (Path(repo_root) / target).resolve()


def parse_dotenv(env_path: Path) -> dict[str, str]:
    """Zero-dependency `.env` parser returning an isolated dict without mutating `os.environ`."""
    parsed: dict[str, str] = {}
    if not env_path.is_file():
        return parsed
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            parsed.setdefault(key, val)
    return parsed


@dataclass(frozen=True)
class SlotDef:
    """One scheduled publishing slot definition for a channel."""

    key: str
    time_ist: str
    cron_utc: str
    prior_weight: float = 0.0
    audience_window: str = ""


@dataclass(frozen=True)
class QuotaDef:
    """Per-channel daily free-tier API/compute quota limits.

    `cloudflare_neurons_per_image` defaults to `200` to match both channels'
    `channel.yaml` manifests and `core/shared/AI_QUOTAS.md` (`ai_quota.image_capacity`
    `minimum_cost=200`). `core/pipeline/bonus.py` applies a stricter `minimum_cost=240`
    buffer for optional bonus Shorts.
    """

    youtube_units_day: int = 10000
    cloudflare_neurons_day: int = 10000
    ig_posts_day: int = 25
    cloudflare_neurons_per_image: int = 200


@dataclass(frozen=True)
class SupabaseChannelSettings:
    """Per-channel Supabase project & table mapping."""

    url: str = ""
    publishable_key: str = ""
    secret_key: str = ""
    admin_email: str = ""
    admin_password: str = ""
    bucket: str = "studio-media"
    episodes_table: str = "episodes"
    config_table: str = "studio_config"
    runs_table: str = "pipeline_runs"
    analytics_table: str = "episode_analytics"
    config_row_id: str = "default"
    playlists_table: str = "playlists"
    content_brain_table: str = ""


@dataclass(frozen=True)
class ChannelPaths:
    """Resolved filesystem paths for one isolated channel."""

    root: Path
    env_file: Path
    credentials_dir: Path
    data_dir: Path
    output_dir: Path
    logs_dir: Path
    episodes_file: Path
    playlists_file: Path
    content_brain_file: Path
    insights_history_file: Path
    token_health_file: Path
    slot_recommendations_file: Path
    scripts_file: Path


@dataclass(frozen=True)
class ChannelConfig:
    """Complete isolated runtime configuration for a single Shorts/Reels channel."""

    slug: str
    display_name: str
    creative_plugin: str
    timezone: str
    launch_start_date: str
    daily_quota: int
    min_gap_minutes: int
    slots: dict[str, SlotDef]
    upload_targets: tuple[str, ...]
    video_duration_range: tuple[float, float]
    youtube_channel_id: str
    youtube_category_id: str
    made_for_kids: bool
    default_privacy: str
    env_prefix: str
    quotas: QuotaDef
    supabase: SupabaseChannelSettings
    paths: ChannelPaths
    env: dict[str, str] = field(default_factory=dict, repr=False)
    extra: dict[str, Any] = field(default_factory=dict)

    def setting(self, key: str, default: str = "") -> str:
        """Read a setting strictly from `self.env` (prefixed first if `env_prefix` set)."""
        norm = str(key or "").strip()
        if not norm:
            return default

        candidates: list[str] = []
        if self.env_prefix:
            if norm.startswith(self.env_prefix):
                candidates.append(norm)
            else:
                candidates.append(f"{self.env_prefix}{norm}")
        else:
            candidates.append(norm)

        for candidate in candidates:
            raw = self.env.get(candidate)
            if raw is not None:
                cleaned = str(raw).strip()
                if cleaned:
                    return cleaned
        return default

    def has_target(self, target: str) -> bool:
        """Return True if the normalized platform target (`yt`/`ig`/`fb`) is enabled."""
        norm = _TARGET_ALIASES.get(str(target or "").strip().lower(), str(target or "").strip().lower())
        enabled = {
            _TARGET_ALIASES.get(str(t).strip().lower(), str(t).strip().lower())
            for t in self.upload_targets
        }
        return norm in enabled

    @property
    def resolved_youtube_channel_id(self) -> str:
        """Return expected YouTube channel ID from isolated env or YAML fallback."""
        return (self.setting("YOUTUBE_CHANNEL_ID") or self.youtube_channel_id or "").strip()

    def resolve_youtube_secrets_path(self, repo_root: Path = REPO_ROOT) -> Path:
        """Resolve YouTube OAuth client secrets path for this channel."""
        default_path = (
            self.extra.get("default_youtube_secrets_file")
            or self.paths.credentials_dir / "youtube_client_secrets.json"
        )
        return resolve_repo_path(
            self.setting("YOUTUBE_CLIENT_SECRETS_FILE"),
            default_path,
            repo_root=repo_root,
        )

    def resolve_youtube_token_path(self, repo_root: Path = REPO_ROOT) -> Path:
        """Resolve YouTube OAuth token JSON path for this channel."""
        default_path = (
            self.extra.get("default_youtube_token_file")
            or self.paths.credentials_dir / "youtube_token.json"
        )
        return resolve_repo_path(
            self.setting("YOUTUBE_TOKEN_FILE"),
            default_path,
            repo_root=repo_root,
        )

    @property
    def free_tier_only(self) -> bool:
        """Return True when paid APIs/models must be blocked (`FREE_TIER_ONLY=true`)."""
        raw = self.setting("FREE_TIER_ONLY", "true").strip().lower()
        return raw not in {"0", "false", "no", "off"}

    def get_llm_config(self) -> LLMConfig:
        """Construct an isolated `LLMConfig` strictly from this channel's `env`."""
        return LLMConfig.from_mapping(self.env, prefix=self.env_prefix)

    @property
    def fb_upload_mode(self) -> str:
        """Normalized Facebook upload mode (`standalone`, `ig_crosspost`, `off`, `disabled`)."""
        return str(self.extra.get("fb_upload_mode") or "standalone").strip().lower()

    @property
    def max_catchup_per_run(self) -> int:
        """Maximum catch-up episodes allowed in one runner invocation."""
        raw_val = self.extra.get("max_catchup_per_run")
        if raw_val is None:
            return 1
        return max(0, int(raw_val))

    @property
    def enforce_daily_quota(self) -> bool:
        """Whether same-day upload quota caps catch-up runs."""
        return bool(self.extra.get("enforce_daily_quota", True))


_UNPREFIXED_ENV_ALLOWLIST: frozenset[str] = frozenset(
    {
        "CHANNEL_NAME",
        "FREE_TIER_ONLY",
        "DRY_RUN",
        "LAUNCH_START_DATE",
        "TIMEZONE",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "GROQ_TEXT_MODEL",
        "GEMINI_TEXT_MODEL",
        "GEMINI_IMAGE_MODEL",
        "GEMINI_TTS_MODEL",
        "GEMINI_TTS_VOICE",
        "TTS_PROVIDER",
        "EDGE_TTS_VOICE",
        "EDGE_TTS_LANG",
        "VISUAL_PROVIDER",
        "CLOUDFLARE_ACCOUNT_ID",
        "CLOUDFLARE_API_TOKEN",
        "CLOUDFLARE_IMAGE_MODEL",
        "YOUTUBE_CHANNEL_ID",
        "YOUTUBE_CLIENT_SECRETS_FILE",
        "YOUTUBE_TOKEN_FILE",
        "YOUTUBE_DEFAULT_PRIVACY",
        "IG_USER_ID",
        "FB_PAGE_ID",
        "META_ACCESS_TOKEN",
        "CLOUDINARY_URL",
        "PUBLIC_MEDIA_BASE_URL",
        "SUPABASE_URL",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_SECRET_KEY",
        "SUPABASE_ADMIN_EMAIL",
        "SUPABASE_ADMIN_PASSWORD",
        "PEXELS_API_KEY",
        "PIXABAY_API_KEY",
        "HF_TOKEN",
    }
)

_EXPLICIT_BLANK_OVERRIDE_KEYS: frozenset[str] = frozenset(
    {
        "SUPABASE_URL",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_SECRET_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
    }
)


def _load_channel_env(env_file: Path, env_prefix: str) -> dict[str, str]:
    """Load channel `.env` and apply scoped `os.environ` overrides safely."""
    env_dict = parse_dotenv(env_file)
    if env_prefix:
        blank_targets = {f"{env_prefix}{k}" for k in _EXPLICIT_BLANK_OVERRIDE_KEYS}
        for k, v in os.environ.items():
            if not k.startswith(env_prefix):
                continue
            if v.strip():
                env_dict[k] = v
            elif k in blank_targets:
                env_dict[k] = ""
        for k in _EXPLICIT_BLANK_OVERRIDE_KEYS:
            if k in os.environ and os.environ[k] == "" and env_prefix + k not in os.environ:
                env_dict[env_prefix + k] = ""
        return env_dict

    for k in _UNPREFIXED_ENV_ALLOWLIST:
        if k not in os.environ:
            continue
        v = os.environ[k]
        if v.strip():
            env_dict[k] = v
        elif k in _EXPLICIT_BLANK_OVERRIDE_KEYS:
            env_dict[k] = ""
    return env_dict


def _build_channel_config(
    raw: dict[str, Any],
    *,
    channel_dir: Path,
    repo_root: Path,
) -> ChannelConfig:
    slug = str(raw.get("slug") or channel_dir.name).strip()
    env_prefix = str(raw.get("env_prefix") or "")

    raw_paths = raw.get("paths") or {}
    root_path = resolve_repo_path(raw_paths.get("root"), ".", repo_root=repo_root)
    env_file = resolve_repo_path(raw_paths.get("env_file"), ".env", repo_root=repo_root)
    credentials_dir = resolve_repo_path(
        raw_paths.get("credentials_dir"), "credentials", repo_root=repo_root
    )
    data_dir = resolve_repo_path(raw_paths.get("data_dir"), "data", repo_root=repo_root)
    output_dir = resolve_repo_path(raw_paths.get("output_dir"), "output", repo_root=repo_root)
    logs_dir = resolve_repo_path(raw_paths.get("logs_dir"), "logs", repo_root=repo_root)

    paths = ChannelPaths(
        root=root_path,
        env_file=env_file,
        credentials_dir=credentials_dir,
        data_dir=data_dir,
        output_dir=output_dir,
        logs_dir=logs_dir,
        episodes_file=resolve_repo_path(
            raw_paths.get("episodes_file"), data_dir / "episodes.json", repo_root=repo_root
        ),
        playlists_file=resolve_repo_path(
            raw_paths.get("playlists_file"), data_dir / "playlists.json", repo_root=repo_root
        ),
        content_brain_file=resolve_repo_path(
            raw_paths.get("content_brain_file"), data_dir / "content_brain.json", repo_root=repo_root
        ),
        insights_history_file=resolve_repo_path(
            raw_paths.get("insights_history_file"),
            data_dir / "insights_history.json",
            repo_root=repo_root,
        ),
        token_health_file=resolve_repo_path(
            raw_paths.get("token_health_file"), data_dir / "token_health.json", repo_root=repo_root
        ),
        slot_recommendations_file=resolve_repo_path(
            raw_paths.get("slot_recommendations_file"),
            data_dir / "slot_recommendations.json",
            repo_root=repo_root,
        ),
        scripts_file=resolve_repo_path(
            raw_paths.get("scripts_file"),
            data_dir / "scripts.json",
            repo_root=repo_root,
        ),
    )

    env_dict = _load_channel_env(env_file, env_prefix)

    slots: dict[str, SlotDef] = {}
    for skey, sdata in (raw.get("slots") or {}).items():
        if not isinstance(sdata, dict):
            continue
        slots[str(skey)] = SlotDef(
            key=str(skey),
            time_ist=str(sdata.get("time_ist") or sdata.get("publish_time_ist") or "09:00"),
            cron_utc=str(sdata.get("cron_utc") or sdata.get("current_cron_utc") or ""),
            prior_weight=float(sdata.get("prior_weight") or 0.0),
            audience_window=str(sdata.get("audience_window") or ""),
        )

    raw_quotas = raw.get("quotas") or {}
    quotas = QuotaDef(
        youtube_units_day=int(raw_quotas.get("youtube_units_day", 10000)),
        cloudflare_neurons_day=int(raw_quotas.get("cloudflare_neurons_day", 10000)),
        ig_posts_day=int(raw_quotas.get("ig_posts_day", 25)),
        cloudflare_neurons_per_image=max(
            1, int(raw_quotas.get("cloudflare_neurons_per_image", 200))
        ),
    )

    raw_supa = raw.get("supabase") or {}
    supabase = SupabaseChannelSettings(
        url=str(raw_supa.get("url") or ""),
        publishable_key=str(raw_supa.get("publishable_key") or ""),
        secret_key=str(raw_supa.get("secret_key") or ""),
        admin_email=str(raw_supa.get("admin_email") or ""),
        admin_password=str(raw_supa.get("admin_password") or ""),
        bucket=str(raw_supa.get("bucket") or "studio-media"),
        episodes_table=str(raw_supa.get("episodes_table") or "episodes"),
        config_table=str(raw_supa.get("config_table") or "studio_config"),
        runs_table=str(raw_supa.get("runs_table") or "pipeline_runs"),
        analytics_table=str(
            raw_supa["analytics_table"] if "analytics_table" in raw_supa else "episode_analytics"
        ),
        config_row_id=str(raw_supa.get("config_row_id") or "default"),
        playlists_table=str(raw_supa.get("playlists_table") or "playlists"),
        content_brain_table=str(raw_supa.get("content_brain_table") or ""),
    )

    raw_targets = raw.get("upload_targets") or ["yt", "ig", "fb"]
    upload_targets = tuple(str(t).strip().lower() for t in raw_targets if str(t).strip())

    raw_dur = raw.get("video_duration_range") or [15.0, 60.0]
    if isinstance(raw_dur, (list, tuple)) and len(raw_dur) >= 2:
        video_duration_range = (float(raw_dur[0]), float(raw_dur[1]))
    else:
        video_duration_range = (15.0, 60.0)

    extra = dict(raw.get("extra") or {})
    if "fb_upload_mode" in raw and "fb_upload_mode" not in extra:
        extra["fb_upload_mode"] = raw["fb_upload_mode"]
    if "max_catchup_per_run" in raw and "max_catchup_per_run" not in extra:
        extra["max_catchup_per_run"] = raw["max_catchup_per_run"]

    return ChannelConfig(
        slug=slug,
        display_name=str(raw.get("display_name") or slug),
        creative_plugin=str(raw.get("creative_plugin") or slug),
        timezone=str(raw.get("timezone") or "Asia/Kolkata"),
        launch_start_date=str(raw.get("launch_start_date") or "2026-12-07"),
        daily_quota=int(raw.get("daily_quota", 3)),
        min_gap_minutes=int(raw.get("min_gap_minutes", 60)),
        slots=slots,
        upload_targets=upload_targets,
        video_duration_range=video_duration_range,
        youtube_channel_id=str(raw.get("youtube_channel_id") or ""),
        youtube_category_id=str(raw.get("youtube_category_id") or "27"),
        made_for_kids=bool(raw.get("made_for_kids", False)),
        default_privacy=str(raw.get("default_privacy") or "public"),
        env_prefix=env_prefix,
        quotas=quotas,
        supabase=supabase,
        paths=paths,
        env=env_dict,
        extra=extra,
    )


class ChannelRegistry:
    """Loader and discovery registry for `core/channels/*/channel.yaml` manifests."""

    @classmethod
    def from_yaml(cls, yaml_path: Path, repo_root: Path = REPO_ROOT) -> ChannelConfig:
        """Load one `ChannelConfig` directly from a `channel.yaml` path."""
        ypath = Path(yaml_path)
        if not ypath.is_file():
            raise FileNotFoundError(f"Channel manifest not found: {ypath}")
        data = yaml.safe_load(ypath.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError(f"Channel manifest must be a YAML mapping: {ypath}")
        return _build_channel_config(data, channel_dir=ypath.parent, repo_root=Path(repo_root))

    @classmethod
    def load(cls, slug: str, repo_root: Path = REPO_ROOT) -> ChannelConfig:
        """Load a single channel manifest by `slug` from `core/channels/<slug>/channel.yaml`."""
        norm_slug = str(slug or "").strip()
        if not norm_slug or norm_slug.startswith("_"):
            raise ValueError(f"Invalid channel slug: {slug!r}")
        yaml_path = Path(repo_root) / "core" / "channels" / norm_slug / "channel.yaml"
        return cls.from_yaml(yaml_path, repo_root=repo_root)

    @classmethod
    def load_all(cls, repo_root: Path = REPO_ROOT) -> list[ChannelConfig]:
        """Discover and load all non-template channels under `core/channels/*/channel.yaml`."""
        root = Path(repo_root)
        channels_dir = root / "core" / "channels"
        if not channels_dir.is_dir():
            return []
        configs: list[ChannelConfig] = []
        for yaml_path in sorted(channels_dir.glob("*/channel.yaml")):
            if yaml_path.parent.name.startswith("_"):
                continue
            configs.append(cls.from_yaml(yaml_path, repo_root=root))
        return configs


__all__ = [
    "ChannelConfig",
    "ChannelPaths",
    "ChannelRegistry",
    "QuotaDef",
    "REPO_ROOT",
    "SlotDef",
    "SupabaseChannelSettings",
    "parse_dotenv",
    "resolve_repo_path",
]
