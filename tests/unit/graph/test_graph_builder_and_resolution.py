"""Unit tests for Phase 1.4 knowledge graph construction, resolution, and queries."""

from __future__ import annotations

from pathlib import Path

import pytest

from graphlox.graph import (
    build_code_graph,
    get_children,
    get_direct_dependencies,
    get_direct_dependents,
    get_parent,
    get_relationships_by_type,
    get_symbol_context_view,
    get_symbols_by_file,
    get_symbols_by_qualified_name,
)
from graphlox.ingestion import extract_python_repository
from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    Symbol,
    SymbolType,
)


def test_empty_repository_graph(tmp_path: Path) -> None:
    ext = extract_python_repository(tmp_path)
    g = build_code_graph(ext)
    assert g.stats().symbol_count == 0
    assert g.stats().relationship_count == 0
    assert g.validate() == []


def test_cross_file_imports_inheritance_calls_tests_and_ambiguity(tmp_path: Path) -> None:
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .core import BaseEngine\n", encoding="utf-8")
    (pkg / "core.py").write_text(
        "class BaseEngine:\n"
        "    def helper(self) -> int:\n"
        "        return 1\n"
        "\n"
        "def compute(x: int) -> int:\n"
        "    return x * 2\n",
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "import json\n"
        "import app.core as core_mod\n"
        "from .core import BaseEngine as EngineAlias, compute\n"
        "\n"
        "class FastEngine(EngineAlias):\n"
        "    def run(self, x: int) -> int:\n"
        "        v = self._local_step(x)\n"
        "        w = core_mod.compute(v)\n"
        "        return compute(w) + getattr(self, 'dyn')()\n"
        "\n"
        "    def _local_step(self, x: int) -> int:\n"
        "        return x + 1\n",
        encoding="utf-8",
    )
    (pkg / "wild.py").write_text(
        "from .core import *\ndef use_wild() -> int:\n    return compute(3)\n",
        encoding="utf-8",
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_core.py").write_text(
        "from app.core import compute\n"
        "def test_compute_works() -> None:\n"
        "    assert compute(2) == 4\n",
        encoding="utf-8",
    )
    # Filename matches service.py but does NOT call or import anything from service.py!
    (tests_dir / "test_service.py").write_text(
        "def test_unrelated() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )

    ext = extract_python_repository(tmp_path, include_tier3_content=True)
    g1 = build_code_graph(ext)
    g2 = build_code_graph(ext)
    assert g1.validate() == []
    # Deterministic repeated construction.
    assert g1.to_dict()["symbols"] == g2.to_dict()["symbols"]
    assert g1.to_dict()["relationships"] == g2.to_dict()["relationships"]

    # Check resolved cross-file aliased inheritance: FastEngine -> BaseEngine.
    fast_cls = get_symbols_by_qualified_name(g1, "app.service.FastEngine")[0]
    base_cls = get_symbols_by_qualified_name(g1, "app.core.BaseEngine")[0]
    inh = g1.outgoing_relationships(fast_cls.symbol_id, RelationshipType.INHERITS)
    assert any(
        r.target_symbol_id == base_cls.symbol_id
        and r.resolution_status == ResolutionStatus.RESOLVED
        for r in inh
    )

    # Check resolved calls: _local_step (self.method) and compute (imported & qualified).
    run_m = get_symbols_by_qualified_name(g1, "app.service.FastEngine.run")[0]
    local_m = get_symbols_by_qualified_name(g1, "app.service.FastEngine._local_step")[0]
    compute_fn = get_symbols_by_qualified_name(g1, "app.core.compute")[0]
    run_calls = g1.outgoing_relationships(run_m.symbol_id, RelationshipType.CALLS)
    resolved_targets = {
        r.target_symbol_id for r in run_calls if r.resolution_status == ResolutionStatus.RESOLVED
    }
    assert local_m.symbol_id in resolved_targets
    assert compute_fn.symbol_id in resolved_targets
    # Dynamic getattr call remains UNRESOLVED.
    assert any(
        r.resolution_status == ResolutionStatus.UNRESOLVED and "getattr" in r.target_symbol_id
        for r in run_calls
    )

    # External import `json` remains explicitly UNRESOLVED.
    svc_mod = get_symbols_by_qualified_name(g1, "app.service")[0]
    svc_imports = g1.outgoing_relationships(svc_mod.symbol_id, RelationshipType.IMPORTS)
    assert any(
        r.resolution_status == ResolutionStatus.UNRESOLVED and "json" in r.target_symbol_id
        for r in svc_imports
    )

    # Wildcard import resolves `use_wild -> compute`.
    wild_fn = get_symbols_by_qualified_name(g1, "app.wild.use_wild")[0]
    assert compute_fn in get_direct_dependencies(g1, wild_fn.symbol_id)

    # TESTS: test_compute_works -> compute, and NO false-positive edge from test_unrelated.
    test_rels = get_relationships_by_type(g1, RelationshipType.TESTS)
    test_compute = get_symbols_by_qualified_name(g1, "tests.test_core.test_compute_works")[0]
    test_unrelated = get_symbols_by_qualified_name(g1, "tests.test_service.test_unrelated")[0]
    assert any(
        r.source_symbol_id == test_compute.symbol_id and r.target_symbol_id == compute_fn.symbol_id
        for r in test_rels
    )
    assert not any(r.source_symbol_id == test_unrelated.symbol_id for r in test_rels)

    # Query utilities: children, parent, dependents, file symbols, context view.
    assert run_m in get_children(g1, fast_cls.symbol_id)
    assert get_parent(g1, run_m.symbol_id) == fast_cls
    assert test_compute in get_direct_dependents(g1, compute_fn.symbol_id)
    assert len(get_symbols_by_file(g1, fast_cls.file_id)) >= 4
    view = get_symbol_context_view(g1, run_m.symbol_id)
    assert (
        view is not None
        and view.span is not None
        and view.tier2 is not None
        and view.tier3 is not None
    )


def test_graph_integrity_validation_catches_cycles_and_bad_edges() -> None:
    g = CodeGraph(repo_id="repo_bad")
    s1 = Symbol.create("a", SymbolType.FUNCTION, "file_1", "python")
    s2 = Symbol.create("b", SymbolType.FUNCTION, "file_1", "python")
    g.add_symbol(s1)
    g.add_symbol(s2)

    # Self-referential CONTAINS rejected immediately.
    with pytest.raises(ValueError):
        g.add_relationship(
            Relationship(s1.symbol_id, s1.symbol_id, RelationshipType.CONTAINS, "ast")
        )

    # Duplicate evidence deduplicated cleanly.
    r = Relationship(
        s1.symbol_id,
        s2.symbol_id,
        RelationshipType.CALLS,
        "ast",
        source_location="L5",
        evidence="b",
    )
    assert g.add_relationship(r) is True
    assert g.add_relationship(r) is False

    # CONTAINS cycle detected by validate().
    g.add_relationship(Relationship(s1.symbol_id, s2.symbol_id, RelationshipType.CONTAINS, "ast"))
    g.add_relationship(Relationship(s2.symbol_id, s1.symbol_id, RelationshipType.CONTAINS, "ast"))
    # Unresolved target masquerading as RESOLVED detected by validate().
    g.add_relationship(
        Relationship(
            s1.symbol_id,
            "unresolved::fake",
            RelationshipType.CALLS,
            "ast",
            confidence_level=ConfidenceLevel.AMBIGUOUS,
            resolution_status=ResolutionStatus.RESOLVED,
        ),
        require_endpoints=False,
    )
    errs = g.validate()
    assert any("cycle" in e.lower() for e in errs)
    assert any("unresolved::fake" in e for e in errs)
