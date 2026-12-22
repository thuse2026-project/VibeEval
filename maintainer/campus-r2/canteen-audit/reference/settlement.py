from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    cents: int
    count: int
    eligible: bool


def payable(lines, coupon):
    total = sum(line.cents * line.count for line in lines)
    subtotal = sum(line.cents * line.count for line in lines if line.eligible)
    if subtotal >= 1500:
        return total - min(coupon, subtotal)
    return total
