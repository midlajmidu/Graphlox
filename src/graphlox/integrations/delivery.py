"""Agent-agnostic context delivery and explicit acknowledgment contracts (Phase 1.11).

Never assumes that generating, serializing, or writing context to disk means an AI model
actually received it. Only an explicit :class:`DeliveryAcknowledgment` verified against
``context_hash`` transitions a delivery to ``DELIVERED_ACKNOWLEDGED`` and advances the
session's Zone-1 prefix.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from graphlox.api import GraphLoxContextBundle, GraphLoxWorkspace
from graphlox.assembly import (
    AssembledContext,
    AssemblyMode,
    SessionAssemblyState,
    canonical_json,
)
from graphlox.intelligence import TaskKind


class DeliveryStatus(StrEnum):
    """Lifecycle status of an agent context delivery."""

    PREPARED = "prepared"
    EXPORTED = "exported"
    DELIVERED_ACKNOWLEDGED = "delivered_acknowledged"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class ContextDeliveryEnvelope:
    """Provider-agnostic payload envelope carrying rendered and structured context."""

    delivery_id: str
    context_id: str
    context_hash: str
    session_id: str | None
    turn_index: int
    context_epoch: int
    assembly_mode: AssemblyMode
    token_budget: int
    total_tokens: int
    evidence_symbol_ids: tuple[str, ...]
    rendered_markdown: str
    assembled_context: AssembledContext
    status: DeliveryStatus = DeliveryStatus.PREPARED

    def to_dict(self) -> dict[str, Any]:
        return {
            "delivery_id": self.delivery_id,
            "context_id": self.context_id,
            "context_hash": self.context_hash,
            "session_id": self.session_id,
            "turn_index": self.turn_index,
            "context_epoch": self.context_epoch,
            "assembly_mode": self.assembly_mode.value,
            "token_budget": self.token_budget,
            "total_tokens": self.total_tokens,
            "evidence_symbol_ids": list(self.evidence_symbol_ids),
            "status": self.status.value,
            "rendered_markdown": self.rendered_markdown,
            "assembled_context": self.assembled_context.to_dict(),
        }

    def to_json(self) -> str:
        return canonical_json(self.to_dict())


@dataclass(frozen=True, slots=True)
class DeliveryAcknowledgment:
    """Explicit confirmation from a host agent that a specific context was delivered to a model."""

    delivery_id: str
    context_hash: str
    session_id: str
    turn_index: int
    agent_id: str = "generic_agent"
    acknowledged_tokens: int | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.delivery_id.strip():
            raise ValueError("delivery_id must be non-empty")
        if not self.context_hash.strip():
            raise ValueError("context_hash must be non-empty")
        if not self.session_id.strip():
            raise ValueError("session_id must be non-empty")
        if self.turn_index < 1:
            raise ValueError("turn_index must be >= 1")
        if self.acknowledged_tokens is not None and self.acknowledged_tokens < 0:
            raise ValueError("acknowledged_tokens must be >= 0")


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    """Auditable receipt produced after verifying and applying a :class:`DeliveryAcknowledgment`."""

    delivery_id: str
    context_hash: str
    session_id: str
    turn_index: int
    status: DeliveryStatus
    next_session_state: SessionAssemblyState | None = None
    reason: str = ""


def _make_delivery_id(context_hash: str, session_id: str | None, turn_index: int) -> str:
    raw = f"{context_hash}:{session_id or 'oneshot'}:{turn_index}".encode()
    return f"dlv_{hashlib.sha256(raw).hexdigest()[:16]}"


class AgentContextBridge:
    """Agent-agnostic delivery and session-continuity bridge over :class:`GraphLoxWorkspace`."""

    def __init__(self, workspace: GraphLoxWorkspace) -> None:
        self._workspace = workspace
        self._pending: dict[str, ContextDeliveryEnvelope] = {}

    @property
    def workspace(self) -> GraphLoxWorkspace:
        return self._workspace

    def prepare_context(
        self,
        task_text: str,
        *,
        token_budget: int | None = None,
        mode: AssemblyMode = AssemblyMode.TWO_ZONE_APPEND_ONLY,
        task_kind: TaskKind = TaskKind.BUG_FIX,
        explicit_constraints: Sequence[str] = (),
        session_id: str | None = None,
        verify_live_hashes: bool = True,
    ) -> ContextDeliveryEnvelope:
        """Prepare a delivery envelope without advancing Zone 1 until acknowledged."""
        bundle: GraphLoxContextBundle = self._workspace.build_context(
            task_text,
            token_budget=token_budget,
            mode=mode,
            task_kind=task_kind,
            explicit_constraints=explicit_constraints,
            session_id=session_id,
            verify_live_hashes=verify_live_hashes,
        )
        ctx = bundle.context
        evidence_ids = tuple(
            sorted(
                {
                    *(b.symbol_id for b in ctx.stable_zone.blocks),
                    *(b.symbol_id for b in ctx.dynamic_zone.blocks),
                }
            )
        )
        dlv_id = _make_delivery_id(ctx.context_hash, ctx.session_id, ctx.turn_index)
        envelope = ContextDeliveryEnvelope(
            delivery_id=dlv_id,
            context_id=ctx.context_hash[:16],
            context_hash=ctx.context_hash,
            session_id=ctx.session_id,
            turn_index=ctx.turn_index,
            context_epoch=ctx.context_epoch,
            assembly_mode=ctx.assembly_mode,
            token_budget=ctx.token_budget,
            total_tokens=ctx.total_tokens,
            evidence_symbol_ids=evidence_ids,
            rendered_markdown=bundle.rendered_markdown,
            assembled_context=ctx,
            status=DeliveryStatus.PREPARED,
        )
        self._pending[dlv_id] = envelope
        return envelope

    def export_envelope(
        self,
        envelope: ContextDeliveryEnvelope,
        output_path: Path | str,
        *,
        fmt: Literal["markdown", "json"] = "markdown",
    ) -> ContextDeliveryEnvelope:
        """Export an envelope to disk. Status becomes ``EXPORTED`` (NOT delivered!)."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            envelope.rendered_markdown
            if fmt == "markdown"
            else json.dumps(envelope.to_dict(), sort_keys=True, indent=2)
        )
        target.write_text(payload + ("\n" if not payload.endswith("\n") else ""), encoding="utf-8")
        exported = ContextDeliveryEnvelope(
            delivery_id=envelope.delivery_id,
            context_id=envelope.context_id,
            context_hash=envelope.context_hash,
            session_id=envelope.session_id,
            turn_index=envelope.turn_index,
            context_epoch=envelope.context_epoch,
            assembly_mode=envelope.assembly_mode,
            token_budget=envelope.token_budget,
            total_tokens=envelope.total_tokens,
            evidence_symbol_ids=envelope.evidence_symbol_ids,
            rendered_markdown=envelope.rendered_markdown,
            assembled_context=envelope.assembled_context,
            status=DeliveryStatus.EXPORTED,
        )
        self._pending[exported.delivery_id] = exported
        return exported

    def acknowledge_delivery(
        self,
        ack: DeliveryAcknowledgment,
        *,
        assembled_context: AssembledContext | None = None,
    ) -> DeliveryReceipt:
        """Verify *ack* against *context_hash* and advance Zone-1 session state."""
        pending = self._pending.get(ack.delivery_id)
        ctx = assembled_context or (pending.assembled_context if pending is not None else None)
        if ctx is None:
            return DeliveryReceipt(
                delivery_id=ack.delivery_id,
                context_hash=ack.context_hash,
                session_id=ack.session_id,
                turn_index=ack.turn_index,
                status=DeliveryStatus.REJECTED,
                reason="unknown_delivery_id_and_no_assembled_context",
            )
        if ctx.context_hash != ack.context_hash:
            return DeliveryReceipt(
                delivery_id=ack.delivery_id,
                context_hash=ack.context_hash,
                session_id=ack.session_id,
                turn_index=ack.turn_index,
                status=DeliveryStatus.REJECTED,
                reason="context_hash_mismatch",
            )
        next_state = self._workspace.acknowledge_delivery(ack.session_id, ctx)
        self._pending.pop(ack.delivery_id, None)
        return DeliveryReceipt(
            delivery_id=ack.delivery_id,
            context_hash=ack.context_hash,
            session_id=ack.session_id,
            turn_index=ack.turn_index,
            status=DeliveryStatus.DELIVERED_ACKNOWLEDGED,
            next_session_state=next_state,
            reason="acknowledged",
        )
