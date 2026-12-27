"""Shared Supabase PostgREST, Auth, and Storage REST helpers.

Strictly credential-isolated: all functions accept an explicit `SupabaseConfig`
(or compatible config mapping) with zero `.env` or `os.environ` reads. JWT caches
are scoped per `(url, email)` so Tiny Genius and Zinker sessions never collide.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

DEFAULT_TIMEOUT = 15
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
IDEMPOTENT_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})

_TOKEN_CACHE_LOCK = threading.Lock()
_TOKEN_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def request_with_retry(
    method: str,
    url: str,
    *,
    session: requests.Session | None = None,
    retries: int = 3,
    backoff: float = 0.5,
    timeout: int | float | tuple[float, float] = 20,
    idempotent: bool = False,
    **kwargs: Any,
) -> requests.Response:
    """Execute an HTTP request, retrying idempotent calls on transient failures.

    Retries only when `method` is in `GET`/`HEAD`/`OPTIONS` or `idempotent=True`
    (e.g., an upsert with `on_conflict` or a read-only Storage list POST).
    """
    from core.monitoring.events import record, transfer
    norm_method = str(method or "").upper()
    can_retry = bool(idempotent) or norm_method in IDEMPOTENT_METHODS
    max_attempts = (max(0, int(retries)) + 1) if can_retry else 1
    requester = session.request if session is not None else requests.request
    base_backoff = max(0.0, float(backoff))

    last_exc: requests.RequestException | None = None
    for attempt in range(max_attempts):
        if attempt:
            record("http_retries")
        try:
            resp = requester(norm_method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            record("http_failures")
            last_exc = exc
            if attempt + 1 >= max_attempts:
                raise
            if base_backoff > 0:
                time.sleep(base_backoff * (2**attempt))
            continue

        if not kwargs.get("stream"):
            transfer(resp, storage="/storage/v1/" in url)
        if resp.status_code not in RETRYABLE_STATUS_CODES or attempt + 1 >= max_attempts:
            return resp
        if base_backoff > 0:
            time.sleep(base_backoff * (2**attempt))

    assert last_exc is not None  # pragma: no cover
    raise last_exc


def paginated_get(
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    page_size: int = 1000,
    timeout: int | float | tuple[float, float] = 20,
    session: requests.Session | None = None,
    retries: int = 3,
    backoff: float = 0.5,
) -> list[dict[str, Any]]:
    """Fetch all rows from a PostgREST endpoint using `Range` pagination."""
    step = max(1, int(page_size))
    offset = 0
    rows: list[dict[str, Any]] = []
    base_params = dict(params or {})

    while True:
        req_headers = dict(headers)
        req_headers["Range-Unit"] = "items"
        req_headers["Range"] = f"{offset}-{offset + step - 1}"
        resp = request_with_retry(
            "GET",
            url,
            session=session,
            retries=retries,
            backoff=backoff,
            timeout=timeout,
            headers=req_headers,
            params=base_params,
        )
        content_range = str(getattr(resp, "headers", {}).get("Content-Range", "") or "")
        if resp.status_code == 416:
            if offset > 0 or content_range.endswith("/0"):
                break
            raise RuntimeError("Supabase paginated GET failed: HTTP 416")
        if not resp.ok:
            raise RuntimeError(f"Supabase paginated GET failed: HTTP {resp.status_code}")
        batch = resp.json()
        if not isinstance(batch, list):
            raise RuntimeError("Supabase paginated GET returned non-list JSON")
        rows.extend(batch)
        if not batch or len(batch) < step:
            break
        if "/" in content_range:
            total_str = content_range.split("/", 1)[1].strip()
            if total_str.isdigit() and offset + len(batch) >= int(total_str):
                break
        offset += len(batch)

    return rows


@dataclass(frozen=True)
class SupabaseConfig:
    """Explicit Supabase connection & auth configuration for one isolated project."""

    url: str
    pub_key: str = ""
    secret_key: str = ""
    email: str = ""
    password: str = ""
    bucket: str = "studio-media"
    timeout: int = DEFAULT_TIMEOUT

    def __post_init__(self) -> None:
        object.__setattr__(self, "url", (self.url or "").strip().rstrip("/"))
        object.__setattr__(self, "pub_key", (self.pub_key or "").strip())
        object.__setattr__(self, "secret_key", (self.secret_key or "").strip())
        object.__setattr__(self, "email", (self.email or "").strip())
        object.__setattr__(self, "password", (self.password or "").strip())
        object.__setattr__(self, "bucket", (self.bucket or "studio-media").strip() or "studio-media")

    @property
    def configured(self) -> bool:
        return bool(self.url and (self.pub_key or self.secret_key))

    def as_dict(self) -> dict[str, str]:
        return {
            "url": self.url,
            "pub_key": self.pub_key,
            "secret_key": self.secret_key,
            "email": self.email,
            "password": self.password,
            "bucket": self.bucket,
        }


def _coerce_config(cfg: SupabaseConfig | dict[str, Any]) -> SupabaseConfig:
    if isinstance(cfg, SupabaseConfig):
        return cfg
    return SupabaseConfig(
        url=str(cfg.get("url") or ""),
        pub_key=str(cfg.get("pub_key") or ""),
        secret_key=str(cfg.get("secret_key") or ""),
        email=str(cfg.get("email") or ""),
        password=str(cfg.get("password") or ""),
        bucket=str(cfg.get("bucket") or "studio-media"),
        timeout=int(cfg.get("timeout") or DEFAULT_TIMEOUT),
    )


def fetch_password_jwt(cfg: SupabaseConfig | dict[str, Any]) -> str:
    """Exchange admin email + password for a cached Supabase Auth JWT."""
    c = _coerce_config(cfg)
    if not (c.url and c.pub_key and c.email and c.password):
        return ""
    cache_key = (c.url, c.email)
    now = time.time()
    with _TOKEN_CACHE_LOCK:
        entry = _TOKEN_CACHE.get(cache_key)
        if entry and entry.get("access_token") and float(entry.get("expires_at", 0.0)) > now + 30:
            return str(entry["access_token"])

    resp = requests.post(
        f"{c.url}/auth/v1/token",
        params={"grant_type": "password"},
        headers={"apikey": c.pub_key, "Content-Type": "application/json"},
        json={"email": c.email, "password": c.password},
        timeout=c.timeout,
    )
    if not resp.ok:
        return ""
    data = resp.json()
    tok = str(data.get("access_token") or "")
    exp_in = int(data.get("expires_in") or 3600)
    if tok:
        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE[cache_key] = {
                "access_token": tok,
                "expires_at": now + max(60, exp_in),
            }
    return tok


def auth_headers(
    cfg: SupabaseConfig | dict[str, Any],
    extra: dict[str, str] | None = None,
) -> tuple[dict[str, str] | None, str]:
    """Build valid Supabase REST/Storage headers or return `(None, mode_label)`."""
    c = _coerce_config(cfg)
    if not c.url:
        return None, "unconfigured"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if c.secret_key:
        headers["apikey"] = c.secret_key
        if c.secret_key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {c.secret_key}"
        mode = "secret_key"
    elif c.pub_key and c.email and c.password:
        jwt = fetch_password_jwt(c)
        if not jwt:
            return None, "password_auth_failed"
        headers["apikey"] = c.pub_key
        headers["Authorization"] = f"Bearer {jwt}"
        mode = "password_jwt"
    else:
        return None, "read_only_no_write_key"

    if extra:
        headers.update(extra)
    return headers, mode


def uniform_chunk(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure every object in a PostgREST bulk payload shares the same key set (avoids PGRST102)."""
    all_keys: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for k in row:
            if k not in seen:
                seen.add(k)
                all_keys.append(k)
    return [{k: row.get(k, None) for k in all_keys} for row in rows]


