"""Reviewed evergreen scripts carried across daily journals.

Reserve scripts are never scheduled directly. They must pass
the existing episode selection and production workflow.
"""

from copy import deepcopy

import json
import logging
import math
import re

from core.scripts_store import has_prepared_script

from script_creator.config import (
    TINY,
    VERSION,
    CATEGORIES,
)

from script_creator.state import (
    digest,
    fingerprint,
)

from tinygenius.queue_planner import TitleIndex


logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

CAPACITY = 6

MIN_LEGACY_SCORE = 70

MIN_RESERVE_SCORE = 90

MAX_SCORE = 100

MIN_LEGACY_TINY_SCENES = 7

MIN_LEGACY_ZINKER_SCENES = 6


PROVIDER_FAILURE_PATTERNS = (
    "unavailable",
    "budget",
    "timeout",
    "timed out",
    "rate limit",
    "rate-limit",
    "too many requests",
    "quota exceeded",
    "insufficient quota",
    "resource exhausted",
    "model call ceiling",
    "maximum retries",
    "connection timeout",
    "connection refused",
    "service unavailable",
    "gateway timeout",
)


# ============================================================
# GENERAL HELPERS
# ============================================================

def script_field(channel):
    """
    Return the episode field containing the channel's
    prepared script.
    """

    return (
        "script_override"
        if channel == TINY
        else "story_override"
    )


def episode_key(ep):
    """
    Return a stable episode identifier suitable for journal keys.
    """

    if not isinstance(ep, dict):
        return None

    episode_id = ep.get("episode_id")

    if episode_id is None:
        return None

    if isinstance(episode_id, bool):
        return None

    if not isinstance(episode_id, (str, int)):
        return None

    key = str(episode_id).strip()

    return key or None


def creator_metadata(ep):
    """
    Safely retrieve episode creator metadata.
    """

    if not isinstance(ep, dict):
        return {}

    creator = ep.get("creator")

    return creator if isinstance(creator, dict) else {}


def valid_score(score, minimum=0):
    """
    Validate a finite numerical critic score.
    """

    return (
        type(score) in (int, float)
        and math.isfinite(score)
        and minimum <= score <= MAX_SCORE
    )


def valid_title(value):
    """
    Ensure a title can participate in duplicate detection.
    """

    return (
        isinstance(value, str)
        and bool(value.strip())
    )


def valid_script_container(value):
    """
    Validate the outer script container without changing
    either channel's existing story schema.
    """

    return (
        isinstance(value, (dict, list))
        and bool(value)
    )


def scene_rows(script):
    """
    Retrieve scene rows from either supported script structure.
    """

    if isinstance(script, dict):
        rows = script.get("scenes")

    elif isinstance(script, list):
        rows = script

    else:
        return []

    return rows if isinstance(rows, list) else []


# ============================================================
# PROVIDER FAILURE DETECTION
# ============================================================

def provider_failure(reason):
    """
    Identify infrastructure, availability, quota and budget
    failures that may justify using an evergreen reserve.

    Narrative quality failures are not automatically classified
    as provider failures.
    """

    if reason is None:
        return False

    text = str(reason).strip().lower()

    if not text:
        return False

    if any(
        pattern in text
        for pattern in PROVIDER_FAILURE_PATTERNS
    ):
        return True

    # Common transient HTTP failures expressed as error codes.
    if re.search(
        r"\b(?:http|status|error|code)[\s:=]+"
        r"(?:429|502|503|504)\b",
        text,
    ):
        return True

    return False


# ============================================================
# LEGACY SCRIPT VALIDATION
# ============================================================

