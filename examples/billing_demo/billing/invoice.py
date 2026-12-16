"""Invoice calculation service combining currency normalization and discount policies."""

from __future__ import annotations

from dataclasses import dataclass

from billing.currency import normalize_currency, round_cents
from billing.discounts import DiscountPolicy, PercentageDiscount


@dataclass(frozen=True)
class InvoiceSummary:
    """Computed invoice total in a normalized currency."""

    currency: str
    subtotal: float
    total: float


class InvoiceCalculator:
    """Computes final invoice totals using an injectable discount policy."""

    def __init__(self, policy: DiscountPolicy | None = None) -> None:
        self._policy = policy or PercentageDiscount(0.0)

    def calculate_total(self, line_items: list[float], currency: str = "usd") -> InvoiceSummary:
        """Compute total across *line_items* after applying the configured discount policy."""
        norm_currency = normalize_currency(currency)
        subtotal = round_cents(sum(line_items))
        total = self._policy.apply(subtotal)
        return InvoiceSummary(currency=norm_currency, subtotal=subtotal, total=total)
