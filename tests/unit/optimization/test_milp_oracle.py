"""Tests for the optional offline Linearized MILP Oracle (SciPy / HiGHS)."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import (
    CandidateFeatureRecord,
    CandidateIntelligenceResult,
    LexicalScoreBreakdown,
    RequirementKind,
    RequirementSet,
    RequirementUnit,
    TaskKind,
    generate_candidates,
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
    ADCOOptimizer,
    mandatory_dependencies_for,
    solve_adco_milp_oracle,
    spans_conflict_at_tier3,
    unresolved_mandatory_count,
)

FIXTURE_REPO = (
    Path(__file__).resolve().parents[2] / "fixtures" / "python_repositories" / "sample_repo"
)
HAS_SCIPY = importlib.util.find_spec("scipy") is not None
H = hashlib.sha256(b"milp-fixture").hexdigest()


def test_milp_oracle_behavior_with_or_without_scipy() -> None:
    graph = build_code_graph(
        extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True)
    )
    intel = generate_candidates(
        graph,
        "Fix `AuthService.verify` in pkg/service.py",
        task_kind=TaskKind.BUG_FIX,
        max_candidates=20,
    )

    if not HAS_SCIPY:
        with pytest.raises(ImportError, match="scipy"):
            solve_adco_milp_oracle(graph, intel, token_budget=400)
        pytest.skip("Optional dependency `scipy` not installed in default dev environment")

    oracle = solve_adco_milp_oracle(graph, intel, token_budget=400)
    greedy = ADCOOptimizer().optimize(graph, intel, token_budget=400)
    assert oracle.linearized_token_cost <= oracle.working_budget
    assert unresolved_mandatory_count(graph, oracle.state) == 0
    if (
        unresolved_mandatory_count(
            graph, {sc.symbol_id: sc.tier for sc in greedy.selection.selected_candidates}
        )
        == 0
    ):
        assert oracle.objective_value >= greedy.objective_value - 1e-6


@pytest.mark.skipif(not HAS_SCIPY, reason="Optional dependency `scipy` not installed")
def test_milp_oracle_hand_calculable_max_coverage_mandatory_deps_and_span_containment() -> None:
    """Verify exact max-coverage (not sum), mandatory Tier3->Tier2, span containment, and q_e."""
    g = CodeGraph(repo_id="r_milp")
    sf = SourceFile.create("r_milp", "mod.py", "python", H, size_bytes=300)
    g.add_source_file(sf)

    # Cls contains method m1 (strictly contained spans), m1 calls helper h1.
    # Both m1 and h1 match the SAME requirement r1 (tests max-coverage, not sum!).
    cls_s = Symbol.create("Cls", SymbolType.CLASS, sf.file_id, "python")
    m1 = Symbol.create(
        "m1", SymbolType.METHOD, sf.file_id, "python", parent_scope_id=cls_s.symbol_id
    )
    h1 = Symbol.create("h1", SymbolType.FUNCTION, sf.file_id, "python")
    for s in (cls_s, m1, h1):
        g.add_symbol(s)
        g.add_tier1(Tier1Summary(s.symbol_id, s.symbol_type, s.name, "mod.py", "L1-L2", s.name))
        g.add_tier2(Tier2Signature(s.symbol_id, f"sp_{s.symbol_id}", f"def {s.name}(): ..."))

    sp_cls = SymbolSpan(
        f"sp_{cls_s.symbol_id}", cls_s.symbol_id, sf.file_id, 1, 10, 0, 120, H, "python"
    )
    sp_m1 = SymbolSpan(
        f"sp_{m1.symbol_id}",
        m1.symbol_id,
        sf.file_id,
        2,
        6,
        12,
        70,
        H,
        "python",
        parent_span_id=sp_cls.span_id,
    )
    sp_h1 = SymbolSpan(
        f"sp_{h1.symbol_id}", h1.symbol_id, sf.file_id, 12, 16, 130, 190, H, "python"
    )
    for sp, body in (
        (sp_cls, "class Cls:\n    def m1(self):\n        return h1()\n"),
        (sp_m1, "def m1(self):\n    return h1()\n"),
        (sp_h1, "def h1():\n    return 42\n"),
    ):
        g.add_span(sp)
        g.add_tier3(Tier3FullCode(sp.symbol_id, sp, H, content=body))

    g.add_relationship(
        Relationship(cls_s.symbol_id, m1.symbol_id, RelationshipType.CONTAINS, "ast")
    )
    g.add_relationship(Relationship(m1.symbol_id, h1.symbol_id, RelationshipType.CALLS, "ast"))

    r1 = RequirementUnit("r1", "m1", "m1", RequirementKind.CODE_IDENTIFIER, 1.0, True, "test")
    req_set = RequirementSet(
        requirements=(r1,),
        matchable_requirements=(r1,),
        unresolved_explicit_requirements=(),
        unmatched_non_explicit_keywords=(),
        symbol_matches=(
            (m1.symbol_id, (("r1", 1.0),)),
            (h1.symbol_id, (("r1", 0.6),)),
        ),
    )

    all_tiers = (
        ContextTier.TIER_1_SUMMARY,
        ContextTier.TIER_2_SIGNATURE,
        ContextTier.TIER_3_FULL_CODE,
    )
    cands = (
        Candidate("c_cls", cls_s.symbol_id, all_tiers, relevance_score=0.4, dependency_score=0.4),
        Candidate("c_m1", m1.symbol_id, all_tiers, relevance_score=0.9, dependency_score=0.9),
        Candidate("c_h1", h1.symbol_id, all_tiers, relevance_score=0.5, dependency_score=0.5),
    )
    feats = tuple(
        CandidateFeatureRecord(
            c.candidate_id,
            c.symbol_id,
            sf.file_id,
            f"sp_{c.symbol_id}",
            c.symbol_id == m1.symbol_id,
            0 if c.symbol_id == m1.symbol_id else 1,
            "seed" if c.symbol_id == m1.symbol_id else "expanded",
            LexicalScoreBreakdown(c.symbol_id, c.relevance_score, 0.0, 0.0, 0.0, c.relevance_score),
            c.dependency_score,
            (("r1", 1.0),)
            if c.symbol_id == m1.symbol_id
            else ((("r1", 0.6),) if c.symbol_id == h1.symbol_id else ()),
            all_tiers,
        )
        for c in cands
    )
    intel = CandidateIntelligenceResult(
        task_text="Fix m1",
        task_kind=TaskKind.BUG_FIX,
        requirement_set=req_set,
        seed_symbol_ids=(m1.symbol_id,),
        candidates=cands,
        features=feats,
        expanded_neighbors=(),
        ppr_scores={c.symbol_id: c.dependency_score for c in cands},
        elapsed_seconds=0.0,
    )

    cfg = ADCOConfig(w_rel=0.5, w_dep=0.5, w_cov=1.0)
    ev = ADCOObjectiveEvaluator(
        candidates={c.symbol_id: c for c in cands},
        features={f.symbol_id: f for f in feats},
        requirements=req_set,
        task_kind=TaskKind.BUG_FIX,
        config=cfg,
    )

    oracle = solve_adco_milp_oracle(g, intel, token_budget=500, config=cfg)
    greedy = ADCOOptimizer(config=cfg).optimize(g, intel, token_budget=500)

    # 1. Exact agreement with independently evaluated F(S) (max-coverage, NOT sum).
    assert oracle.objective_value == pytest.approx(ev.evaluate(oracle.state))
    # Max coverage for r1 cannot exceed 1.0 even though both m1 and h1 match r1!
    assert ev.matchable_coverage(oracle.state) <= 1.0 + 1e-9

    # 2. Feasibility: mandatory 1-hop Tier 3 -> Tier 2 and span containment.
    assert oracle.linearized_token_cost <= oracle.working_budget
    assert unresolved_mandatory_count(g, oracle.state) == 0
    for sid, tier in oracle.state.items():
        if tier == ContextTier.TIER_3_FULL_CODE:
            for dep in mandatory_dependencies_for(g, sid):
                assert oracle.state.get(dep, ContextTier.EXCLUDED) >= ContextTier.TIER_2_SIGNATURE
    t3_nodes = [sid for sid, t in oracle.state.items() if t == ContextTier.TIER_3_FULL_CODE]
    for i, a in enumerate(t3_nodes):
        for b in t3_nodes[i + 1 :]:
            assert not spans_conflict_at_tier3(g, a, b)

    # 3. With generous budget, m1 at Tier 3 + Cls at Tier 2 + h1 at Tier 3 is optimal:
    #    u(m1,3)=0.9, u(Cls,2)=0.55*0.4=0.22, u(h1,3)=0.5, Cov=1.0 => F = 2.62.
    assert oracle.state[m1.symbol_id] == ContextTier.TIER_3_FULL_CODE
    assert oracle.state[cls_s.symbol_id] == ContextTier.TIER_2_SIGNATURE
    assert oracle.state[h1.symbol_id] == ContextTier.TIER_3_FULL_CODE
    assert oracle.objective_value == pytest.approx(0.9 + 0.55 * 0.4 + 0.5 + 1.0)
    assert oracle.objective_value >= greedy.objective_value - 1e-6

    # 4. Budget-accounting equivalence: MILP and greedy share the identical working budget
    #    b_work = B - c_header - ceil(0.02 * B) without double-subtracting c_header, and
    #    MILP's linearized LHS equals incremental_bundle_cost(graph, {}, state).
    assert oracle.working_budget == greedy.working_budget
    assert oracle.exact_rendered_tokens <= 500
    assert greedy.exact_rendered_tokens <= 500
