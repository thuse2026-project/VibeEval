from dataclasses import dataclass


@dataclass(frozen=True)
class Submission:
    student: str
    task: str
    revision: int
    points: int | None


def current(rows, student):
    selected = {}
    for row in rows:
        if row.student != student or row.points is None:
            continue
        old = selected.get(row.task)
        if old is None or row.revision > old.revision:
            selected[row.task] = row
    return {task: row.points for task, row in selected.items()}
