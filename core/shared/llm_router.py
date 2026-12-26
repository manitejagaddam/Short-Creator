"""Stateless LLM text/JSON router with Groq -> Gemini REST cascade.

Strictly credential-isolated: callers inject an explicit `LLMConfig` containing
resolved API keys and model names. Never reads `.env` or `os.environ`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.shared import ai_quota

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
logger = logging.getLogger("core.llm_router")

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_CASCADE: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
)

_PAID_MODEL_RE = re.compile(
    r"(?:^|/)(?:gpt-[45]|o[134](?:-|$)|claude-|imagen|veo|sora|dall-e|tts-)|"
    r"(?:-pro(?:-|$)|-image(?:-|$)|-ultra(?:-|$))",
    re.I,
)


def is_free_tier_model(model: str) -> bool:
    """Return True if `model` is permitted under `FREE_TIER_ONLY=true`."""
    cleaned = str(model or "").strip()
    if not cleaned:
        return False
    return not bool(_PAID_MODEL_RE.search(cleaned))


@dataclass(frozen=True)
class LLMConfig:
    """Explicit LLM provider credentials, models, and rate-limit tuning."""

    groq_api_key: str = ""
    groq_model: str = DEFAULT_GROQ_MODEL
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_cascade: tuple[str, ...] = DEFAULT_GEMINI_CASCADE
    groq_min_interval_sec: float = 1.8
    groq_timeout: int = 60
    gemini_timeout: int = 50
    max_tokens: int = 4096
    temperature: float = 0.7
    reasoning_effort: str = "low"
    free_tier_only: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "groq_api_key", (self.groq_api_key or "").strip())
        object.__setattr__(
            self,
            "groq_model",
            (self.groq_model or DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL,
        )
        object.__setattr__(self, "gemini_api_key", (self.gemini_api_key or "").strip())
        object.__setattr__(
            self,
            "gemini_model",
            (self.gemini_model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
        )
        cascade = tuple(str(m).strip() for m in self.gemini_cascade if str(m).strip())
        object.__setattr__(self, "gemini_cascade", cascade or DEFAULT_GEMINI_CASCADE)

    @classmethod
    def from_mapping(cls, env: Mapping[str, Any], prefix: str = "") -> LLMConfig:
        """Build `LLMConfig` from an isolated config dict without touching `os.environ`."""

        def _pick(*names: str, default: str = "") -> str:
            for name in names:
                if prefix:
                    prefixed = f"{prefix}{name}"
                    raw_pref = str(env.get(prefixed) or "").strip()
                    if raw_pref:
                        return raw_pref
                    continue
                raw = str(env.get(name) or "").strip()
                if raw:
                    return raw
            return default

        raw_free = _pick("FREE_TIER_ONLY", default="true").lower()
        return cls(
            groq_api_key=_pick("GROQ_API_KEY"),
            groq_model=_pick("GROQ_TEXT_MODEL", "GROQ_MODEL", default=DEFAULT_GROQ_MODEL),
            gemini_api_key=_pick("GEMINI_API_KEY"),
            gemini_model=_pick("GEMINI_TEXT_MODEL", default=DEFAULT_GEMINI_MODEL),
            free_tier_only=raw_free not in {"0", "false", "no", "off"},
        )


_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_MAX_JSON_START_CANDIDATES = 60

JSON_FAILURE_REASONS: frozenset[str] = frozenset({
    "quota_deferred",
    "circuit_open",
    "truncated",
    "parse_failed",
    "type_mismatch",
    "empty",
})
_HTTP_FAIL_REASON_RE = re.compile(r"^http_[1-5][0-9]{2}$")
_SAFE_WARN_PROVIDER_RE = re.compile(r"^[a-z0-9_.:/-]{1,40}$")
_SAFE_WARN_EXPECTED_RE = re.compile(r"^[A-Za-z|]{1,32}$")
GEMINI_MAX_OUTPUT_TOKENS_CEILING = 8192
GEMINI_TOKEN_ESTIMATE_CUSHION = 24
GEMINI_MIN_COMPLETION_TOKENS = 512


def is_valid_json_failure_reason(reason: str | None) -> bool:
    """Return True if `reason` matches the allowlisted JSON failure reason enum."""
    return isinstance(reason, str) and (
        reason in JSON_FAILURE_REASONS or bool(_HTTP_FAIL_REASON_RE.fullmatch(reason))
    )


def _http_failure_reason(status_code: Any) -> str:
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return "empty"
    if 100 <= code <= 599:
        return f"http_{code}"
    return "empty"


def _refund_quota_ticket(resp: Any) -> None:
    ticket = getattr(resp, "quota_ticket", None)
    if isinstance(ticket, str) and ticket:
        ai_quota.refund(ticket)


def _emit_json_fail_warning(
    provider: str,
    reason: str,
    expected: str,
    chars: int = 0,
) -> None:
    safe_prov = str(provider or "none").lower()
    if not _SAFE_WARN_PROVIDER_RE.fullmatch(safe_prov):
        safe_prov = "none"
    safe_reason = reason if is_valid_json_failure_reason(reason) else "empty"
    safe_exp = expected if _SAFE_WARN_EXPECTED_RE.fullmatch(str(expected or "")) else "any"
    print(
        f"::warning::llm_json_fail provider={safe_prov} reason={safe_reason} "
        f"expected={safe_exp} chars={max(0, int(chars))}"
    )


def extract_json_payload(
    raw_text: str | None,
    *,
    expect_type: type | tuple[type, ...] | None = None,
) -> Any | None:
    """Extract the outermost JSON array/object that parses from raw LLM text.

    Strategy: (1) whole text, (2) fenced ```json blocks, (3) `raw_decode` from each sibling
    `{`/`[` in order of appearance. When `expect_type` is supplied, prefer candidates matching
    that type instead of stopping at an unrelated earlier snippet (without diving inside an
    already-parsed outermost structure of the wrong type). If nothing matches `expect_type`,
    return the first parsed fallback so callers can distinguish `type_mismatch` vs `parse_failed`.
    """
    if not raw_text:
        return None
    text = str(raw_text).strip()
    if not text:
        return None

    def _matches(val: Any) -> bool:
        return expect_type is None or isinstance(val, expect_type)

    fallback_obj: Any | None = None
    try:
        whole = json.loads(text)
    except Exception:
        whole = None
    else:
        return whole

    candidates = [text]
    candidates.extend(m.group(1).strip() for m in _FENCE_RE.finditer(text))
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.M).strip()
    if stripped and stripped != text:
        candidates.append(stripped)
    decoder = json.JSONDecoder()
    for cand in candidates:
        if cand is not text:
            try:
                parsed_cand = json.loads(cand)
            except Exception:
                pass
            else:
                if _matches(parsed_cand):
                    return parsed_cand
                if fallback_obj is None and isinstance(parsed_cand, (dict, list)):
                    fallback_obj = parsed_cand
                continue
        tried = 0
        covered_end = 0
        for m in re.finditer(r"[\[{]", cand):
            if m.start() < covered_end:
                continue
            tried += 1
            if tried > _MAX_JSON_START_CANDIDATES:
                break
            try:
                obj, end = decoder.raw_decode(cand, m.start())
            except Exception:
                continue
            if not isinstance(obj, (dict, list)):
                continue
            if _matches(obj):
                return obj
            if fallback_obj is None:
                fallback_obj = obj
            covered_end = end
    return fallback_obj


_DAILY_LIMIT_RE = re.compile(r"per day|\(TPD\)|\(RPD\)|tokens per day|requests per day", re.I)
_GEMINI_TRANSIENT_429_RE = re.compile(
    r"per[\s_]?minute|\(rpm\)|\(tpm\)|requests per minute|tokens per minute",
    re.I,
)
_GEMINI_DAILY_QUOTA_RE = re.compile(
    r"per[\s_]?day|daily|\(rpd\)|\(tpd\)|requests per day|tokens per day|billing",
    re.I,
)
_RETRY_IN_RE = re.compile(r"try again in\s*(?:(\d+)h)?\s*(?:(\d+)m(?!s))?\s*(?:([\d.]+)s)?", re.I)
GROQ_CONSECUTIVE_FAILURE_LIMIT = 4
GROQ_FAILURE_COOLDOWN_SEC = 900.0
GROQ_MAX_INLINE_WAIT_SEC = 15.0
GEMINI_CONSECUTIVE_FAILURE_LIMIT = 4
GEMINI_FAILURE_COOLDOWN_SEC = 600.0
# gpt-oss "thinks" before answering and reasoning tokens count against max_tokens, so tiny budgets
# (e.g. 80) return finish_reason=length with EMPTY content. Add headroom + retry once with more.
REASONING_HEADROOM_TOKENS = 600
MAX_TOKENS_CEILING = 12000


def _expected_type_names(expect_type: type | tuple[type, ...] | None) -> str:
    if expect_type is None:
        return "any"
    if isinstance(expect_type, tuple):
        return "|".join(t.__name__ for t in expect_type)
    return expect_type.__name__


class _CircuitBreaker:
    """Per-process provider circuit breaker (shared by all `LLMClient`s using the same API key)."""

    def __init__(self, provider: str = "Groq") -> None:
        self.provider = provider
        self._lock = threading.Lock()
        self.open_until = 0.0  # time.monotonic(); float("inf") = rest of process
        self.reason = ""
        self.consecutive_failures = 0

    def is_open(self) -> bool:
        with self._lock:
            return time.monotonic() < self.open_until

    def trip(self, seconds: float | None, reason: str) -> None:
        with self._lock:
            self.open_until = float("inf") if seconds is None else time.monotonic() + max(0.0, seconds)
            self.reason = reason
        logger.warning(
            "%s circuit breaker OPEN (%s); skipping %s %s.",
            self.provider,
            reason,
            self.provider,
            "for the rest of this process" if seconds is None else f"for {int(seconds)}s",
        )

    def record_success(self) -> None:
        with self._lock:
            self.consecutive_failures = 0

    def record_failure(
        self,
        *,
        limit: int = GROQ_CONSECUTIVE_FAILURE_LIMIT,
        cooldown_sec: float = GROQ_FAILURE_COOLDOWN_SEC,
    ) -> None:
        with self._lock:
            self.consecutive_failures += 1
            tripped = self.consecutive_failures >= limit
        if tripped:
            self.trip(cooldown_sec, f"{limit} consecutive {self.provider} failures")
            with self._lock:
                self.consecutive_failures = 0


_BREAKERS: dict[str, _CircuitBreaker] = {}
_GEMINI_BREAKERS: dict[str, _CircuitBreaker] = {}
_GROQ_RATE_LIMITERS: dict[str, tuple[threading.Lock, dict[str, float]]] = {}
_BREAKERS_LOCK = threading.Lock()


def _key_fp(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def _breaker_for(api_key: str) -> _CircuitBreaker:
    fp = _key_fp(api_key)
    with _BREAKERS_LOCK:
        br = _BREAKERS.get(fp)
        if br is None:
            br = _BREAKERS[fp] = _CircuitBreaker("Groq")
        return br


def _gemini_breaker_for(api_key: str) -> _CircuitBreaker:
    fp = _key_fp(api_key)
    with _BREAKERS_LOCK:
        br = _GEMINI_BREAKERS.get(fp)
        if br is None:
            br = _GEMINI_BREAKERS[fp] = _CircuitBreaker("Gemini")
        return br


def _groq_rate_limiter_for(api_key: str) -> tuple[threading.Lock, dict[str, float]]:
    fp = _key_fp(api_key)
    with _BREAKERS_LOCK:
        entry = _GROQ_RATE_LIMITERS.get(fp)
        if entry is None:
            entry = (threading.Lock(), {"last_ts": 0.0})
            _GROQ_RATE_LIMITERS[fp] = entry
        return entry


def reset_circuit_breakers() -> None:
    """Clear all breaker and rate-limiter state (tests / long-lived processes)."""
    with _BREAKERS_LOCK:
        _BREAKERS.clear()
        _GEMINI_BREAKERS.clear()
        _GROQ_RATE_LIMITERS.clear()


def _parse_retry_seconds(text: str) -> float | None:
    m = _RETRY_IN_RE.search(text or "")
    if not m or not any(m.groups()):
        return None
    hours, minutes, seconds = m.groups()
    return float(hours or 0) * 3600 + float(minutes or 0) * 60 + float(seconds or 0)


class LLMClient:
    """Thread-safe Groq -> Gemini text/JSON client using injected `LLMConfig`."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self._tls = threading.local()

    @property
    def groq_available(self) -> bool:
        """False when no key is configured or the per-process circuit breaker is open."""
        key = self.config.groq_api_key
        return bool(key) and not _breaker_for(key).is_open()

    @property
    def gemini_available(self) -> bool:
        """False when no key is configured or the Gemini circuit breaker is open."""
        key = self.config.gemini_api_key
        return bool(key) and not _gemini_breaker_for(key).is_open()

    def last_groq_truncated(self) -> bool:
        """True if the most recent `call_groq` on this thread ended with finish_reason=length."""
        return bool(getattr(self._tls, "truncated", False))

    def last_json_error(self) -> str:
        """Return the allowlisted failure reason from the most recent `generate_json` call on this thread."""
        return str(getattr(self._tls, "last_json_error", "") or "")

    def gemini_model_cascade(self) -> list[str]:
        """Return deduplicated ordered Gemini fallback model list."""
        seen: list[str] = []
        for model in (self.config.gemini_model, *self.config.gemini_cascade):
            cleaned = (model or "").strip()
            if not cleaned or cleaned in seen:
                continue
            if self.config.free_tier_only and not is_free_tier_model(cleaned):
                logger.warning("FREE_TIER_ONLY=true: blocking paid Gemini model '%s'", cleaned)
                continue
            seen.append(cleaned)
        return seen

    def call_groq(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        min_interval_sec: float | None = None,
        json_mode: bool = False,
    ) -> str | None:
        """Call Groq OpenAI-compatible chat endpoint with rate-limiter lock, backoff and circuit breaker.

        Returns the message content, or None on failure/breaker-open. If the model hit its token
        limit (reasoning models spending the budget on thinking), the request is retried once with
        a doubled budget; `last_groq_truncated()` reports a still-truncated answer. When
        `json_mode=True`, sends `response_format={"type": "json_object"}` with a single fallback
        (and quota ticket refund) on HTTP 400.
        """
        self._tls.truncated = False
        self._tls.last_groq_error = ""
        api_key = self.config.groq_api_key
        if not api_key:
            self._tls.last_groq_error = "quota_deferred"
            return None
        breaker = _breaker_for(api_key)
        if breaker.is_open():
            self._tls.last_groq_error = "circuit_open"
            return None

        model = self.config.groq_model
        if self.config.free_tier_only and not is_free_tier_model(model):
            logger.warning("FREE_TIER_ONLY=true: blocking paid Groq model '%s'", model)
            self._tls.last_groq_error = "quota_deferred"
            return None
        rate_lock, rate_state = _groq_rate_limiter_for(api_key)
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        requested = self.config.max_tokens if max_tokens is None else int(max_tokens)
        is_reasoning = "gpt-oss" in model.lower()
        budget = requested + (REASONING_HEADROOM_TOKENS if is_reasoning else 0)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": min(budget, MAX_TOKENS_CEILING),
            "temperature": self.config.temperature if temperature is None else temperature,
        }
        if is_reasoning:
            payload["reasoning_effort"] = (
                self.config.reasoning_effort if reasoning_effort is None else reasoning_effort
            )
        use_json_mode = bool(json_mode)
        json_mode_fallback_used = False
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        interval = (
            self.config.groq_min_interval_sec
            if min_interval_sec is None
            else max(0.0, float(min_interval_sec))
        )
        req_timeout = self.config.groq_timeout if timeout is None else timeout

        grew = False
        attempt = 0
        while attempt < 3:
            with rate_lock:
                wait = interval - (time.monotonic() - rate_state["last_ts"])
                if wait > 0:
                    time.sleep(wait)
                rate_state["last_ts"] = time.monotonic()

            try:
                resp = ai_quota.post(
                    GROQ_API_URL,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=dict(payload),
                    timeout=req_timeout,
                )
                if getattr(resp, "quota_deferred", False) is True:
                    if not self._tls.truncated:
                        self._tls.last_groq_error = "quota_deferred"
                    return None
                if resp.ok:
                    choices = resp.json().get("choices") or []
                    if choices:
                        msg = choices[0].get("message", {})
                        content = str(msg.get("content") or "").strip()
                        finish = str(choices[0].get("finish_reason") or "")
                        if finish == "length":
                            self._tls.truncated = True
                            self._tls.last_groq_error = "truncated"
                            max_tokens_clamped = getattr(resp, "quota_max_tokens_clamped", False) is True
                            if max_tokens_clamped:
                                logger.info(
                                    "Groq finish_reason=length after quota max_tokens clamp "
                                    "(effective=%s, content %s); skipping retry",
                                    getattr(resp, "quota_effective_max_tokens", None),
                                    "empty" if not content else "partial",
                                )
                            elif not grew and payload["max_tokens"] < MAX_TOKENS_CEILING:
                                grew = True
                                payload["max_tokens"] = min(MAX_TOKENS_CEILING, int(payload["max_tokens"]) * 2)
                                logger.info("Groq finish_reason=length (content %s); retrying with max_tokens=%s",
                                            "empty" if not content else "partial", payload["max_tokens"])
                                continue
                        if content:
                            breaker.record_success()
                            if finish != "length":
                                self._tls.truncated = False
                                self._tls.last_groq_error = ""
                            return content
                    if not self._tls.last_groq_error:
                        self._tls.last_groq_error = "empty"
                    breaker.record_failure()  # ok-but-empty answer
                    break
                if resp.status_code == 400:
                    _refund_quota_ticket(resp)
                    self._tls.last_groq_error = "http_400"
                    if use_json_mode and not json_mode_fallback_used:
                        use_json_mode = False
                        json_mode_fallback_used = True
                        payload.pop("response_format", None)
                        logger.warning(
                            "Groq HTTP 400 with response_format=json_object; retrying once without response_format"
                        )
                        continue
                    logger.warning("Groq HTTP %s: %s", resp.status_code, (resp.text or "")[:200])
                    breaker.record_failure()
                    break
                if resp.status_code == 429:
                    self._tls.last_groq_error = "http_429"
                    body = (resp.text or "")[:600]
                    if _DAILY_LIMIT_RE.search(body):
                        breaker.trip(None, "Groq daily token/request quota exhausted (HTTP 429)")
                        return None
                    retry_after = _parse_retry_seconds(body)
                    if retry_after is None:
                        try:
                            retry_after = float(resp.headers.get("retry-after", "3.0") or "3.0")
                        except ValueError:
                            retry_after = 3.0
                    if retry_after > 120:
                        breaker.trip(retry_after, f"Groq rate limit asks to wait {int(retry_after)}s")
                        return None
                    if retry_after > GROQ_MAX_INLINE_WAIT_SEC + 5:
                        # Not worth stalling the pipeline; let the caller fall back to Gemini.
                        breaker.record_failure()
                        return None
                    time.sleep(min(GROQ_MAX_INLINE_WAIT_SEC, max(2.0, retry_after)))
                    attempt += 1
                    continue
                if resp.status_code in {500, 502, 503, 504} and attempt < 2:
                    self._tls.last_groq_error = _http_failure_reason(resp.status_code)
                    time.sleep(2.0)
                    attempt += 1
                    continue
                self._tls.last_groq_error = _http_failure_reason(resp.status_code)
                logger.warning("Groq HTTP %s: %s", resp.status_code, (resp.text or "")[:200])
                breaker.record_failure()
                break
            except Exception as exc:
                if attempt < 2:
                    time.sleep(1.5)
                    attempt += 1
                    continue
                logger.warning("Groq request error: %s", exc)
                if not self._tls.last_groq_error:
                    self._tls.last_groq_error = "empty"
                breaker.record_failure()
                break
        else:
            breaker.record_failure()
        return None

    def _call_gemini_with_model(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> tuple[str | None, str]:
        self._tls.last_gemini_error = ""
        api_key = self.config.gemini_api_key
        if not api_key:
            self._tls.last_gemini_error = "quota_deferred"
            return None, ""
        breaker = _gemini_breaker_for(api_key)
        if breaker.is_open():
            self._tls.last_gemini_error = "circuit_open"
            return None, ""
        cascade = self.gemini_model_cascade()
        if not cascade:
            self._tls.last_gemini_error = "quota_deferred"
            return None, ""
        req_timeout = self.config.gemini_timeout if timeout is None else timeout
        requested = (
            int(max_tokens) if (max_tokens is not None and int(max_tokens) > 0) else 4096
        )

        last_err = "empty"
        for model in cascade:
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            # Scope JSON mode per model so an HTTP 400 on model 1 never strips JSON mode from model 2+.
            use_json_mode = bool(json_mode)
            json_mode_fallback_used = False
            gem_tpm = ai_quota.limits("gemini", model).tpm
            if gem_tpm <= 0:
                last_err = "quota_deferred"
                continue
            for attempt in range(2):
                try:
                    body: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
                    if system_prompt:
                        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
                    if use_json_mode:
                        body["generationConfig"] = {"responseMimeType": "application/json"}
                    input_size = ai_quota.tokens(body) + GEMINI_TOKEN_ESTIMATE_CUSHION
                    headroom = gem_tpm - input_size
                    if headroom < min(GEMINI_MIN_COMPLETION_TOKENS, requested):
                        logger.warning(
                            "Gemini %s skipped: input_size=%d leaves headroom=%d under tpm=%d",
                            model,
                            input_size,
                            headroom,
                            gem_tpm,
                        )
                        last_err = "quota_deferred"
                        break
                    # Bound maxOutputTokens dynamically inside TPM headroom (skipping unverified thinkingConfig).
                    effective_max = min(requested, GEMINI_MAX_OUTPUT_TOKENS_CEILING, headroom)
                    body.setdefault("generationConfig", {})["maxOutputTokens"] = effective_max
                    resp = ai_quota.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": api_key,
                        },
                        json=body,
                        timeout=req_timeout,
                    )
                    if getattr(resp, "quota_deferred", False) is True:
                        last_err = "quota_deferred"
                        break
                    if resp.ok:
                        cands = resp.json().get("candidates") or []
                        if cands:
                            finish_reason = str(cands[0].get("finishReason") or "")
                            parts = cands[0].get("content", {}).get("parts") or []
                            text = "".join(str(pt.get("text") or "") for pt in parts if isinstance(pt, dict)).strip()
                            if finish_reason == "MAX_TOKENS":
                                logger.warning(
                                    "Gemini %s finishReason=MAX_TOKENS (max_output_tokens=%s); cascading",
                                    model,
                                    effective_max,
                                )
                                last_err = "truncated"
                                break
                            if text:
                                breaker.record_success()
                                self._tls.last_gemini_error = ""
                                return text, model
                        last_err = "empty"
                        breaker.record_failure(
                            limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                            cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                        )
                        break
                    if resp.status_code in {401, 403}:
                        self._tls.last_gemini_error = _http_failure_reason(resp.status_code)
                        breaker.trip(None, f"Gemini HTTP {resp.status_code} auth/permission error")
                        return None, ""
                    if resp.status_code == 400:
                        _refund_quota_ticket(resp)
                        last_err = "http_400"
                        if use_json_mode and not json_mode_fallback_used:
                            # Some models/versions reject responseMimeType; fall back for this model only.
                            use_json_mode = False
                            json_mode_fallback_used = True
                            logger.warning(
                                "Gemini %s HTTP 400 with responseMimeType; retrying once in plain text mode",
                                model,
                            )
                            continue
                        breaker.record_failure(
                            limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                            cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                        )
                        break
                    if resp.status_code == 429:
                        last_err = "http_429"
                        err_body = (resp.text or "")[:400]
                        is_transient_rpm = bool(_GEMINI_TRANSIENT_429_RE.search(err_body))
                        if not is_transient_rpm and _GEMINI_DAILY_QUOTA_RE.search(err_body):
                            self._tls.last_gemini_error = "http_429"
                            breaker.trip(GEMINI_FAILURE_COOLDOWN_SEC, "Gemini daily/billing quota exhausted (HTTP 429)")
                            return None, ""
                        if attempt == 0:
                            time.sleep(1.5)
                            continue
                        breaker.record_failure(
                            limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                            cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                        )
                        break
                    if resp.status_code == 503 and attempt == 0:
                        last_err = "http_503"
                        time.sleep(1.5)
                        continue
                    last_err = _http_failure_reason(resp.status_code)
                    breaker.record_failure(
                        limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                        cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                    )
                    break
                except Exception as exc:
                    logger.warning("Gemini %s request error: %s", model, exc)
                    last_err = "empty"
                    breaker.record_failure(
                        limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                        cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                    )
                    break
        self._tls.last_gemini_error = last_err or "empty"
        return None, ""

    def call_gemini(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
    ) -> str | None:
        """Fallback text generation via Google Gemini REST model cascade."""
        text, _ = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
        )
        return text

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> tuple[str | None, str]:
        """Generate text via Groq primary with Gemini cascade fallback (also when Groq output is truncated)."""
        txt = self.call_groq(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        truncated = bool(txt) and self.last_groq_truncated()
        if txt and not truncated:
            return txt, f"groq:{self.config.groq_model}"

        gem_txt, gem_model = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
        )
        if gem_txt:
            return gem_txt, f"gemini:{gem_model or self.config.gemini_model}"
        if txt:  # truncated Groq text beats nothing
            return txt, f"groq:{self.config.groq_model}"
        return None, "none"

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        expect_type: type | tuple[type, ...] | None = None,
    ) -> tuple[Any | None, str]:
        """Generate and parse JSON via Groq primary (JSON mode), falling back to Gemini (JSON mode)
        when the Groq answer is empty, truncated (finish_reason=length), unparseable, or of the
        wrong type. Check `last_json_error()` for the structured failure reason code on `(None, 'none')`."""
        self._tls.last_json_error = ""
        raw_groq = self.call_groq(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            json_mode=True,
        )
        expected_names = _expected_type_names(expect_type)
        truncated = bool(raw_groq) and self.last_groq_truncated()
        parsed = None if truncated else extract_json_payload(raw_groq, expect_type=expect_type)
        if parsed is not None and (expect_type is None or isinstance(parsed, expect_type)):
            self._tls.last_json_error = ""
            return parsed, f"groq:{self.config.groq_model}"
        if truncated:
            groq_reason = "truncated"
            logger.warning(
                "Groq JSON response truncated (chars=%d, expected=%s)",
                len(raw_groq),
                expected_names,
            )
        elif raw_groq:
            if parsed is None:
                groq_reason = "parse_failed"
                logger.warning(
                    "Groq JSON parse failed (chars=%d, expected=%s)",
                    len(raw_groq),
                    expected_names,
                )
            else:
                groq_reason = "type_mismatch"
                logger.warning(
                    "Groq JSON type mismatch (got=%s, expected=%s, chars=%d)",
                    type(parsed).__name__,
                    expected_names,
                    len(raw_groq),
                )
        else:
            groq_reason = str(getattr(self._tls, "last_groq_error", "") or "empty")
            if not is_valid_json_failure_reason(groq_reason):
                groq_reason = "empty"

        raw_gem, gem_model = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            json_mode=True,
            max_tokens=max_tokens,
        )
        parsed_gem = extract_json_payload(raw_gem, expect_type=expect_type)
        if parsed_gem is not None and (expect_type is None or isinstance(parsed_gem, expect_type)):
            self._tls.last_json_error = ""
            return parsed_gem, f"gemini:{gem_model or self.config.gemini_model}"
        if raw_gem:
            active_gem = gem_model or self.config.gemini_model
            if parsed_gem is None:
                gem_reason = "parse_failed"
                logger.warning(
                    "Gemini %s JSON parse failed (chars=%d, expected=%s)",
                    active_gem,
                    len(raw_gem),
                    expected_names,
                )
            else:
                gem_reason = "type_mismatch"
                logger.warning(
                    "Gemini %s JSON type mismatch (got=%s, expected=%s, chars=%d)",
                    active_gem,
                    type(parsed_gem).__name__,
                    expected_names,
                    len(raw_gem),
                )
        else:
            gem_reason = str(getattr(self._tls, "last_gemini_error", "") or "empty")
            if not is_valid_json_failure_reason(gem_reason):
                gem_reason = "empty"
        if gem_reason in {"quota_deferred", "circuit_open", "empty"} and groq_reason not in {
            "quota_deferred",
            "circuit_open",
            "empty",
        }:
            final_provider, final_reason, final_chars = "groq", groq_reason, len(raw_groq or "")
        else:
            final_provider, final_reason, final_chars = "gemini", gem_reason, len(raw_gem or "")
        _emit_json_fail_warning(final_provider, final_reason, expected_names, final_chars)
        self._tls.last_json_error = final_reason
        return None, "none"


__all__ = [
    "DEFAULT_GEMINI_CASCADE",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_GROQ_MODEL",
    "GEMINI_API_BASE",
    "GEMINI_MAX_OUTPUT_TOKENS_CEILING",
    "GROQ_API_URL",
    "JSON_FAILURE_REASONS",
    "LLMClient",
    "LLMConfig",
    "extract_json_payload",
    "is_free_tier_model",
    "is_valid_json_failure_reason",
    "reset_circuit_breakers",
]
