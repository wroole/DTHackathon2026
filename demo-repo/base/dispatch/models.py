"""Orders & delivery domain models."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Order:
    total: float
    urgent: bool = False
    weight_kg: float = 1.0
    vip: bool = False
