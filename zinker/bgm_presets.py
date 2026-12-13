"""Deterministic per-episode BGM presets for Zinker (all synthesised in `audio_engine`, $0, no samples).

Each comedy track owns a disjoint pool of four presets. `pick_preset(episode_id, track)` rotates through the
track's pool with a stride that is coprime to the pool size, so

* two consecutive episode ids never get the same preset (same track: stride shifts the index; different
  tracks: the pools are disjoint), and
* episodes of one track that are 3 apart (the usual morning/afternoon/evening cycle) still walk through the
  whole pool.

A preset fixes key/mode, tempo, chord progression, chord/lead/bass instruments, rhythm and melody pattern, so
the soundtrack changes audibly between episodes while keeping the same loudness / ducking contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Scale interval tables (semitones above the tonic)
MODES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "pentatonic_major": (0, 2, 4, 7, 9, 11, 12),
}


@dataclass(frozen=True)
class BgmPreset:
    name: str
    track: str  # daily_short | cringe_tease | comedy_long
    mood: str
    root_midi: int  # tonic of the key (MIDI note number, octave 4 region)
    mode: str
    step: float  # seconds per beat-step (smaller = faster)
    progression: tuple[int, ...]  # chord root scale degrees (0-based), one chord per bar of 4 steps
    chord_instr: str  # ukulele | pizzicato | pad | muted
    lead_instr: str  # marimba | bell | square | pluck
    bass_pattern: tuple[str | None, ...]  # per step: "r"(root) "5"(fifth) "3"(third) "o"(octave) or None
    chord_hits: tuple[int, ...]  # steps (0-3) where the chord is strummed; other steps arpeggiate
    lead_steps: tuple[int, ...]  # steps (0-3) that trigger a melody note (offset half a step)
    melody: tuple[int, ...]  # scale degrees (can exceed 6 for the next octave) cycled by the lead
    shaker: float  # 0..1 density of the shaker / tick layer
    swing: float = 0.0  # fraction of a step added to off-beats
    level: float = 1.0  # relative loudness trim (keeps all presets at the same perceived level)


_P = BgmPreset

# 4 presets per track (disjoint pools).
PRESETS: tuple[BgmPreset, ...] = (
    # --- daily_short: bright, everyday, relatable ---------------------------------------------------------------
    _P("sunny_ukulele", "daily_short", "bright", 60, "major", 0.285, (0, 4, 5, 3), "ukulele", "marimba",
       ("r", None, "r", None), (0, 2), (0, 3), (7, 9, 11, 9, 8, 9, 11, 14), 0.8),
    _P("lofi_campus", "daily_short", "mellow", 62, "dorian", 0.335, (0, 3, 0, 6), "pad", "bell",
       ("r", None, None, "5"), (0, 2), (1, 3), (4, 6, 7, 6, 4, 2, 4, 6), 0.35, 0.10, 1.05),
    _P("tuition_bounce", "daily_short", "peppy", 67, "mixolydian", 0.262, (0, 6, 3, 0), "ukulele", "pluck",
       ("r", "5", "r", "5"), (0, 1, 3), (2,), (7, 8, 9, 7, 11, 9, 8, 7), 0.9),
    _P("bus_stop_pop", "daily_short", "upbeat", 65, "pentatonic_major", 0.275, (0, 5, 3, 4), "muted", "marimba",
       ("r", None, "o", None), (0, 2, 3), (0, 2), (7, 9, 8, 11, 9, 8, 7, 4), 0.7),
    # --- cringe_tease: sneaky, smug, roast energy ----------------------------------------------------------------
    _P("smug_pizzicato", "cringe_tease", "sneaky", 62, "minor", 0.300, (0, 3, 4, 0), "pizzicato", "pluck",
       ("r", None, "5", None), (0, 2), (1, 3), (0, 2, 4, 2, 3, 2, 1, 0), 0.5, 0.0, 1.05),
    _P("roast_groove", "cringe_tease", "cheeky", 57, "dorian", 0.318, (0, 3, 0, 4), "muted", "marimba",
       ("r", "r", None, "5"), (0, 3), (0, 2), (4, 5, 7, 5, 4, 2, 4, 7), 0.65, 0.12),
    _P("cringe_chiptune", "cringe_tease", "glitchy", 64, "major", 0.255, (0, 3, 4, 3), "pizzicato", "square",
       ("r", None, "r", "5"), (0, 2), (1, 2, 3), (7, 11, 9, 7, 8, 7, 4, 7), 0.55, 0.0, 0.9),
    _P("awkward_pause_waltz", "cringe_tease", "awkward", 59, "lydian", 0.345, (0, 1, 4, 0), "pad", "bell",
       ("r", None, "5", None), (0, 1), (0, 2), (6, 4, 2, 4, 5, 4, 2, 0), 0.25, 0.08, 1.05),
    # --- comedy_long: chaos, slapstick, build ---------------------------------------------------------------------
    _P("chaos_caper", "comedy_long", "frantic", 57, "minor", 0.250, (0, 5, 2, 6), "pizzicato", "marimba",
       ("r", "5", "r", "5"), (0, 1, 2, 3), (0, 1, 2, 3), (7, 9, 7, 6, 4, 6, 7, 9), 0.9, 0.0, 0.95),
    _P("slapstick_waltzy", "comedy_long", "silly", 55, "major", 0.290, (0, 3, 4, 0), "ukulele", "pluck",
       ("r", "3", "5", "3"), (0, 2), (1, 3), (4, 7, 9, 7, 8, 7, 5, 4), 0.6),
    _P("heist_tiptoe", "comedy_long", "scheming", 62, "minor", 0.330, (0, 5, 3, 4), "muted", "bell",
       ("r", None, None, "r"), (0, 3), (2,), (4, 3, 2, 0, 2, 3, 4, 7), 0.4, 0.10, 1.05),
    _P("big_finish_funk", "comedy_long", "punchy", 60, "mixolydian", 0.272, (0, 6, 0, 3), "ukulele", "square",
       ("r", None, "r", "o"), (0, 1, 3), (0, 2), (7, 9, 11, 9, 7, 6, 7, 4), 0.75, 0.05, 0.92),
)

TRACKS: tuple[str, ...] = ("daily_short", "cringe_tease", "comedy_long")
_POOLS: dict[str, tuple[BgmPreset, ...]] = {t: tuple(p for p in PRESETS if p.track == t) for t in TRACKS}
_STRIDE = 3  # coprime to the pool size (4); also keeps 3-apart episodes of a track walking the whole pool

STINGERS: tuple[str, ...] = ("vine_boom", "record_scratch", "rimshot")
HOOKS: tuple[str, ...] = ("bloop_rise", "pop_pop", "whip_tick")


def normalize_track(track: Any) -> str:
    t = str(track or "").strip().lower()
    return t if t in _POOLS else "daily_short"


def pick_preset(episode_id: int | str | None, track: Any = "daily_short") -> BgmPreset:
    """Deterministic preset for an episode; see the module docstring for the no-repeat guarantee."""
    try:
        ep_id = int(episode_id or 0)
    except (TypeError, ValueError):
        ep_id = 0
    pool = _POOLS[normalize_track(track)]
    return pool[(ep_id * _STRIDE) % len(pool)]


def pick_stinger(episode_id: int | str | None) -> str:
    try:
        ep_id = int(episode_id or 0)
    except (TypeError, ValueError):
        ep_id = 0
    return STINGERS[(ep_id * 2 + ep_id // 3) % len(STINGERS)]


def pick_hook(episode_id: int | str | None) -> str:
    try:
        ep_id = int(episode_id or 0)
    except (TypeError, ValueError):
        ep_id = 0
    return HOOKS[(ep_id + ep_id // 3) % len(HOOKS)]


def preset_seed(episode_id: int | str | None) -> int:
    try:
        return int(episode_id or 0) * 7919 + 13
    except (TypeError, ValueError):
        return 13


__all__ = [
    "HOOKS",
    "MODES",
    "PRESETS",
    "STINGERS",
    "TRACKS",
    "BgmPreset",
    "normalize_track",
    "pick_hook",
    "pick_preset",
    "pick_stinger",
    "preset_seed",
]
