"""Deterministic story, source-order and illustration checks."""

import re

from core.shared.scene_prompt import compact
from core.shared.web_search import is_unsafe_visual_prompt
from core.story_text import key


class StoryRevision(ValueError):
    """A specific editorial issue that the same writer can repair."""


def check_verse_order(scenes, reference):
    labels = {int(n) for n in re.findall(r"^(\d+)(?:-\d+)?\. ", reference, re.M)}
    previous = 0
    for scene in scenes or []:
        raw = str(scene.get("source_verse", "")) if isinstance(scene, dict) else ""
        number = int(raw) if re.fullmatch(r"[0-9]{1,4}", raw) else 0
        if number not in labels or number < previous:
            raise StoryRevision("Use source_verse numbers from this part only, in chronological order.")
        previous = number


DEVOTIONAL_FORBIDDEN_VISUAL_RE = re.compile(
    r"\b(?:phones?|smartphones?|videos?|school|classroom|selfie|internet|laptop|cow-shaped earth|earth cow)\b|ఫోన్|వీడియో|స్కూల్",
    re.I,
)


def check_narration(scenes, tiny, devotional=False):
    lines = [key(sc["narration"]).strip(" .!?") for sc in scenes]
    if tiny:
        # Numbered copies of the same sentence do not advance a story.
        lines = [re.sub(r"\s+\d+$", "", line) for line in lines]
    if len(set(lines)) < len(lines) - 1:
        raise StoryRevision(
            "Replace repeated lines with new choices, reactions and a payoff."
        )
    if (
        any(
            re.match(
                r"^(?:maindoodle|calmfriend|hyperfriend|narrator|friend|me|అమ్మ|నాన్న):",
                line,
            )
            for line in lines
        )
        or sum(line.startswith(('"', "“", "‘")) for line in lines) >= 2
    ):
        raise StoryRevision(
            "One narrator only. Convert all quoted conversation to indirect speech."
        )
    if tiny:
        # Reject translated fragments in the writer's existing revision pass.
        # A familiar loanword is fine. No minimum English word count.
        for sc in scenes:
            voice = sc["narration"]
            english = re.findall(r"[A-Za-z]+", voice)
            if (not re.search(r"[అ-హ]", voice)
                    or re.search(r"[\u0900-\u097f]|[A-Za-z][\u0c00-\u0c7f]|[\u0c00-\u0c7f][A-Za-z]", voice)
                    or len(english) > 2 or len(english) * 3 > len(voice.split())
                    or re.search(r"\b(?:they|tried|together|clever|briefly|deeper|stronger|explain|again|without)\b", voice, re.I)):
                raise StoryRevision(
                    "Retell the whole thought in simple spoken Telugu. Write names in Telugu script. "
                    "Remove English clauses and word-for-word substitutions. Match the Roman caption."
                )
            if re.search(r"(?:^|\s)(?:చూసి|అనుకుని|వెళ్లి|కానీ)[.…\s]*$", voice.strip()):
                raise StoryRevision(
                    "Finish the sentence with a living verb or softly told result instead of stopping on చూసి, అనుకుని, వెళ్లి or కానీ."
                )
    if devotional:
        for sc in scenes:
            spoken = sc["narration"]
            combined = " ".join(str(sc.get(k) or "") for k in (
                "narration", "subtitle_tenglish", "image_prompt"))
            if re.search(r"\b(?:cow|earth|help|smile|idea|again|light|share|school|phone|video)\b", spoken, re.I) or DEVOTIONAL_FORBIDDEN_VISUAL_RE.search(combined):
                raise StoryRevision("Remove modern props and forced English. Use natural spoken Telugu and source events only.")
        return
    if tiny:
        return
    from zinker.story_voice import review

    edit = review([sc["narration"] for sc in scenes])
    if edit:
        raise StoryRevision(edit)
    if sum(line.startswith("my friend ") for line in lines) >= 3:
        raise StoryRevision(
            "Tell one connected third-person story without repetitive my friend sentences."
        )


_TENGLISH_DIACRITICS = str.maketrans({
    "ā": "a", "ī": "i", "ū": "u", "ē": "e", "ō": "o",
    "Ā": "a", "Ī": "i", "Ū": "u", "Ē": "e", "Ō": "o",
    "ṭ": "t", "ḍ": "d", "ṇ": "n", "ṅ": "n", "ñ": "n",
    "ṣ": "sh", "ś": "sh", "ṛ": "r", "ḷ": "l", "ḥ": "h",
    "Ṭ": "t", "Ḍ": "d", "Ṇ": "n", "Ṅ": "n", "Ñ": "n",
    "Ṣ": "sh", "Ś": "sh", "Ṛ": "r", "Ḷ": "l", "Ḥ": "h",
})


