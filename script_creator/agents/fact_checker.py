from script_creator.validators.factual import supported
from script_creator.agents.web_researcher import sources
from script_creator.state import Deferred


def check(ask, channel, topic):
    evidence = sources(topic)
    if not evidence:
        raise Deferred("No usable source excerpts")
    pinned = bool(topic.get("card"))
    citation = (
        "For each evidence item return only {index:0} for the first excerpt or {index:1} for the second if present. "
        "The exact quotation is attached by the caller. "
        if pinned
        else "Each evidence item must include index (zero-based integer) and quote (literal substring of excerpt >=16 characters including original punctuation). "
    )
    report = ask(
        "fact checker",
        "Check the premise against reliable excerpts. Prefer authoritative sources. "
        "For comedy verify only the factual background, never claim an invented gag actually happened. "
        "For a reference card verify the premise against its excerpt, ignoring fictional staging. "
        "Qualify traditions and legends, avoid unsupported numbers, reject unsafe or misleading topics. "
        "Return {verified:bool,facts:[{claim:string,disputed:bool,evidence:[...]}]}. "
        + citation
        + "Set disputed=true for contested or consequential facts and cite two independent sources. "
        "Keep invented analogies and staging out of the claims.",
        dict(channel=channel, topic=topic, evidence=evidence),
    )
    if report.get("verified") is not True:
        raise Deferred("Fact checker rejected premise")
    if pinned:
        for fact in report["facts"]:
            for ref in fact["evidence"]:
                i = ref.get("index")
                if type(i) is int and 0 <= i < len(evidence):
                    ref.setdefault("quote", evidence[i]["excerpt"])
                else:
                    raise Deferred("Invalid reference card index")
    facts = supported(report, evidence)
    if not facts:
        raise Deferred("Invalid quotation or insufficient independent evidence")
    return facts
