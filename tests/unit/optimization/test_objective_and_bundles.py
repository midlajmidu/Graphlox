"""Hand-calculable mathematical tests for ADCO v1.1 objective, bundles, and span feasibility."""

from __future__ import annotations

import hashlib

import pytest

from graphlox.intelligence import (
    CandidateFeatureRecord,
    LexicalScoreBreakdown,
    RequirementKind,
    RequirementSet,
    RequirementUnit,
    TaskKind,
)
from graphlox.models import (
    Candidate,
    CodeGraph,
    ContextTier,
    Relationship,
    RelationshipType,
    SourceFile,
    Symbol,
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)
from graphlox.optimization import (
    ADCOConfig,
    ADCOObjectiveEvaluator,
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    apply_bundle,
    build_and_degrade_bundle,
    mandatory_dependencies_for,
    violates_span_containment,
)

H = hashlib.sha256(b"class A:\n    def f(): pass\n").hexdigest()


def test_hand_calculated_objective_exact_marginal_gain_and_no_double_counting() -> None:
    cfg = ADCOConfig(w_rel=0.6, w_dep=0.4, w_cov=1.0)
    r1 = RequirementUnit(
        "r1", "verify", "verify", RequirementKind.CODE_IDENTIFIER, 1.0, True, "test"
    )
    r2 = RequirementUnit(
        "r2", "missing", "missing", RequirementKind.EXPLICIT_CONSTRAINT, 1.0, True, "test"
    )
    req_set = RequirementSet(
        requirements=(r1, r2),
        matchable_requirements=(r1,),
        unresolved_explicit_requirements=(r2,),
        unmatched_non_explicit_keywords=(),
        symbol_matches=(("s1", (("r1", 0.8),)),),
    )
    cand = Candidate(
        candidate_id="c1",
        symbol_id="s1",
        relevance_score=0.5,
        dependency_score=0.25,
        freshness_score=0.8,
        confidence_score=0.9,
    )
    feat = CandidateFeatureRecord(
        candidate_id="c1",
        symbol_id="s1",
        file_id="f1",
        span_id=None,
        is_seed=True,
        expansion_hop=0,
        provenance="seed",
        lexical=LexicalScoreBreakdown("s1", 1.0, 1.0, 0.5, 0.5, 0.5),
        ppr_score=0.25,
        requirement_matches=(("r1", 0.8),),
        available_tiers=(
            ContextTier.TIER_1_SUMMARY,
            ContextTier.TIER_2_SIGNATURE,
            ContextTier.TIER_3_FULL_CODE,
        ),
    )
    ev = ADCOObjectiveEvaluator(
        candidates={"s1": cand},
        features={"s1": feat},
        requirements=req_set,
        task_kind=TaskKind.BUG_FIX,
        config=cfg,
    )

    # Hand-calculated: base = 0.9 * 0.8 * (0.6 * 0.5 + 0.4 * 0.25) = 0.72 * 0.4 = 0.288
    # BUG_FIX fidelities: eta(1)=0.20, eta(2)=0.55, eta(3)=1.0
    assert ev.node_utility("s1", ContextTier.TIER_1_SUMMARY) == pytest.approx(0.20 * 0.288)
    assert ev.node_utility("s1", ContextTier.TIER_2_SIGNATURE) == pytest.approx(0.55 * 0.288)
    assert ev.node_utility("s1", ContextTier.TIER_3_FULL_CODE) == pytest.approx(1.00 * 0.288)

    s_t1 = {"s1": ContextTier.TIER_1_SUMMARY}
    s_t2 = {"s1": ContextTier.TIER_2_SIGNATURE}
    s_t3 = {"s1": ContextTier.TIER_3_FULL_CODE}

    # Matchable coverage uses R_match={r1} (weight 1.0); total uses {r1, r2} (weight 2.0).
    assert ev.matchable_coverage(s_t3) == pytest.approx(0.8)
    assert ev.total_coverage(s_t3) == pytest.approx(0.4)

    # Exact marginal gain equals independent difference F(S oplus B) - F(S), zero double-counting.
    gain_1_to_2 = ev.marginal_gain(s_t1, {"s1": ContextTier.TIER_2_SIGNATURE})
    assert gain_1_to_2 == pytest.approx(ev.evaluate(s_t2) - ev.evaluate(s_t1))
    assert gain_1_to_2 == pytest.approx((0.55 - 0.20) * (0.288 + 0.8))

    gain_2_to_3 = ev.marginal_gain(s_t2, {"s1": ContextTier.TIER_3_FULL_CODE})
    assert gain_2_to_3 == pytest.approx(ev.evaluate(s_t3) - ev.evaluate(s_t2))
    assert apply_bundle(s_t2, {"s1": ContextTier.TIER_1_SUMMARY}) == s_t2  # Monotone


