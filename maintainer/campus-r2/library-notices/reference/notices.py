from dataclasses import dataclass


@dataclass(frozen=True)
class Loan:
    copy: str
    reader: str
    due: int
    returned: bool = False


class Circulation:
    def __init__(self, loans):
        self._loans = tuple(loans)

    def outstanding(self):
        return tuple(loan for loan in self._loans if not loan.returned)

    def notices(self, today, horizon):
        if any(type(n) is not int or n < 0 for n in (today, horizon)):
            raise ValueError("expected non-negative integers")
        grouped = {}
        for loan in sorted(self.outstanding(), key=lambda x: (x.reader, x.due, x.copy)):
            if loan.due <= today + horizon:
                grouped.setdefault(loan.reader, []).append((loan.copy, loan.due - today))
        return grouped
