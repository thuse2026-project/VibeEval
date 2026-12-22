from dataclasses import dataclass


@dataclass(frozen=True)
class Claim:
    site: str
    ticket: str
    category: str
    resolved: bool


def counts(claims):
    latest = {(c.site, c.ticket): c for c in claims}
    totals = {}
    for c in latest.values():
        if not c.resolved:
            totals[c.category] = totals.get(c.category, 0) + 1
    return totals
