from script_creator.config import TINY, knowledge


def direct(ask, channel, category, draft, previous=None, feedback=None):
    # Single-pass visual direction: `previous` and `feedback` are retained in the
    # signature only for backward compatibility and are intentionally ignored.
    styles = (
        {**knowledge("historical_visuals"), **knowledge("science_visuals")}
        if channel == TINY
        else knowledge("stickman_visuals")
    )
    # The shot planner needs spoken text and staging, not subtitle, audio
    # timing, or renderer metadata repeated in every scene.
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
    shot_guide = (
        "Each English shot is 25-40 words for devotional scenes (so the full deity anchor fits the image provider) "
        "and 25-55 words otherwise: one distinct visible action, camera framing, facial reaction, "
        "spatial context and physical evidence of that beat."
        if channel == TINY
        else "Each English shot is 25-55 words: one distinct visible action, camera framing, facial reaction, "
        "spatial context and physical evidence of that beat."
    )
    return ask(
        "director",
        "Read the complete episode before storyboarding. Return {continuity:string, reveal_id:int, "
        "scenes:[{id:int,shot:string,query:string,deity:string}]}. Continuity is a compact English "
        "description of the same cast, clothing, colors, recurring props, world and light, <=140 characters. "
        f"{shot_guide} No baked words. Query is 2-4 English search words. "
        "Use exact deity keys when visible, otherwise empty string. For unlisted deities use symbolic "
        "settings only. Never substitute a human. Include a recognizable deity in "
        "devotional stories. For comedy use stickman cast and preserve role attributes. "
        "Use 'view' for camera framing and 'streaming' for light. Never draw a mascot overlay.",
        dict(
            category=category,
            rules=knowledge("storytelling_rules"),
            style=styles.get(category, styles),
            deities=knowledge("deity_bible") if channel == TINY else {},
            story=story,
        ),
        3200,
    )
