"""Shared Cloudflare Workers AI FLUX image generation client.

Supports:
  - FLUX.2 Klein (`@cf/black-forest-labs/flux-2-klein-4b`, the only FLUX.2 model with verified
    neuron pricing in `core.shared.ai_quota`)
    via `multipart/form-data` with native 9:16 (`768x1344`) dimensions and optional
    `input_image_0` reference image for multi-scene character/style continuity.
  - Legacy FLUX.1 (`@cf/black-forest-labs/flux-1-schnell`) via JSON fallback when a
    non-quota failure occurs on FLUX.2.
  - Immediate bailout on daily 10,000-neuron quota exhaustion (`HTTP 429`).
  - Bounded retries: exponential backoff with jitter (honouring `Retry-After`) for transient 429/5xx/network
    errors, capped by `max_total_sec` so concurrent callers can never hang a pipeline run.
"""

from __future__ import annotations

import base64
import logging
import random
import time
from pathlib import Path
from typing import Any

import requests
from core.shared import ai_quota

logger = logging.getLogger("core.cloudflare_flux")

DEFAULT_FLUX2_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
FALLBACK_FLUX1_MODEL = "@cf/black-forest-labs/flux-1-schnell"
DEFAULT_MAX_TOTAL_SEC = 120.0


def is_flux2_model(model: str) -> bool:
    """Return True if `model` uses the Workers AI FLUX.2 multipart API."""
    return "flux-2-" in str(model or "").lower()


def is_flux1_schnell(model: str) -> bool:
    """Return True if `model` is the legacy JSON-only `flux-1-schnell` endpoint (ignores width/height)."""
    return str(model or "").strip().rstrip("/").lower().endswith("flux-1-schnell")


def resolve_flux_model(
    model: str = DEFAULT_FLUX2_MODEL,
    *,
    width: int = 768,
    height: int = 1344,
    landscape_model: str | None = DEFAULT_FLUX2_MODEL,
) -> str:
    """Select the effective Cloudflare FLUX model, upgrading `flux-1-schnell` on landscape requests."""
    chosen = str(model or DEFAULT_FLUX2_MODEL).strip() or DEFAULT_FLUX2_MODEL
    is_landscape = int(width) > int(height)
    if is_landscape and is_flux1_schnell(chosen) and landscape_model:
        upgraded = str(landscape_model).strip()
        if upgraded:
            return upgraded
    return chosen


def _backoff_sleep(attempt: int, resp: requests.Response | None, deadline: float | None, base: float = 1.5, cap: float = 20.0) -> bool:
    """Sleep with exponential backoff + jitter (or `Retry-After`). Returns False when the deadline leaves no room to retry."""
    delay = min(cap, base * (2 ** attempt))
    if resp is not None:
        ra = resp.headers.get("retry-after") if hasattr(resp, "headers") else None
        try:
            if ra:
                delay = min(cap, max(delay, float(ra)))
        except (TypeError, ValueError):
            pass
    delay *= 0.75 + 0.5 * random.random()
    if deadline is not None and time.monotonic() + delay >= deadline:
        return False
    time.sleep(delay)
    return True


def _is_quota_exhausted(resp: requests.Response) -> bool:
    if resp.status_code != 429:
        return False
    body = (resp.text or "").lower()
    markers = (
        "10,000 neurons",
        "daily free allocation",
        "daily limit",
        "quota",
        "exhausted",
        "exceeded",
        "neurons",
        "allocation",
    )
    return any(m in body for m in markers)


def _decode_image_response(resp: requests.Response) -> bytes | None:
    ct = (resp.headers.get("content-type") or "").lower()
    if "application/json" in ct:
        try:
            data = resp.json()
        except Exception:
            return None
        result = data.get("result") if isinstance(data, dict) else None
        img_b64 = (result or {}).get("image") if isinstance(result, dict) else ""
        if img_b64:
            try:
                raw = base64.b64decode(img_b64)
                return raw if len(raw) > 4096 else None
            except Exception:
                return None
        return None
    if len(resp.content) > 4096:
        return resp.content
    return None


