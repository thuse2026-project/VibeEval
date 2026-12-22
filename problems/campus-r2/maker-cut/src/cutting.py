from dataclasses import dataclass


@dataclass(frozen=True)
class Piece:
    code: str
    length: int


def total(pieces):
    return sum(p.length for p in pieces)


def cutting_plan(pieces, bar, kerf):
    raise NotImplementedError
