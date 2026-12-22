from dataclasses import dataclass


@dataclass(frozen=True)
class Runner:
    bib: str
    first: int | None
    second: int | None
    third: int | None


def times(runner):
    return runner.first, runner.second, runner.third


def team(runners):
    raise NotImplementedError
