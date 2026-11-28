"""Delivery pricing calculation using centralized rule (Patch A)."""

from dispatch.models import Order
from dispatch.rules import qualifies_free_delivery


def delivery_fee(order: Order) -> float:
    if qualifies_free_delivery(order) and not order.urgent:
        return 0.0
    return 15.0 if order.urgent else 5.0
