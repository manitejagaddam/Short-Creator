from zinker import story_engine as engine
from zinker.name_scrub import scrub_episode_overrides


def context(ep, cfg):
    return engine.build_generation_context(
        ep, ep["runtime_mode"], channel_cfg=cfg, allow_network_context=False
    )


def instructions(ep, cfg):
    system, prompt = engine._build_generation_prompts(
        ep, None, ep["runtime_mode"], channel_cfg=cfg, gen_ctx=context(ep, cfg)
    )
    return (
        system
        + " "
        + prompt
        + " Exactly 8-10 beats. 40-62 spoken English words. Make the punchline visible before explaining anything."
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
