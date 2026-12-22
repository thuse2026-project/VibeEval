from dataclasses import dataclass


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
    raise NotImplementedError
