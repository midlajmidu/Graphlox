"""Unit tests for canonical CodeGraph container."""

from __future__ import annotations

import hashlib

import pytest

from graphlox.models import (
    CodeGraph,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    SourceFile,
    Symbol,
    SymbolType,
)

H = hashlib.sha256(b"x = 1\n").hexdigest()


def test_code_graph_operations_parallel_edges_and_round_trip() -> None:
    g = CodeGraph(repo_id="repo_demo", metadata={"branch": "main"})
    sf = SourceFile.create("repo_demo", "src/a.py", "python", H, size_bytes=6)
    g.add_source_file(sf)

    cls_sym = Symbol.create("Service", SymbolType.CLASS, sf.file_id, "python")
    fn_sym = Symbol.create(
        "run", SymbolType.METHOD, sf.file_id, "python", parent_scope_id=cls_sym.symbol_id
    )
    g.add_symbol(cls_sym)
    g.add_symbol(fn_sym)

    # Duplicate symbol rejected by default.
    with pytest.raises(ValueError):
        g.add_symbol(fn_sym)

    # Multiple distinct relationships between the same pair of nodes.
    r_contains = Relationship(cls_sym.symbol_id, fn_sym.symbol_id, RelationshipType.CONTAINS, "ast")
    r_calls = Relationship(cls_sym.symbol_id, fn_sym.symbol_id, RelationshipType.CALLS, "ast")
    r_unresolved = Relationship(
        fn_sym.symbol_id,
        "unresolved::ext",
        RelationshipType.CALLS,
        "ast",
        resolution_status=ResolutionStatus.UNRESOLVED,
    )
    g.add_relationship(r_contains)
    g.add_relationship(r_calls)
    g.add_relationship(r_unresolved)

    assert len(g.outgoing_relationships(cls_sym.symbol_id)) == 2
    assert len(g.incoming_relationships(fn_sym.symbol_id, RelationshipType.CALLS)) == 1
    assert g.degree(fn_sym.symbol_id) == 3
    assert g.validate() == []

    stats = g.stats()
    assert stats.symbol_count == 2
    assert stats.relationship_count == 3
    assert stats.source_file_count == 1
    assert stats.relationship_counts_by_type == {"calls": 2, "contains": 1}

    # Canonical serialization round-trip without exposing raw NetworkX internals.
    payload = g.to_dict()
    assert "links" not in payload
    reloaded = CodeGraph.from_dict(payload)
    assert reloaded.stats() == stats
    assert reloaded.validate() == []
    assert reloaded.get_symbol(fn_sym.symbol_id) == fn_sym


def test_code_graph_rejects_missing_resolved_endpoints() -> None:
    g = CodeGraph(repo_id="repo_demo")
    rel = Relationship("missing_src", "missing_tgt", RelationshipType.CALLS, "ast")
    with pytest.raises(ValueError):
        g.add_relationship(rel)
