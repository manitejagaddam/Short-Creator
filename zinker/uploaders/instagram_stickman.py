"""Instagram Reels & optional Facebook Page Reels uploader for Zinker.

Delegates Cloudinary cache management and Meta Graph API uploads to
`core.uploaders.MetaChannelUploader`; the uploads themselves are driven by the
core runner (name-scrubbed metadata comes from `ZinkerPlugin.build_metadata`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.uploaders import MetaChannelUploader  # noqa: E402
from core.shared.cloudinary_client import parse_cloudinary_url, upload_to_cloudinary  # noqa: E402
from zinker.config import load_zinker_env  # noqa: E402


def _get_meta_uploader() -> tuple[ChannelConfig, MetaChannelUploader]:
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return cfg, MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    return parse_cloudinary_url(raw_url, var_name="ZINKER_CLOUDINARY_URL")


def _upload_to_cloudinary(
    media_path: Path,
    cfg: dict[str, str],
    resource_type: str = "video",
    public_id: str | None = None,
    overwrite: bool = False,
    invalidate: bool = False,
) -> tuple[str, str]:
    return upload_to_cloudinary(
        media_path,
        cfg,
        resource_type=resource_type,
        public_id=public_id,
        overwrite=overwrite,
        invalidate=invalidate,
        default_prefix="zinker_tmp",
    )


def upload_zinker_episode_to_cloudinary(
    ep: dict[str, Any],
    video_path: Path | str,
    overwrite: bool = True,
) -> str | None:
    """Persist a generated/scheduled Zinker MP4 in Zinker Cloudinary (replaces cleanly on regeneration)."""
    _, meta = _get_meta_uploader()
    return meta.upload_cloudinary_cache(ep, video_path, overwrite=overwrite)


def delete_zinker_episode_from_cloudinary(ep: dict[str, Any]) -> bool:
    """Delete a Zinker episode MP4 from Zinker Cloudinary only after all enabled platforms succeeded."""
    _, meta = _get_meta_uploader()
    return meta.delete_cloudinary_cache(ep)


def check_zinker_instagram_config(verify_live: bool = False) -> dict[str, Any]:
    _, meta = _get_meta_uploader()
    return meta.check_instagram_config(verify_live=verify_live)


def check_zinker_facebook_config(verify_live: bool = False) -> dict[str, Any]:
    """Validate ZINKER_FB_PAGE_ID and ZINKER_META_ACCESS_TOKEN without leaking secrets."""
    _, meta = _get_meta_uploader()
    return meta.check_facebook_config(verify_live=verify_live)


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker Instagram & Facebook Reels config check.")
    parser.add_argument("--live", action="store_true", help="Verify live Meta Graph API accounts")
    args = parser.parse_args()
    out = {
        "instagram": check_zinker_instagram_config(verify_live=args.live),
        "facebook": check_zinker_facebook_config(verify_live=args.live),
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
