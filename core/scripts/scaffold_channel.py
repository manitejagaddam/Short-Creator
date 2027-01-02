"""Scaffold a brand-new isolated channel manifest and directory tree.

Usage:
    python core/scripts/scaffold_channel.py --slug science_snacks --name "Science Snacks" \
        --plugin tiny_genius --daily-quota 3 --min-gap-minutes 90
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ChannelRegistry  # noqa: E402

_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_IST_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _supported_plugins() -> tuple[str, ...]:
    """Return creative plugin identifiers discovered from `ChannelRegistry.load_all()`."""
    return tuple(
        sorted(
            {
                cfg.creative_plugin
                for cfg in ChannelRegistry.load_all()
                if cfg.creative_plugin
            }
        )
    )


def _validate_slug(slug: str) -> str:
    cleaned = str(slug or "").strip()
    if not _SLUG_RE.fullmatch(cleaned) or cleaned.startswith("_"):
        raise ValueError(
            f"Invalid channel slug {slug!r}: must match ^[a-z][a-z0-9_-]{{1,47}}$ and not start with '_'."
        )
    return cleaned


def _build_env_example(slug: str, env_prefix: str, display_name: str, plugin: str) -> str:
    p = env_prefix
    lines = [
        f"# Isolated environment template for {display_name} ({slug})",
        f"# Creative plugin: {plugin}",
        "# Never share credentials across channels.",
        "",
        f"{p}DRY_RUN=true",
        f"{p}FREE_TIER_ONLY=true",
        f"{p}TIMEZONE=Asia/Kolkata",
        "",
        "# LLM & AI Media",
        f"{p}GROQ_API_KEY=",
        f"{p}GROQ_MODEL=openai/gpt-oss-120b",
        f"{p}GEMINI_API_KEY=",
        f"{p}CLOUDFLARE_ACCOUNT_ID=",
        f"{p}CLOUDFLARE_API_TOKEN=",
        f"{p}CLOUDFLARE_IMAGE_MODEL=@cf/black-forest-labs/flux-1-schnell",
        "",
        "# YouTube Channel Lock",
        f"{p}YOUTUBE_CHANNEL_ID=",
        f"{p}YOUTUBE_CLIENT_SECRETS_FILE=core/channels/{slug}/credentials/youtube_client_secrets.json",
        f"{p}YOUTUBE_TOKEN_FILE=core/channels/{slug}/credentials/youtube_token.json",
        f"{p}YOUTUBE_DEFAULT_PRIVACY=public",
        "",
        "# Meta (Instagram Reels + Facebook Page Reels) + Cloudinary Cache",
        f"{p}IG_USER_ID=",
        f"{p}FB_PAGE_ID=",
        f"{p}META_ACCESS_TOKEN=",
        f"{p}META_APP_ID=",
        f"{p}META_APP_SECRET=",
        f"{p}META_TOKEN_EXPIRES_AT=",
        f"{p}CLOUDINARY_URL=",
        "",
        "# Dedicated Per-Channel Supabase Project",
        f"{p}SUPABASE_URL=",
        f"{p}SUPABASE_PUBLISHABLE_KEY=",
        f"{p}SUPABASE_SECRET_KEY=",
        f"{p}SUPABASE_ADMIN_EMAIL=",
        f"{p}SUPABASE_ADMIN_PASSWORD=",
        f"{p}SUPABASE_STORAGE_BUCKET={slug}-media",
        "",
    ]
    return "\n".join(lines)


def scaffold_channel(
    *,
    slug: str,
    name: str,
    plugin: str,
    daily_quota: int = 3,
    min_gap_minutes: int = 90,
    launch_start_date: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Create `core/channels/<slug>/` from `core/channels/_template/channel.yaml` without touching existing channels."""
    clean_slug = _validate_slug(slug)
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("--name must not be empty")
    clean_plugin = str(plugin or "").strip()
    supported_plugins = _supported_plugins()
    if clean_plugin not in supported_plugins:
        expected = ", ".join(repr(p) for p in supported_plugins)
        raise ValueError(f"Unsupported plugin {plugin!r} (expected one of: {expected})")
    quota_val = max(1, int(daily_quota))
    gap_val = max(0, int(min_gap_minutes))

    start_date = (launch_start_date or dt.datetime.now(_IST_TZ).date().isoformat()).strip()
    dt.date.fromisoformat(start_date)

    root = Path(repo_root)
    template_path = root / "core" / "channels" / "_template" / "channel.yaml"
    if not template_path.is_file():
        raise FileNotFoundError(f"Channel template not found: {template_path}")

    channel_dir = root / "core" / "channels" / clean_slug
    if channel_dir.exists():
        raise FileExistsError(
            f"Channel directory already exists at {channel_dir}; refusing to overwrite existing channel."
        )

    env_prefix = f"{clean_slug.upper().replace('-', '_')}_"
    raw_yaml = template_path.read_text(encoding="utf-8")
    rendered = (
        raw_yaml.replace("__SLUG__", clean_slug)
        .replace("__DISPLAY_NAME__", clean_name.replace('"', '\\"'))
        .replace("__CREATIVE_PLUGIN__", clean_plugin)
        .replace("__LAUNCH_START_DATE__", start_date)
        .replace("__ENV_PREFIX__", env_prefix)
    )
    manifest: dict[str, Any] = yaml.safe_load(rendered) or {}
    manifest["slug"] = clean_slug
    manifest["display_name"] = clean_name
    manifest["creative_plugin"] = clean_plugin
    manifest["launch_start_date"] = start_date
    manifest["daily_quota"] = quota_val
    manifest["min_gap_minutes"] = gap_val
    manifest["env_prefix"] = env_prefix
    if clean_plugin == "tiny_genius":
        manifest["youtube_category_id"] = "27"
        manifest["video_duration_range"] = [24.0, 60.0]
    else:
        manifest["youtube_category_id"] = "24"
        manifest["video_duration_range"] = [15.0, 58.0]

    creds_dir = channel_dir / "credentials"
    data_dir = channel_dir / "data"
    output_dir = channel_dir / "output"
    logs_dir = channel_dir / "logs"
    for d in (creds_dir, data_dir, output_dir, logs_dir):
        d.mkdir(parents=True, exist_ok=False)

    (creds_dir / ".gitkeep").write_text("", encoding="utf-8")
    (output_dir / ".gitkeep").write_text("", encoding="utf-8")
    (logs_dir / ".gitkeep").write_text("", encoding="utf-8")

    manifest_path = channel_dir / "channel.yaml"
    manifest_path.write_text(
        yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    env_example_path = channel_dir / ".env.example"
    env_example_path.write_text(
        _build_env_example(clean_slug, env_prefix, clean_name, clean_plugin),
        encoding="utf-8",
    )

    slots_list = list((manifest.get("slots") or {}).keys())
    now_iso = dt.datetime.now(_IST_TZ).isoformat(timespec="seconds")

    episodes_path = data_dir / "episodes.json"
    episodes_path.write_text(
        json.dumps(
            {
                "channel_name": clean_name,
                "slug": clean_slug,
                "creative_plugin": clean_plugin,
                "launch_start_date": start_date,
                "timezone": str(manifest.get("timezone") or "Asia/Kolkata"),
                "daily_quota": quota_val,
                "min_gap_minutes": gap_val,
                "slots": slots_list,
                "episodes": [],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    playlists_path = data_dir / "playlists.json"
    playlists_path.write_text(
        json.dumps(
            {
                "channel_name": clean_name,
                "slug": clean_slug,
                "daily_quota": quota_val,
                "slots": slots_list,
                "playlists": [],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    brain_path = data_dir / "content_brain.json"
    brain_path.write_text(
        json.dumps(
            {
                "channel_name": clean_name,
                "slug": clean_slug,
                "creative_plugin": clean_plugin,
                "version": 1,
                "winning_patterns": [],
                "avoid_patterns": [],
                "dynamic_guidance": "",
                "updated_at": now_iso,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    loaded_cfg = ChannelRegistry.load(clean_slug, repo_root=root)
    return {
        "ok": True,
        "slug": loaded_cfg.slug,
        "display_name": loaded_cfg.display_name,
        "creative_plugin": loaded_cfg.creative_plugin,
        "env_prefix": loaded_cfg.env_prefix,
        "daily_quota": loaded_cfg.daily_quota,
        "min_gap_minutes": loaded_cfg.min_gap_minutes,
        "channel_dir": str(channel_dir),
        "files": [
            str(manifest_path),
            str(env_example_path),
            str(episodes_path),
            str(playlists_path),
            str(brain_path),
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scaffold a new isolated Shorts/Reels channel")
    parser.add_argument("--slug", required=True, help="Channel slug (lowercase alphanumeric/underscore/hyphen)")
    parser.add_argument("--name", required=True, help="Human-readable display name")
    parser.add_argument(
        "--plugin",
        required=True,
        choices=_supported_plugins(),
        help="Creative plugin implementation to bind",
    )
    parser.add_argument("--daily-quota", type=int, default=3, help="Daily episode quota (default: 3)")
    parser.add_argument("--min-gap-minutes", type=int, default=90, help="Minimum gap between uploads in minutes")
    parser.add_argument("--launch-start-date", type=str, default=None, help="Optional YYYY-MM-DD launch date")
    args = parser.parse_args(argv)

    result = scaffold_channel(
        slug=args.slug,
        name=args.name,
        plugin=args.plugin,
        daily_quota=args.daily_quota,
        min_gap_minutes=args.min_gap_minutes,
        launch_start_date=args.launch_start_date,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
