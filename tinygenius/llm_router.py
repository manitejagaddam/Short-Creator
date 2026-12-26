"""Shared LLM text/code router for Tiny Genius: delegates to `core.shared.llm_router`.

Preserves existing `tinygenius.llm_router` function signatures while routing all
Groq -> Gemini REST cascade calls through `core.shared.llm_router.LLMClient`.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import threading
from typing import Any, Iterator

from core.shared.llm_router import (
    DEFAULT_GEMINI_CASCADE,
    DEFAULT_GROQ_MODEL,
    GROQ_API_URL,
    LLMClient,
    LLMConfig,
    extract_json_payload,
)

DEFAULT_GEMINI_TEXT_CASCADE: list[str] = list(DEFAULT_GEMINI_CASCADE)

_ACTIVE_LLM_CONFIG: contextvars.ContextVar[LLMConfig | None] = contextvars.ContextVar(
    "tiny_genius_llm_config",
    default=None,
)
_CLIENT_CACHE_LOCK = threading.Lock()
_CLIENT_CACHE: dict[LLMConfig, LLMClient] = {}


def _resolve_llm_config(llm_config: LLMConfig | None = None) -> LLMConfig:
    if llm_config is not None:
        return llm_config
    ctx_cfg = _ACTIVE_LLM_CONFIG.get()
    if ctx_cfg is not None:
        return ctx_cfg
    return LLMConfig.from_mapping(os.environ)


def _get_client(llm_config: LLMConfig | None = None) -> LLMClient:
    cfg = _resolve_llm_config(llm_config)
    with _CLIENT_CACHE_LOCK:
        client = _CLIENT_CACHE.get(cfg)
        if client is None:
            client = LLMClient(cfg)
            _CLIENT_CACHE[cfg] = client
        return client


@contextlib.contextmanager
def using_llm_config(llm_config: LLMConfig) -> Iterator[None]:
    """Temporarily bind an isolated `ChannelConfig.get_llm_config()` for this context."""
    token = _ACTIVE_LLM_CONFIG.set(llm_config)
    try:
        yield
    finally:
        _ACTIVE_LLM_CONFIG.reset(token)


def _gemini_model_cascade(llm_config: LLMConfig | None = None) -> list[str]:
    return _get_client(llm_config).gemini_model_cascade()


def call_groq_text(
    prompt: str,
    *,
    system_prompt: str | None = None,
    timeout: int = 60,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    reasoning_effort: str = "low",
    min_interval_sec: float = 1.8,
    llm_config: LLMConfig | None = None,
) -> str | None:
    """Call Groq (`openai/gpt-oss-120b`) respecting 8,000 TPM / RPM rate limits."""
    return _get_client(llm_config).call_groq(
        prompt,
        system_prompt=system_prompt,
        timeout=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
        min_interval_sec=min_interval_sec,
    )


def call_gemini_text(
    prompt: str,
    *,
    timeout: int = 50,
    system_prompt: str | None = None,
    llm_config: LLMConfig | None = None,
) -> str | None:
    """Fallback text generation via Google Gemini Free Tier cascade."""
    return _get_client(llm_config).call_gemini(
        prompt,
        system_prompt=system_prompt,
        timeout=timeout,
    )


def generate_text_best(
    prompt: str,
    *,
    system_prompt: str | None = None,
    timeout: int = 60,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    reasoning_effort: str = "low",
    llm_config: LLMConfig | None = None,
) -> tuple[str | None, str]:
    """Generate high-quality content via Groq `openai/gpt-oss-120b`, falling back to Gemini."""
    return _get_client(llm_config).generate_text(
        prompt,
        system_prompt=system_prompt,
        timeout=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
    )


def generate_json_best(
    prompt: str,
    *,
    system_prompt: str | None = None,
    timeout: int = 60,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    reasoning_effort: str = "low",
    expect_type: type | tuple[type, ...] | None = None,
    retries: int = 1,
    allow_empty: bool = False,
    llm_config: LLMConfig | None = None,
) -> tuple[Any | None, str]:
    """Groq -> Gemini JSON generation (falls back on EMPTY, empty `{}`/`[]`, or invalid JSON) with `retries` extra attempts."""
    client = _get_client(llm_config)
    for _ in range(max(0, int(retries)) + 1):
        parsed, src = client.generate_json(
            prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            expect_type=expect_type,
        )
        if parsed is not None:
            if not allow_empty and isinstance(parsed, (dict, list)) and not parsed:
                continue
            return parsed, src
    return None, "none"


__all__ = [
    "DEFAULT_GEMINI_TEXT_CASCADE",
    "DEFAULT_GROQ_MODEL",
    "GROQ_API_URL",
    "LLMConfig",
    "call_gemini_text",
    "call_groq_text",
    "extract_json_payload",
    "generate_json_best",
    "generate_text_best",
    "using_llm_config",
]
