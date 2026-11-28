"""Invoice summary with duplicated rule and complex untested helper (Patch B)."""

from dispatch.models import Order


def invoice_shipping_label(order: Order) -> str:
    if order.urgent:
        return "EXPRESS"
    if order.total > 100:
        return "FREE"
    return "STANDARD"


def compute_invoice_surcharge(order: Order) -> float:
    """Complex untested surcharge function for CRAP + no_coverage demo."""
    surcharge = 0.0
    if order.weight_kg > 20 and order.urgent:
        surcharge += 12.0
    elif order.weight_kg > 10:
        surcharge += 4.0
    if order.vip and order.total > 100:
        surcharge -= 2.0
    elif order.total < 20:
        surcharge += 3.0
    if surcharge < 0:
        return 0.0
    return surcharge
