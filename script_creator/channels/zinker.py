from zinker import story_engine as engine
from zinker.name_scrub import scrub_episode_overrides


def context(ep, cfg):
    return engine.build_generation_context(
        ep, ep["runtime_mode"], channel_cfg=cfg, allow_network_context=False
    )


def instructions(ep, cfg):
    ctx = context(ep, cfg)
    framework = ctx.get("hook_framework") or "cold_open"
    formula = ctx.get("frameworks", {}).get(framework, {}).get("formula", "")
    return (
        "Write original Indian college stickman comedy in natural spoken English. "
        "Exactly 8-10 rapid scenes, 40-62 spoken words total. Start mid-action with a visual contradiction. "
        "Use at least two speakers with first-person dialogue, two 2-5 word reactions, and three escalating attempts. "
        "End on a surprising spoken callback to the first prop. No moral or spoken call to action. "
        "No proper names or accessory descriptions in speech, captions, titles or badges. "
        "Use only MainDoodle, CalmFriend and HyperFriend for speaker IDs. "
        "Each image_prompt needs 22+ words of distinct watercolor stickman staging, action, expression and camera angle. "
        "No lettering. Use bubble helmets and a space setting for space comedy. "
        "Return {title,hook,hook_framework,comment_cta,end_card_text,scenes:[{id,name,speaker,narration,"
        "on_screen_text,delivery,camera_motion,transition,duration_hint,pause_after_sec,image_prompt}]}. "
        "Use 1.8-2.6 seconds per beat, short captions (<=3 words), varied camera motion and cuts. "
        f"Mode {ep['runtime_mode']}. Hook {framework}: {formula}. "
        f"Avoid repeating these openers: {ctx.get('recent_openers', [])[-4:]}. "
        f"Avoid these cliches: {ctx.get('banned_cliches', [])[:12]}."
    )


def normalize(ep, draft, cfg, assessment=None):
    ctx = context(ep, cfg)
    story = engine._normalize_v2_story(draft, ep, ctx=ctx)
    report = engine.score_v2_script(story, ep, ctx=ctx)
    engine._assert_story_nameless(story)
    if not report["brand_safe"]:
        raise ValueError("Zinker critic: " + " ".join(report["findings"])[:500])
    if assessment is not None:
        assessment.update(
            score=report["overall_score"], findings=report["findings"][:4]
        )
    story["hook_framework"] = (
        ctx.get("hook_framework") or ep.get("sunday_target_hook") or "cold_open"
    )
    return story


def apply(ep, story):
    ep.update(
        story_override=story,
        hook_framework=story["hook_framework"],
        hook_line=story["hook"],
        lesson=story["lesson"],
        comment_cta=story["comment_cta"],
        end_card_text=story["end_card_text"],
        problem=story["hook"],
        escalation=[s["narration"] for s in story["scenes"][1:-1]],
        twist=story["scenes"][-1]["narration"],
        next_tease="",
    )
    scrub_episode_overrides(ep)
