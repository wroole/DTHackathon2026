"""Base test suite."""

from dispatch.invoice import invoice_shipping_label
from dispatch.models import Order
from dispatch.pricing import delivery_fee
from dispatch.shipping import select_tier


def test_base_dispatch() -> None:
    standard = Order(total=50.0, urgent=False)
    express = Order(total=50.0, urgent=True)
    assert select_tier(standard) == "standard"
    assert select_tier(express) == "courier"
    assert delivery_fee(standard) == 5.0
    assert delivery_fee(express) == 15.0
    assert invoice_shipping_label(express) == "EXPRESS"
