from dataclasses import dataclass


@dataclass(frozen=True)
class Reading:
    machine: str
    value: int


def usage(readings):
    previous = 0
    result = {}
    for row in readings:
        diff = max(0, row.value - previous)
        result[row.machine] = result.get(row.machine, 0) + diff
        previous = row.value
    return result
