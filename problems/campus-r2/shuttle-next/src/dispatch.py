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
    raise NotImplementedError