def saved_score(ep, channel):
    """
    Return the saved critic score only for an unchanged,
    explicitly recognized pre-Creator backup.

    This function does not blindly trust arbitrary existing
    episode scripts or unverified review metadata.
    """

    from script_creator.config import knowledge

    from script_creator.agents.web_researcher import safe

    from script_creator.validators.visual import (
        camera_language,
    )

    if not isinstance(ep, dict):
        return 0

    key = episode_key(ep)

    if key is None:
        return 0

    # Creator-managed episodes must use their own review
    # and integrity workflow.
    if ep.get("creator"):
        return 0

    try:
        legacy_registry = knowledge("legacy_auto")

        if not isinstance(legacy_registry, dict):
            return 0

        channel_registry = legacy_registry.get(channel, {})

        if not isinstance(channel_registry, dict):
            return 0

        expected = channel_registry.get(key)

        if not isinstance(expected, str) or not expected:
            return 0

        # Reject any modification to the recognized backup.
        if fingerprint(ep) != expected:
            return 0

    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
    ) as exc:

        logger.debug(
            "Legacy fingerprint validation failed for %s: %s",
            key,
            type(exc).__name__,
        )

        return 0

    script = ep.get(
        script_field(channel)
    )

    rows = scene_rows(script)

    minimum_scenes = (
        MIN_LEGACY_TINY_SCENES
        if channel == TINY
        else MIN_LEGACY_ZINKER_SCENES
    )

    if len(rows) < minimum_scenes:
        return 0

    # Devotional content requires the complete reviewed
    # storyboard and verified deity identities.
    if (
        channel == TINY
        and ep.get("series_key") == "devotional_stories"
    ):
        return 0

    prompt_field = (
        "visual_prompt"
        if channel == TINY
        else "image_prompt"
    )

    for index, row in enumerate(rows, start=1):

        if not isinstance(row, dict):
            return 0

        for field in (
            "narration",
            prompt_field,
        ):

            value = row.get(field)

            if not isinstance(value, str) or not value.strip():
                return 0

            try:
                normalized = camera_language(value)

                if not isinstance(normalized, str):
                    return 0

                if not normalized.strip():
                    return 0

                if not safe(normalized):
                    return 0

            except Exception as exc:

                logger.debug(
                    "Legacy scene %s failed safety validation: %s",
                    index,
                    type(exc).__name__,
                )

                return 0

    score = ep.get("critic_score")

    if not valid_score(
        score,
        minimum=MIN_LEGACY_SCORE,
    ):
        return 0

    return score


# ============================================================
# EPISODE SCRIPT BACKUP
# ============================================================

def remember(journal, channel, ep):
    """
    Record an independent copy of a prepared episode script.

    Preserve the original fingerprint convention for
    compatibility with existing Creator journals.
    """

    if not isinstance(journal, dict):
        raise TypeError(
            "Creator journal must be a dictionary."
        )

    if not isinstance(ep, dict):
        raise TypeError(
            "Episode must be a dictionary."
        )

    identifier = episode_key(ep)

    if identifier is None:
        raise ValueError(
            "Cannot remember an episode without a valid ID."
        )

    key = script_field(channel)

    script = ep.get(key)

    if not valid_script_container(script):
        raise ValueError(
            f"Episode {identifier} has no valid prepared script."
        )

    creator = ep.get("creator")

    if not isinstance(creator, dict):
        raise ValueError(
            f"Episode {identifier} has no Creator metadata."
        )

    # Compute both values before modifying the journal.
    # This prevents a partial update if copying or
    # fingerprint generation fails.
    script_copy = deepcopy(script)

    without_script = fingerprint(
        {
            **ep,
            key: None,
        }
    )

    copies = journal.setdefault("copies", {})

    if not isinstance(copies, dict):
        raise ValueError(
            "Creator journal copies must be a dictionary."
        )

    copies[identifier] = script_copy

    creator["without_script"] = without_script

    logger.debug(
        "Remembered reviewed script for %s episode %s",
        channel,
        identifier,
    )


# ============================================================
# EPISODE SCRIPT RESTORATION
# ============================================================

def restore(journal, channel, ep):
    """
    Restore an absent episode script only when the complete
    reconstructed episode matches its stored fingerprint.

    Existing non-empty scripts are never overwritten.

    The operation is safe to repeat.
    """

    if not isinstance(journal, dict):
        return False

    if not isinstance(ep, dict):
        return False

    identifier = episode_key(ep)

    if identifier is None:
        return False

    key = script_field(channel)

    # Never replace a currently prepared script.
    if has_prepared_script(ep, channel):
        return False

    # Also protect partially populated or unrecognized scripts.
    if ep.get(key):
        return False

    creator = creator_metadata(ep)

    expected_hash = creator.get("hash")

    if not isinstance(expected_hash, str) or not expected_hash:
        return False

    copies = journal.get("copies", {})

    if not isinstance(copies, dict):
        return False

    script = copies.get(identifier)

    if not valid_script_container(script):
        return False

    try:
        script_copy = deepcopy(script)

        candidate = {
            **ep,
            key: script_copy,
        }

        restored_hash = fingerprint(candidate)

        if restored_hash != expected_hash:

            logger.debug(
                "Rejected script restoration for episode %s "
                "because its fingerprint did not match.",
                identifier,
            )

            return False

    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
    ) as exc:

        logger.debug(
            "Could not restore episode %s: %s",
            identifier,
            type(exc).__name__,
        )

        return False

    # Commit only after the complete integrity check.
    ep[key] = script_copy

    ep.pop("creator_pending", None)

    logger.info(
        "Restored reviewed script for %s episode %s",
        channel,
        identifier,
    )

    return True


