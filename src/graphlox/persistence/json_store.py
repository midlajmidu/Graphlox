"""Deterministic JSON graph serialization and persistence store (Phase 1.4)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from graphlox.models import CodeGraph, SourceFile
from graphlox.models.graph import SUPPORTED_SCHEMA_VERSIONS


def export_graph_json(graph: CodeGraph, path: Path | str) -> Path:
    """Export *graph* as deterministic UTF-8 JSON with sorted keys."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(graph.to_dict(), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    out_path.write_text(text, encoding="utf-8")
    return out_path


def import_graph_json(path: Path | str) -> CodeGraph:
    """Load a canonical :class:`CodeGraph` from deterministic JSON, validating schema."""
    in_path = Path(path)
    if not in_path.exists():
        raise FileNotFoundError(f"Graph JSON file not found: {in_path}")
    data = json.loads(in_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Graph JSON root must be a JSON object")
    schema_ver = str(data.get("schema_version", ""))
    if schema_ver not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"Unsupported graph JSON schema_version: {schema_ver!r}")
    return CodeGraph.from_dict(data)


class JSONGraphStore:
    """Directory-backed JSON persistence conforming to :class:`PersistenceInterface`."""

    def __init__(self, directory: Path | str) -> None:
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, repo_id: str) -> Path:
        return self._dir / f"{repo_id}.graph.json"

    def save_graph(self, graph: CodeGraph) -> None:
        export_graph_json(graph, self._path_for(graph.repo_id))

    def load_graph(self, repo_id: str) -> CodeGraph | None:
        path = self._path_for(repo_id)
        if not path.exists():
            return None
        return import_graph_json(path)

    def detect_stale_files(
        self,
        repo_id: str,
        current_files: Sequence[SourceFile],
    ) -> list[str]:
        loaded = self.load_graph(repo_id)
        if loaded is None:
            return sorted(sf.relative_path for sf in current_files)
        stored = {sf.relative_path: sf.content_hash for sf in loaded.source_files()}
        current = {sf.relative_path: sf.content_hash for sf in current_files}
        stale = {p for p, h in current.items() if stored.get(p) != h}
        stale.update(p for p in stored if p not in current)
        return sorted(stale)

    def update_changed_files(
        self,
        repo_id: str,
        changed_paths: Sequence[Path],
    ) -> None:
        raise NotImplementedError(
            "Incremental JSON updates are deferred beyond Phase 1.4; use save_graph()."
        )
