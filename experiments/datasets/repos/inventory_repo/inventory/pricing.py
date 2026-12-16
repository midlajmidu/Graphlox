"""Tiered pricing and currency rounding helpers."""

from __future__ import annotations

TIER_DISCOUNTS: dict[str, float] = {
    "standard": 0.0,
    "silver": 0.05,
    "gold": 0.12,
}


def round_money(value: float) -> float:
    """Round a monetary value to two decimal places."""
    return round(float(value), 2)


class PricingEngine:
    """Computes discounted line totals for customer tiers."""

    def compute_line_total(self, quantity: int, unit_price: float, tier: str = "standard") -> float:
        """Compute total price for *quantity* units after customer *tier* discount."""
        if quantity <= 0:
            raise ValueError(f"quantity must be > 0, got: {quantity}")
        rate = TIER_DISCOUNTS.get(tier.lower(), 0.0)
        gross = quantity * unit_price
        return round_money(gross * (1.0 - rate))

