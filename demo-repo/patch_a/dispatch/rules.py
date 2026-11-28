"""Centralized delivery rules (Patch A)."""

from dispatch.models import Order

FREE_DELIVERY_THRESHOLD = 100.0


def qualifies_free_delivery(order: Order) -> bool:
    return order.total > FREE_DELIVERY_THRESHOLD
