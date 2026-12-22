from dataclasses import dataclass


@dataclass(frozen=True)
class Piece:
    code: str
    length: int


def total(pieces):
    return sum(p.length for p in pieces)


def cutting_plan(pieces, bar, kerf):
    if type(bar) is not int or bar <= 0 or type(kerf) is not int or kerf < 0:
        raise ValueError("invalid dimensions")
    groups = []
    remaining = []
    for piece in sorted(pieces, key=lambda p: (-p.length, p.code)):
        if piece.length > bar:
            raise ValueError("oversized piece")
        needed = piece.length + kerf
        for i, free in enumerate(remaining):
            if free >= needed:
                groups[i].append(piece.code)
                remaining[i] -= needed
                break
        else:
            groups.append([piece.code])
            remaining.append(bar - piece.length)
    return [(tuple(group), free) for group, free in zip(groups, remaining)]
