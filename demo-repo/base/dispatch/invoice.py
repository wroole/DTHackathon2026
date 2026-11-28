"""Invoice line summary (base)."""

from dispatch.models import Order


def invoice_shipping_label(order: Order) -> str:
    return "EXPRESS" if order.urgent else "STANDARD"
