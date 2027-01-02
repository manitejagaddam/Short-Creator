"""Validate and repair individual story acts before committing illustrations."""

import copy
import re


def _spoken_scene_ok(narration, subtitle):
    return (
        len(narration.split()) >= 3
        and len(subtitle.split()) >= 3
        and bool(re.search(r"[\u0c00-\u0c7f]", narration))
    )


def _oversized_act(part):
    # Reserve at least 24 words for each of the eight closing scenes.
    return sum(len(sc["narration"].split()) for sc in part["scenes"]) > 304


def _ending_instruction(previous):
    prior = sum(len(sc["narration"].split()) for sc in previous)
    minimum, maximum = max(24, 350 - prior), 800 - prior
    target = min(maximum, max(160, minimum + 16))
    return (
        f"Acts 1 and 2 already contain {prior} spoken words. Write {minimum} to {maximum} words "
        f"across the 8 closing narrations. Aim for {target} total, about {target // 8} per scene. "
        "Use two short sentences per scene. Count only narration. Develop consequences "
        "with verified details, without filler. Each cheat_sheet line must be at most 60 characters."
    )


def _ending_word_defect(previous, ending):
    prior = sum(len(sc["narration"].split()) for sc in previous)
    count = sum(len(sc["narration"].split()) for sc in ending)
    if 350 <= prior + count <= 800:
        return ""
    return f"Act 3 had {count} spoken words. " + _ending_instruction(previous)


def _validate_long_act_part(part, act):
    if not isinstance(part, dict):
        return None, "response_not_object"
    act_scenes = part.get("scenes")
    if (
        not isinstance(act_scenes, list)
        or not 7 <= len(act_scenes) <= 12
        or not all(isinstance(s, dict) for s in act_scenes)
    ):
        return None, "scenes_must_be_7_to_12_objects"
    cleaned_scenes = []
    for idx, sc in enumerate(act_scenes, 1):
        narr = sc.get("narration")
        sub = sc.get("subtitle_tenglish")
        title_raw = sc.get("title", "")
        if not isinstance(narr, str) or not narr.strip():
            return None, f"scene_{idx}_missing_narration"
        if not isinstance(sub, str) or not sub.strip():
            return None, f"scene_{idx}_missing_subtitle_tenglish"
        if not _spoken_scene_ok(narr, sub):
            return None, f"scene_{idx}_needs_Telugu_narration_and_matching_subtitle_min_three_words_each"
        if title_raw is not None and not isinstance(title_raw, str):
            return None, f"scene_{idx}_invalid_title"
        cleaned_scenes.append(
            {
                "title": (title_raw or "").strip(),
                "narration": narr.strip(),
                "subtitle_tenglish": sub.strip(),
            }
        )
    if act == 2:
        q = part.get("quiz")
        if not isinstance(q, str) or not q.strip():
            return None, "missing_quiz"
    if act == 3:
        cs = part.get("cheat_sheet")
        if (
            not isinstance(cs, list)
            or not 2 <= len(cs) <= 4
            or not all(isinstance(line, str) and 0 < len(line.strip()) <= 60 for line in cs)
        ):
            return None, "invalid_cheat_sheet"
    return {
        "scenes": cleaned_scenes,
        "quiz": part["quiz"].strip() if act == 2 else "",
        "cheat_sheet": [line.strip() for line in part["cheat_sheet"]] if act == 3 else [],
    }, None


def normalize_act_response(part, act):
    """Accept unambiguous field aliases only. Validation still runs on every scene."""
    if not isinstance(part, dict):
        return part
    if "scenes" not in part:
        nested = part.get(f"act_{act}")
        if isinstance(nested, dict):
            part = {**part, **nested}
        elif isinstance(nested, list):
            part = {**part, "scenes": nested}
    if not isinstance(part.get("scenes"), list):
        return part
    result = copy.deepcopy(part)
    for scene in result["scenes"]:
        if isinstance(scene, dict) and "subtitle_tenglish" not in scene:
            for alias in ("subtitle_tinglish", "tenglish_subtitle", "subtitle_roman_telugu"):
                if alias in scene:
                    scene["subtitle_tenglish"] = scene[alias]
                    break
    if act == 2 and "quiz" not in result:
        result["quiz"] = result.get("quiz_question")
    if act == 3 and "cheat_sheet" not in result:
        result["cheat_sheet"] = result.get("cheatSheet")
    return result


def _repair_field(part, act, defect, previous):
    """Use the existing retry for a small patch only if everything else passes."""
    match = re.fullmatch(r"scene_(\d+)_missing_subtitle_tenglish", defect)
    weak = re.fullmatch(
        r"scene_(\d+)_needs_Telugu_narration_and_matching_subtitle_min_three_words_each", defect
    )
    if weak:
        index = int(weak[1]) - 1
        field = "scenes"
        instruction = (
            f"Rewrite only scene {index + 1} of the supplied sequence. Preserve meaning. "
            "Return a one-item scenes array with title, narration in Telugu script and "
            "matching subtitle_tenglish in Roman Telugu, each spoken line at least three words."
        )
        data = part["scenes"]
    elif match:
        index = int(match[1]) - 1
        field = "subtitle_tenglish"
        instruction = "Transliterate this narration into lowercase Roman Telugu, at least three words."
        data = part["scenes"][index]["narration"]
    elif defect in ("missing_quiz", "invalid_cheat_sheet"):
        index = None
        field = "quiz" if act == 2 else "cheat_sheet"
        instruction = (
            "Repeat the spoken quiz from scene 4 as a short question."
            if act == 2
            else "Summarize only these scenes in three short Tenglish strings, each at most 60 characters."
        )
        data = [s["narration"] for s in part["scenes"]]
    else:
        return None

    def apply(reply):
        updated = copy.deepcopy(part)
        if weak:
            scenes = reply.get("scenes")
            if isinstance(scenes, list) and len(scenes) == 1:
                updated["scenes"][index] = scenes[0]
            return updated
        target = updated if index is None else updated["scenes"][index]
        target[field] = reply.get(field)
        return updated

    # A probe never enters a checkpoint or the model context.
    probe = ["a", "b"] if field == "cheat_sheet" else "a b c"
    if weak:
        # Validate the surrounding sequence without inventing a replacement line.
        probe = [next((s for i, s in enumerate(data) if i != index), {})]
    checked, _ = _validate_long_act_part(apply({field: probe}), act)
    if not checked or (act < 3 and _oversized_act(checked)):
        return None
    if act == 3 and _ending_word_defect(previous, checked["scenes"]):
        return None
    prompt = f"Previous output defect: {defect}. Return only a JSON object with key {field}. {instruction}"
    return prompt, data, apply
