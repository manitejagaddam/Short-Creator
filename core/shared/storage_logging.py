"""Redacted diagnostics shared by Supabase persistence adapters."""

import logging
from typing import Any

from core.shared.util import SECRET_PATTERNS, apply_secret_patterns

logger = logging.getLogger("core.storage")


def log_http_failure(what: str, resp: Any) -> None:
    """Log a failed Supabase HTTP call with status + truncated (redacted) body."""
    try:
        body = apply_secret_patterns(str(getattr(resp, "text", "") or "")[:300], SECRET_PATTERNS)
        logger.warning("%s failed: HTTP %s %s", what, getattr(resp, "status_code", "?"), body)
    except Exception:  # pragma: no cover - logging must never raise
        pass