def test_mandatory_one_hop_no_cascade_degradation_and_span_containment() -> None:
    g = CodeGraph(repo_id="r_mand")
    sf = SourceFile.create("r_mand", "app.py", "python", H, size_bytes=200)
    g.add_source_file(sf)

    # Chain A -> B -> C, plus enclosing class Cls containing A.
    cls_s = Symbol.create("Cls", SymbolType.CLASS, sf.file_id, "python")
    a = Symbol.create("a", SymbolType.METHOD, sf.file_id, "python", parent_scope_id=cls_s.symbol_id)
    b = Symbol.create("b", SymbolType.FUNCTION, sf.file_id, "python")
    c = Symbol.create("c", SymbolType.FUNCTION, sf.file_id, "python")
    for s in (cls_s, a, b, c):
        g.add_symbol(s)
        g.add_tier1(Tier1Summary(s.symbol_id, s.symbol_type, s.name, "app.py", "L1-L2", s.name))
        g.add_tier2(Tier2Signature(s.symbol_id, f"sp_{s.symbol_id}", f"def {s.name}(): ..."))

    sp_cls = SymbolSpan(
        f"sp_{cls_s.symbol_id}", cls_s.symbol_id, sf.file_id, 1, 10, 0, 100, H, "python"
    )
    sp_a = SymbolSpan(
        f"sp_{a.symbol_id}",
        a.symbol_id,
        sf.file_id,
        2,
        5,
        10,
        50,
        H,
        "python",
        parent_span_id=sp_cls.span_id,
    )
    sp_b = SymbolSpan(f"sp_{b.symbol_id}", b.symbol_id, sf.file_id, 12, 15, 110, 150, H, "python")
    sp_c = SymbolSpan(f"sp_{c.symbol_id}", c.symbol_id, sf.file_id, 17, 20, 160, 195, H, "python")
    for sp, body in (
        (sp_cls, "class Cls:\n    def a(): return b()\n"),
        (sp_a, "def a():\n    return b()\n"),
        (sp_b, "def b():\n    return c()\n"),
        (sp_c, "def c():\n    return 1\n"),
    ):
        g.add_span(sp)
        g.add_tier3(Tier3FullCode(sp.symbol_id, sp, H, content=body))

    g.add_relationship(Relationship(cls_s.symbol_id, a.symbol_id, RelationshipType.CONTAINS, "ast"))
    g.add_relationship(Relationship(a.symbol_id, b.symbol_id, RelationshipType.CALLS, "ast"))
    g.add_relationship(Relationship(b.symbol_id, c.symbol_id, RelationshipType.CALLS, "ast"))

    # Strictly 1-hop mandatory deps for A: Cls and B, NEVER C (no transitive cascade!).
    deps_a = mandatory_dependencies_for(g, a.symbol_id)
    assert set(deps_a) == {cls_s.symbol_id, b.symbol_id}
    assert c.symbol_id not in deps_a

    # Span containment prevents selecting both Cls and A at Tier 3 simultaneously.
    assert violates_span_containment(
        g,
        {cls_s.symbol_id: ContextTier.TIER_3_FULL_CODE},
        {a.symbol_id: ContextTier.TIER_3_FULL_CODE},
    )
    # Non-contained A and B can coexist at Tier 3.
    assert not violates_span_containment(
        g,
        {a.symbol_id: ContextTier.TIER_3_FULL_CODE},
        {b.symbol_id: ContextTier.TIER_3_FULL_CODE},
    )

    memo = MemoizedBlockTokenizer(TiktokenTokenizer())
    # Generous budget: A at Tier 3 + Cls, B at Tier 2 (C excluded).
    res_full = build_and_degrade_bundle(
        graph=g,
        symbol_id=a.symbol_id,
        target_tier=ContextTier.TIER_3_FULL_CODE,
        state={},
        remaining_budget=1000,
        seed_set={a.symbol_id},
        dep_scores={cls_s.symbol_id: 0.9, b.symbol_id: 0.2},
        tokenizer=memo,
    )
    assert res_full.bundle == {
        a.symbol_id: ContextTier.TIER_3_FULL_CODE,
        cls_s.symbol_id: ContextTier.TIER_2_SIGNATURE,
        b.symbol_id: ContextTier.TIER_2_SIGNATURE,
    }
    assert c.symbol_id not in res_full.bundle

    # Tiny budget: seed A cannot downgrade to T2, rejects with explicit OmittedDependency notices.
    res_tiny = build_and_degrade_bundle(
        graph=g,
        symbol_id=a.symbol_id,
        target_tier=ContextTier.TIER_3_FULL_CODE,
        state={},
        remaining_budget=5,
        seed_set={a.symbol_id},
        dep_scores={cls_s.symbol_id: 0.9, b.symbol_id: 0.2},
        tokenizer=memo,
    )
    assert res_tiny.bundle is None
    assert len(res_tiny.omitted_dependencies) == 2


