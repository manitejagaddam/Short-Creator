from script_creator.validators.factual import supported
from script_creator.agents.web_researcher import sources


def check(ask, channel, topic):
    evidence = sources(topic)
    if not evidence:
        return []
    report = ask(
        "fact checker",
        "Check the premise against reliable excerpts. Prefer authoritative sources. "
        "For comedy check only the real-world inspiration, keep the rest fictional. "
        "Qualify traditions and legends, avoid unsupported numbers, reject unsafe or misleading topics. "
        "Return {verified:bool,facts:[{claim:string,disputed:bool,evidence:[{index:zero-based integer,quote:exact "
        "substring of excerpt >=16 characters}]}]}. Set disputed=true for contested or consequential facts and cite two independent sources. "
        "Include a safe analogy or suggested demonstration in the claim when useful.",
        dict(channel=channel, topic=topic, evidence=evidence),
    )
    return supported(report, evidence)
