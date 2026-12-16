"""Unit tests for soft degree damping, dependency expansion, and fixed-seed PPR."""

from __future__ import annotations

import math

import pytest

from graphlox.intelligence import (
    TaskKind,
    compute_fixed_seed_ppr,
    expand_dependencies,
    soft_degree_damping,
)
from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    Symbol,
    SymbolType,
)


def test_soft_degree_damping_exact_formula() -> None:
    assert soft_degree_damping(0) == pytest.approx(1.0 / math.log2(2.0))
    assert soft_degree_damping(2) == pytest.approx(1.0 / math.log2(4.0))
    assert soft_degree_damping(62) == pytest.approx(1.0 / math.log2(64.0))
    assert soft_degree_damping(100) < soft_degree_damping(10) < soft_degree_damping(1)
    with pytest.raises(ValueError):
        soft_degree_damping(-1)


def test_expansion_cycles_unresolved_inherits_override_and_empty_graph() -> None:
    empty_g = CodeGraph(repo_id="empty")
    assert expand_dependencies(empty_g, ["missing"]) == ()

    g = CodeGraph(repo_id="r_exp")
    seed = Symbol.create("Child", SymbolType.CLASS, "f1", "python")
    base = Symbol.create("Base", SymbolType.CLASS, "f1", "python")
    helper = Symbol.create("helper", SymbolType.FUNCTION, "f1", "python")
    for s in (seed, base, helper):
        g.add_symbol(s)

    # Create a cycle seed <-> helper, an INHERITS edge, and an UNRESOLVED edge.
    g.add_relationship(
        Relationship(seed.symbol_id, base.symbol_id, RelationshipType.INHERITS, "ast")
    )
    g.add_relationship(
        Relationship(seed.symbol_id, helper.symbol_id, RelationshipType.CALLS, "ast")
    )
    g.add_relationship(
        Relationship(helper.symbol_id, seed.symbol_id, RelationshipType.CALLS, "ast")
    )
    g.add_relationship(
        Relationship(
            seed.symbol_id,
            "unresolved::ext",
            RelationshipType.CALLS,
            "ast",
            confidence_level=ConfidenceLevel.AMBIGUOUS,
            resolution_status=ResolutionStatus.UNRESOLVED,
        ),
        require_endpoints=False,
    )

    exp = expand_dependencies(g, [seed.symbol_id], max_hops=2, max_neighbors_per_node=1)
    ids = [e.symbol_id for e in exp]
    # Both base (1-hop INHERITS always permitted) and helper admitted, no duplicates, no unresolved.
    assert base.symbol_id in ids
    assert helper.symbol_id in ids
    assert "unresolved::ext" not in ids
    assert len(ids) == len(set(ids))


def test_fixed_seed_ppr_reproducibility_dangling_disconnected_and_hubs() -> None:
    empty_g = CodeGraph(repo_id="empty")
    assert compute_fixed_seed_ppr(empty_g, []) == {}

    g = CodeGraph(repo_id="r_ppr")
    seed = Symbol.create("target_fn", SymbolType.FUNCTION, "f1", "python")
    direct = Symbol.create("direct_callee", SymbolType.FUNCTION, "f1", "python")
    two_hop = Symbol.create("two_hop_callee", SymbolType.FUNCTION, "f1", "python")
    isolated = Symbol.create("dangling_isolated", SymbolType.FUNCTION, "f1", "python")
    hub = Symbol.create("logger_hub", SymbolType.FUNCTION, "f1", "python")
    for s in (seed, direct, two_hop, isolated, hub):
        g.add_symbol(s)
    # Attach 20 leaf nodes to logger_hub to simulate a high-degree hub.
    leaves = [Symbol.create(f"leaf_{i}", SymbolType.FUNCTION, "f1", "python") for i in range(20)]
    for lf in leaves:
        g.add_symbol(lf)
        g.add_relationship(Relationship(lf.symbol_id, hub.symbol_id, RelationshipType.CALLS, "ast"))

    g.add_relationship(
        Relationship(seed.symbol_id, direct.symbol_id, RelationshipType.CALLS, "ast")
    )
    g.add_relationship(
        Relationship(direct.symbol_id, two_hop.symbol_id, RelationshipType.CALLS, "ast")
    )
    g.add_relationship(Relationship(seed.symbol_id, hub.symbol_id, RelationshipType.CALLS, "ast"))

    # No-seed behavior returns all zeros.
    zero_scores = compute_fixed_seed_ppr(g, [])
    assert all(v == 0.0 for v in zero_scores.values())

    s1 = compute_fixed_seed_ppr(g, [seed.symbol_id], task_kind=TaskKind.BUG_FIX)
    s2 = compute_fixed_seed_ppr(g, [seed.symbol_id], task_kind=TaskKind.BUG_FIX)
    assert s1 == s2  # Bit-identical determinism

    assert s1[direct.symbol_id] > s1[two_hop.symbol_id] > 0.0
    assert s1[isolated.symbol_id] == 0.0
    assert s1[direct.symbol_id] > s1[leaves[0].symbol_id]

    # Verify experimental opt-in destination-degree damping is strictly separate from canonical PPR.
    s_exp = compute_fixed_seed_ppr(
        g,
        [seed.symbol_id],
        task_kind=TaskKind.BUG_FIX,
        experimental_dest_degree_damping=True,
    )
    assert s_exp != s1
    assert s_exp[seed.symbol_id] == pytest.approx(1.0)
    assert s_exp[seed.symbol_id] > s_exp[hub.symbol_id]


