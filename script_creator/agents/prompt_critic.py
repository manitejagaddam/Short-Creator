from script_creator.config import knowledge, PROMPT_TARGET


def review(ask, story):
    result = ask(
        "scene prompt critic",
        "Evaluate every shot for correct subject/form and markers, narration match, visual continuity, "
        "cultural and physical accuracy, distinct action, framing and caption space. "
        "Set correct=false for material errors in subject, action, safety or continuity. "
        "Use the score alone for stylistic improvements. Deity keys apply only when a deity is depicted. "
        "Fail generic humans posing as deities and missing or incorrect deity keys. "
        "Return {scenes:[{id:int,score:0-100,correct:bool,fix:string}]} in order.",
        dict(
            scenes=[
                {
                    key: scene[key]
                    for key in (
                        "id",
                        "narration",
                        "speaker",
                        "deity",
                        "visual_prompt",
                        "image_prompt",
                    )
                    if key in scene
                }
                for scene in story["scenes"]
            ],
            identities=knowledge("deity_bible")
            if any(s.get("deity") for s in story["scenes"])
            else {},
        ),
    )
    rows = result["scenes"]
    if [r["id"] for r in rows] != [s["id"] for s in story["scenes"]]:
        raise ValueError("Incomplete prompt audit")
    if any(
        type(r["score"]) not in (int, float) or not 0 <= r["score"] <= 100 for r in rows
    ):
        raise ValueError("Invalid shot score")
    return dict(
        score=min(r["score"] for r in rows),
        correct=all(r["correct"] is True for r in rows),
        issues=[
            r for r in rows if r["correct"] is not True or r["score"] < PROMPT_TARGET
        ],
    )
