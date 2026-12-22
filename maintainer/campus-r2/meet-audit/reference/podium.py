from dataclasses import dataclass


@dataclass(frozen=True)
class Jump:
    bib: str
    distance: int
    foul: bool = False


def ranking(jumps):
    marks = {}
    for jump in jumps:
        if not jump.foul:
            marks[jump.bib] = max(marks.get(jump.bib, 0), jump.distance)
    previous = None
    rank = 0
    result = []
    for bib, mark in sorted(marks.items(), key=lambda pair: (-pair[1], pair[0])):
        if mark != previous:
            rank = len(result) + 1
            previous = mark
        result.append((rank, bib, mark))
    return result
