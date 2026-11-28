"""Weak test suite (Patch B): passes CI, misses boundary at 100, has empty test."""

from dispatch.invoice import invoice_shipping_label
from dispatch.models import Order
from dispatch.pricing import delivery_fee
from dispatch.shipping import select_tier


def test_free_delivery_large_order() -> None:
    large = Order(total=250.0)
    small = Order(total=20.0)
    assert select_tier(large) == "free"
    assert select_tier(small) == "standard"
    assert delivery_fee(large) == 0.0
    assert delivery_fee(small) == 5.0


def test_invoice_smoke() -> None:
    invoice_shipping_label(Order(total=250.0))
