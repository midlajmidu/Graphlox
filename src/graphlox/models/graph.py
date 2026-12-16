"""Canonical CodeGraph container backed internally by NetworkX MultiDiGraph.

NetworkX is strictly an internal implementation detail: callers interact only
with GraphLox-owned models and deterministic query/serialization methods.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import networkx as nx

from graphlox.models.enums import RelationshipType, ResolutionStatus
from graphlox.models.relationship import Relationship
from graphlox.models.repository import SCHEMA_VERSION
from graphlox.models.source_file import SourceFile
from graphlox.models.source_span import (
    SymbolSpan,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)
from graphlox.models.symbol import Symbol

SUPPORTED_SCHEMA_VERSIONS: frozenset[str] = frozenset({SCHEMA_VERSION})


def relationship_identity_key(rel: Relationship) -> tuple[str, str, str, str, str]:
    """Deterministic identity key for deduplicating identical relationship evidence."""
    return (
        rel.source_symbol_id,
        rel.target_symbol_id,
        rel.relation_type.value,
        rel.source_location or "",
        rel.evidence or "",
    )


@dataclass(frozen=True, slots=True)
class GraphStats:
    """Summary statistics for a CodeGraph instance."""

    symbol_count: int
    relationship_count: int
    source_file_count: int
    relationship_counts_by_type: dict[str, int]


class CodeGraph:
    """Canonical repository knowledge graph owned by GraphLox."""

    def __init__(
        self,
        repo_id: str,
        *,
        schema_version: str = SCHEMA_VERSION,
        metadata: dict[str, Any] | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
    ) -> None:
        if not repo_id or not repo_id.strip():
            raise ValueError("repo_id must be non-empty")
        if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"Unsupported CodeGraph schema_version: {schema_version!r}")
        now_iso = datetime.now(UTC).isoformat()
        self._repo_id = repo_id
        self._schema_version = schema_version
        self._metadata: dict[str, Any] = dict(metadata) if metadata else {}
        self._created_at = created_at or now_iso
        self._updated_at = updated_at or self._created_at
        self._graph: nx.MultiDiGraph = nx.MultiDiGraph()
        self._source_files: dict[str, SourceFile] = {}
        self._spans: dict[str, SymbolSpan] = {}
        self._tier1: dict[str, Tier1Summary] = {}
        self._tier2: dict[str, Tier2Signature] = {}
        self._tier3: dict[str, Tier3FullCode] = {}
        self._relationship_keys: set[tuple[str, str, str, str, str]] = set()

    @property
    def repo_id(self) -> str:
        return self._repo_id

    @property
    def schema_version(self) -> str:
        return self._schema_version

    @property
    def metadata(self) -> dict[str, Any]:
        return dict(self._metadata)

    @property
    def created_at(self) -> str:
        return self._created_at

    @property
    def updated_at(self) -> str:
        return self._updated_at

    def add_source_file(self, source_file: SourceFile) -> None:
        """Register or update a source file belonging to this repository."""
        if source_file.repo_id != self._repo_id:
            raise ValueError(
                f"SourceFile repo_id {source_file.repo_id!r} != CodeGraph repo_id {self._repo_id!r}"
            )
        self._source_files[source_file.file_id] = source_file
        self._touch()

    def get_source_file(self, file_id: str) -> SourceFile | None:
        return self._source_files.get(file_id)

    def source_files(self) -> list[SourceFile]:
        return sorted(self._source_files.values(), key=lambda f: f.relative_path)

    def add_symbol(self, symbol: Symbol, *, allow_overwrite: bool = False) -> None:
        """Add a symbol node to the graph."""
        if not allow_overwrite and self._graph.has_node(symbol.symbol_id):
            raise ValueError(f"Duplicate symbol_id: {symbol.symbol_id!r}")
        self._graph.add_node(symbol.symbol_id, symbol=symbol)
        self._touch()

    def has_symbol(self, symbol_id: str) -> bool:
        return bool(self._graph.has_node(symbol_id))

    def get_symbol(self, symbol_id: str) -> Symbol | None:
        if not self._graph.has_node(symbol_id):
            return None
        node_data = self._graph.nodes[symbol_id]
        sym = node_data.get("symbol")
        return sym if isinstance(sym, Symbol) else None

    def symbols(self) -> list[Symbol]:
        out: list[Symbol] = []
        for _, data in self._graph.nodes(data=True):
            sym = data.get("symbol")
            if isinstance(sym, Symbol):
                out.append(sym)
        return sorted(out, key=lambda s: s.symbol_id)

    def add_span(self, span: SymbolSpan) -> None:
        self._spans[span.symbol_id] = span
        self._touch()

    def get_span(self, symbol_id: str) -> SymbolSpan | None:
        return self._spans.get(symbol_id)

    def spans(self) -> list[SymbolSpan]:
        return sorted(self._spans.values(), key=lambda sp: sp.symbol_id)

    def add_tier1(self, summary: Tier1Summary) -> None:
        self._tier1[summary.symbol_id] = summary
        self._touch()

    def get_tier1(self, symbol_id: str) -> Tier1Summary | None:
        return self._tier1.get(symbol_id)

    def tier1_summaries(self) -> list[Tier1Summary]:
        return sorted(self._tier1.values(), key=lambda t: t.symbol_id)

    def add_tier2(self, sig: Tier2Signature) -> None:
        self._tier2[sig.symbol_id] = sig
        self._touch()

    def get_tier2(self, symbol_id: str) -> Tier2Signature | None:
        return self._tier2.get(symbol_id)

    def tier2_signatures(self) -> list[Tier2Signature]:
        return sorted(self._tier2.values(), key=lambda t: t.symbol_id)

    def add_tier3(self, code: Tier3FullCode) -> None:
        self._tier3[code.symbol_id] = code
        self._touch()

    def get_tier3(self, symbol_id: str) -> Tier3FullCode | None:
        return self._tier3.get(symbol_id)

    def tier3_code(self) -> list[Tier3FullCode]:
        return sorted(self._tier3.values(), key=lambda t: t.symbol_id)

    def add_relationship(
        self,
        relationship: Relationship,
        *,
        require_endpoints: bool = True,
        deduplicate: bool = True,
    ) -> bool:
        """Add a directed relationship (parallel distinct edges are preserved).

        Returns:
            True if the relationship was added, False if skipped as a duplicate.
        """
        if (
            relationship.relation_type == RelationshipType.CONTAINS
            and relationship.source_symbol_id == relationship.target_symbol_id
        ):
            raise ValueError(
                f"Self-referential CONTAINS edge rejected for {relationship.source_symbol_id!r}"
            )
        if require_endpoints:
            if not self.has_symbol(relationship.source_symbol_id):
                raise ValueError(
                    f"Missing source symbol_id in graph: {relationship.source_symbol_id!r}"
                )
            if relationship.resolution_status == ResolutionStatus.RESOLVED and not self.has_symbol(
                relationship.target_symbol_id
            ):
                raise ValueError(
                    f"Missing resolved target symbol_id in graph: {relationship.target_symbol_id!r}"
                )
        key = relationship_identity_key(relationship)
        if deduplicate and key in self._relationship_keys:
            return False
        self._relationship_keys.add(key)
        self._graph.add_edge(
            relationship.source_symbol_id,
            relationship.target_symbol_id,
            relationship=relationship,
        )
        self._touch()
        return True

    def relationships(
        self,
        relation_type: RelationshipType | None = None,
    ) -> list[Relationship]:
        out: list[Relationship] = []
        for _, _, data in self._graph.edges(data=True):
            rel = data.get("relationship")
            if isinstance(rel, Relationship) and (
                relation_type is None or rel.relation_type == relation_type
            ):
                out.append(rel)
        return sorted(out, key=relationship_identity_key)

    def outgoing_relationships(
        self,
        symbol_id: str,
        relation_type: RelationshipType | None = None,
    ) -> list[Relationship]:
        if not self._graph.has_node(symbol_id):
            return []
        out: list[Relationship] = []
        for _, _, data in self._graph.out_edges(symbol_id, data=True):
            rel = data.get("relationship")
            if isinstance(rel, Relationship) and (
                relation_type is None or rel.relation_type == relation_type
            ):
                out.append(rel)
        return sorted(out, key=relationship_identity_key)

    def incoming_relationships(
        self,
        symbol_id: str,
        relation_type: RelationshipType | None = None,
    ) -> list[Relationship]:
        if not self._graph.has_node(symbol_id):
            return []
        out: list[Relationship] = []
        for _, _, data in self._graph.in_edges(symbol_id, data=True):
            rel = data.get("relationship")
            if isinstance(rel, Relationship) and (
                relation_type is None or rel.relation_type == relation_type
            ):
                out.append(rel)
        return sorted(out, key=relationship_identity_key)

    def degree(self, symbol_id: str) -> int:
        """Return total incident degree (in + out) of *symbol_id*, or 0 if absent."""
        if not self._graph.has_node(symbol_id):
            return 0
        return int(self._graph.degree(symbol_id))

    def stats(self) -> GraphStats:
        counts: dict[str, int] = {}
        rels = self.relationships()
        for rel in rels:
            key = rel.relation_type.value
            counts[key] = counts.get(key, 0) + 1
        return GraphStats(
            symbol_count=len(self.symbols()),
            relationship_count=len(rels),
            source_file_count=len(self._source_files),
            relationship_counts_by_type=dict(sorted(counts.items())),
        )

    def validate(self) -> list[str]:
        """Validate internal graph integrity and return a list of error strings."""
        errors: list[str] = []
        sym_ids = {s.symbol_id for s in self.symbols()}
        for sf in self._source_files.values():
            if sf.repo_id != self._repo_id:
                errors.append(f"SourceFile {sf.file_id!r} belongs to wrong repo {sf.repo_id!r}")
        for sym in self.symbols():
            if self._source_files and sym.file_id not in self._source_files:
                errors.append(
                    f"Symbol {sym.symbol_id!r} references unknown file_id {sym.file_id!r}"
                )

        contains_graph: nx.DiGraph = nx.DiGraph()
        for rel in self.relationships():
            if rel.source_symbol_id not in sym_ids:
                errors.append(f"Relationship references unknown source {rel.source_symbol_id!r}")
            if rel.resolution_status == ResolutionStatus.RESOLVED:
                if rel.target_symbol_id.startswith("unresolved::"):
                    errors.append(f"Unresolved target {rel.target_symbol_id!r} marked RESOLVED")
                elif rel.target_symbol_id not in sym_ids:
                    errors.append(
                        f"Resolved relationship references unknown target {rel.target_symbol_id!r}"
                    )
            if rel.relation_type == RelationshipType.CONTAINS:
                if rel.source_symbol_id == rel.target_symbol_id:
                    errors.append(f"Self-referential CONTAINS edge on {rel.source_symbol_id!r}")
                else:
                    contains_graph.add_edge(rel.source_symbol_id, rel.target_symbol_id)

        if contains_graph.number_of_edges() > 0 and not nx.is_directed_acyclic_graph(
            contains_graph
        ):
            errors.append("CONTAINS relationships form an invalid cycle")
        return errors

    def to_dict(self) -> dict[str, Any]:
        """Serialize to GraphLox's canonical JSON-compatible dictionary (no raw NX internals)."""
        return {
            "schema_version": self._schema_version,
            "repo_id": self._repo_id,
            "created_at": self._created_at,
            "updated_at": self._updated_at,
            "metadata": dict(self._metadata),
            "source_files": [sf.to_dict() for sf in self.source_files()],
            "symbols": [s.to_dict() for s in self.symbols()],
            "relationships": [r.to_dict() for r in self.relationships()],
            "symbol_spans": [sp.to_dict() for sp in self.spans()],
            "tier1_summaries": [t.to_dict() for t in self.tier1_summaries()],
            "tier2_signatures": [t.to_dict() for t in self.tier2_signatures()],
            "tier3_code": [t.to_dict() for t in self.tier3_code()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodeGraph:
        """Deserialize from a dictionary produced by :meth:`to_dict`."""
        schema_ver = str(data.get("schema_version", SCHEMA_VERSION))
        if schema_ver not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"Unsupported CodeGraph schema_version: {schema_ver!r}")
        graph = cls(
            repo_id=str(data["repo_id"]),
            schema_version=schema_ver,
            metadata=dict(data.get("metadata", {})),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )
        for sf_dict in data.get("source_files", []):
            graph.add_source_file(SourceFile.from_dict(sf_dict))
        for sym_dict in data.get("symbols", []):
            graph.add_symbol(Symbol.from_dict(sym_dict))
        for rel_dict in data.get("relationships", []):
            graph.add_relationship(Relationship.from_dict(rel_dict), require_endpoints=False)
        for sp_dict in data.get("symbol_spans", []):
            graph.add_span(SymbolSpan.from_dict(sp_dict))
        for t1_dict in data.get("tier1_summaries", []):
            graph.add_tier1(Tier1Summary.from_dict(t1_dict))
        for t2_dict in data.get("tier2_signatures", []):
            graph.add_tier2(Tier2Signature.from_dict(t2_dict))
        for t3_dict in data.get("tier3_code", []):
            graph.add_tier3(Tier3FullCode.from_dict(t3_dict))
        graph._updated_at = str(data.get("updated_at", graph._created_at))
        return graph

    def _touch(self) -> None:
        self._updated_at = datetime.now(UTC).isoformat()
