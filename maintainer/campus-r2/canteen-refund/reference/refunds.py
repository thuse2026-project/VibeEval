class Sale:
    def __init__(self, paid):
        self._paid = dict(paid)
        self._back = dict.fromkeys(self._paid, 0)
        self._seen = set()

    def remaining(self, order):
        return self._paid[order] - self._back[order]

    def refund(self, order, request, cents):
        if order not in self._paid:
            raise KeyError(order)
        if type(cents) is not int or cents <= 0:
            raise ValueError("invalid amount")
        key = (order, request)
        if key in self._seen:
            return False
        if cents > self.remaining(order):
            raise ValueError("over refund")
        self._back[order] += cents
        self._seen.add(key)
        return True
