from dataclasses import dataclass


@dataclass(frozen=True)
class Book:
    code: str
    title: str
    shelf: str


def index(rows):
    entries = {}
    for raw, title, shelf in rows:
        code = raw.strip().upper()
        if not code or not title.strip():
            continue
        entries[code] = Book(code, title.strip(), shelf)
    return entries
