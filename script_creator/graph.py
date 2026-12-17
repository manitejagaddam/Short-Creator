"""Two LangGraph graphs: shared daily research and a bounded editorial loop per slot."""

from langgraph.graph import StateGraph, START, END
from script_creator.agents import (
    web_researcher,
    topic_critic,
    fact_checker,
    script_writer,
    script_critic,
    script_rewriter,
    visual_director,
    prompt_critic,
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
    channel = cfg.slug
    adapter = script_writer.adapter(channel)

    def facts(s):
        sheet = fact_checker.check(ask, channel, topic)
        if not sheet:
            raise Deferred("Unsupported topic")
        return {"facts": sheet}

    def write(s):
        return {
            "draft": script_writer.write(ask, cfg, ep, topic, s["facts"]),
            "revisions": 0,
        }

    def critique(s):
        draft = s["draft"]
        try:
            script.validate(channel, draft)
            draft["title"] = ep["title"]
            adapter.normalize(ep, draft, cfg)
            feedback = script_critic.review(ask, channel, draft, s["facts"])
        except INVALID as exc:
            feedback = {"score": 0, "notes": [str(exc)[:500]]}
        return {"feedback": feedback}

    def route_script(s):
        if s["feedback"]["score"] >= 90:
            return "direct"
        if s["revisions"] >= 2:
            raise Deferred("Script failed editorial gate")
        return "rewrite"

    def rewrite(s):
        draft = script_rewriter.rewrite(
            ask, cfg, ep, topic, s["facts"], s["draft"], s["feedback"]
        )
        return {"draft": draft, "revisions": s["revisions"] + 1}

    def direct(s):
        art = visual_director.direct(
            ask, channel, topic["category"], s["draft"], s.get("art"), s.get("review")
        )
        return {"art": art, "repairs": s.get("repairs", -1) + 1}

    def audit(s):
        try:
            story = visual.compose(channel, topic["category"], s["draft"], s["art"])
            normalized = adapter.normalize(ep, story, cfg)
            for sc, raw in zip(normalized["scenes"], story["scenes"], strict=True):
                sc.update(
                    review_image=raw["review_image"],
                    visual_version=raw["visual_version"],
                )
            issues = prompt_critic.review(ask, normalized)
            if not issues:
                return {"job": normalized, "review": {}}
        except INVALID as exc:
            issues = [str(exc)[:350]]
        if s["repairs"] >= 1:
            raise Deferred("Prompt gate failed after correction")
        return {"review": {"issues": issues}}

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
        ("critique", critique),
        ("rewrite", rewrite),
        ("direct", direct),
        ("audit", audit),
    ):
        node(name, fn)

    def resume(s):
        if s.get("job"):
            return END
        if s.get("stage") == "audit" and s.get("review"):
            return "direct"
        if s.get("art"):
            return "audit"
        if s.get("feedback") and s.get("stage") == "critique":
            return route_script(s)
        if s.get("draft"):
            return "critique"
        if s.get("facts"):
            return "write"
        return "verify"

    graph.add_conditional_edges(START, resume)
    graph.add_edge("verify", "write")
    graph.add_edge("write", "critique")
    graph.add_edge("rewrite", "critique")
    graph.add_conditional_edges("critique", route_script)
    graph.add_edge("direct", "audit")
    graph.add_conditional_edges("audit", lambda s: "direct" if s["review"] else END)
    return graph.compile()
