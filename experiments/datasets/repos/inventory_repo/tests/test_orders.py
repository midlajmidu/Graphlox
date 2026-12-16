"""Unit tests for InventoryFlow warehouse reservations, pricing, and order processing."""

from __future__ import annotations

import pytest

from inventory.errors import InsufficientStockError
from inventory.orders import OrderProcessor
from inventory.policy import TieredBufferPolicy
from inventory.warehouse import WarehouseService


def test_warehouse_enforces_safety_buffer() -> None:
    wh = WarehouseService({"SKU-1": 10}, policy=TieredBufferPolicy(default_buffer=2))
    assert wh.available_for_sale("SKU-1") == 8
    remaining = wh.reserve_stock("SKU-1", 5)
    assert remaining == 5
    with pytest.raises(InsufficientStockError) as exc_info:
        wh.reserve_stock("SKU-1", 4)
    assert exc_info.value.sku == "SKU-1"
    assert exc_info.value.requested == 4
    assert exc_info.value.available == 3


def test_order_processor_fulfill_single_records_audit() -> None:
    wh = WarehouseService({"SKU-2": 20}, policy=TieredBufferPolicy(default_buffer=2))
    proc = OrderProcessor(wh)
    receipt = proc.fulfill_single("SKU-2", 5, 10.0, tier="gold")
    assert receipt.total_amount == 44.0
    assert receipt.remaining_stock == 15
    assert len(proc.audit_log.events_for_sku("SKU-2")) == 1