def _run_flux2_multipart(
    *,
    account_id: str,
    api_token: str,
    model: str,
    prompt: str,
    width: int,
    height: int,
    ref_image_path: Path | None,
    timeout: int,
    max_retries: int,
    deadline: float | None = None,
) -> tuple[bytes | None, bool]:
    """Call Cloudflare FLUX.2 endpoint with multipart/form-data. Returns (bytes, quota_hit)."""
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {api_token}"}

    ref_bytes: bytes | None = None
    ref_name = "scene_ref.png"
    ref_mime = "image/png"
    if ref_image_path is not None and ref_image_path.is_file():
        try:
            raw_ref = ref_image_path.read_bytes()
            if len(raw_ref) > 1024:
                ref_bytes = raw_ref
                ref_name = ref_image_path.name
                if ref_image_path.suffix.lower() in (".jpg", ".jpeg"):
                    ref_mime = "image/jpeg"
        except Exception:
            ref_bytes = None

    use_ref_variants = [True, False] if ref_bytes is not None else [False]
    for include_ref in use_ref_variants:
        schema_rejected = False
        for attempt in range(max(1, max_retries)):
            multipart_fields: list[tuple[str, tuple[str | None, Any] | tuple[str, bytes, str]]] = [
                ("prompt", (None, str(prompt))),
                ("width", (None, str(int(width)))),
                ("height", (None, str(int(height)))),
            ]
            if include_ref and ref_bytes is not None:
                multipart_fields.append(("input_image_0", (ref_name, ref_bytes, ref_mime)))

            if deadline is not None and time.monotonic() >= deadline:
                return None, False
            ticket = ai_quota.image(account_id, model, width, height, ref_image_path if include_ref else None)
            if not ticket:
                return None, False
            try:
                resp = requests.post(
                    url,
                    headers=headers,
                    files=multipart_fields,
                    timeout=timeout,
                )
            except Exception:
                if not _backoff_sleep(attempt, None, deadline, base=0.8):
                    return None, False
                continue

            if _is_quota_exhausted(resp):
                return None, True
            if resp.status_code == 400:
                ai_quota.refund(ticket)
                schema_rejected = True
                break
            if resp.status_code in (429, 500, 502, 503, 504):
                if not _backoff_sleep(attempt, resp, deadline):
                    return None, False
                continue
            if not resp.ok:
                break

            decoded = _decode_image_response(resp)
            if decoded:
                return decoded, False
            break
        if not schema_rejected:
            break
    return None, False


def _run_flux_json(
    *,
    account_id: str,
    api_token: str,
    model: str,
    prompt: str,
    width: int,
    height: int,
    steps: int,
    seed: int | None,
    timeout: int,
    max_retries: int,
    deadline: float | None = None,
) -> tuple[bytes | None, bool]:
    """Call Cloudflare FLUX JSON endpoint (e.g., flux-1-schnell). Returns (bytes, quota_hit)."""
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"}

    is_schnell_v1 = is_flux1_schnell(model)
    clamped_steps = max(4, min(8, int(steps)))
    if is_schnell_v1:
        candidate_bodies: list[dict[str, Any]] = [
            {"prompt": prompt, "steps": clamped_steps},
            {"prompt": prompt},
        ]
    else:
        body_full: dict[str, Any] = {
            "prompt": prompt,
            "width": int(width),
            "height": int(height),
            "steps": clamped_steps,
        }
        if seed is not None:
            body_full["seed"] = int(seed)
        candidate_bodies = [
            body_full,
            {"prompt": prompt, "steps": clamped_steps},
            {"prompt": prompt},
        ]

    for body in candidate_bodies:
        schema_rejected = False
        for attempt in range(max(1, max_retries)):
            if deadline is not None and time.monotonic() >= deadline:
                return None, False
            ticket = ai_quota.image(account_id, model, width, height)
            if not ticket:
                return None, False
            try:
                resp = requests.post(
                    url,
                    headers=headers,
                    json=body,
                    timeout=timeout,
                )
            except Exception:
                if not _backoff_sleep(attempt, None, deadline, base=0.8):
                    return None, False
                continue

            if _is_quota_exhausted(resp):
                return None, True
            if resp.status_code == 400:
                ai_quota.refund(ticket)
                schema_rejected = True
                break
            if resp.status_code in (429, 500, 502, 503, 504):
                if not _backoff_sleep(attempt, resp, deadline):
                    return None, False
                continue
            if not resp.ok:
                break

            decoded = _decode_image_response(resp)
            if decoded:
                return decoded, False
            break
        if not schema_rejected:
            break
    return None, False


