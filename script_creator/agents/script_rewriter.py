from script_creator.agents.script_writer import write


def rewrite(ask, cfg, ep, topic, facts, draft, feedback):
    return write(
        ask,
        cfg,
        ep,
        topic,
        facts,
        prior=draft if feedback["score"] >= 80 else None,
        feedback=feedback,
    )
