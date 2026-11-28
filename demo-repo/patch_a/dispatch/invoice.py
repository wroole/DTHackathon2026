"""Invoice line summary using centralized rule (Patch A)."""

from dispatch.models import Order
from dispatch.rules import qualifies_free_delivery


def invoice_shipping_label(order: Order) -> str:
    if order.urgent:
        return "EXPRESS"
    if qualifies_free_delivery(order):
        return "FREE"
    return "STANDARD"
