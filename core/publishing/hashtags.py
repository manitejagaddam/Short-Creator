"""YouTube title hashtags shared by Shorts, long episodes and compilations."""

import re

from core.shared.youtube_core import clip_title


def strip_title_hashtags(title: str) -> str:
    """Remove the discovery suffix when matching analytics to catalog titles."""
    return re.sub(r"(?:\s+#[\w\u0c00-\u0c7f]+)+\s*$", "", title)


def tagged_title(title: str, topic: str, *, short: bool = False) -> str:
    """Keep the hook, remove repeated tags on retries and reserve room for complete tags."""
    base = re.sub(r"(?<!\S)#[\w\u0c00-\u0c7f]+", "", title).strip()
    suffix = f" {topic}" + (" #shorts" if short else "")
    return clip_title(base, max_chars=100 - len(suffix)) + suffix