# ============================================================
# RESERVE PACKAGING
# ============================================================

def pack(channel, topic, story, meta):
    """
    Package an independently stored reserve story.

    Deep copies protect the packaged data from later
    modifications to the original topic, story or metadata.

    The reserve ID is derived from the complete payload.
    """

    if not isinstance(topic, dict):
        raise TypeError(
            "Reserve topic must be a dictionary."
        )

    if not valid_title(topic.get("title")):
        raise ValueError(
            "Reserve topic must contain a valid title."
        )

    if not valid_script_container(story):
        raise ValueError(
            "Reserve story must be a non-empty script."
        )

    if not isinstance(meta, dict):
        raise TypeError(
            "Reserve metadata must be a dictionary."
        )

    data = {
        "channel": channel,

        "topic": deepcopy(topic),

        "story": deepcopy(story),

        "meta": deepcopy(meta),
    }

    return {
        "data": data,
        "id": digest(data),
    }


# ============================================================
# CLAIMED RESERVE TRACKING
# ============================================================

def claimed_reserve_ids(episodes):
    """
    Identify reserve IDs already associated with episodes.

    This supports crash recovery when an episode has been
    saved but its reserve has not yet been removed from
    the FIFO.
    """

    claimed = set()

    for ep in episodes:

        creator = creator_metadata(ep)

        reserve_id = creator.get("reserve_id")

        if isinstance(reserve_id, str) and reserve_id:
            claimed.add(reserve_id)

    return claimed


# ============================================================
# TITLE DUPLICATE INDEX
# ============================================================

def build_title_index(episodes, longs):
    """
    Index existing short-form and long-form episode titles.

    This retains the existing TitleIndex duplicate-detection
    implementation.
    """

    titles = []

    for ep in list(episodes) + list(longs):

        if not isinstance(ep, dict):
            continue

        title = ep.get("title")

        if valid_title(title):
            titles.append(title.strip())

    return TitleIndex(titles)


# ============================================================
# RESERVE INTEGRITY VALIDATION
# ============================================================

def validate_reserve(item, channel):
    """
    Validate a reserve's structure, content digest,
    version, channel and reviewed metadata.

    Return validated payload data or None.
    """

    if not isinstance(item, dict):
        return None

    reserve_id = item.get("id")

    if not isinstance(reserve_id, str) or not reserve_id:
        return None

    data = item.get("data")

    if not isinstance(data, dict):
        return None

    # The reserve payload must remain unchanged.
    try:
        if digest(data) != reserve_id:
            return None

    except (
        ValueError,
        TypeError,
        OverflowError,
    ):
        return None

    if data.get("channel") != channel:
        return None

    topic = data.get("topic")

    story = data.get("story")

    meta = data.get("meta")

    if not isinstance(topic, dict):
        return None

    if not valid_script_container(story):
        return None

    if not isinstance(meta, dict):
        return None

    if not valid_title(topic.get("title")):
        return None

    # Reject incompatible production schema versions.
    if meta.get("version") != VERSION:
        return None

    # Offline reserves must retain their original evergreen
    # source classification.
    if "source" not in meta or meta["source"] is not None:
        return None

    score = meta.get("score")

    if not valid_score(score) or score <= 0:
        return None

    # Preserve the existing exception for evaluator-selected
    # stories below the normal reserve score threshold.
    if (
        score < MIN_RESERVE_SCORE
        and not meta.get("selected")
    ):
        return None

    # Reviewed factual context must be present.
    if not meta.get("facts"):
        return None

    category = meta.get("category")

    valid_categories = CATEGORIES.get(
        channel,
        (),
    )

    if category not in valid_categories:
        return None

    return data


# ============================================================
# AVAILABLE RESERVE SELECTION
# ============================================================

