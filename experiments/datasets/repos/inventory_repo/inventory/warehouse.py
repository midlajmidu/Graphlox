"""Warehouse stock tracking and safety-buffer-enforced reservations."""

from __future__ import annotations

from inventory.errors import InsufficientStockError, UnknownSkuError
from inventory.policy import StockPolicy, TieredBufferPolicy


class WarehouseService:
    """Tracks SKU stock quantities and enforces StockPolicy safety buffers."""

    def __init__(
        self,
        initial_stock: dict[str, int],
        policy: StockPolicy | None = None,
    ) -> None:
        self._stock = dict(initial_stock)
        self._policy = policy or TieredBufferPolicy(default_buffer=2)

    def available_for_sale(self, sku: str) -> int:
        """Return stock available above the configured minimum safety buffer."""
        if sku not in self._stock:
            raise UnknownSkuError(sku)
        return max(0, self._stock[sku] - self._policy.minimum_buffer(sku))

    def reserve_stock(self, sku: str, quantity: int) -> int:
        """Reserve *quantity* units of *sku* while keeping the safety buffer intact."""
        if sku not in self._stock:
            raise UnknownSkuError(sku)
        if quantity <= 0:
            raise ValueError(f"quantity must be > 0, got: {quantity}")
        sellable = self.available_for_sale(sku)
        if quantity > sellable:
            raise InsufficientStockError(sku, quantity, sellable)
        self._stock[sku] -= quantity
        return self._stock[sku]

