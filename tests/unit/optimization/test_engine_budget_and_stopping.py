"""Tests for ADCO v1.1 greedy, best-of-two safeguard, strict budget, stopping, and determinism."""

from __future__ import annotations

import hashlib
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
from graphlox.interfaces import OptimizerInterface, TokenizerInterface
from graphlox.models import (
    Candidate,
    CodeGraph,
    ContextSelection,
    ContextTier,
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
    ADCOOptimizer,
    MemoizedBlockTokenizer,
    StoppingReason,
    TiktokenTokenizer,
    compute_working_budget,
    has_code_tier3,
)

FIXTURE_REPO = (
    Path(__file__).resolve().parents[2] / "fixtures" / "python_repositories" / "sample_repo"
)
H = hashlib.sha256(b"dummy").hexdigest()


def test_tokenizer_conformance_memoization_and_working_budget() -> None:
    tok = TiktokenTokenizer()
    assert isinstance(tok, TokenizerInterface)
    assert tok.tokenizer_id.startswith("tiktoken:")
    assert compute_working_budget(1000, 50, 0.02) == 930

    g = CodeGraph(repo_id="r_tok")
    sf = SourceFile.create("r_tok", "a.py", "python", H)
    g.add_source_file(sf)
    s = Symbol.create("fn", SymbolType.FUNCTION, sf.file_id, "python")
    g.add_symbol(s)
    g.add_tier1(Tier1Summary(s.symbol_id, s.symbol_type, "fn", "a.py", "L1-L2", "fn()"))

    memo = MemoizedBlockTokenizer(tok)
    c1 = memo.block_tokens(g, s.symbol_id, ContextTier.TIER_1_SUMMARY)
    c2 = memo.block_tokens(g, s.symbol_id, ContextTier.TIER_1_SUMMARY)
    assert c1 == c2 and c1 > 0
    assert memo.cache_misses == 1 and memo.cache_hits == 1


def test_has_code_tier3_rejects_test_only_and_accepts_impl_code() -> None:
    g = CodeGraph(repo_id="r_guard")
    sf_test = SourceFile.create("r_guard", "tests/test_a.py", "python", H)
    sf_impl = SourceFile.create("r_guard", "pkg/a.py", "python", H)
    g.add_source_file(sf_test)
    g.add_source_file(sf_impl)
    t_sym = Symbol.create("test_x", SymbolType.TEST, sf_test.file_id, "python")
    i_sym = Symbol.create("impl_x", SymbolType.FUNCTION, sf_impl.file_id, "python")
    g.add_symbol(t_sym)
    g.add_symbol(i_sym)

    assert not has_code_tier3(g, {t_sym.symbol_id: ContextTier.TIER_3_FULL_CODE})
    assert not has_code_tier3(g, {i_sym.symbol_id: ContextTier.TIER_2_SIGNATURE})
    assert has_code_tier3(g, {i_sym.symbol_id: ContextTier.TIER_3_FULL_CODE})