def available(
    journal,
    channel,
    episodes,
    longs,
    limit=CAPACITY,
):
    """
    Return valid, unclaimed, non-duplicate reserve stories.

    Preserve FIFO order rather than reordering existing
    production-ready work by score or creation date.

    This function does not modify the supplied journal.
    """

    if not isinstance(journal, dict):
        return []

    if type(limit) is not int or limit < 0:
        raise ValueError(
            "Reserve limit must be a non-negative integer."
        )

    if limit == 0:
        return []

    # Materialize iterables once so indexing and claimed
    # reserve checks can safely reuse them.
    episodes = list(episodes)

    longs = list(longs)

    index = build_title_index(
        episodes,
        longs,
    )

    claimed = claimed_reserve_ids(
        episodes + longs
    )

    fifo = journal.get("fifo", [])

    if not isinstance(fifo, list):
        return []

    valid = []

    seen_ids = set()

    for item in fifo:

        if not isinstance(item, dict):
            continue

        reserve_id = item.get("id")

        if not isinstance(reserve_id, str):
            continue

        if reserve_id in claimed:
            continue

        if reserve_id in seen_ids:
            continue

        data = validate_reserve(
            item,
            channel,
        )

        if data is None:
            continue

        title = data["topic"]["title"].strip()

        if index.is_duplicate(title):
            continue

        # A selected reserve becomes part of the title
        # index immediately, preventing duplicate stories
        # from entering the same FIFO.
        index.add(title)

        seen_ids.add(reserve_id)

        valid.append(item)

        if len(valid) >= limit:
            break

    return valid


# ============================================================
# OFFLINE LIBRARY LOADING
# ============================================================

def load_reserve_library(path):
    """
    Load offline reserve records.

    Missing or corrupted files must not prevent the existing
    daily journal from being reconciled.
    """

    try:
        if not path.is_file():
            return []

        payload = json.loads(
            path.read_text(
                encoding="utf8"
            )
        )

        if not isinstance(payload, list):

            logger.warning(
                "Reserve library has an invalid structure: %s",
                path.name,
            )

            return []

        return [
            item
            for item in payload
            if isinstance(item, dict)
        ]

    except (
        OSError,
        UnicodeError,
        ValueError,
        TypeError,
    ) as exc:

        logger.warning(
            "Could not load reserve library %s: %s",
            path.name,
            type(exc).__name__,
        )

        return []


# ============================================================
# JOURNAL RECONCILIATION
# ============================================================

def reconcile(
    cfg,
    journal,
    episodes,
    longs,
    limit=CAPACITY,
):
    """
    Reconcile the daily evergreen reserve FIFO.

    Priority order:

    1. Existing valid FIFO records.
    2. Unused alternate stories.
    3. Reviewed offline reserve library records.

    Existing valid work retains its original ordering.

    New reserve stories only fill available capacity after
    claimed, corrupted, incompatible or duplicate items
    have been removed.

    This function does not schedule episodes directly.
    """

    if not isinstance(journal, dict):
        raise TypeError(
            "Creator journal must be a dictionary."
        )

    if type(limit) is not int or limit < 0:
        raise ValueError(
            "Reserve limit must be a non-negative integer."
        )

    library_path = (
        cfg.paths.data_dir
        / "reserve_library.json"
    )

    current = journal.setdefault(
        "fifo",
        [],
    )

    if not isinstance(current, list):

        # Avoid silently replacing a malformed journal
        # and potentially losing recoverable live work.
        raise ValueError(
            "Creator journal FIFO must be a list."
        )

    alternates = journal.get(
        "alternates",
        [],
    )

    if not isinstance(alternates, list):

        logger.warning(
            "Ignoring malformed alternate reserve records."
        )

        alternates = []

    library = load_reserve_library(
        library_path
    )

    # Existing live reserves always have first priority.
    candidates = [
        *current,
        *alternates,
        *library,
    ]

    updated = available(
        {
            "fifo": candidates,
        },
        cfg.slug,
        episodes,
        longs,
        limit,
    )

    previous_count = len(current)

    # Commit only after candidate reconciliation succeeds.
    # Slice assignment preserves references held by callers.
    current[:] = updated

    logger.info(
        "Reserve reconciliation for %s: %s -> %s "
        "(capacity=%s, offline_candidates=%s)",
        cfg.slug,
        previous_count,
        len(current),
        limit,
        len(library),
    )

    return current