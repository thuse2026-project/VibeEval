from dataclasses import dataclass


@dataclass(frozen=True)
class Trip:
    line: str
    minute: int
    bus: str


@dataclass(frozen=True)
class Closure:
    line: str
    start: int
    end: int


def timetable(trips, line):
    return sorted((trip for trip in trips if trip.line == line),
                  key=lambda trip: (trip.minute, trip.bus))


def next_bus(trips, closures, line, now):
    if type(now) is not int or now < 0:
        raise ValueError("invalid minute")
    blocked = tuple(c for c in closures if c.line == line)
    choices = []
    for trip in timetable(trips, line):
        departure = now + (trip.minute - now) % 1440
        if not any(c.start <= departure < c.end for c in blocked):
            choices.append((departure, trip.bus))
    return min(choices, default=None)