def test_best_of_two_prevents_tiny_item_starvation() -> None:
    """Prove Tier-3 anchor safeguard prevents tiny Tier-1 items from starving a key seed."""
    g = CodeGraph(repo_id="r_starve")
    sf = SourceFile.create("r_starve", "pkg/core.py", "python", H, size_bytes=500)
    g.add_source_file(sf)

    # High-value Tier-3 seed (large body ~90 tokens) + 5 tiny decoy symbols (~10 tokens each).
    target = Symbol.create("big_target", SymbolType.FUNCTION, sf.file_id, "python")
    g.add_symbol(target)
    sp_t = SymbolSpan(
        f"sp_{target.symbol_id}", target.symbol_id, sf.file_id, 1, 20, 0, 300, H, "python"
    )
    g.add_span(sp_t)
    g.add_tier1(
        Tier1Summary(
            target.symbol_id, SymbolType.FUNCTION, "big_target", "pkg/core.py", "L1-L20", "t"
        )
    )
    g.add_tier2(
        Tier2Signature(target.symbol_id, sp_t.span_id, "def big_target(x: int) -> int: ...")
    )
    big_body = "def big_target(x: int) -> int:\n" + ("    x = x + 1\n" * 18) + "    return x\n"
    g.add_tier3(Tier3FullCode(target.symbol_id, sp_t, H, content=big_body))

    req = RequirementUnit(
        "r1", "big_target", "big_target", RequirementKind.CODE_IDENTIFIER, 1.0, True, "test"
    )
    cands: list[Candidate] = [
        Candidate("c_target", target.symbol_id, relevance_score=1.0, dependency_score=1.0)
    ]
    feats: list[CandidateFeatureRecord] = [
        CandidateFeatureRecord(
            "c_target",
            target.symbol_id,
            sf.file_id,
            sp_t.span_id,
            True,
            0,
            "seed",
            LexicalScoreBreakdown(target.symbol_id, 1.0, 1.0, 1.0, 1.0, 1.0),
            1.0,
            (("r1", 1.0),),
            (
                ContextTier.TIER_1_SUMMARY,
                ContextTier.TIER_2_SIGNATURE,
                ContextTier.TIER_3_FULL_CODE,
            ),
        )
    ]
    for i in range(6):
        d = Symbol.create(f"d{i}", SymbolType.FUNCTION, sf.file_id, "python")
        g.add_symbol(d)
        g.add_tier1(
            Tier1Summary(
                d.symbol_id, SymbolType.FUNCTION, f"d{i}", "pkg/core.py", f"L{i + 1}", f"d{i}"
            )
        )
        cands.append(
            Candidate(
                f"c_d{i}",
                d.symbol_id,
                available_tiers=(ContextTier.TIER_1_SUMMARY,),
                relevance_score=0.45,
                dependency_score=0.45,
            )
        )
        feats.append(
            CandidateFeatureRecord(
                f"c_d{i}",
                d.symbol_id,
                sf.file_id,
                None,
                False,
                1,
                "expanded:calls",
                LexicalScoreBreakdown(d.symbol_id, 0.4, 0.4, 0.4, 0.0, 0.45),
                0.45,
                (),
                (ContextTier.TIER_1_SUMMARY,),
            )
        )

    intel = CandidateIntelligenceResult(
        task_text="Fix big_target",
        task_kind=TaskKind.BUG_FIX,
        requirement_set=RequirementSet(
            (req,), (req,), (), (), ((target.symbol_id, (("r1", 1.0),)),)
        ),
        seed_symbol_ids=(target.symbol_id,),
        candidates=tuple(cands),
        features=tuple(feats),
        expanded_neighbors=(),
        ppr_scores={target.symbol_id: 1.0},
        elapsed_seconds=0.0,
    )

    opt = ADCOOptimizer()
    assert isinstance(opt, OptimizerInterface)
    # Budget fits big_target at Tier 3 (~160 tokens), while tiny Tier-1 items could crowd it out.
    res = opt.optimize(g, intel, token_budget=220)
    assert res.exact_rendered_tokens <= 220
    assert any(
        sc.symbol_id == target.symbol_id and sc.tier == ContextTier.TIER_3_FULL_CODE
        for sc in res.selection.selected_candidates
    )


def test_end_to_end_fixture_strict_budget_unresolved_notices_and_determinism() -> None:
    graph = build_code_graph(
        extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True)
    )
    intel = generate_candidates(
        graph,
        "Fix `AuthService.verify` in pkg/service.py when calling `normalize_token`",
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=["missing_explicit_xyz"],
    )
    opt = ADCOOptimizer(config=ADCOConfig(gamma_cov=0.90))

    r1 = opt.optimize(graph, intel, token_budget=400)
    r2 = opt.optimize(graph, intel, token_budget=400)
    assert r1.selection == r2.selection
    assert r1.rendered_text == r2.rendered_text
    assert r1.exact_rendered_tokens <= 400
    assert r1.selection.within_budget
    assert not r1.selection.all_explicit_requirements_resolved
    assert r1.selection.total_coverage < 1.0
    assert "[UNRESOLVED_EXPLICIT_REQUIREMENT: missing_explicit_xyz" in r1.rendered_text
    assert ContextSelection.from_dict(r1.selection.to_dict()) == r1.selection

    # Extreme tight budget triggers strict fallback without ever exceeding B.
    r_tight = opt.optimize(graph, intel, token_budget=30)
    assert r_tight.exact_rendered_tokens <= 30
    assert r_tight.stopping_reason in (
        StoppingReason.BUDGET_EXHAUSTED,
        StoppingReason.MARGINAL_UTILITY_FLOOR,
        StoppingReason.COVERAGE_SUFFICIENT,
    )


