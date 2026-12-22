"""Immutable Cloudinary originals. Supabase holds only their identifiers and hashes."""

import hashlib
import os
from pathlib import Path
import re
import time

import requests

from core.ci.cloudinary_recovery import archive_video, verify_download, request_json
from core.ci.artifact_retention import fingerprint
from core.shared.cloudinary_client import parse_cloudinary_url, cloudinary_sign


def credentials(channel, raw=None):
    if raw is None:
        raw = os.environ.get("MEDIA_CLOUDINARY_URL", "")
        if not raw and not os.getenv("GITHUB_ACTIONS"):
            from core.config import ChannelRegistry

            raw = ChannelRegistry.load(channel).setting("CLOUDINARY_URL")
    return parse_cloudinary_url(raw)


def signed(cfg, params):
    return dict(
        params,
        api_key=cfg["api_key"],
        signature=cloudinary_sign(params, cfg["api_secret"]),
    )


def download(channel, ref, raw=None):
    cfg = credentials(channel, raw)
    digest = ref["sha256"]
    kind = ref["resource_type"]
    if kind not in ("image", "video") or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid media reference")
    prefix = "pipeline" if kind == "image" else "shorts_recovery"
    if ref["public_id"] != f"{prefix}/{channel}/{digest}":
        raise ValueError("Invalid channel or asset")
    now = int(time.time())
    params = signed(
        cfg,
        dict(
            public_id=ref["public_id"],
            type="authenticated",
            format=ref["format"],
            timestamp=now,
            expires_at=now + 300,
        ),
    )
    try:
        response = requests.get(
            f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/{kind}/download",
            params=params,
            timeout=(10, 90),
            allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("Private media download unavailable") from None
    if (
        response.status_code != 200
        or hashlib.sha256(response.content).hexdigest() != digest
    ):
        raise RuntimeError(
            f"Cloudinary original verification failed ({response.status_code})"
        )
    return response.content


def archive(channel, path, raw=None):
    path = Path(path)
    digest = fingerprint(path)
    cfg = credentials(channel, raw)
    fmt = path.suffix.lower().lstrip(".")
    if fmt not in ("png", "jpg", "jpeg", "webp", "mp4"):
        raise ValueError("Unsupported media type")
    with requests.Session() as http:
        if fmt == "mp4":
            archive_video(http, cfg, channel, path, digest)
            verify_download(http, cfg, channel, path, digest)
            return dict(
                public_id=f"shorts_recovery/{channel}/{digest}",
                sha256=digest,
                resource_type="video",
                format=fmt,
            )
        public_id = f"pipeline/{channel}/{digest}"
        params = signed(
            cfg,
            dict(
                public_id=public_id,
                type="authenticated",
                overwrite="false",
                timestamp=int(time.time()),
            ),
        )
        request_json(
            http,
            "POST",
            f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/image/upload",
            data=params,
            files={"file": ("scene." + fmt, path.read_bytes())},
        )
        ref = dict(
            public_id=public_id, sha256=digest, resource_type="image", format=fmt
        )
        download(channel, ref, raw)
        return ref