def test_canonical_ppr_exact_transition_weights() -> None:
    """Verify canonical PPR uses task-weighted edges without destination-degree damping."""
    g = CodeGraph(repo_id="r_exact")
    a = Symbol.create("a", SymbolType.FUNCTION, "f1", "python")
    b = Symbol.create("b", SymbolType.FUNCTION, "f1", "python")
    c = Symbol.create("c", SymbolType.FUNCTION, "f1", "python")
    for s in (a, b, c):
        g.add_symbol(s)
    # a -> b (CALLS, weight 1.0 in BUG_FIX) and a -> c (IMPORTS, weight 0.8 in BUG_FIX).
    g.add_relationship(Relationship(a.symbol_id, b.symbol_id, RelationshipType.CALLS, "ast"))
    g.add_relationship(Relationship(a.symbol_id, c.symbol_id, RelationshipType.IMPORTS, "ast"))

    scores = compute_fixed_seed_ppr(g, [a.symbol_id], task_kind=TaskKind.BUG_FIX)
    assert scores[a.symbol_id] == pytest.approx(1.0)
    # With equal degrees (deg(b)==deg(c)==1), CALLS (1.0) must strictly outrank IMPORTS (0.8).
    assert scores[b.symbol_id] > scores[c.symbol_id] > 0.0


def test_ambiguous_edges_skipped_when_extracted_exists_else_downweighted() -> None:
    """Verify ADCO spec: skip AMBIGUOUS when EXTRACTED path exists; else retain down-weighted."""
    g = CodeGraph(repo_id="r_amb")
    src1 = Symbol.create("src1", SymbolType.FUNCTION, "f1", "python")
    src2 = Symbol.create("src2", SymbolType.FUNCTION, "f1", "python")
    ext_tgt = Symbol.create("ext_tgt", SymbolType.FUNCTION, "f1", "python")
    amb_tgt1 = Symbol.create("amb_tgt1", SymbolType.FUNCTION, "f1", "python")
    amb_tgt2 = Symbol.create("amb_tgt2", SymbolType.FUNCTION, "f1", "python")
    for s in (src1, src2, ext_tgt, amb_tgt1, amb_tgt2):
        g.add_symbol(s)

    # src1 has BOTH an EXTRACTED edge and an AMBIGUOUS edge -> AMBIGUOUS skipped.
    g.add_relationship(
        Relationship(
            src1.symbol_id,
            ext_tgt.symbol_id,
            RelationshipType.CALLS,
            "ast",
            confidence=1.0,
            confidence_level=ConfidenceLevel.EXTRACTED,
            resolution_status=ResolutionStatus.RESOLVED,
        )
    )
    g.add_relationship(
        Relationship(
            src1.symbol_id,
            amb_tgt1.symbol_id,
            RelationshipType.CALLS,
            "ast",
            confidence=0.5,
            confidence_level=ConfidenceLevel.AMBIGUOUS,
            resolution_status=ResolutionStatus.PARTIAL,
        )
    )
    # src2 has ONLY an AMBIGUOUS edge -> retained (down-weighted, not dropped as UNRESOLVED).
    g.add_relationship(
        Relationship(
            src2.symbol_id,
            amb_tgt2.symbol_id,
            RelationshipType.CALLS,
            "ast",
            confidence=0.5,
            confidence_level=ConfidenceLevel.AMBIGUOUS,
            resolution_status=ResolutionStatus.PARTIAL,
        )
    )

    exp1 = expand_dependencies(g, [src1.symbol_id], max_hops=1)
    assert [e.symbol_id for e in exp1] == [ext_tgt.symbol_id]

    exp2 = expand_dependencies(g, [src2.symbol_id], max_hops=1)
    assert [e.symbol_id for e in exp2] == [amb_tgt2.symbol_id]
    assert exp2[0].resolution_status == ResolutionStatus.PARTIAL
    assert exp2[0].priority < exp1[0].priority