def test_tight_budget_selects_feasible_lower_tier_despite_rejected_tier3_omissions() -> None:
    """Regression for B=150 dogfood bug: rejected Tier-3 omission notices stay out-of-band."""
    g = CodeGraph(repo_id="r_tight_t1")
    sf = SourceFile.create("r_tight_t1", "pkg/mod.py", "python", H, size_bytes=1200)
    g.add_source_file(sf)

    # Seed S has a large body + 4 mandatory deps (Tier-3 bundle > 300 tokens, cannot fit in B=100).
    # Yet S at Tier 1 (~20 tokens) IS feasible and MUST be selected!
    seed = Symbol.create("heavy_seed", SymbolType.FUNCTION, sf.file_id, "python")
    g.add_symbol(seed)
    sp_s = SymbolSpan(
        f"sp_{seed.symbol_id}", seed.symbol_id, sf.file_id, 1, 30, 0, 600, H, "python"
    )
    g.add_span(sp_s)
    g.add_tier1(
        Tier1Summary(seed.symbol_id, SymbolType.FUNCTION, "heavy_seed", "pkg/mod.py", "L1", "heavy")
    )
    g.add_tier2(Tier2Signature(seed.symbol_id, sp_s.span_id, "def heavy_seed(a: int) -> int: ..."))
    g.add_tier3(
        Tier3FullCode(
            seed.symbol_id,
            sp_s,
            H,
            content="def heavy_seed(a: int) -> int:\n" + ("    a += 1\n" * 35) + "    return a\n",
        )
    )

    from graphlox.models import Relationship, RelationshipType

    for i in range(4):
        dep = Symbol.create(f"dep_{i}", SymbolType.FUNCTION, sf.file_id, "python")
        g.add_symbol(dep)
        g.add_tier1(
            Tier1Summary(
                dep.symbol_id, SymbolType.FUNCTION, f"dep_{i}", "pkg/mod.py", "L40", f"d{i}"
            )
        )
        g.add_tier2(
            Tier2Signature(dep.symbol_id, f"sp_{dep.symbol_id}", f"def dep_{i}(x: int) -> int: ...")
        )
        g.add_relationship(
            Relationship(seed.symbol_id, dep.symbol_id, RelationshipType.CALLS, "ast")
        )

    req = RequirementUnit(
        "r1", "heavy_seed", "heavy_seed", RequirementKind.CODE_IDENTIFIER, 1.0, True, "test"
    )
    all_tiers = (
        ContextTier.TIER_1_SUMMARY,
        ContextTier.TIER_2_SIGNATURE,
        ContextTier.TIER_3_FULL_CODE,
    )
    cand = Candidate("c_seed", seed.symbol_id, all_tiers, relevance_score=1.0, dependency_score=1.0)
    feat = CandidateFeatureRecord(
        "c_seed",
        seed.symbol_id,
        sf.file_id,
        sp_s.span_id,
        True,
        0,
        "seed",
        LexicalScoreBreakdown(seed.symbol_id, 1.0, 1.0, 1.0, 1.0, 1.0),
        1.0,
        (("r1", 1.0),),
        all_tiers,
    )
    intel = CandidateIntelligenceResult(
        task_text="Fix heavy_seed",
        task_kind=TaskKind.BUG_FIX,
        requirement_set=RequirementSet((req,), (req,), (), (), ((seed.symbol_id, (("r1", 1.0),)),)),
        seed_symbol_ids=(seed.symbol_id,),
        candidates=(cand,),
        features=(feat,),
        expanded_neighbors=(),
        ppr_scores={seed.symbol_id: 1.0},
        elapsed_seconds=0.0,
    )

    res = ADCOOptimizer().optimize(g, intel, token_budget=100)
    assert res.exact_rendered_tokens <= 100
    assert len(res.selection.selected_candidates) == 1
    assert res.selection.selected_candidates[0].symbol_id == seed.symbol_id
    assert res.selection.selected_candidates[0].tier in (
        ContextTier.TIER_1_SUMMARY,
        ContextTier.TIER_2_SIGNATURE,
    )
    # Out-of-band rejection notices are preserved in selection.omitted_dependencies,
    # NOT injected into rendered_text to evict the valid Tier-1/Tier-2 selection.
    assert len(res.selection.omitted_dependencies) == 4
    assert "[DEPENDENCY_OMITTED:" not in res.rendered_text


