from script_creator.config import knowledge


def review(ask, story):
    result = ask(
        "scene prompt critic",
        "Evaluate every shot for correct subject/form and markers, narration match, visual continuity, "
        "cultural and physical accuracy, distinct action, framing and caption space. "
        "Fail generic humans posing as deities and missing or incorrect deity keys. "
        "Return {scenes:[{id:int,score:0-100,correct:bool,fix:string}]} in order.",
        dict(scenes=story["scenes"], identities=knowledge("deity_bible")),
    )
    rows = result["scenes"]
    if [r["id"] for r in rows] != [s["id"] for s in story["scenes"]]:
        raise ValueError("Incomplete prompt audit")
    return [r for r in rows if r["correct"] is not True or not 90 <= r["score"] <= 100]
