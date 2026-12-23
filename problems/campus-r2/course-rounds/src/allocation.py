from dataclasses import dataclass


@dataclass(frozen=True)
class Bid:
    student: str
    choices: tuple[str, ...]


def demand(bids):
    counts = {}
    for bid in bids:
        for code in set(bid.choices):
            counts[code] = counts.get(code, 0) + 1
    return counts


def allocate(capacity, bids):
    raise NotImplementedError
