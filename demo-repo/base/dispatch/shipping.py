"""Shipping carrier selection (base)."""

from dispatch.models import Order


def select_tier(order: Order) -> str:
    if order.urgent:
        return "courier"
    return "standard"
