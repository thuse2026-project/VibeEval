from events import latest


class Board:
    def __init__(self):
        self._state = ()
        self._revision = 0

    def accept(self, batch):
        candidate = latest((*self._state, *batch))
        if candidate != self._state:
            self._state = candidate
            self._revision += 1
        return self._revision

    def arrivals(self, stop, now):
        choices = [(u.eta - now, u.route) for u in self._state
                   if u.stop == stop and u.eta is not None and u.eta >= now]
        return sorted(choices)

    def snapshot(self):
        return self._revision, self._state
