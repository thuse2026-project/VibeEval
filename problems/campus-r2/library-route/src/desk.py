from catalogue import index


class Desk:
    def __init__(self, rows):
        self.books = index(rows)
        self._held = {}
        self._events = []

    def hold(self, reader, raw):
        code = raw.strip().upper()
        book = self.books[code]
        owner = self._held.get(code)
        if owner is not None:
            return book if owner == reader else None
        self._held[code] = reader
        self._events.append(("hold", reader, code))
        return book

    def release(self, reader, code):
        if code not in self._held or self._held[code] != reader:
            return False
        del self._held[code]
        self._events.append(("release", reader, code))
        return True

    def available(self):
        return tuple(book for key, book in self.books.items() if key not in self._held)

    def events(self):
        return tuple(self._events)
