"""Credential-isolated shared core helpers for Tiny Genius and Zinker pipelines.

All modules in `core/shared/` are pure parameterized helpers: they NEVER read `.env`,
`zinker/.env`, or `os.environ` directly. Callers must inject resolved credentials,
paths, and channel-specific configuration explicitly.
"""

from __future__ import annotations

__all__ = [
    "cloudinary_client",
    "media_qa",
    "supabase_rest",
    "youtube_core",
]
