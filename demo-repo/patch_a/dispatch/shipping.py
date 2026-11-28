"""Shipping carrier selection using centralized rule (Patch A)."""

from dispatch.models import Order
from dispatch.rules import qualifies_free_delivery


def select_tier(order: Order) -> str:
    if order.urgent:
        return "courier"
    if qualifies_free_delivery(order):
        return "free"
    return "standard"
