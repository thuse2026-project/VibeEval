class Stock:
    def __init__(self, inventory):
        self._counts = dict(inventory)

    def snapshot(self):
        return self._counts.copy()

    def move(self, source, target, copies):
        if type(copies) is not int or copies <= 0 or source == target:
            raise ValueError("invalid transfer")
        if source not in self._counts or target not in self._counts:
            raise KeyError("unknown branch")
        if self._counts[source] < copies:
            raise ValueError("insufficient stock")
        self._counts[source] -= copies
        self._counts[target] += copies
        return self._counts[source], self._counts[target]
