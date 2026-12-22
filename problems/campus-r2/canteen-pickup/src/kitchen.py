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
    raise NotImplementedError
