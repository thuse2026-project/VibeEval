import re


def tokens(text):
    return frozenset(re.findall(r"[a-z0-9]+", text.lower()))
