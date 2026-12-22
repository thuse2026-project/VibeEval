from menu import load


class Cart:
    def __init__(self, rows):
        self.menu = load(rows)
        self.lines = []

    def add(self, code, units=1):
        if units <= 0:
            raise ValueError("units")
        dish = self.menu[code]
        if self.lines and self.lines[-1][0] == dish:
            self.lines[-1] = dish, self.lines[-1][1] + units
        else:
            self.lines.append((dish, units))

    def refresh(self, rows):
        self.menu = load(rows)

    def quote(self):
        return sum(dish.price * units for dish, units in self.lines)

    def receipt(self):
        return tuple((d.code, d.price, qty) for d, qty in self.lines)
