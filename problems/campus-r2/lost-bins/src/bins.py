class Bins:
    def __init__(self, labels):
        self._bins = dict.fromkeys(labels, [])

    def store(self, label, item):
        if item in self._bins[label]:
            raise ValueError("duplicate")
        self._bins[label].append(item)

    def items(self, label):
        return self._bins[label]

    def take(self, label):
        if not self._bins[label]:
            return None
        return self._bins[label].pop(0)
