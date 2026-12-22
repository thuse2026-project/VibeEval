from dataclasses import dataclass


@dataclass(frozen=True)
class Batch:
    material: str
    pieces: int
    per_sheet: int


def purchase(batches):
    required = {}
    for batch in batches:
        sheets = (batch.pieces + batch.per_sheet - 1) // batch.per_sheet
        required[batch.material] = required.get(batch.material, 0) + sheets
    return required
