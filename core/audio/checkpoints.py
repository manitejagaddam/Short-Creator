"""Private retry records for in-progress Shorts. No pickle or persistent credentials."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.monitoring.events import record

log = logging.getLogger(__name__)
MAX_BYTES = 32 * 1024 * 1024


class AudioCheckpoint:
    """One atomic record per stage, scoped to a specific script and voice recipe."""

    def __init__(self, folder, channel, ep, story, settings=None, *, force=False):
        self.folder = Path(folder)
        fields = ("episode_id", "slot", "genre", "runtime_mode", "series", "series_key",
                  "tts_voice", "_channel_default_voice", "tts_provider", "tts_lang",
                  "subtitle_style", "voice_role", "voice_gender", "title", "min_duration_sec", "max_duration_sec")
        recipe = [2, channel, {k: ep.get(k) for k in fields}, story, settings]
        self.key = hashlib.sha256(json.dumps(recipe, sort_keys=True, default=str).encode()).hexdigest()
        self.force = force

    def path(self, stage):
        if stage not in {"speech", "mix"} and not (stage.startswith("clip") and stage[4:].isdigit()):
            raise ValueError("Unknown audio checkpoint")
        return self.folder / f"retry_{stage}.bin"

    def save(self, stage, audio, metadata):
        if not audio:
            return
        tmp = None
        try:
            header = json.dumps([self.key, stage, metadata], allow_nan=False, ensure_ascii=False).encode()
            if len(header) > 2_000_000 or len(header) + len(audio) + 33 > MAX_BYTES:
                return
            payload = header + b"\n" + audio
            self.folder.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.folder, delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(hashlib.sha256(payload).digest())
                stream.write(payload)
            os.replace(tmp, self.path(stage))
            # New lower-stage results supersede stale mixes after edits or force.
            if stage != "mix":
                self.path("mix").unlink(missing_ok=True)
            if stage.startswith("clip"):
                self.path("speech").unlink(missing_ok=True)
        except (OSError, TypeError, ValueError):
            log.warning("Could not save optional audio checkpoint")
        finally:
            if tmp and tmp.exists():
                tmp.unlink(missing_ok=True)

    def load(self, stage):
        path = self.path(stage)
        try:
            if self.force or path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
                return None
            raw = path.read_bytes()
            payload = raw[32:]
            if hashlib.sha256(payload).digest() != raw[:32]:
                return None
            header, data = payload.split(b"\n", 1)
            key, saved_stage, metadata = json.loads(header)
            if key == self.key and saved_stage == stage and data and isinstance(metadata, dict):
                record("mix_cache_hits" if stage == "mix" else "voice_cache_hits")
                return data, metadata
        except (OSError, ValueError, TypeError):
            pass
        return None
