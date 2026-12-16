"""Technology-independent graph persistence interface contract."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from graphlox.models.graph import CodeGraph
from graphlox.models.source_file import SourceFile


@runtime_checkable
class PersistenceInterface(Protocol):
    """Contract for saving, loading, and incrementally refreshing persisted graphs."""

    def save_graph(self, graph: CodeGraph) -> None:
        """Persist *graph* atomically."""
        ...

    def load_graph(self, repo_id: str) -> CodeGraph | None:
        """Load the persisted graph for *repo_id*, or None if absent."""
        ...

    def detect_stale_files(
        self,
        repo_id: str,
        current_files: Sequence[SourceFile],
    ) -> list[str]:
        """Return relative paths of files that were added, modified, or deleted."""
        ...

    def update_changed_files(
        self,
        repo_id: str,
        changed_paths: Sequence[Path],
    ) -> None:
        """Incrementally refresh persisted records for *changed_paths*."""
        ...
