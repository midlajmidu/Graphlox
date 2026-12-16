"""Technology-independent context assembly and source-hash provider interfaces (Stage 1.7.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from graphlox.assembly.models import (
        AssembledContext,
        AssemblyConfig,
        SessionAssemblyState,
    )
    from graphlox.models.context import ContextSelection
    from graphlox.models.graph import CodeGraph


@runtime_checkable
class SourceHashProvider(Protocol):
    """Injected abstraction for obtaining live source-file SHA-256 hashes (UDD-1.7-D).

    Decouples context assembly from direct filesystem access. When no provider is
    supplied, assembled evidence must record ``FreshnessStatus.SNAPSHOT_ONLY``.
    """

    def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
        """Return 64-char SHA-256 hex digest for *relative_path*, or ``None`` if absent."""
        ...


@runtime_checkable
class ContextAssemblerInterface(Protocol):
    """Contract for deterministic, budget-compliant Phase 1.7 context assemblers."""

    def assemble(
        self,
        graph: CodeGraph,
        selection: ContextSelection,
        config: AssemblyConfig,
        *,
        session_state: SessionAssemblyState | None = None,
        hash_provider: SourceHashProvider | None = None,
    ) -> AssembledContext:
        """Assemble a structured, provenance-rich, budget-compliant context from *selection*."""
        ...
