"""Boundary-tested suite (Patch A)."""

from dispatch.invoice import invoice_shipping_label
from dispatch.models import Order
from dispatch.pricing import delivery_fee
from dispatch.shipping import select_tier


def test_free_delivery_boundary() -> None:
    below = Order(total=99.99)
    at_limit = Order(total=100.0)
    above = Order(total=100.01)
    assert select_tier(below) == "standard"
    assert select_tier(at_limit) == "standard"
    assert select_tier(above) == "free"
    assert delivery_fee(at_limit) == 5.0
    assert delivery_fee(above) == 0.0
    assert invoice_shipping_label(at_limit) == "STANDARD"
    assert invoice_shipping_label(above) == "FREE"
