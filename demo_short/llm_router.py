"""Shared LLM text/code router: Groq `openai/gpt-oss-120b` primary with Gemini cascade fallback."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

import requests

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_TEXT_CASCADE = [
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
]

_GROQ_LOCK = threading.Lock()
_LAST_GROQ_TS = 0.0


def _gemini_model_cascade() -> list[str]:
    primary = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite").strip()
    seen: list[str] = []
    for m in [primary] + DEFAULT_GEMINI_TEXT_CASCADE:
        if m and m not in seen:
            seen.append(m)
    return seen


def call_groq_text(
    prompt: str,
    *,
    system_prompt: str | None = None,
    timeout: int = 60,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    reasoning_effort: str = "low",
    min_interval_sec: float = 1.8,
) -> str | None:
    """Call Groq (`openai/gpt-oss-120b`) respecting 8,000 TPM / RPM rate limits."""
    global _LAST_GROQ_TS
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.getenv("GROQ_TEXT_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if "gpt-oss" in model.lower():
        payload["reasoning_effort"] = reasoning_effort

    for attempt in range(3):
        with _GROQ_LOCK:
            wait = min_interval_sec - (time.monotonic() - _LAST_GROQ_TS)
            if wait > 0:
                time.sleep(wait)
            _LAST_GROQ_TS = time.monotonic()

        try:
            resp = requests.post(
                GROQ_API_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
            if resp.ok:
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    msg = choices[0].get("message", {})
                    content = str(msg.get("content") or "").strip()
                    if content:
                        return content
                break
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("retry-after", "3.0") or "3.0")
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


def call_gemini_text(prompt: str, *, timeout: int = 50) -> str | None:
    """Fallback text generation via Google Gemini Free Tier cascade."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    for model in _gemini_model_cascade():
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                resp = requests.post(
                    url,
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=timeout,
                )
                if resp.ok:
                    data = resp.json()
                    cands = data.get("candidates") or []
                    if cands:
                        parts = cands[0].get("content", {}).get("parts") or []
                        if parts and parts[0].get("text"):
                            return str(parts[0]["text"]).strip()
                if resp.status_code in {429, 503} and attempt == 0:
                    time.sleep(1.5)
                    continue
                break
            except Exception:
                break
    return None


def generate_text_best(
    prompt: str,
    *,
    system_prompt: str | None = None,
    timeout: int = 60,
    max_tokens: int = 4096,
    temperature: float = 0.7,
    reasoning_effort: str = "low",
) -> tuple[str | None, str]:
    """Generate high-quality content via Groq `openai/gpt-oss-120b`, falling back to Gemini."""
    txt = call_groq_text(
        prompt,
        system_prompt=system_prompt,
        timeout=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
    )
    if txt:
        return txt, f"groq:{os.getenv('GROQ_TEXT_MODEL', DEFAULT_GROQ_MODEL)}"
    g_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
    txt = call_gemini_text(g_prompt, timeout=timeout)
    if txt:
        return txt, f"gemini:{os.getenv('GEMINI_TEXT_MODEL', 'gemini-3.5-flash-lite')}"
    return None, "none"


def extract_json_payload(raw_text: str | None) -> Any | None:
    """Robustly extract first JSON array or object from LLM text."""
    if not raw_text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.I | re.M).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    for pat in (r"\[[\s\S]*\]", r"\{[\s\S]*\}"):
        m = re.search(pat, cleaned)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None
