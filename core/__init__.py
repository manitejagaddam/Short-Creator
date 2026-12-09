"""Multi-channel OOP orchestration core package."""

from __future__ import annotations

from core.config import (
    ChannelConfig,
    ChannelPaths,
    ChannelRegistry,
    QuotaDef,
    REPO_ROOT,
    SlotDef,
    SupabaseChannelSettings,
    parse_dotenv,
    resolve_repo_path,
)

__all__ = [
    "ChannelConfig",
    "ChannelPaths",
    "ChannelRegistry",
    "QuotaDef",
    "REPO_ROOT",
    "SlotDef",
    "SupabaseChannelSettings",
    "parse_dotenv",
    "resolve_repo_path",
]
