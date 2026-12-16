"""Stock buffer and replenishment policy contracts."""

from __future__ import annotations


class StockPolicy:
    """Base safety-buffer policy for warehouse reservations."""

    def minimum_buffer(self, sku: str) -> int:
        del sku
        return 0


class TieredBufferPolicy(StockPolicy):
    """Maintains a fixed safety buffer for critical SKUs and a default buffer otherwise."""

    def __init__(self, default_buffer: int = 2, critical_skus: set[str] | None = None) -> None:
        self.default_buffer = default_buffer
        self.critical_skus = set(critical_skus or ())

    def minimum_buffer(self, sku: str) -> int:
        if sku in self.critical_skus:
            return self.default_buffer * 3
        return self.default_buffer

