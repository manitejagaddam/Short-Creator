from pathlib import Path
import json

ROOT = Path(__file__).parent
VERSION = 1
TOPIC_TARGET = 60
# Linear single-pass mode: deterministic scores come from adapter.normalize().
# Existing target constants remain for runner/reserve/test compatibility.
SCRIPT_TARGET = 70
PROMPT_TARGET = 80
LINEAR_MODE = True
MAX_SCRIPT_REWRITES = 0
MAX_PROMPT_REPAIRS = 0
TINY = "tiny_genius"
CATEGORIES = {
    TINY: {
        "devotional": "devotional_stories",
        "history": "indian_history_wonders",
        "animals": "animals_inventions",
        "inventions": "animals_inventions",
        "science": "science_mysteries",
        "space": "space_cosmos",
        "math": "magical_math",
    },
    "zinker": {
        "school": "daily_short",
        "hostel": "daily_short",
        "exams": "daily_short",
        "friends": "cringe_tease",
        "family": "cringe_tease",
        "social": "cringe_tease",
        "everyday": "comedy_long",
        "slapstick": "comedy_long",
        "space": "comedy_long",
    },
}
GENRES = {
    "daily_short": "Daily Life Relatable",
    "cringe_tease": "Cringe & Teasing Friends",
    "comedy_long": "Comedy Slapstick",
}
TOPIC = dict(
    relevance=20,
    curiosity=20,
    storytelling=15,
    visuals=15,
    freshness=10,
    originality=10,
    performance=10,
)
RUBRIC = {
    TINY: dict(
        hook=20,
        pacing=15,
        accuracy=20,
        emotion=10,
        dialogue=10,
        visual=10,
        originality=10,
        replay=5,
    ),
    "zinker": dict(
        hook=20,
        pacing=15,
        coherence=10,
        comedy=20,
        dialogue=10,
        visual=10,
        originality=10,
        replay=5,
    ),
}


def knowledge(name):
    return json.loads(
        (ROOT / "knowledge" / (name + ".json")).read_text(encoding="utf8")
    )