def upload_media_file(
    cfg: SupabaseConfig | dict[str, Any],
    local_path: Path | str,
    object_path: str,
    content_type: str,
    max_bytes: int = 49 * 1024 * 1024,
) -> str | None:
    """Upload a local media file to Supabase Storage and return its public URL."""
    c = _coerce_config(cfg)
    lpath = Path(local_path)
    if not lpath.is_file():
        return None
    if lpath.stat().st_size > max_bytes:
        return None
    headers, _ = auth_headers(c, {"x-upsert": "true", "Content-Type": content_type})
    if headers is None:
        return None
    clean_obj = object_path.lstrip("/")
    with open(lpath, "rb") as fh:
        resp = requests.post(
            f"{c.url}/storage/v1/object/{c.bucket}/{clean_obj}",
            headers=headers,
            data=fh,
            timeout=120,
        )
    if not resp.ok:
        return None
    return f"{c.url}/storage/v1/object/public/{c.bucket}/{clean_obj}"


def check_supabase_rest_health(
    cfg: SupabaseConfig | dict[str, Any],
    *,
    probe_table: str = "episodes",
    missing_detail: str = "Missing SUPABASE_URL or key in .env",
    readonly_detail: str | None = None,
) -> dict[str, Any]:
    """Inspect Supabase PostgREST reachability, write auth, and storage bucket health."""
    c = _coerce_config(cfg)
    info: dict[str, Any] = {
        "configured": c.configured,
        "url": c.url,
        "bucket": c.bucket,
        "reachable": False,
        "storage_reachable": False,
        "writable": False,
        "auth_mode": "unconfigured",
        "episode_count": None,
        "detail": "",
    }
    if not info["configured"]:
        info["detail"] = missing_detail
        return info

    pub_or_sec = c.pub_key or c.secret_key
    try:
        r_ping = requests.get(
            f"{c.url}/rest/v1/",
            headers={"apikey": pub_or_sec},
            timeout=10,
        )
        info["reachable"] = r_ping.status_code in (200, 401, 404)
    except Exception as exc:
        info["detail"] = f"REST unreachable: {exc}"
        return info

    headers, mode = auth_headers(c, {"Prefer": "count=exact"})
    info["auth_mode"] = mode
    if headers is None:
        info["detail"] = readonly_detail or f"Supabase reachable ({mode}), write credentials missing."
        return info

    try:
        r_ep = requests.get(
            f"{c.url}/rest/v1/{probe_table}",
            params={"select": "episode_id", "limit": "1"},
            headers=headers,
            timeout=c.timeout,
        )
        if r_ep.ok:
            info["writable"] = True
            cr = r_ep.headers.get("Content-Range", "")
            if "/" in cr:
                try:
                    info["episode_count"] = int(cr.split("/", 1)[1])
                except ValueError:
                    pass
            info["detail"] = f"Connected ({mode}), {probe_table}={info['episode_count']}"
            try:
                r_st = requests.get(
                    f"{c.url}/storage/v1/bucket/{c.bucket}",
                    headers=headers,
                    timeout=10,
                )
                info["storage_reachable"] = bool(r_st.ok)
            except Exception:
                info["storage_reachable"] = False
        else:
            info["detail"] = f"HTTP {r_ep.status_code}: {r_ep.text[:160]}"
    except Exception as exc:
        info["detail"] = f"Auth check failed: {exc}"
    return info
