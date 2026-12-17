from script_creator.validators.factual import supported
from script_creator.agents.web_researcher import sources
from script_creator.state import Deferred


def check(ask, channel, topic):
    evidence = sources(topic)
    if not evidence:
        raise Deferred("No usable source excerpts")
    report = ask(
        "fact checker",
        "Check the premise against reliable excerpts. Prefer authoritative sources. "
        "For comedy verify only the factual background, never claim an invented gag actually happened. "
        "For a reference card verify the premise against its excerpt, ignoring fictional staging. "
        "Qualify traditions and legends, avoid unsupported numbers, reject unsafe or misleading topics. "
        "Return {verified:bool,facts:[{claim:string,disputed:bool,evidence:[{index:zero-based integer,quote:exact "
        "substring of excerpt >=16 characters}]}]}. Set disputed=true for contested or consequential facts and cite two independent sources. "
        "Copy quotes literally, including punctuation. Keep invented analogies and staging out of the claims.",
        dict(channel=channel, topic=topic, evidence=evidence),
    )
    if report.get("verified") is not True:
        raise Deferred("Fact checker rejected premise")
    facts = supported(report, evidence)
    if not facts:
        raise Deferred("Invalid quotation or insufficient independent evidence")
    return facts
