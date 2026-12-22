from dataclasses import dataclass


@dataclass(frozen=True)
class Draft:
    title: str
    tags: tuple[str, ...]


def draft(title, tags):
    return Draft(title.strip(), tuple(dict.fromkeys(tags)))
