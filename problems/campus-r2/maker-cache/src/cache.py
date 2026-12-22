from collections import OrderedDict
from settings import estimate, key


class Preview:
    def __init__(self, capacity):
        self.capacity = capacity
        self._cache = OrderedDict()
        self.renders = 0

    def show(self, model, options):
        k = key(model, options)
        if k in self._cache:
            self._cache.move_to_end(k)
        else:
            self.renders += 1
            self._cache[k] = estimate(options)
            if len(self._cache) > self.capacity:
                self._cache.popitem(last=False)
        return self._cache[k]

    def models(self):
        return tuple(k[0] for k in self._cache)
