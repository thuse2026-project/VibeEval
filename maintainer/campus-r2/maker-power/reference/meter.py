from dataclasses import dataclass


@dataclass(frozen=True)
class Reading:
    machine: str
    value: int


def usage(readings):
    previous = {}
    result = {}
    for row in readings:
        last = previous.get(row.machine, 0)
        diff = row.value - last if row.value >= last else row.value
        result[row.machine] = result.get(row.machine, 0) + diff
        previous[row.machine] = row.value
    return result
