"""Two LangGraph graphs: shared daily research and a bounded editorial loop per slot."""

import heapq
from copy import deepcopy
from langgraph.graph import StateGraph, START, END
from script_creator.config import SCRIPT_TARGET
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
            assessment = {}
            adapter.normalize(ep, draft, cfg, assessment)
            feedback = script_critic.review(ask, channel, draft, s["facts"], assessment)
        except Deferred:
            if not s.get("ranked_drafts"):
                raise
            return {"feedback": {"score": 0, "notes": []}, "revisions": 2}
        except INVALID as exc:
            feedback = {"score": 0, "notes": [str(exc)[:500]]}
        ranked = list(s.get("ranked_drafts", []))
        # A JSON-safe heap survives the Actions checkpoint. Ties prefer the
        # earlier draft. Zero represents a missing, unsafe or unsupported review.
        if feedback["score"] > 0:
            heapq.heappush(
                ranked, [-feedback["score"], s["revisions"], deepcopy(draft), feedback]
            )
        return {"feedback": feedback, "ranked_drafts": ranked}

    def route_script(s):
        if s["feedback"]["score"] >= SCRIPT_TARGET or s["revisions"] >= 2:
            return "select"
        return "rewrite"

    def select(s):
        if not s.get("ranked_drafts"):
            raise Deferred("No supported, valid script draft")
        _, revision, draft, feedback = s["ranked_drafts"][0]
        return dict(
            selected=True,
            draft=draft,
            feedback=feedback,
            revisions=revision,
            ranked_drafts=[],
        )

    def rewrite(s):
        try:
            draft = script_rewriter.rewrite(
                ask, cfg, ep, topic, s["facts"], s["draft"], s["feedback"]
            )
        except (Deferred, *INVALID):
            if not s.get("ranked_drafts"):
                raise
            return {"draft": None, "revisions": 2}
        return {"draft": draft, "revisions": s["revisions"] + 1}

    def best_art(ranked):
        return {
            "job": ranked[0][2],
            "prompt_score": -ranked[0][0],
            "review": {},
            "ranked_art": [],
        }

    def direct(s):
        # Reuse the writer's scene prompts when the selected story is complete.
        # Devotional scenes still need explicit deity keys from the director.
        if topic["category"] != "devotional" and not s.get("review"):
            try:
                rows = s["draft"]["scenes"]
                art = dict(
                    continuity="Keep the same cast, clothing, palette and recurring props throughout.",
                    reveal_id=max(1, len(rows)-1),
                    scenes=[dict(id=sc["id"], shot=sc.get("visual_prompt") or sc["image_prompt"],
                                 query=" ".join((sc.get("image_query") or "story scene").split()[:4]))
                            for sc in rows],
                )
                story = visual.compose(channel, topic["category"], s["draft"], art)
                return dict(job=adapter.normalize(ep, story, cfg), review={}, ranked_art=[])
            except INVALID:
                pass
        try:
            art = visual_director.direct(
                ask,
                channel,
                topic["category"],
                s["draft"],
                s.get("art"),
                s.get("review"),
            )
        except (Deferred, *INVALID):
            if not s.get("ranked_art"):
                raise
            return best_art(s["ranked_art"])
        return {"art": art, "repairs": s.get("repairs", -1) + 1}

    def audit(s):
        ranked = list(s.get("ranked_art", []))
        try:
            story = visual.compose(channel, topic["category"], s["draft"], s["art"])
            normalized = adapter.normalize(ep, story, cfg)
            for sc, raw in zip(normalized["scenes"], story["scenes"], strict=True):
                sc.update(
                    review_image=raw["review_image"],
                    visual_version=raw["visual_version"],
                )
            report = prompt_critic.review(ask, normalized)
            issues = report["issues"]
            if report["correct"] and report["score"] > 0:
                heapq.heappush(ranked, [-report["score"], s["repairs"], normalized])
        except Deferred:
            if not ranked:
                raise
            return best_art(ranked)
        except INVALID as exc:
            issues = [str(exc)[:350]]
        if ranked and (not issues or s["repairs"] >= 1):
            return best_art(ranked)
        if s["repairs"] >= 1:
            raise Deferred("Prompt gate failed after correction")
        return {"review": {"issues": issues}, "ranked_art": ranked}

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
        ("select", select),
        ("rewrite", rewrite),
        ("direct", direct),
        ("audit", audit),
    ):
        node(name, fn)

    def resume(s):
        if s.get("job"):
            return END
        if s.get("stage") == "audit" and s.get("review"):
            if s["review"].get("issues") == [
                "Unsafe, repeated, missing or out-of-order shot"
            ]:
                # Revalidate legacy camera terminology before requesting replacement art.
                return "audit"
            return "direct"
        if s.get("art"):
            return "audit"
        if s.get("selected"):
            return "direct"
        if s.get("ranked_drafts") and not s.get("draft"):
            return "select"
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
    graph.add_conditional_edges(
        "rewrite", lambda s: "select" if s["draft"] is None else "critique"
    )
    graph.add_edge("select", "direct")
    graph.add_conditional_edges("critique", route_script)
    graph.add_conditional_edges("direct", lambda s: END if s.get("job") else "audit")
    graph.add_conditional_edges("audit", lambda s: "direct" if s["review"] else END)
    return graph.compile()
