"""Discount policy hierarchy."""

from __future__ import annotations

from billing.currency import round_cents


class DiscountPolicy:
    """Base pricing policy for invoice discounts."""

    def apply(self, subtotal: float) -> float:
        return round_cents(subtotal)


class PercentageDiscount(DiscountPolicy):
    """Applies a bounded percentage discount to an invoice subtotal."""

    def __init__(self, percent: float) -> None:
        if not (0.0 <= percent <= 100.0):
            raise ValueError(f"percent must be in [0, 100], got: {percent}")
        self.percent = percent

    def apply(self, subtotal: float) -> float:
        factor = 1.0 - (self.percent / 100.0)
        return round_cents(subtotal * factor)
