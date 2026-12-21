from dataclasses import dataclass


@dataclass(frozen=True)
class Return:
    reader: str
    copy: str
    late_days: int


def line_fee(days):
    if days <= 2:
        return 0
    return min(600, days * 50)


def invoice(records, reader):
    total = 0
    for record in records:
        if record.reader == reader:
            total += line_fee(record.late_days)
    return min(600, total)
