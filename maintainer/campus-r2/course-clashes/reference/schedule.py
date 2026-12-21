from dataclasses import dataclass


@dataclass(frozen=True)
class Lesson:
    course: str
    weekday: int
    weeks: frozenset[int]
    start: int
    end: int


def clashes(first, second):
    if first.weekday != second.weekday:
        return False
    if first.weeks.isdisjoint(second.weeks):
        return False
    return first.start < second.end and second.start < first.end


def insert(plan, candidate):
    if any(clashes(other, candidate) for other in plan):
        raise ValueError("time conflict")
    return (*plan, candidate)
