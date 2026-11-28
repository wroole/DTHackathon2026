"""Shipping carrier selection with duplicated rule (Patch B)."""

from dispatch.models import Order


def select_tier(order: Order) -> str:
    if order.urgent:
        return "courier"
    if order.total > 100:
        return "free"
    return "standard"
