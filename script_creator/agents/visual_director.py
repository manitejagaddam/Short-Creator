from script_creator.config import TINY, knowledge

DIRECTOR_TOKEN_BUDGET = 2400
MAX_CONTINUITY_CHARS = 160


def _get_styles(channel):
    if channel == TINY:
        return {**knowledge("historical_visuals"), **knowledge("science_visuals")}
    return knowledge("stickman_visuals")


def _select_style(channel, category, styles):
    if channel == TINY:
        return styles.get(category, styles)
    # Keep astronaut/helmet rules strictly isolated to Zinker space episodes.
    return styles.get("space" if category == "space" else "style", styles)


def _director_instructions(channel, category, scene_ids):
    if channel == TINY:
        shot_len = (
            "25-40 words (compact so the full deity identity anchor fits cleanly without truncation)"
            if category == "devotional"
            else "25-55 words"
        )
        channel_block = (
            "TINY GENIUS ART DIRECTION:\n"
            "- Lead with one visible action and the state of its prop. Preserve screen direction and light across cuts. Warm, family-safe painterly storybook realism with authentic Indian homes, courtyards, temples, schools, nature, or cosmic wonder.\n"
            "- Devotional scenes: choose exact deity keys from supplied `deities` whenever the deity appears (else ''); preserve sacred dignity and traditional iconography; do not duplicate details already locked in the deity anchor. Never substitute a human for a deity — for unlisted deities, depict sacred symbolic settings, glowing lamps, lotus petals, or divine radiance only.\n"
            "- Science/history/everyday scenes: show physical cause-and-effect visibly (light rays, shadows, water ripples, steam, tools, scale comparisons) rather than abstract concepts. Never draw mascot overlays."
        )
    else:
        shot_len = "25-55 words"
        channel_block = (
            "ZINKER ART DIRECTION: Make the visual joke legible through eye direction, hand contact and a consistent prop. Preserve each accessory on its owner.\n"
            "- Crisp, high-contrast 2D doodle stickman comedy designed to read in 0.3s on mobile: bold silhouettes, uncluttered backgrounds, exaggerated brows/eyes/mouth/sweat drops/motion lines, clear hero-prop scale and comic physics.\n"
            "- Lock consistent anonymous role shapes and recurring props across scenes. Zero realistic humans, zero proper names, and zero astronaut suits/helmets unless category is 'space'."
        )

    return (
        "ROLE: Senior storyboard director & text-to-image prompt supervisor for vertical 9:16 Shorts.\n"
        "Read the ENTIRE story before designing any frame so lighting, props, emotions, and visual callbacks lock together.\n\n"
        "OUTPUT SCHEMA (one valid JSON object, no markdown/commentary):\n"
        "{continuity:string, reveal_id:int, scenes:[{id:int, shot:string, query:string, deity:string}]}\n"
        f"- Preserve exact input scene IDs {scene_ids} in order.\n"
        "- Set `reveal_id` to the exact ID of the payoff/reveal beat where the viewer's question or joke flips.\n"
        f"- `continuity` (<={MAX_CONTINUITY_CHARS} chars): lock recurring cast (age/role/clothes/colors), hero prop material/color, setting, time of day, and light direction/temperature.\n\n"
        "SHOT CRAFT (make every frame render cleanly in Flux/image-gen):\n"
        f"- Each English `shot` is {shot_len}: ONE frozen decisive moment (never two sequential actions joined by 'then').\n"
        "- Include: (1) concrete subject + exact pose/hand placement, (2) unmistakable facial reaction matching the spoken emotion, (3) one hero object or physical evidence proving the beat, (4) foreground/midground/background depth, (5) camera framing using the word 'view', and (6) directional light using the word 'streaming' plus color contrast against uncluttered lower-quarter caption space.\n"
        "- Cinematic progression: build visually (hook -> setup -> rising tension/clue -> tight reaction -> reveal payoff -> clean close). Alternate shot distance/angle between consecutive scenes (wide / medium / close-up / low-angle / over-the-shoulder / top-down) — never repeat framing twice in a row and never paraphrase narration verbatim.\n"
        "- Describe only what IS visible (positive phrasing). Never bake text, letters, numbers, labels, speech bubbles, subtitles, logos, or watermarks into the scene.\n"
        "- `query`: 2-4 plain English concrete nouns/actions for stock fallback (e.g. 'child prism sunlight desk', never abstract themes); empty string allowed only if unnecessary.\n\n"
        f"{channel_block}"
    )


def direct(ask, channel, category, draft, previous=None, feedback=None):
    """Generate one complete visual storyboard in a single LLM pass.

    `previous` and `feedback` stay in the signature for backward compatibility
    and are intentionally ignored.
    """
    styles = _get_styles(channel)
    story = dict(
        title=draft.get("title"),
        scenes=[
            {
                key: scene[key]
                for key in (
                    "id",
                    "narration",
                    "speaker",
                    "visual_prompt",
                    "image_prompt",
                )
                if key in scene
            }
            for scene in draft["scenes"]
        ],
    )
    scene_ids = [scene["id"] for scene in story["scenes"]]
    deities = (
        knowledge("deity_bible")
        if channel == TINY and category == "devotional"
        else {}
    )
    payload = dict(
        category=category,
        rules=knowledge("storytelling_rules"),
        style=_select_style(channel, category, styles),
        deities=deities,
        story=story,
    )
    return ask(
        "director",
        _director_instructions(channel, category, scene_ids),
        payload,
        DIRECTOR_TOKEN_BUDGET,
    )
