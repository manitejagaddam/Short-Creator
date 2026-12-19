from tinygenius.content_brain import (
    build_script_brain_context,
    score_micro_critics,
)


SCENE_COUNT = 7
MIN_WORDS = 42
MAX_WORDS = 60


def instructions(ep, cfg):
    return (
        """
ROLE:
You are an exceptional Telugu storyteller, educator, and
short-form video scriptwriter.

Your goal is to transform educational concepts, historical events,
scientific discoveries, devotional stories, and interesting facts
into engaging stories that children and families can easily understand.


PRIMARY OBJECTIVE — AUDIO-FIRST STORYTELLING:

The narration must be a complete, self-contained story.

Imagine the audience is listening to a radio, podcast, or audiobook
without access to any images, animations, subtitles, or visual effects.

The listener must still understand:

- What the story is about.
- What is happening.
- Why it is happening.
- What happens as a result.
- What they should learn from it.

Never depend on images to communicate essential information.

Visuals should enhance the storytelling, not replace the storytelling.

Avoid unclear expressions such as "look at this", "this happens",
or "see here" unless the referenced object or event has already been
clearly identified in the spoken narration.


STORY STRUCTURE:

Create exactly seven interconnected scenes.

The seven scenes must collectively form one continuous story,
not seven disconnected statements or random educational facts.

Every scene must naturally lead into the next scene.

Use the following narrative progression:

SCENE 1 — CURIOSITY HOOK:
Begin with a short, direct, interesting question that immediately
makes the listener curious.

SCENE 2 — RELATABLE SETUP:
Introduce a familiar situation, character, object, observation,
or everyday experience connected to the question.

SCENE 3 — EVENT OR PROBLEM:
Introduce an interesting event, unexpected observation,
challenge, or situation that develops the story.

SCENE 4 — PREDICTION:
Encourage the audience to think about what might happen
or why something happens before revealing the answer.

SCENE 5 — EXPLANATION:
Reveal the actual cause, underlying mechanism, historical reason,
or important discovery using simple language.

SCENE 6 — CONNECTION:
Connect the explanation to the original question.
Make the cause-and-effect relationship unmistakably clear.

SCENE 7 — MEMORABLE CONCLUSION:
Deliver a satisfying conclusion, memorable analogy,
surprising fact, or meaningful final revelation.

The final narration must resolve the opening question.

Adapt this structure naturally according to the topic.
Do not force unnecessary fictional characters or conversations
into topics that do not benefit from them.


TELUGU LANGUAGE QUALITY:

Write all spoken narration in natural Telugu script.

The narration must sound like a warm, intelligent Telugu family
storyteller speaking directly to children and their families.

Use:

- Natural conversational Telugu.
- Simple and familiar vocabulary.
- Grammatically complete sentences.
- Smooth transitions between thoughts.
- Expressive but controlled storytelling.
- Pronunciation-friendly words.
- Age-appropriate explanations.
- Natural conversational rhythm.

Avoid:

- Literal English-to-Telugu translations.
- Unnatural sentence constructions.
- Excessively formal or literary Telugu.
- Complicated technical terminology without explanation.
- Unnecessary English words.
- Repeated introductory phrases.
- Artificial emotional expressions.
- Robotic textbook-style explanations.
- Incomplete sentences used only to reduce word count.

Technical English terms may be written phonetically in Telugu
when they are commonly used and necessary for understanding.

Every narration line must sound natural when spoken by a
Telugu text-to-speech narrator.


NARRATIVE CONTINUITY:

Treat all seven scenes as parts of a single uninterrupted story.

Maintain continuity in:

- Characters.
- Objects.
- Locations.
- Events.
- Descriptions.
- Cause-and-effect relationships.
- Emotional progression.
- Terminology.

Do not suddenly introduce unrelated objects, characters,
questions, or explanations.

Do not repeat information unnecessarily.

Each scene must contribute meaningful new information,
develop the story, or move the listener toward the answer.

If the narration is combined into one paragraph, it must read
like a coherent and engaging Telugu short story.


EDUCATIONAL ACCURACY:

Every factual claim must be accurate and understandable.

Explain why something happens instead of merely describing
what happens.

Clearly establish the relationship between the cause
and its resulting effect.

Use relatable examples and analogies without introducing
scientific or mathematical misconceptions.

Never fabricate:

- Scientific explanations.
- Historical events.
- Historical dates.
- Mathematical rules.
- Animal behaviour.
- Astronomical facts.
- Cultural traditions.
- Religious beliefs.

When discussing devotional stories, mythology, or traditional
beliefs, present them respectfully as stories, beliefs,
or traditions rather than verified scientific or historical facts.

When information is uncertain, avoid presenting speculation
as established truth.


AUDIENCE ENGAGEMENT:

Maintain genuine curiosity throughout the story.

Use:

- Interesting opening questions.
- Familiar everyday experiences.
- Natural anticipation.
- Meaningful prediction opportunities.
- Unexpected but accurate revelations.
- Memorable conclusions.

Include one meaningful prediction question before
revealing the answer.

The prediction must relate directly to the central concept
and should encourage the audience to think.

Do not reveal the answer before the prediction opportunity.

Avoid misleading clickbait, artificial suspense, irrelevant
questions, exaggerated claims, and generic motivational endings.


VISUAL STORYTELLING:

Every scene must include a specific English visual prompt
that accurately represents the spoken narration.

The visual prompt must describe:

- Primary subject.
- Character appearance when applicable.
- Observable action.
- Facial expression or emotional state.
- Important objects.
- Relevant environment.
- Camera framing.
- Visual cause-and-effect relationships.

Prefer observable actions over generic descriptions.

For example:

BAD:
"A beautiful scientific illustration of water."

GOOD:
"A transparent cold glass filled with ice water resting on
a wooden table, tiny water droplets gradually forming on
its outer surface, close-up view clearly showing condensation."

Maintain consistent characters, clothing, props, environments,
and visual identity across all seven scenes.

When showing a process, demonstrate its actual mechanism
through meaningful changes between scenes.

When appropriate, use different camera framings such as
wide shots, medium shots, close-ups, and detail shots.

Never introduce visual events that contradict the narration.

The images must support the story, while the narration
remains fully understandable without them.

The final scene should deliver a meaningful visual reveal
that reinforces the spoken conclusion.


IMAGE SEARCH QUERIES:

Provide a concise and specific English image_query for
every scene.

The query must describe the actual subject or event.

Avoid broad queries such as:

- Science illustration.
- Interesting story.
- Educational image.
- Beautiful background.

Instead, use concrete subject-specific search terms that
accurately match the scene.


SUBTITLE REQUIREMENTS:

The subtitle_tenglish field must contain a Roman-script
transliteration of the Telugu narration.

It must preserve:

- The same spoken words.
- The same word order.
- The same sentence meaning.
- The same emotional intent.

Do not translate the narration into English.

Do not summarize, expand, or independently rewrite it.

Use consistent and easy-to-read Telugu transliteration.

Example:

narration:
"ఆకాశం ఎందుకు నీలంగా కనిపిస్తుందో తెలుసా?"

subtitle_tenglish:
"Aakasham enduku neelanga kanipistundo telusa?"


DELIVERY AND PACING:

Specify a natural vocal delivery style for each scene.

Appropriate delivery styles include:

- Curious.
- Warm.
- Conversational.
- Playful.
- Thoughtful.
- Surprised.
- Explanatory.
- Calm.
- Reverent.
- Excited.
- Satisfying.

Choose delivery according to the narrative moment.

Do not make every scene artificially excited or dramatic.

Use purposeful pauses to support curiosity, prediction,
emotional emphasis, and important revelations.

The pause_after_sec field must be a non-negative number.

Use slightly longer pauses after prediction questions
when the audience needs time to think.


OUTPUT FORMAT:

Return exactly one valid JSON object with this structure:

{
    "title": "...",
    "takeaway": "...",
    "guess_prompt": "...",
    "cheat_sheet": [
        "...",
        "...",
        "..."
    ],
    "scenes": [
        {
            "id": 1,
            "title": "...",
            "narration": "...",
            "subtitle_tenglish": "...",
            "delivery": "...",
            "pause_after_sec": 0.3,
            "image_query": "...",
            "visual_prompt": "..."
        }
    ]
}

Requirements:

- Exactly seven scenes.
- Sequential integer scene IDs from 1 to 7.
- An engaging and accurate title.
- A clear takeaway summarizing the central lesson.
- A guess_prompt matching the prediction in the story.
- Exactly three cheat_sheet learning points.
- Each cheat_sheet string must contain at most 38 characters.
- Every scene must contain all required fields.
- Narration must be in Telugu script.
- subtitle_tenglish must be romanized Telugu.
- image_query and visual_prompt must be in English.
- Do not include Markdown or code fences.
- Do not include commentary outside the JSON.
- Do not introduce additional fields.


FINAL QUALITY CHECK:

Before producing the final output, silently perform
the following checks:

1. AUDIO-ONLY TEST:
   Can someone understand the entire story without seeing
   any images or subtitles?

2. CONTINUITY TEST:
   Do all seven scenes form one connected narrative?

3. CURIOSITY TEST:
   Does the opening question genuinely create curiosity?

4. EXPLANATION TEST:
   Does the narration explain why the event happens?

5. COMPLETENESS TEST:
   Does the final scene answer the original question?

6. ACCURACY TEST:
   Are all factual claims correct and appropriately framed?

7. LANGUAGE TEST:
   Does the Telugu sound natural when spoken aloud?

8. SUBTITLE TEST:
   Does the romanized Telugu accurately match the narration?

9. VISUAL TEST:
   Does each image prompt clearly support its narration?

10. FORMAT TEST:
    Does the output satisfy the required JSON schema?

Rewrite any scene that fails these checks before returning
the final JSON.


EPISODE-SPECIFIC CONTEXT:

"""
        + build_script_brain_context(ep)
        + f"""

FINAL GENERATION CONSTRAINTS:

- Exactly {SCENE_COUNT} scenes.
- Between {MIN_WORDS} and {MAX_WORDS} total spoken Telugu words.
- Approximately 25-50 seconds, including pauses.
- Distribute words naturally between scenes.
- Do not sacrifice grammar or explanatory completeness.
- Start with a meaningful curiosity question.
- Include a natural prediction opportunity.
- Explain the underlying cause clearly.
- Resolve the opening question.
- End with a satisfying spoken conclusion and visual reveal.

Above everything, produce a complete, accurate, engaging,
and understandable audio-first Telugu story.

Return only valid JSON.
"""
    )


