"""Deterministic story, source-order and illustration checks."""

import re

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
    if devotional:
        for sc in scenes:
            spoken = sc["narration"]
            combined = " ".join(str(sc.get(k) or "") for k in (
                "narration", "subtitle_tenglish", "image_prompt"))
            if re.search(r"\b(?:cow|earth|help|smile|idea|again|light|share|school|phone|video)\b", spoken, re.I) or re.search(
                r"\b(?:phones?|smartphones?|videos?|school|classroom|selfie|internet|laptop|cow-shaped earth|earth cow)\b|ఫోన్|వీడియో|స్కూల్", combined, re.I
            ):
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


def normalize_tenglish(draft):
    """Expand the compact writer contract without changing the spoken story."""
    scenes = draft.get("scenes")
    if not isinstance(scenes, list) or not scenes or not all(isinstance(s,dict) for s in scenes):
        return
    for i, scene in enumerate(scenes):
        scene.setdefault("title",str(draft.get("title") or "")[:60])
        scene.setdefault("delivery","warm and curious" if i==0 else "gentle storytelling")
        scene.setdefault("pause_after_sec",0.35)
        if not scene.get("subtitle_tenglish"):
            scene["subtitle_tenglish"]=scene.get("tenglish") or scene.get("romanized") or ""
    closing=scenes[-1].get("narration")
    draft.setdefault("takeaway",closing)
    draft.setdefault("guess_prompt","Tarvaata em jarigindo telusaa?")
    draft.setdefault("cheat_sheet",[s.get("subtitle_tenglish") for s in scenes[-2:]])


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
        if original and not is_unsafe_visual_prompt(original):
            continue
        voice = scene.get("narration")
        if not isinstance(voice, str) or not voice.strip() or is_unsafe_visual_prompt(voice):
            continue
        beat = scene.get("subtitle_tenglish") if tiny else voice
        if not isinstance(beat, str) or not beat.strip() or is_unsafe_visual_prompt(beat):
            continue
        style = "warm detailed Indian storybook illustration" if tiny else "expressive watercolor stick figures with bold ink outlines"
        prompt = (f"Vertical {framing[i % len(framing)]}, {style}. Illustrate this story moment: {beat[:260]}. "
                  "Maintain character appearance and location, visible gestures, soft directional light, no lettering.")
        if not is_unsafe_visual_prompt(prompt):
            scene["image_prompt"] = prompt
            scene["visual_prompt"] = prompt
            scene["image_query"] = beat[:90]
