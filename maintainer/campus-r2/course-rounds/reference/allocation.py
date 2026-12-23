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
    if any(type(n) is not int or n < 0 for n in capacity.values()):
        raise ValueError("invalid capacity")
    rows = list(bids)
    result = {bid.student: None for bid in rows}
    if len(result) != len(rows):
        raise ValueError("duplicate student")
    left = capacity.copy()
    for rank in range(max((len(bid.choices) for bid in rows), default=0)):
        for bid in rows:
            if result[bid.student] is not None or rank >= len(bid.choices):
                continue
            code = bid.choices[rank]
            if left.get(code, 0) > 0:
                result[bid.student] = code
                left[code] -= 1
    return result
