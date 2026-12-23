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
        raise NotImplementedError
