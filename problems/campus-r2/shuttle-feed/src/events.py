from dataclasses import dataclass


@dataclass(frozen=True)
class Update:
    route: str
    stop: str
    seq: int
    eta: int | None


def latest(rows):
    chosen = {}
    for event in rows:
        key = (event.route, event.stop)
        previous = chosen.get(key)
        if previous is None or event.seq > previous.seq:
            chosen[key] = event
    return tuple(chosen.values())
