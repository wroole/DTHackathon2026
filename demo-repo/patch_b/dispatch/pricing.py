"""Delivery pricing calculation with duplicated rule (Patch B)."""

from dispatch.models import Order


def delivery_fee(order: Order) -> float:
    if order.urgent:
        return 15.0
    if order.total > 100:
        return 0.0
    return 5.0
