class Bins:
    def __init__(self, labels):
        self._bins = {label: [] for label in labels}

    def store(self, label, item):
        if item in self._bins[label]:
            raise ValueError("duplicate")
        self._bins[label].append(item)

    def items(self, label):
        return self._bins[label].copy()

    def take(self, label):
        if not self._bins[label]:
            return None
        return self._bins[label].pop(0)
