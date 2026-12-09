"""Stateless LLM text/JSON router with Groq -> Gemini REST cascade.

Strictly credential-isolated: callers inject an explicit `LLMConfig` containing
resolved API keys and model names. Never reads `.env` or `os.environ`.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_CASCADE: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
)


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

        return cls(
            groq_api_key=_pick("GROQ_API_KEY"),
            groq_model=_pick("GROQ_TEXT_MODEL", "GROQ_MODEL", default=DEFAULT_GROQ_MODEL),
            gemini_api_key=_pick("GEMINI_API_KEY"),
            gemini_model=_pick("GEMINI_TEXT_MODEL", default=DEFAULT_GEMINI_MODEL),
        )


def extract_json_payload(raw_text: str | None) -> Any | None:
    """Robustly extract the first JSON array or object from raw LLM text."""
    if not raw_text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.I | re.M).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    for pat in (r"\[[\s\S]*\]", r"\{[\s\S]*\}"):
        match = re.search(pat, cleaned)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                continue
    return None


class LLMClient:
    """Thread-safe Groq -> Gemini text/JSON client using injected `LLMConfig`."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self._groq_lock = threading.Lock()
        self._last_groq_ts = 0.0

    def gemini_model_cascade(self) -> list[str]:
        """Return deduplicated ordered Gemini fallback model list."""
        seen: list[str] = []
        for model in (self.config.gemini_model, *self.config.gemini_cascade):
            cleaned = (model or "").strip()
            if cleaned and cleaned not in seen:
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
        """Call Groq OpenAI-compatible chat endpoint with rate-limiter lock and backoff."""
        api_key = self.config.groq_api_key
        if not api_key:
            return None

        model = self.config.groq_model
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
            "temperature": self.config.temperature if temperature is None else temperature,
        }
        if "gpt-oss" in model.lower():
            payload["reasoning_effort"] = (
                self.config.reasoning_effort if reasoning_effort is None else reasoning_effort
            )

        interval = (
            self.config.groq_min_interval_sec
            if min_interval_sec is None
            else max(0.0, float(min_interval_sec))
        )
        req_timeout = self.config.groq_timeout if timeout is None else timeout

        for attempt in range(3):
            with self._groq_lock:
                wait = interval - (time.monotonic() - self._last_groq_ts)
                if wait > 0:
                    time.sleep(wait)
                self._last_groq_ts = time.monotonic()

            try:
                resp = requests.post(
                    GROQ_API_URL,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=req_timeout,
                )
                if resp.ok:
                    choices = resp.json().get("choices") or []
                    if choices:
                        msg = choices[0].get("message", {})
                        content = str(msg.get("content") or "").strip()
                        if content:
                            return content
                    break
                if resp.status_code == 429:
                    raw_retry = resp.headers.get("retry-after", "3.0") or "3.0"
                    try:
                        retry_after = float(raw_retry)
                    except ValueError:
                        retry_after = 3.0
                    time.sleep(min(15.0, max(2.0, retry_after)))
                    continue
                if resp.status_code in {500, 502, 503, 504} and attempt < 2:
                    time.sleep(2.0)
                    continue
                break
            except Exception:
                if attempt < 2:
                    time.sleep(1.5)
                    continue
                break
        return None

    def _call_gemini_with_model(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        timeout: int | None = None,
    ) -> tuple[str | None, str]:
        api_key = self.config.gemini_api_key
        if not api_key:
            return None, ""
        full_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
        req_timeout = self.config.gemini_timeout if timeout is None else timeout

        for model in self.gemini_model_cascade():
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            for attempt in range(2):
                try:
                    resp = requests.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": api_key,
                        },
                        json={"contents": [{"parts": [{"text": full_prompt}]}]},
                        timeout=req_timeout,
                    )
                    if resp.ok:
                        cands = resp.json().get("candidates") or []
                        if cands:
                            parts = cands[0].get("content", {}).get("parts") or []
                            if parts and parts[0].get("text"):
                                return str(parts[0]["text"]).strip(), model
                    if resp.status_code in {429, 503} and attempt == 0:
                        time.sleep(1.5)
                        continue
                    break
                except Exception:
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
        """Generate text via Groq primary with Gemini cascade fallback."""
        txt = self.call_groq(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        if txt:
            return txt, f"groq:{self.config.groq_model}"

        gem_txt, gem_model = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
        )
        if gem_txt:
            return gem_txt, f"gemini:{gem_model or self.config.gemini_model}"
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
        """Generate and parse JSON via Groq primary, falling back to Gemini if invalid JSON."""
        raw_groq = self.call_groq(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        parsed = extract_json_payload(raw_groq)
        if parsed is not None and (expect_type is None or isinstance(parsed, expect_type)):
            return parsed, f"groq:{self.config.groq_model}"

        raw_gem, gem_model = self._call_gemini_with_model(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
        )
        parsed_gem = extract_json_payload(raw_gem)
        if parsed_gem is not None and (expect_type is None or isinstance(parsed_gem, expect_type)):
            return parsed_gem, f"gemini:{gem_model or self.config.gemini_model}"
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
]
