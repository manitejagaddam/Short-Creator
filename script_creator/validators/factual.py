def supported(report, evidence):
    if report.get("verified") is not True:
        return []
    facts = []
    for fact in report["facts"]:
        if (
            type(fact.get("disputed")) is not bool
            or not isinstance(fact.get("claim"), str)
            or not fact["claim"].strip()
        ):
            return []
        refs, hosts = [], set()
        for ref in fact["evidence"]:
            i, quote = ref["index"], ref["quote"].strip()
            if (
                type(i) is not int
                or not 0 <= i < len(evidence)
                or len(quote) < 16
                or quote not in evidence[i]["excerpt"]
            ):
                return []
            row = evidence[i]
            hosts.add(row["host"])
            refs.append(dict(url=row["url"], quote=quote))
        if not refs or (fact.get("disputed", True) and len(hosts) < 2):
            return []
        facts.append(dict(claim=fact["claim"], sources=refs))
    return facts
