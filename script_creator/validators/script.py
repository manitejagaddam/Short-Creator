import re
from script_creator.agents.web_researcher import safe
from script_creator.config import TINY


def validate(channel, draft):
    rows = draft["scenes"]
    tiny = channel == TINY
    if not isinstance(rows, list) or len(rows) not in (
        range(10, 13) if tiny else range(8, 11)
    ):
        raise ValueError("Wrong scene count")
    for i, sc in enumerate(rows, 1):
        sc["id"] = i
        if not safe(sc["narration"]):
            raise ValueError("Unsafe or missing narration")
        if tiny:
            if (
                not re.search(r"[\u0c00-\u0c7f]", sc["narration"])
                or not sc["subtitle_tenglish"].strip()
            ):
                raise ValueError("Missing Telugu or romanized subtitles")
            if (
                abs(len(sc["subtitle_tenglish"].split()) - len(sc["narration"].split()))
                > 2
            ):
                raise ValueError("Match Tenglish subtitles to the spoken words")
            sc["pause_after_sec"] = max(
                0, min(0.65, float(sc.get("pause_after_sec") or 0.1))
            )
    count = sum(len(s["narration"].split()) for s in rows)
    if not (36 <= count <= 82 if tiny else 34 <= count <= 62):
        raise ValueError(f"Wrong word count: {count}")
    if tiny and (
        not draft["guess_prompt"].strip()
        or not isinstance(draft["cheat_sheet"], list)
        or len(draft["cheat_sheet"]) != 3
        or not all(
            isinstance(x, str) and 4 <= len(x.strip()) <= 38
            for x in draft["cheat_sheet"]
        )
    ):
        raise ValueError("Need a prediction question and three concise summary bullets")
