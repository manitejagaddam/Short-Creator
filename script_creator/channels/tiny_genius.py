from tinygenius.content_brain import build_script_brain_context, score_micro_critics


def instructions(ep, cfg):
    return (
        "A warm Telugu family storyteller. Write 7-8 rapid scenes, 48-82 spoken words, 4-9 per scene, "
        "25-50 seconds. Start with a direct curiosity question. Show cause and effect visually, let kids "
        "predict mid-story, reveal a concrete answer and end on a memorable analogy or a related question. "
        "Telugu script narration, word-matched romanized subtitle_tenglish. Describe traditions as stories. "
        "Return {title, takeaway, guess_prompt, cheat_sheet:[three short strings <=38 characters], scenes:"
        "[{id,title,narration,subtitle_tenglish,delivery,pause_after_sec,image_query,visual_prompt}]}. "
        "Give a specific English action sketch per scene. "
        + build_script_brain_context(ep)
        + " For this daily batch use exactly seven scenes, 42-60 words. Close on a visual reveal."
    )


def normalize(ep, draft, cfg, assessment=None):
    rows = draft["scenes"]
    report = score_micro_critics(
        {**ep, "hook": rows[0]["narration"], "takeaway": draft["takeaway"]}, rows
    )
    findings = [
        f
        for c in report["critics"].values()
        for f in c["findings"]
        if c["status"] in ("warn", "fail")
    ]
    if report["critical_fail"]:
        raise ValueError("Content Brain: " + " ".join(findings)[:500])
    if assessment is not None:
        assessment.update(score=report["overall_score"], findings=findings[:4])
    return draft


def apply(ep, story):
    ep.update(
        script_override=story["scenes"],
        takeaway=story["takeaway"],
        guess_prompt=story["guess_prompt"],
        quiz_question=story["guess_prompt"],
        cheat_sheet=dict(title=ep["title"], bullets=story["cheat_sheet"]),
        visual_idea=story["scenes"][0]["visual_prompt"],
        tts_lang="te-IN",
    )
