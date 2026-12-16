"""Unit tests exercising the billing_demo invoice calculator."""

from __future__ import annotations

from billing.discounts import PercentageDiscount
from billing.invoice import InvoiceCalculator


def test_invoice_calculator_applies_percentage_discount() -> None:
    calc = InvoiceCalculator(policy=PercentageDiscount(10.0))
    summary = calc.calculate_total([50.0, 50.0], currency=" usd ")
    assert summary.currency == "USD"
    assert summary.subtotal == 100.0
    assert summary.total == 90.0
