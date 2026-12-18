import re
from script_creator.config import RUBRIC, TINY
from script_creator.agents.topic_critic import weighted


def review(ask, channel, draft, facts, assessment=None):
    if channel == TINY:
        numbers = r"\d+(?:[.,]\d+)*"
        spoken = " ".join(scene["narration"] for scene in draft["scenes"])
        quotes = " ".join(
            source["quote"] for fact in facts for source in fact["sources"]
        )
        extra = set(re.findall(numbers, spoken)) - set(re.findall(numbers, quotes))
        if extra:
            return dict(
                score=0,
                notes=[
                    "Remove unsupported figures from narration: "
                    + ", ".join(sorted(extra))
                ],
            )
    report = ask(
        "independent senior script editor",
        "Reward a clear muted opening and a single visual payoff. Prefer prediction and observable evidence for Tiny Genius, escalating irony and a silent reaction for Zinker. Penalize repeated explanations. Evaluate the script critically against the evidence. Give each dimension an independent 0 to 100 score. "
        "For example, strong pacing might be 86. Do not divide by ten, apply weights or sum the scores. "
        "For Telugu educational narration evaluate dialogue as conversational delivery and questions to the viewer. "
        "Check whether the opening visual makes sense with sound off. Do not require a silent intro. "
        "Evaluate dialogue aloud, escalation, payoff, claims, no exaggerated secrets, "
        "pronunciation and captions. Reject unsafe or unsupported claims. Fictional jokes need no citations. "
        "If any fact is inaccurate or lacks evidence, set supported=false even if the main premise is true. "
        "Return {safe:bool,supported:bool,scores:{...},notes:[{id,issue,fix}]}.",
        dict(
            channel=channel,
            script=draft,
            evidence=facts,
            rubric=list(RUBRIC[channel]),
            channel_findings=(assessment or {}).get("findings", []),
        ),
    )
    valid = report.get("safe") is True and report.get("supported") is True
    return dict(
        score=weighted(report["scores"], RUBRIC[channel]) if valid else 0,
        notes=report.get("notes", [])[:12],
    )
