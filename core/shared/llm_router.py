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


def extract_json_payload(raw_text: str | None) -> Any | None:
    """Extract the outermost JSON array/object that parses from raw LLM text.

    Strategy: (1) whole text, (2) fenced ```json blocks, (3) `raw_decode` from each `{`/`[` in
    order of appearance -- the earliest start that parses is the outermost structure, so an object
    containing arrays is never mistaken for its inner array (the old regex tried `[...]` first).
    """
    if not raw_text:
        return None
    text = str(raw_text).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    candidates = [text]
    candidates.extend(m.group(1).strip() for m in _FENCE_RE.finditer(text))
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.M).strip()
    if stripped and stripped != text:
        candidates.append(stripped)
    decoder = json.JSONDecoder()
    for cand in candidates:
        if cand is not text:
            try:
                return json.loads(cand)
            except Exception:
                pass
        tried = 0
        for m in re.finditer(r"[\[{]", cand):
            tried += 1
            if tried > _MAX_JSON_START_CANDIDATES:
                break
            try:
                obj, _end = decoder.raw_decode(cand, m.start())
            except Exception:
                continue
            if isinstance(obj, (dict, list)):
                return obj
    return None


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
    ) -> str | None:
        """Call Groq OpenAI-compatible chat endpoint with rate-limiter lock, backoff and circuit breaker.

        Returns the message content, or None on failure/breaker-open. If the model hit its token
        limit (reasoning models spending the budget on thinking), the request is retried once with
        a doubled budget; `last_groq_truncated()` reports a still-truncated answer.
        """
        self._tls.truncated = False
        api_key = self.config.groq_api_key
        if not api_key:
            return None
        breaker = _breaker_for(api_key)
        if breaker.is_open():
            return None

        model = self.config.groq_model
        if self.config.free_tier_only and not is_free_tier_model(model):
            logger.warning("FREE_TIER_ONLY=true: blocking paid Groq model '%s'", model)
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
                    json=payload,
                    timeout=req_timeout,
                )
                if getattr(resp, "quota_deferred", False) is True:
                    return None
                if resp.ok:
                    choices = resp.json().get("choices") or []
                    if choices:
                        msg = choices[0].get("message", {})
                        content = str(msg.get("content") or "").strip()
                        finish = str(choices[0].get("finish_reason") or "")
                        if finish == "length":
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
                            self._tls.truncated = True
                        if content:
                            breaker.record_success()
                            return content
                    breaker.record_failure()  # ok-but-empty answer
                    break
                if resp.status_code == 429:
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
                    time.sleep(2.0)
                    attempt += 1
                    continue
                logger.warning("Groq HTTP %s: %s", resp.status_code, (resp.text or "")[:200])
                breaker.record_failure()
                break
            except Exception as exc:
                if attempt < 2:
                    time.sleep(1.5)
                    attempt += 1
                    continue
                logger.warning("Groq request error: %s", exc)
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
        api_key = self.config.gemini_api_key
        if not api_key:
            return None, ""
        breaker = _gemini_breaker_for(api_key)
        if breaker.is_open():
            return None, ""
        cascade = self.gemini_model_cascade()
        if not cascade:
            return None, ""
        req_timeout = self.config.gemini_timeout if timeout is None else timeout

        use_json_mode = json_mode
        for model in cascade:
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            for attempt in range(2):
                try:
                    body: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
                    if system_prompt:
                        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
                    if use_json_mode:
                        body["generationConfig"] = {"responseMimeType": "application/json"}
                    if max_tokens is not None and max_tokens > 0:
                        body.setdefault("generationConfig", {})["maxOutputTokens"] = min(max_tokens, 4096)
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
                        break
                    if resp.ok:
                        cands = resp.json().get("candidates") or []
                        if cands:
                            finish_reason = str(cands[0].get("finishReason") or "")
                            if finish_reason == "MAX_TOKENS":
                                logger.warning(
                                    "Gemini %s finishReason=MAX_TOKENS (max_output_tokens=%s)",
                                    model,
                                    body.get("generationConfig", {}).get("maxOutputTokens"),
                                )
                            parts = cands[0].get("content", {}).get("parts") or []
                            text = "".join(str(pt.get("text") or "") for pt in parts if isinstance(pt, dict)).strip()
                            if text:
                                breaker.record_success()
                                return text, model
                        breaker.record_failure(
                            limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                            cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                        )
                        break
                    if resp.status_code in {401, 403}:
                        breaker.trip(None, f"Gemini HTTP {resp.status_code} auth/permission error")
                        return None, ""
                    if resp.status_code == 400 and use_json_mode:
                        # Some models/versions reject responseMimeType; fall back to plain text mode.
                        use_json_mode = False
                        continue
                    if resp.status_code == 429:
                        err_body = (resp.text or "")[:400]
                        is_transient_rpm = bool(_GEMINI_TRANSIENT_429_RE.search(err_body))
                        if not is_transient_rpm and _GEMINI_DAILY_QUOTA_RE.search(err_body):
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
                        time.sleep(1.5)
                        continue
                    breaker.record_failure(
                        limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                        cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                    )
                    break
                except Exception as exc:
                    logger.warning("Gemini %s request error: %s", model, exc)
                    breaker.record_failure(
                        limit=GEMINI_CONSECUTIVE_FAILURE_LIMIT,
                        cooldown_sec=GEMINI_FAILURE_COOLDOWN_SEC,
                    )
                    break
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
        """Generate and parse JSON via Groq primary, falling back to Gemini (JSON mode) when the Groq
        answer is empty, truncated (finish_reason=length), unparseable, or of the wrong type."""
        raw_groq = self.call_groq(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        expected_names = _expected_type_names(expect_type)
        truncated = bool(raw_groq) and self.last_groq_truncated()
        parsed = None if truncated else extract_json_payload(raw_groq)
        if parsed is not None and (expect_type is None or isinstance(parsed, expect_type)):
            return parsed, f"groq:{self.config.groq_model}"
        if truncated:
            logger.warning(
                "Groq JSON response truncated (chars=%d, expected=%s)",
                len(raw_groq),
                expected_names,
            )
        elif raw_groq:
            if parsed is None:
                logger.warning(
                    "Groq JSON parse failed (chars=%d, expected=%s)",
                    len(raw_groq),
                    expected_names,
                )
            else:
                logger.warning(
                    "Groq JSON type mismatch (got=%s, expected=%s, chars=%d)",
                    type(parsed).__name__,
                    expected_names,
                    len(raw_groq),
                )

        raw_gem, gem_model = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            json_mode=True,
            max_tokens=max_tokens,
        )
        parsed_gem = extract_json_payload(raw_gem)
        if parsed_gem is not None and (expect_type is None or isinstance(parsed_gem, expect_type)):
            return parsed_gem, f"gemini:{gem_model or self.config.gemini_model}"
        if raw_gem:
            active_gem = gem_model or self.config.gemini_model
            if parsed_gem is None:
                logger.warning(
                    "Gemini %s JSON parse failed (chars=%d, expected=%s)",
                    active_gem,
                    len(raw_gem),
                    expected_names,
                )
            else:
                logger.warning(
                    "Gemini %s JSON type mismatch (got=%s, expected=%s, chars=%d)",
                    active_gem,
                    type(parsed_gem).__name__,
                    expected_names,
                    len(raw_gem),
                )
        return None, "none"


__all__ = [
    "DEFAULT_GEMINI_CASCADE",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_GROQ_MODEL",
    "GEMINI_API_BASE",
    "GROQ_API_URL",
    "LLMClient",
    "LLMConfig",
    "extract_json_payload",
    "is_free_tier_model",
    "reset_circuit_breakers",
]
