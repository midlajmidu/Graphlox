"""Currency normalization and rounding utilities."""

from __future__ import annotations


def normalize_currency(code: str) -> str:
    """Normalize an ISO-4217 currency code to uppercase."""
    cleaned = code.strip().upper()
    if len(cleaned) != 3:
        raise ValueError(f"Invalid currency code: {code!r}")
    return cleaned


def round_cents(amount: float) -> float:
    """Round a monetary amount to two decimal places."""
    return round(float(amount), 2)