def _clean_tenglish_line(text):
    cleaned = " ".join(str(text or "").translate(_TENGLISH_DIACRITICS).split())
    if not cleaned:
        return ""
    # Use natural lowercase Roman Telugu for the spoken subtitle track.
    # (preserves true uppercase acronyms like ISRO, NASA, TV).
    words = []
    for word in cleaned.split():
        alpha = re.sub(r"[^A-Za-z]", "", word)
        if len(alpha) >= 2 and alpha.isupper():
            words.append(word)
        else:
            words.append(word.lower())
    return " ".join(words)


def _ensure_end_punctuation(text):
    cleaned = " ".join(str(text or "").split())
    if cleaned and cleaned[-1] not in ".?!…":
        cleaned += "."
    return cleaned


def normalize_tenglish(draft):
    """Expand the compact writer contract without changing the spoken story."""
    scenes = draft.get("scenes")
    if not isinstance(scenes, list) or not scenes or not all(isinstance(s, dict) for s in scenes):
        return
    for i, scene in enumerate(scenes):
        scene.setdefault("title", str(draft.get("title") or "")[:60])
        scene.setdefault("delivery", "warm and curious" if i == 0 else "gentle storytelling")
        raw_pause = scene.get("pause_after_sec")
        try:
            pause_val = float(raw_pause) if raw_pause is not None else 0.35
        except (TypeError, ValueError):
            pause_val = 0.35
        scene["pause_after_sec"] = round(max(0.30, min(0.65, pause_val)), 2)
        if isinstance(scene.get("narration"), str) and scene["narration"].strip():
            scene["narration"] = _ensure_end_punctuation(scene["narration"])
        sub = scene.get("subtitle_tenglish") or scene.get("tenglish") or scene.get("romanized") or ""
        scene["subtitle_tenglish"] = _ensure_end_punctuation(_clean_tenglish_line(sub)) if sub else ""
    closing = scenes[-1].get("narration")
    draft.setdefault("takeaway", closing)
    draft.setdefault("guess_prompt", "Tarvaata em jarigindo telusaa?")
    draft.setdefault("cheat_sheet", [s.get("subtitle_tenglish") for s in scenes[-2:]])


def repair_visuals(draft, tiny):
    """Discard rejected art directions. Rebuild only from a safe, complete story beat."""
    if not isinstance(draft, dict) or not isinstance(draft.get("scenes"), list):
        return
    framing = ("wide establishing view", "eye-level portrait", "close view of the key prop",
               "side view", "over-the-shoulder view", "low camera view",
               "expressive reaction portrait", "wide final composition")
    for i, scene in enumerate(draft["scenes"]):
        if not isinstance(scene, dict):
            continue
        original = scene.get("image_prompt") or scene.get("visual_prompt")
        has_original = isinstance(original, str) and bool(original.strip())
        if has_original and not is_unsafe_visual_prompt(original):
            continue
        voice = scene.get("narration")
        beat = scene.get("subtitle_tenglish") if tiny else voice
        style = "warm Indian picture book art" if tiny else "watercolor stick figures, bold ink"
        head = f"{framing[i % len(framing)].capitalize()}, {style}: "
        tail = ". Visible gestures, soft directional light."
        safe_beat = (
            beat
            if isinstance(voice, str) and voice.strip() and not is_unsafe_visual_prompt(voice)
            and isinstance(beat, str) and beat.strip() and not is_unsafe_visual_prompt(beat)
            else ""
        )
        fallback_beat = (
            "quiet storybook moment with expressive characters and calm background"
            if tiny
            else "expressive character pause in an everyday setting"
        )
        prompt = ""
        if safe_beat:
            short_beat = compact(safe_beat, max(0, 260 - len(head) - len(tail)))
            if short_beat:
                candidate = f"{head}{short_beat}{tail}"
                if not is_unsafe_visual_prompt(candidate):
                    prompt = candidate
        if not prompt and not has_original:
            short_fallback = compact(fallback_beat, max(0, 260 - len(head) - len(tail)))
            prompt = f"{head}{short_fallback}{tail}"
        if prompt and not is_unsafe_visual_prompt(prompt):
            scene["image_prompt"] = prompt
            scene["visual_prompt"] = prompt
            scene["image_query"] = (safe_beat or str(draft.get("title") or fallback_beat))[:90]
