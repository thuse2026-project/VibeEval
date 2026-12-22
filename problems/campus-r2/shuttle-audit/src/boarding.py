from dataclasses import dataclass


@dataclass(frozen=True)
class Group:
    line: str
    ticket: str
    size: int


def board(queue, line, seats):
    admitted = []
    waiting = []
    for group in queue:
        if group.line != line:
            waiting.append(group)
        elif group.size <= seats:
            admitted.append(group.ticket)
            seats -= 1
        else:
            waiting.append(group)
    return admitted, waiting