def test_overflow_correction_utility_floor_max_depth_and_deterministic_tie_breaking() -> None:
    """Verify BPE overflow fallback, marginal utility floor, max_depth, and tie-breaking."""
    g = CodeGraph(repo_id="r_edges")
    sf = SourceFile.create("r_edges", "pkg/m.py", "python", H, size_bytes=300)
    g.add_source_file(sf)

    # Two identical-score, identical-cost symbols to test deterministic canonical-ID tie-breaking.
    s_a = Symbol(
        symbol_id="sym_0001_alpha",
        name="fn_a",
        symbol_type=SymbolType.FUNCTION,
        file_id=sf.file_id,
        language="python",
        qualified_name="pkg.m.fn_a",
    )
    s_b = Symbol(
        symbol_id="sym_0002_beta",
        name="fn_b",
        symbol_type=SymbolType.FUNCTION,
        file_id=sf.file_id,
        language="python",
        qualified_name="pkg.m.fn_b",
    )
    s_deep = Symbol(
        symbol_id="sym_0003_deep",
        name="fn_d",
        symbol_type=SymbolType.FUNCTION,
        file_id=sf.file_id,
        language="python",
        qualified_name="pkg.m.fn_d",
    )
    for s in (s_a, s_b, s_deep):
        g.add_symbol(s)
        g.add_tier1(
            Tier1Summary(s.symbol_id, SymbolType.FUNCTION, s.name, "pkg/m.py", "L1", "same text")
        )

    t1_only = (ContextTier.TIER_1_SUMMARY,)
    cands_rev = (
        Candidate("c_deep", s_deep.symbol_id, t1_only, relevance_score=1.0, dependency_score=1.0),
        Candidate("c_b", s_b.symbol_id, t1_only, relevance_score=0.5, dependency_score=0.5),
        Candidate("c_a", s_a.symbol_id, t1_only, relevance_score=0.5, dependency_score=0.5),
    )
    feats_rev = (
        CandidateFeatureRecord(
            "c_deep",
            s_deep.symbol_id,
            sf.file_id,
            None,
            False,
            5,
            "expanded",
            LexicalScoreBreakdown(s_deep.symbol_id, 1.0, 0.0, 0.0, 0.0, 1.0),
            1.0,
            (),
            t1_only,
        ),
        CandidateFeatureRecord(
            "c_b",
            s_b.symbol_id,
            sf.file_id,
            None,
            False,
            1,
            "expanded",
            LexicalScoreBreakdown(s_b.symbol_id, 0.5, 0.0, 0.0, 0.0, 0.5),
            0.5,
            (),
            t1_only,
        ),
        CandidateFeatureRecord(
            "c_a",
            s_a.symbol_id,
            sf.file_id,
            None,
            False,
            1,
            "expanded",
            LexicalScoreBreakdown(s_a.symbol_id, 0.5, 0.0, 0.0, 0.0, 0.5),
            0.5,
            (),
            t1_only,
        ),
    )
    empty_reqs = RequirementSet((), (), (), (), ())
    intel = CandidateIntelligenceResult(
        task_text="Tie break test",
        task_kind=TaskKind.BUG_FIX,
        requirement_set=empty_reqs,
        seed_symbol_ids=(),
        candidates=cands_rev,
        features=feats_rev,
        expanded_neighbors=(),
        ppr_scores={s_a.symbol_id: 0.5, s_b.symbol_id: 0.5, s_deep.symbol_id: 1.0},
        elapsed_seconds=0.0,
    )

    # 1. max_depth=2 excludes s_deep (hop=5); tight budget fits 1 node -> s_a wins tie over s_b.
    res_tie = ADCOOptimizer(config=ADCOConfig(max_depth=2)).optimize(g, intel, token_budget=25)
    assert res_tie.exact_rendered_tokens <= 25
    selected_ids = [sc.symbol_id for sc in res_tie.selection.selected_candidates]
    assert s_deep.symbol_id not in selected_ids
    assert selected_ids == [s_a.symbol_id]

    # 2. Marginal utility floor stops immediately when epsilon_util exceeds all densities.
    res_floor = ADCOOptimizer(config=ADCOConfig(epsilon_util=10.0)).optimize(
        g, intel, token_budget=500
    )
    assert res_floor.stopping_reason == StoppingReason.MARGINAL_UTILITY_FLOOR
    assert len(res_floor.selection.selected_candidates) == 0

    # 3. Complete-render BPE overflow correction: custom tokenizer inflates rendered count above B.
    class _OverflowTokenizer:
        @property
        def tokenizer_id(self) -> str:
            return "test:overflow"

        def count_tokens(self, text: str) -> int:
            return 10 if text else 0

        def count_rendered_context(self, rendered_text: str) -> int:
            # Header = 5; each [T1] block adds 30 tokens on full render (exceeds block est. 10).
            return 5 + 30 * rendered_text.count("[T1]")

    res_ovf = ADCOOptimizer(
        config=ADCOConfig(max_depth=2), tokenizer=_OverflowTokenizer()
    ).optimize(g, intel, token_budget=40)
    assert res_ovf.exact_rendered_tokens <= 40
    # Greedy initially picks both s_a and s_b (working estimate 20 <= 34), full render = 65 > 40,
    # fallback Step 1 drops 1 node -> 35 <= 40!
    assert len(res_ovf.selection.selected_candidates) == 1
    assert res_ovf.exact_rendered_tokens == 35


