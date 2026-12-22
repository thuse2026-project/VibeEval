from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Item:
    number: str
    kind: str
    day: int
    tags: tuple[str, ...]
    collected: bool = False


def available(items):
    return [item for item in items if not item.collected]


def suggest(items, kind, day, tags, limit):
    if type(limit) is not int or limit < 0:
        raise ValueError("invalid limit")
    if not limit:
        return []

    def clean(values):
        return {value.strip().lower() for value in values if value.strip()}

    query = clean(tags)
    scores = []
    for item in available(items):
        distance = abs(item.day - day)
        if item.kind != kind or distance > 3:
            continue
        actual = clean(item.tags)
        overlap = len(query & actual)
        if overlap:
            score = Fraction(overlap, len(query | actual))
            scores.append((-score, distance, item.number))
    return [number for _, _, number in sorted(scores)[:limit]]
