from dataclasses import dataclass


@dataclass(frozen=True)
class Story:
    number: int
    day: int
    headline: str


def page(stories, limit, after=None):
    if type(limit) is not int or limit < 1:
        raise ValueError("invalid limit")
    ordered = sorted(stories, key=lambda s: (-s.day, s.number))
    if after is not None:
        day, number = after
        ordered = [s for s in ordered if (-s.day, s.number) > (-day, number)]
    rows = ordered[:limit]
    cursor = None
    if len(ordered) > limit:
        cursor = (rows[-1].day, rows[-1].number)
    return [s.headline for s in rows], cursor
