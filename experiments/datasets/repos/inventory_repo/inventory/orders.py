"""Order fulfillment orchestrating warehouse, pricing, and audit services."""

from __future__ import annotations

from dataclasses import dataclass

from inventory.audit import AuditEvent, AuditLog
from inventory.pricing import PricingEngine
from inventory.warehouse import WarehouseService


@dataclass(frozen=True)
class OrderReceipt:
    """Receipt returned after successful order fulfillment."""

    sku: str
    quantity: int
    total_amount: float
    remaining_stock: int


class OrderProcessor:
    """Coordinates reservation, tiered pricing, and audit recording."""

    def __init__(
        self,
        warehouse: WarehouseService,
        pricing: PricingEngine | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._warehouse = warehouse
        self._pricing = pricing or PricingEngine()
        self._audit = audit or AuditLog()

    @property
    def audit_log(self) -> AuditLog:
        return self._audit

    def fulfill_single(
        self,
        sku: str,
        quantity: int,
        unit_price: float,
        tier: str = "standard",
    ) -> OrderReceipt:
        """Reserve stock, price the order, log an AuditEvent, and return an OrderReceipt."""
        remaining = self._warehouse.reserve_stock(sku, quantity)
        total = self._pricing.compute_line_total(quantity, unit_price, tier)
        self._audit.record_event(
            AuditEvent(event_type="ORDER_FILLED", sku=sku, quantity=quantity, total_amount=total)
        )
        return OrderReceipt(
            sku=sku,
            quantity=quantity,
            total_amount=total,
            remaining_stock=remaining,
        )

    def process_order(
        self,
        sku: str,
        quantity: int,
        unit_price: float,
        tier: str = "standard",
    ) -> OrderReceipt:
        """Placeholder entrypoint replaced during feature-implementation benchmarks."""
        raise NotImplementedError("process_order not implemented")

