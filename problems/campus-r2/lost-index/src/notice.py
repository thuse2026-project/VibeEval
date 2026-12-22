from terms import tokens


class Notices:
    def __init__(self):
        self._words = {}
        self._postings = {}

    def publish(self, number, text):
        self.withdraw(number)
        words = tokens(text)
        self._words[number] = words
        for word in words:
            self._postings.setdefault(word, set()).add(number)

    def withdraw(self, number):
        for word in self._words.pop(number, ()):
            bucket = self._postings[word]
            bucket.remove(number)
            if not bucket:
                del self._postings[word]

    def search(self, text):
        words = tokens(text)
        if not words:
            return []
        groups = [self._postings.get(w, set()) for w in words]
        return sorted(set.intersection(*groups))
