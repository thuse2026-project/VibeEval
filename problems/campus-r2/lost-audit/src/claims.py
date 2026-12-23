from dataclasses import dataclass


@dataclass(frozen=True)
class Claim:
    site: str
    ticket: str
    category: str
    resolved: bool


def counts(claims):
    seen = set()
    totals = {}
    for c in claims:
        if c.ticket in seen:
            continue
        seen.add(c.ticket)
        if not c.resolved:
            totals[c.category] = totals.get(c.category, 0) + 1
    return totals
