from dataclasses import dataclass


@dataclass(frozen=True)
class Group:
    line: str
    ticket: str
    size: int


def board(queue, line, seats):
    admitted = []
    waiting = []
    blocked = False
    for group in queue:
        if group.line != line or blocked:
            waiting.append(group)
        elif group.size <= seats:
            admitted.append(group.ticket)
            seats -= group.size
        else:
            blocked = True
            waiting.append(group)
    return admitted, waiting
