"""Two linear LangGraph graphs: shared daily research and a single-pass editorial chain."""

from langgraph.graph import StateGraph, START, END
from script_creator.agents import (
    web_researcher,
    topic_critic,
    fact_checker,
    script_writer,
    visual_director,
)
from script_creator.validators import script, visual
from script_creator.state import CreativeState, Deferred

INVALID = (ValueError, KeyError, TypeError, AttributeError, IndexError)


def research_graph(ask, channel, now, context, save):
    def research(s):
        rows = s.get("candidates") or web_researcher.research(channel, now)
        save(candidates=rows)
        return {"candidates": rows}

    def rank(s):
        choices = topic_critic.select(ask, channel, s["candidates"], **context)
        save(selection=choices)
        return {"selection": choices}

    graph = StateGraph(CreativeState)
    graph.add_node("research", research)
    graph.add_node("rank", rank)
    graph.add_edge(START, "research")
    graph.add_edge("research", "rank")
    graph.add_edge("rank", END)
    return graph.compile()


def editorial_graph(ask, cfg, ep, topic, save):
    """Single-pass editorial chain: verify -> write -> direct -> END."""
    channel = cfg.slug
    adapter = script_writer.adapter(channel)

    def facts(s):
        sheet = fact_checker.check(ask, channel, topic)
        if not sheet:
            raise Deferred("Unsupported topic")
        return {"facts": sheet}

    def write(s):
        draft = script_writer.write(ask, cfg, ep, topic, s["facts"])
        script.validate(channel, draft)
        draft["title"] = ep["title"]
        assessment = {}
        normalized = adapter.normalize(ep, draft, cfg, assessment)
        score = float(assessment.get("score", 0))
        notes = list(assessment.get("findings") or [])
        return {
            "draft": normalized,
            "assessment": {"score": score, "findings": notes},
            "feedback": {"score": score, "notes": notes},
            "selected": True,
            "revisions": 0,
        }

    def _compose_and_score(draft, art):
        story = visual.compose(channel, topic["category"], draft, art)
        assessment = {}
        normalized = adapter.normalize(ep, story, cfg, assessment)
        for sc, raw in zip(normalized["scenes"], story["scenes"], strict=True):
            sc.update(
                review_image=raw["review_image"],
                visual_version=raw["visual_version"],
            )
            if "deity" in raw:
                sc["deity"] = raw["deity"]
        return normalized, assessment

    def _finish_direct(s, art, normalized, assessment):
        prev = s.get("assessment") or {}
        prev_fb = s.get("feedback") or {}
        score = float(assessment.get("score", prev.get("score", prev_fb.get("score", 0))))
        notes = list(assessment.get("findings", prev.get("findings", prev_fb.get("notes", []))))
        return {
            "art": art,
            "job": normalized,
            "assessment": {"score": score, "findings": notes},
            "feedback": {"score": score, "notes": notes},
            "repairs": 0,
            "review": {},
        }

    def direct(s):
        draft = s["draft"]
        # Reuse existing art from a legacy checkpoint without another LLM call.
        if s.get("art"):
            try:
                normalized, assessment = _compose_and_score(draft, s["art"])
                return _finish_direct(s, s["art"], normalized, assessment)
            except INVALID:
                pass
        # Non-devotional episodes reuse writer's scene prompts first; devotional
        # episodes go straight to the visual director for deity bible keys.
        if topic["category"] != "devotional":
            try:
                rows = draft["scenes"]
                art = dict(
                    continuity="Keep the same cast, clothing, palette and recurring props throughout.",
                    reveal_id=max(1, len(rows) - 1),
                    scenes=[
                        dict(
                            id=sc["id"],
                            shot=sc.get("visual_prompt") or sc["image_prompt"],
                            query=" ".join((sc.get("image_query") or "story scene").split()[:4]),
                        )
                        for sc in rows
                    ],
                )
                normalized, assessment = _compose_and_score(draft, art)
                return _finish_direct(s, art, normalized, assessment)
            except INVALID:
                pass
        art = visual_director.direct(ask, channel, topic["category"], draft)
        normalized, assessment = _compose_and_score(draft, art)
        return _finish_direct(s, art, normalized, assessment)

    graph = StateGraph(CreativeState)

    # Persist the last completed stage and sanitized creative payloads, never transport responses.
    def node(name, fn):
        def run(s):
            result = fn(s)
            save(name, result)
            return result

        graph.add_node(name, run)

    for name, fn in (
        ("verify", facts),
        ("write", write),
        ("direct", direct),
    ):
        node(name, fn)

    def resume(s):
        stage = s.get("stage")
        if s.get("job"):
            return END
        # Gracefully map legacy loop checkpoint stages onto the linear chain.
        if stage == "audit":
            if s.get("draft"):
                return "direct"
            return "write" if s.get("facts") else "verify"
        if stage in ("critique", "rewrite", "select", "write", "direct"):
            if s.get("draft") and s.get("facts"):
                return "direct"
            return "write" if s.get("facts") else "verify"
        if s.get("draft") and s.get("facts"):
            return "direct"
        if s.get("facts"):
            return "write"
        return "verify"

    graph.add_conditional_edges(
        START,
        resume,
        {"verify": "verify", "write": "write", "direct": "direct", END: END},
    )
    graph.add_edge("verify", "write")
    graph.add_edge("write", "direct")
    graph.add_edge("direct", END)
    return graph.compile()
