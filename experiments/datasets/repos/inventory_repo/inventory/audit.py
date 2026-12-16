"""Structured audit log for warehouse and order events."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AuditEvent:
    """Immutable record of an inventory or order action."""

    event_type: str
    sku: str
    quantity: int
    total_amount: float


class AuditLog:
    """In-memory append-only audit log for order processing."""

    def __init__(self) -> None:
        self._events: list[AuditEvent] = []

    def record_event(self, event: AuditEvent) -> None:
        self._events.append(event)

    def events_for_sku(self, sku: str) -> list[AuditEvent]:
        return [e for e in self._events if e.sku == sku]

