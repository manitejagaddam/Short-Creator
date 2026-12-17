from script_creator.config import RUBRIC
from script_creator.agents.topic_critic import weighted


def review(ask, channel, draft, facts, assessment=None):
    report = ask(
        "independent senior script editor",
        "Evaluate the script critically against the evidence. Score each rubric dimension from 0 to 100. "
        "For Telugu educational narration evaluate dialogue as conversational delivery and questions to the viewer. "
        "Check the first second muted, dialogue aloud, escalation, payoff, claims, no exaggerated secrets, "
        "pronunciation and captions. Reject unsafe or unsupported claims. Fictional jokes need no citations. "
        "Return {safe:bool,supported:bool,scores:{...},notes:[{id,issue,fix}]}.",
        dict(
            channel=channel,
            script=draft,
            evidence=facts,
            rubric=RUBRIC[channel],
            channel_findings=(assessment or {}).get("findings", []),
        ),
    )
    valid = report.get("safe") is True and report.get("supported") is True
    return dict(
        score=weighted(report["scores"], RUBRIC[channel]) if valid else 0,
        notes=report.get("notes", [])[:12],
    )
