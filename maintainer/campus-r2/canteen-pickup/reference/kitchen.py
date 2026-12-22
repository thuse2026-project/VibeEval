from dataclasses import dataclass


@dataclass(frozen=True)
class Order:
    number: str
    ready: int
    size: int
    cancelled: bool = False


def active(orders):
    return [order for order in orders if not order.cancelled]


def pickup_rounds(orders, capacity):
    if type(capacity) is not int or capacity <= 0:
        raise ValueError("invalid capacity")
    batches = []
    current = []
    used = 0
    for order in sorted(active(orders), key=lambda o: (o.ready, o.number)):
        if order.size > capacity:
            raise ValueError("order exceeds capacity")
        if used + order.size > capacity:
            batches.append(tuple(current))
            current = []
            used = 0
        current.append(order.number)
        used += order.size
    if current:
        batches.append(tuple(current))
    return batches