def call_cloudflare_flux_image(
    *,
    account_id: str,
    api_token: str,
    prompt: str,
    model: str = DEFAULT_FLUX2_MODEL,
    width: int = 768,
    height: int = 1344,
    steps: int = 4,
    seed: int | None = None,
    ref_image_path: Path | None = None,
    fallback_model: str = FALLBACK_FLUX1_MODEL,
    landscape_model: str | None = DEFAULT_FLUX2_MODEL,
    timeout: int = 75,
    max_retries: int = 3,
    max_total_sec: float | None = DEFAULT_MAX_TOTAL_SEC,
    on_quota_exhausted: Any = None,
    ledger: Any = None,
    free_tier_only: bool = True,
) -> bytes | None:
    """Generate raw image bytes using FLUX.2 multipart (`768x1344` / `1344x768` + optional ref) or JSON fallback.

    For landscape requests (`width > height`, e.g. `1344x768`), automatically upgrades `flux-1-schnell`
    to `landscape_model` (default FLUX.2 Klein 4B) and avoids silently falling back to 1024x1024 square
    `flux-1-schnell` JSON. `max_total_sec` bounds the whole call (all retries and any fallback; defaults to 120s).
    """
    effective_cap = DEFAULT_MAX_TOTAL_SEC if max_total_sec is None else float(max_total_sec)
    deadline = time.monotonic() + effective_cap if effective_cap > 0 else None
    acc = str(account_id or "").strip()
    tok = str(api_token or "").strip()
    clean_prompt = str(prompt or "").strip()
    if not acc or not tok or not clean_prompt:
        return None

    is_landscape = int(width) > int(height)
    requested_model = str(model or DEFAULT_FLUX2_MODEL).strip() or DEFAULT_FLUX2_MODEL
    chosen_model = resolve_flux_model(
        requested_model,
        width=width,
        height=height,
        landscape_model=landscape_model,
    )
    if chosen_model != requested_model:
        logger.info(
            "Upgrading landscape FLUX request (%dx%d) from '%s' to '%s'",
            int(width),
            int(height),
            requested_model,
            chosen_model,
        )
    if free_tier_only and not chosen_model.startswith("@cf/"):
        logger.warning("FREE_TIER_ONLY=true: blocking non-free-tier Cloudflare model '%s'", chosen_model)
        return None

    reserved = False
    if ledger is not None:
        try:
            reserved = bool(ledger.reserve_image(1, label="flux"))
        except Exception:
            reserved = True
        if not reserved:
            logger.warning("Cloudflare neuron ledger exhausted; skipping FLUX call.")
            return None

    def _notify_quota() -> None:
        if ledger is not None:
            try:
                ledger.mark_exhausted()
            except Exception:
                pass
        if callable(on_quota_exhausted):
            try:
                on_quota_exhausted()
            except Exception:
                pass

    def _refund_if_needed() -> None:
        if reserved and ledger is not None:
            try:
                ledger.refund_image(1, label="flux")
            except Exception:
                pass

    try:
        if is_flux2_model(chosen_model):
            raw, quota_hit = _run_flux2_multipart(
                account_id=acc,
                api_token=tok,
                model=chosen_model,
                prompt=clean_prompt,
                width=width,
                height=height,
                ref_image_path=ref_image_path,
                timeout=timeout,
                max_retries=max_retries,
                deadline=deadline,
            )
            if raw:
                return raw
            if quota_hit:
                _notify_quota()
                return None
            fb = str(fallback_model or "").strip()
            if is_landscape and is_flux1_schnell(fb):
                logger.info(
                    "Skipping '%s' square JSON fallback for landscape request (%dx%d)",
                    fb,
                    int(width),
                    int(height),
                )
                fb = ""
            if free_tier_only and fb and not fb.startswith("@cf/"):
                fb = ""
            if fb and fb != chosen_model and not is_flux2_model(fb):
                raw_fb, fb_quota = _run_flux_json(
                    account_id=acc,
                    api_token=tok,
                    model=fb,
                    prompt=clean_prompt,
                    width=width,
                    height=height,
                    steps=steps,
                    seed=seed,
                    timeout=timeout,
                    max_retries=max_retries,
                    deadline=deadline,
                )
                if fb_quota:
                    _notify_quota()
                    return None
                if raw_fb:
                    return raw_fb
            _refund_if_needed()
            return None

        raw_json, json_quota = _run_flux_json(
            account_id=acc,
            api_token=tok,
            model=chosen_model,
            prompt=clean_prompt,
            width=width,
            height=height,
            steps=steps,
            seed=seed,
            timeout=timeout,
            max_retries=max_retries,
            deadline=deadline,
        )
        if json_quota:
            _notify_quota()
            return None
        if raw_json:
            return raw_json
        _refund_if_needed()
        return None
    except ValueError:
        _refund_if_needed()
        raise