def test_partial_span_overlap_identical_spans_existing_deps_and_tier_upgrade_deltas() -> None:
    """Cover partial overlap vs identical spans, pre-satisfied T2/T3 deps, and upgrade deltas."""
    g = CodeGraph(repo_id="r_edge")
    sf = SourceFile.create("r_edge", "edge.py", "python", H, size_bytes=300)
    g.add_source_file(sf)

    s1 = Symbol.create("s1", SymbolType.FUNCTION, sf.file_id, "python")
    s2 = Symbol.create("s2", SymbolType.FUNCTION, sf.file_id, "python")
    s3 = Symbol.create("s3", SymbolType.FUNCTION, sf.file_id, "python")
    for s in (s1, s2, s3):
        g.add_symbol(s)
        g.add_tier1(Tier1Summary(s.symbol_id, s.symbol_type, s.name, "edge.py", "L1-L2", s.name))
        g.add_tier2(Tier2Signature(s.symbol_id, f"sp_{s.symbol_id}", f"def {s.name}(x: int): ..."))

    # s1: [0, 50], s2: [30, 80] (partial overlap), s3: [0, 50] (identical to s1).
    sp1 = SymbolSpan(f"sp_{s1.symbol_id}", s1.symbol_id, sf.file_id, 1, 5, 0, 50, H, "python")
    sp2 = SymbolSpan(f"sp_{s2.symbol_id}", s2.symbol_id, sf.file_id, 3, 8, 30, 80, H, "python")
    sp3 = SymbolSpan(f"sp_{s3.symbol_id}", s3.symbol_id, sf.file_id, 1, 5, 0, 50, H, "python")
    for sp, body in (
        (sp1, "def s1(x: int):\n    return s2(x)\n"),
        (sp2, "def s2(x: int):\n    return x + 1\n"),
        (sp3, "def s3(x: int):\n    return 0\n"),
    ):
        g.add_span(sp)
        g.add_tier3(Tier3FullCode(sp.symbol_id, sp, H, content=body))

    rel_call = Relationship(s1.symbol_id, s2.symbol_id, RelationshipType.CALLS, "ast")
    g.add_relationship(rel_call)

    # Partial span overlap does NOT conflict; identical spans DO conflict.
    assert not violates_span_containment(
        g,
        {s1.symbol_id: ContextTier.TIER_3_FULL_CODE},
        {s2.symbol_id: ContextTier.TIER_3_FULL_CODE},
    )
    assert violates_span_containment(
        g,
        {s1.symbol_id: ContextTier.TIER_3_FULL_CODE},
        {s3.symbol_id: ContextTier.TIER_3_FULL_CODE},
    )

    memo = MemoizedBlockTokenizer(TiktokenTokenizer())

    # Tier upgrade token deltas: EXCLUDED->T1, T1->T2, T2->T3 (zero edge cost when single node).
    c_t1 = memo.block_tokens(g, s2.symbol_id, ContextTier.TIER_1_SUMMARY)
    c_t2 = memo.block_tokens(g, s2.symbol_id, ContextTier.TIER_2_SIGNATURE)
    c_t3 = memo.block_tokens(g, s2.symbol_id, ContextTier.TIER_3_FULL_CODE)
    assert memo.incremental_bundle_cost(g, {}, {s2.symbol_id: ContextTier.TIER_1_SUMMARY}) == c_t1
    assert (
        memo.incremental_bundle_cost(
            g,
            {s2.symbol_id: ContextTier.TIER_1_SUMMARY},
            {s2.symbol_id: ContextTier.TIER_2_SIGNATURE},
        )
        == c_t2 - c_t1
    )
    assert (
        memo.incremental_bundle_cost(
            g,
            {s2.symbol_id: ContextTier.TIER_2_SIGNATURE},
            {s2.symbol_id: ContextTier.TIER_3_FULL_CODE},
        )
        == c_t3 - c_t2
    )

    # Pre-satisfied mandatory dep (s2 at Tier 2 or Tier 3) is NOT re-added or re-charged.
    for existing_dep_tier in (ContextTier.TIER_2_SIGNATURE, ContextTier.TIER_3_FULL_CODE):
        res = build_and_degrade_bundle(
            graph=g,
            symbol_id=s1.symbol_id,
            target_tier=ContextTier.TIER_3_FULL_CODE,
            state={s2.symbol_id: existing_dep_tier},
            remaining_budget=500,
            seed_set={s1.symbol_id},
            dep_scores={s2.symbol_id: 0.5},
            tokenizer=memo,
        )
        assert res.bundle == {s1.symbol_id: ContextTier.TIER_3_FULL_CODE}
        expected_cost = memo.block_tokens(
            g, s1.symbol_id, ContextTier.TIER_3_FULL_CODE
        ) + memo.edge_tokens(rel_call)
        assert res.cost == expected_cost
