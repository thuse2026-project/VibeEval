from draft import draft


class Editor:
    def __init__(self, title, tags=()):
        self.past = []
        self.current = draft(title, tags)
        self.future = []

    def save(self, title, tags=()):
        new = draft(title, tags)
        if new == self.current:
            return False
        self.past.append(self.current)
        self.current = new
        self.future.clear()
        return True

    def undo(self):
        if not self.past:
            return False
        self.future.append(self.current)
        self.current = self.past.pop()
        return True

    def redo(self):
        if not self.future:
            return False
        self.past.append(self.current)
        self.current = self.future.pop()
        return True
