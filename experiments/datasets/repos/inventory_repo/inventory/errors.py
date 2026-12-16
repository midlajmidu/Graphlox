"""Domain errors for inventory reservation and order fulfillment."""

from __future__ import annotations


class InventoryError(Exception):
    """Base error for all inventory domain failures."""


class InsufficientStockError(InventoryError):
    """Raised when stock cannot cover requested quantity plus safety buffer."""

    def __init__(self, sku: str, requested: int, available: int) -> None:
        self.sku = sku
        self.requested = requested
        self.available = available
        super().__init__(f"SKU {sku!r}: requested {requested}, available {available}")


class UnknownSkuError(InventoryError):
    """Raised when an operation references an unregistered SKU."""

    def __init__(self, sku: str) -> None:
        self.sku = sku
        super().__init__(f"Unknown SKU: {sku!r}")
