from dataclasses import dataclass


@dataclass(frozen=True)
class Hit:
    bib: str
    second: int


def crossings(hits, gap):
    previous = {}
    for hit in hits:
        last = previous.get(hit.bib)
        if last is None or hit.second - last >= gap:
            previous[hit.bib] = hit.second
            yield hit