def test_fallback_eviction_uses_lowest_density_not_lowest_utility_and_protects_seed_and_deps() -> (
    None
):
    """Demonstrate ADCO v1.1 §4.1 lowest-density fallback vs lowest-utility ordering.

    - ``opt_heavy`` has higher utility (0.16) but much larger cost (100) -> density 0.0016.
    - ``opt_compact`` has lower utility (0.10) but small cost (10) -> density 0.0100.
    Lowest-utility ordering would evict ``opt_compact``; ADCO v1.1 lowest-density ordering
    MUST evict ``opt_heavy`` first while preserving ``opt_compact``, the seed, and its
    mandatory dependency.
    """
    from graphlox.models import Relationship, RelationshipType
    from graphlox.optimization.objective import ADCOObjectiveEvaluator

    g = CodeGraph(repo_id="r_dens")
    sf = SourceFile.create("r_dens", "pkg/d.py", "python", H, size_bytes=500)
    g.add_source_file(sf)

    seed = Symbol.create("seed_fn", SymbolType.FUNCTION, sf.file_id, "python")
    mand_dep = Symbol.create("mand_dep", SymbolType.FUNCTION, sf.file_id, "python")
    opt_heavy = Symbol.create("opt_heavy", SymbolType.FUNCTION, sf.file_id, "python")
    opt_compact = Symbol.create("opt_compact", SymbolType.FUNCTION, sf.file_id, "python")
    for s in (seed, mand_dep, opt_heavy, opt_compact):
        g.add_symbol(s)
        g.add_tier1(
            Tier1Summary(s.symbol_id, SymbolType.FUNCTION, s.name, "pkg/d.py", "L1", s.name)
        )
        g.add_tier2(Tier2Signature(s.symbol_id, f"sp_{s.symbol_id}", f"def {s.name}(): ..."))
    sp_seed = SymbolSpan(
        f"sp_{seed.symbol_id}", seed.symbol_id, sf.file_id, 1, 3, 0, 30, H, "python"
    )
    g.add_span(sp_seed)
    g.add_tier3(
        Tier3FullCode(seed.symbol_id, sp_seed, H, content="def seed_fn():\n    return mand_dep()\n")
    )
    g.add_relationship(
        Relationship(seed.symbol_id, mand_dep.symbol_id, RelationshipType.CALLS, "ast")
    )

    all_tiers = (
        ContextTier.TIER_1_SUMMARY,
        ContextTier.TIER_2_SIGNATURE,
        ContextTier.TIER_3_FULL_CODE,
    )
    cands = {
        seed.symbol_id: Candidate(
            "c_seed", seed.symbol_id, all_tiers, relevance_score=1.0, dependency_score=1.0
        ),
        mand_dep.symbol_id: Candidate(
            "c_dep", mand_dep.symbol_id, all_tiers, relevance_score=0.1, dependency_score=0.1
        ),
        opt_heavy.symbol_id: Candidate(
            "c_heavy",
            opt_heavy.symbol_id,
            (ContextTier.TIER_1_SUMMARY,),
            relevance_score=0.8,
            dependency_score=0.8,
        ),
        opt_compact.symbol_id: Candidate(
            "c_compact",
            opt_compact.symbol_id,
            (ContextTier.TIER_1_SUMMARY,),
            relevance_score=0.5,
            dependency_score=0.5,
        ),
    }
    feats = {
        sid: CandidateFeatureRecord(
            c.candidate_id,
            sid,
            sf.file_id,
            None,
            sid == seed.symbol_id,
            0 if sid == seed.symbol_id else 1,
            "seed" if sid == seed.symbol_id else "expanded",
            LexicalScoreBreakdown(sid, c.relevance_score, 0.0, 0.0, 0.0, c.relevance_score),
            c.dependency_score,
            (),
            c.available_tiers,
        )
        for sid, c in cands.items()
    }
    cfg = ADCOConfig(w_rel=0.5, w_dep=0.5, w_cov=1.0)
    ev = ADCOObjectiveEvaluator(
        candidates=cands,
        features=feats,
        requirements=RequirementSet((), (), (), (), ()),
        task_kind=TaskKind.BUG_FIX,
        config=cfg,
    )

    # Confirm utility ordering vs density ordering diverge strictly on opt_heavy vs opt_compact.
    assert ev.node_utility(opt_heavy.symbol_id, ContextTier.TIER_1_SUMMARY) == pytest.approx(0.16)
    assert ev.node_utility(opt_compact.symbol_id, ContextTier.TIER_1_SUMMARY) == pytest.approx(0.10)

    class _ControlledCostTokenizer:
        @property
        def tokenizer_id(self) -> str:
            return "test:controlled_density"

        def count_tokens(self, text: str) -> int:
            if not text or text == "\n---\n":
                return 0
            if "opt_heavy" in text:
                return 100
            if "opt_compact" in text:
                return 10
            return 20

        def count_rendered_context(self, rendered_text: str) -> int:
            total = 5  # header
            if "seed_fn" in rendered_text:
                total += 20
            if "mand_dep" in rendered_text:
                total += 20
            if "opt_heavy" in rendered_text:
                total += 100
            if "opt_compact" in rendered_text:
                total += 10
            return total

    tok = _ControlledCostTokenizer()
    memo = MemoizedBlockTokenizer(tok)
    opt = ADCOOptimizer(config=cfg, tokenizer=tok)

    initial_state = {
        seed.symbol_id: ContextTier.TIER_3_FULL_CODE,
        mand_dep.symbol_id: ContextTier.TIER_2_SIGNATURE,
        opt_heavy.symbol_id: ContextTier.TIER_1_SUMMARY,
        opt_compact.symbol_id: ContextTier.TIER_1_SUMMARY,
    }
    # Initial render = 5 + 20 + 20 + 100 + 10 = 155 > B=60.
    # Dropping opt_heavy (density 0.0016) brings render to 55 <= 60;
    # dropping opt_compact (density 0.0100) would have left 145 > 60!
    final_state, _, final_toks, _, _ = opt._verify_and_enforce_budget(
        graph=g,
        state=initial_state,
        token_budget=60,
        seed_set={seed.symbol_id},
        evaluator=ev,
        memo_tok=memo,
        unresolved_explicit=(),
        initial_omitted=(),
    )
    assert final_toks == 55 <= 60
    assert opt_heavy.symbol_id not in final_state
    assert opt_compact.symbol_id in final_state
    assert final_state[seed.symbol_id] == ContextTier.TIER_3_FULL_CODE
    assert final_state[mand_dep.symbol_id] == ContextTier.TIER_2_SIGNATURE