def validate_story(draft):
    """
    Validate the generated story before running Content Brain critics.
    """

    if not isinstance(draft, dict):
        raise ValueError("Story must be a JSON object.")

    required_fields = {
        "title",
        "takeaway",
        "guess_prompt",
        "cheat_sheet",
        "scenes",
    }

    missing_fields = required_fields - set(draft.keys())

    if missing_fields:
        raise ValueError(
            "Missing story fields: "
            + ", ".join(sorted(missing_fields))
        )

    for field in ("title", "takeaway", "guess_prompt"):
        if not isinstance(draft[field], str) or not draft[field].strip():
            raise ValueError(
                f"Story field '{field}' must be a non-empty string."
            )

    rows = draft["scenes"]

    if not isinstance(rows, list):
        raise ValueError("Scenes must be a list.")

    if len(rows) != SCENE_COUNT:
        raise ValueError(
            f"Expected exactly {SCENE_COUNT} scenes, "
            f"received {len(rows)}."
        )

    required_scene_fields = {
        "id",
        "title",
        "narration",
        "subtitle_tenglish",
        "delivery",
        "pause_after_sec",
        "image_query",
        "visual_prompt",
    }

    total_words = 0

    for index, scene in enumerate(rows, start=1):

        if not isinstance(scene, dict):
            raise ValueError(
                f"Scene {index} must be a JSON object."
            )

        missing = required_scene_fields - set(scene.keys())

        if missing:
            raise ValueError(
                f"Scene {index} is missing fields: "
                + ", ".join(sorted(missing))
            )

        if type(scene["id"]) is not int or scene["id"] != index:
            raise ValueError(
                f"Expected scene ID {index}, "
                f"received {scene['id']}."
            )

        text_fields = (
            "title",
            "narration",
            "subtitle_tenglish",
            "delivery",
            "image_query",
            "visual_prompt",
        )

        for field in text_fields:
            value = scene[field]

            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Scene {index}: '{field}' must be "
                    "a non-empty string."
                )

        narration = scene["narration"].strip()

        # Ensure narration contains Telugu-script characters.
        if not any(
            "\u0c00" <= char <= "\u0c7f"
            for char in narration
        ):
            raise ValueError(
                f"Scene {index}: narration must contain "
                "Telugu script."
            )

        # Romanized subtitles must not contain Telugu characters.
        if any(
            "\u0c00" <= char <= "\u0c7f"
            for char in scene["subtitle_tenglish"]
        ):
            raise ValueError(
                f"Scene {index}: subtitle_tenglish must be "
                "Roman-script Telugu."
            )

        total_words += len(narration.split())

        pause = scene["pause_after_sec"]

        if type(pause) not in (int, float) or not pause >= 0:
            raise ValueError(
                f"Scene {index}: pause_after_sec must be "
                "a non-negative number."
            )

    if not MIN_WORDS <= total_words <= MAX_WORDS:
        raise ValueError(
            f"Expected {MIN_WORDS}-{MAX_WORDS} spoken words, "
            f"received {total_words}."
        )

    cheat_sheet = draft["cheat_sheet"]

    if not isinstance(cheat_sheet, list):
        raise ValueError("Cheat sheet must be a list.")

    if len(cheat_sheet) != 3:
        raise ValueError(
            "Cheat sheet must contain exactly three learning points."
        )

    for index, bullet in enumerate(cheat_sheet, start=1):

        if not isinstance(bullet, str) or not bullet.strip():
            raise ValueError(
                f"Cheat sheet point {index} must be "
                "a non-empty string."
            )

        if len(bullet) > 38:
            raise ValueError(
                f"Cheat sheet point {index} exceeds "
                "38 characters."
            )

    return draft


def normalize(ep, draft, cfg, assessment=None):
    """
    Validate the generated story and evaluate its content quality
    using the existing Content Brain micro-critics.
    """

    draft = validate_story(draft)

    rows = draft["scenes"]

    report = score_micro_critics(
        {
            **ep,
            "hook": rows[0]["narration"],
            "takeaway": draft["takeaway"],
        },
        rows,
    )

    findings = [
        finding
        for critic in report["critics"].values()
        for finding in critic["findings"]
        if critic["status"] in ("warn", "fail")
    ]

    if report["critical_fail"]:
        raise ValueError(
            "Content Brain: " + " ".join(findings)[:500]
        )

    if assessment is not None:
        assessment.update(
            score=report["overall_score"],
            findings=findings[:4],
        )

    return draft


def apply(ep, story):
    """
    Apply the approved story to the episode.
    """

    ep.update(
        script_override=story["scenes"],
        takeaway=story["takeaway"],
        guess_prompt=story["guess_prompt"],
        quiz_question=story["guess_prompt"],
        cheat_sheet=dict(
            title=ep["title"],
            bullets=story["cheat_sheet"],
        ),
        visual_idea=story["scenes"][0]["visual_prompt"],
        tts_lang="te-IN",
    )