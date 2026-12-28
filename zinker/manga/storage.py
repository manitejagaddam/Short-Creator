"""Private, authenticated object storage. No Git, artifact or disk fallback."""

import json
import re
from urllib.parse import urlsplit

import requests

from core.shared.supabase_rest import auth_headers, request_with_retry

BUCKET = "zinker-originals"
SERIES = "last-bench/s01"


class Vault:
    def __init__(self, store, create=False):
        if store.cfg.slug != "zinker":
            raise ValueError("Zinker storage only")
        self.http = requests.Session()
        self.c = store.supabase_config
        if not self.c.secret_key or not self.c.url.startswith("https://"):
            raise RuntimeError("Zinker Supabase server credentials required")
        self.base = self.c.url.rstrip("/") + "/storage/v1"
        info = self.request("GET", "bucket/" + BUCKET, missing=True)
        if info is None and create:
            self.request(
                "POST",
                "bucket",
                json={
                    "name": BUCKET,
                    "id": BUCKET,
                    "public": False,
                    "file_size_limit": 50000000,
                    "allowed_mime_types": [
                        "image/png",
                        "image/jpeg",
                        "application/json",
                        "video/mp4",
                        "audio/mpeg",
                        "text/plain",
                    ],
                },
            )
            info = self.request("GET", "bucket/" + BUCKET)
        if info is None or info.json().get("public") is not False:
            raise RuntimeError("Private Zinker Originals bucket required")

    def request(self, method, path, missing=False, **kw):
        headers, _ = auth_headers(self.c, kw.pop("headers", {}))
        r = request_with_retry(
            method,
            self.base + "/" + path,
            session=self.http,
            headers=headers,
            timeout=(10, 180),
            allow_redirects=False,
            **kw,
        )
        if missing and r.status_code in (400, 404):
            error = r.json()
            if str(error.get("statusCode")) == "404" or error.get("error") in (
                "not_found",
                "NoSuchKey",
                "NoSuchBucket",
            ):
                return None
        if not 200 <= r.status_code < 300:
            raise RuntimeError(f"Supabase {method} {path} failed ({r.status_code})")
        return r

    def path(self, key):
        if not re.fullmatch(r"[a-z0-9_-]+(?:/[a-z0-9_-]+)*[.][a-z0-9]+", key):
            raise ValueError("Invalid manga key")
        return f"{BUCKET}/{SERIES}/{key}"

    def get(self, key):
        r = self.request("GET", "object/authenticated/" + self.path(key), missing=True)
        return r.content if r is not None else None

    def read(self, key, default=None):
        value = self.get(key)
        return default if value is None else json.loads(value)

    def put(self, key, value, *, replace=False):
        ext = key.split(".")[-1]
        mime = {
            "json": "application/json",
            "txt": "text/plain",
            "png": "image/png",
            "jpg": "image/jpeg",
            "mp4": "video/mp4",
            "mp3": "audio/mpeg",
        }[ext]
        if ext == "json":
            value = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
        if not value or len(value) > 49_000_000:
            raise ValueError("Empty or oversized object")
        self.request(
            "POST",
            "object/" + self.path(key),
            data=value,
            headers={
                "Content-Type": mime,
                "x-upsert": str(replace).lower(),
                "Cache-Control": "no-store",
            },
        )
        if self.get(key) != value:
            raise RuntimeError("Supabase readback mismatch: " + key)

    def sign(self, key, seconds=3600):
        path = self.request(
            "POST", "object/sign/" + self.path(key), json={"expiresIn": seconds}
        ).json()["signedURL"]
        if not path.startswith("/object/sign/") or urlsplit(path).netloc:
            raise ValueError("Invalid signed path")
        return self.base + path


def connect(create=False):
    from core.config import ChannelRegistry
    from core.storage import ChannelSupabaseStore

    return Vault(ChannelSupabaseStore(ChannelRegistry.load("zinker")), create=create)
