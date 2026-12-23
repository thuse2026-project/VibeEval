from dataclasses import dataclass


@dataclass(frozen=True)
class Dish:
    code: str
    price: int


def load(rows):
    menu = {}
    for code, price in rows:
        if price >= 0:
            menu[code] = Dish(code, price)
    return menu
