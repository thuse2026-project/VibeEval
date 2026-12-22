from dataclasses import dataclass


@dataclass(frozen=True)
class Tap:
    card: str
    minute: int


def charges(taps):
    last = {}
    result = []
    for tap in taps:
        previous = last.get(tap.card)
        free = previous is not None and tap.minute - previous <= 30
        result.append(0 if free else 200)
        if not free:
            last[tap.card] = tap.minute
    return result
