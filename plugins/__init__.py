"""Channel creative plugins package and lazy plugin factory."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

from plugins.base import CreativePlugin

if TYPE_CHECKING:
    from core.config import ChannelConfig

_PLUGIN_REGISTRY: dict[str, str] = {
    "tiny_genius": "plugins.tiny_genius.plugin:TinyGeniusPlugin",
    "zinker": "plugins.zinker.plugin:ZinkerPlugin",
}


def get_plugin(name: str, cfg: ChannelConfig) -> CreativePlugin:
    """Lazily import and instantiate a registered `CreativePlugin` by name."""
    key = str(name or "").strip().lower()
    if not key or key not in _PLUGIN_REGISTRY:
        raise ValueError(
            f"Unknown creative plugin {name!r}; expected one of {sorted(_PLUGIN_REGISTRY)}"
        )

    spec = _PLUGIN_REGISTRY[key]
    module_path, attr_name = spec.split(":", 1)
    module = importlib.import_module(module_path)
    plugin_cls = getattr(module, attr_name, None)
    if not isinstance(plugin_cls, type) or not issubclass(plugin_cls, CreativePlugin):
        raise ImportError(f"Plugin target '{spec}' is not a CreativePlugin subclass")

    plugin = plugin_cls(cfg)
    if not isinstance(plugin, CreativePlugin):
        raise TypeError(f"Plugin '{spec}' did not instantiate a CreativePlugin")
    return plugin


__all__ = ["CreativePlugin", "get_plugin"]
