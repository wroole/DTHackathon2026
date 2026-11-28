"""Delivery pricing calculation (base)."""

from dispatch.models import Order


def delivery_fee(order: Order) -> float:
    return 15.0 if order.urgent else 5.0
