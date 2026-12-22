from dataclasses import dataclass


@dataclass(frozen=True)
class Leg:
    team: str
    number: int
    seconds: int | None


def finish_times(events):
    times = {}
    for row in events:
        if row.number in (1, 2, 3):
            times.setdefault(row.team, {})[row.number] = row.seconds
    result = []
    for team, legs in times.items():
        if len(legs) == 3 and None not in legs.values():
            result.append((sum(legs.values()), team))
    return sorted(result)
