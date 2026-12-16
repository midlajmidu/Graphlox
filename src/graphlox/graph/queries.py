"""Deterministic query utilities over canonical CodeGraph instances (Phase 1.4)."""

from __future__ import annotations

from dataclasses import dataclass

from graphlox.models import (
    CodeGraph,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    SourceFile,
    Symbol,
    SymbolSpan,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)


@dataclass(frozen=True, slots=True)
class SymbolContextView:
    """Bundled symbol metadata, source file, span, and Tier 1/2/3 representations."""

    symbol: Symbol
    source_file: SourceFile | None
    span: SymbolSpan | None
    tier1: Tier1Summary | None
    tier2: Tier2Signature | None
    tier3: Tier3FullCode | None


def get_symbol_by_id(graph: CodeGraph, symbol_id: str) -> Symbol | None:
    return graph.get_symbol(symbol_id)


def get_symbols_by_file(graph: CodeGraph, file_id: str) -> list[Symbol]:
    return [s for s in graph.symbols() if s.file_id == file_id]


def get_symbols_by_qualified_name(graph: CodeGraph, qualified_name: str) -> list[Symbol]:
    return [s for s in graph.symbols() if s.qualified_name == qualified_name]


def get_outgoing_relationships(
    graph: CodeGraph,
    symbol_id: str,
    relation_type: RelationshipType | None = None,
) -> list[Relationship]:
    return graph.outgoing_relationships(symbol_id, relation_type=relation_type)


def get_incoming_relationships(
    graph: CodeGraph,
    symbol_id: str,
    relation_type: RelationshipType | None = None,
) -> list[Relationship]:
    return graph.incoming_relationships(symbol_id, relation_type=relation_type)


def get_relationships_by_type(
    graph: CodeGraph,
    relation_type: RelationshipType,
) -> list[Relationship]:
    return graph.relationships(relation_type=relation_type)


def get_direct_dependencies(graph: CodeGraph, symbol_id: str) -> list[Symbol]:
    """Return resolved direct dependency targets (IMPORTS, CALLS, INHERITS)."""
    dep_types = {RelationshipType.IMPORTS, RelationshipType.CALLS, RelationshipType.INHERITS}
    seen: set[str] = set()
    out: list[Symbol] = []
    for rel in graph.outgoing_relationships(symbol_id):
        if (
            rel.relation_type in dep_types
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.target_symbol_id not in seen
        ):
            sym = graph.get_symbol(rel.target_symbol_id)
            if sym is not None:
                seen.add(sym.symbol_id)
                out.append(sym)
    return sorted(out, key=lambda s: s.symbol_id)


def get_direct_dependents(graph: CodeGraph, symbol_id: str) -> list[Symbol]:
    """Return resolved direct dependent sources (IMPORTS, CALLS, INHERITS, TESTS)."""
    dep_types = {
        RelationshipType.IMPORTS,
        RelationshipType.CALLS,
        RelationshipType.INHERITS,
        RelationshipType.TESTS,
    }
    seen: set[str] = set()
    out: list[Symbol] = []
    for rel in graph.incoming_relationships(symbol_id):
        if (
            rel.relation_type in dep_types
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.source_symbol_id not in seen
        ):
            sym = graph.get_symbol(rel.source_symbol_id)
            if sym is not None:
                seen.add(sym.symbol_id)
                out.append(sym)
    return sorted(out, key=lambda s: s.symbol_id)


def get_children(graph: CodeGraph, symbol_id: str) -> list[Symbol]:
    """Return direct child symbols connected via CONTAINS edges."""
    out: list[Symbol] = []
    for rel in graph.outgoing_relationships(symbol_id, RelationshipType.CONTAINS):
        sym = graph.get_symbol(rel.target_symbol_id)
        if sym is not None:
            out.append(sym)
    return sorted(out, key=lambda s: s.symbol_id)


def get_parent(graph: CodeGraph, symbol_id: str) -> Symbol | None:
    """Return direct parent symbol connected via incoming CONTAINS edge, if any."""
    rels = graph.incoming_relationships(symbol_id, RelationshipType.CONTAINS)
    if not rels:
        return None
    return graph.get_symbol(rels[0].source_symbol_id)


def get_symbol_context_view(graph: CodeGraph, symbol_id: str) -> SymbolContextView | None:
    """Retrieve a symbol together with its SourceFile, SymbolSpan, and Tier 1/2/3 data."""
    sym = graph.get_symbol(symbol_id)
    if sym is None:
        return None
    return SymbolContextView(
        symbol=sym,
        source_file=graph.get_source_file(sym.file_id),
        span=graph.get_span(symbol_id),
        tier1=graph.get_tier1(symbol_id),
        tier2=graph.get_tier2(symbol_id),
        tier3=graph.get_tier3(symbol_id),
    )
