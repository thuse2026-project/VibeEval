from dataclasses import dataclass
from itertools import permutations


@dataclass(frozen=True)
class Runner:
    bib: str
    first: int | None
    second: int | None
    third: int | None


def times(runner):
    return runner.first, runner.second, runner.third


def team(runners):
    best = None
    for a, b, c in permutations(runners, 3):
        legs = a.first, b.second, c.third
        if None in legs:
            continue
        candidate = sum(legs), (a.bib, b.bib, c.bib)
        if best is None or candidate < best:
            best = candidate
    return best
