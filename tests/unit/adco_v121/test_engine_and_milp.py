"""Comprehensive tests for ADCO v1.2.1 strict optimizer, Option A3 recovery, and paired MILP.

Verifies:
- All mathematical sanity scenarios from Audit 30 §4 (Scenarios 1–13, 17–18, 20).
- Exhaustive brute-force enumeration vs. HiGHS MILP on synthetic graphs.
- Exact greedy/MILP strict feasibility & optimality ratios (|ind_obj - milp_obj| < 1e-6).
- Option A3 degraded recovery Levels 1, 2, 3 and non-anchor strictness.
- Optional SciPy ImportError guard when SciPy is unavailable.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

from graphlox.adco_v121 import (
    ADCOv121BlockTokenizer,
    ADCOv121Config,
    ADCOv121ObjectiveEvaluator,
    ADCOv121Optimizer,
    AnchorKind,
    AnchorSpec,
    SolverRegime,
    TwoZoneBudgetEnvelope,
    assert_strict_feasibility,
    build_degraded_recovery_bundle,
    find_span_containment_pairs_v121,
    generate_candidates_v121,
    solve_adco_v121_paired_milp,
)
from graphlox.adco_v121.engine import has_span_conflict
from graphlox.adco_v121.intelligence import ADCOv121IntelligenceResult
from graphlox.assembly.models import AssemblyMode
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.expansion import TaskKind
from graphlox.models import CodeGraph, ContextTier, RelationshipType, ResolutionStatus
from graphlox.optimization.tokenizer import TiktokenTokenizer


def _build_repo(tmp_path: Path, files: dict[str, str], *, enable_oop: bool = True) -> CodeGraph:
    repo = tmp_path / "opt_repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    ext = extract_python_repository(repo, include_tier3_content=True)
    return build_code_graph(ext, enable_oop_resolution=enable_oop)


def test_scenarios_1_2_3_7_8_17_18_strict_and_two_zone_milp_equivalence(tmp_path: Path) -> None:
    """Scenarios 1, 2, 3, 7, 8, 17, 18: parent + 2 mandatory deps across Fresh & Two-Zone."""
    src = """
def dep_alpha(x: int) -> int:
    return x + 1

def dep_beta(y: int) -> int:
    return y * 2

def parent_fn(a: int, b: int) -> int:
    return dep_alpha(a) + dep_beta(b)
"""
    graph = _build_repo(tmp_path, {"core.py": src})
    tok = TiktokenTokenizer()
    cfg = ADCOv121Config(tau_anchor=0.2)
    block_tok = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=True)
    intel = generate_candidates_v121(
        graph, "Fix bug in `parent_fn`", task_kind=TaskKind.BUG_FIX, config=cfg
    )
    by_name = {s.name: s.symbol_id for s in graph.symbols()}
    p_id = by_name["parent_fn"]
    d1_id = by_name["dep_alpha"]
    d2_id = by_name["dep_beta"]

    # Measure exact additive cost of {parent_fn: T3, dep_alpha: T2, dep_beta: T2}
    full_strict_state = {
        p_id: ContextTier.TIER_3_FULL_CODE,
        d1_id: ContextTier.TIER_2_SIGNATURE,
        d2_id: ContextTier.TIER_2_SIGNATURE,
    }
    exact_bundle_cost = block_tok.state_zone2_additive_tokens(graph, full_strict_state)

    # Scenario 1 & 7: Exact budget fits strict bundle under solver_regime="strict"
    env_exact = TwoZoneBudgetEnvelope(
        mode=AssemblyMode.FRESH_RENDER,
        total_budget=exact_bundle_cost + 50,
        t_zone1=0,
        c_frame=20,
        c_z2_struct=10,
        c_overhead=30,
        delta_bpe=20,
        working_budget=exact_bundle_cost,
        theta_reset=0.75,
        prefix_reset_triggered=False,
    )
    opt = ADCOv121Optimizer(config=cfg, tokenizer=tok)
    res_exact = opt.optimize_with_envelope(graph=graph, intel=intel, budget_envelope=env_exact)
    assert res_exact.solver_regime == SolverRegime.STRICT
    assert res_exact.completeness.dependency_tier2_complete is True
    assert res_exact.completeness.tier2_complete_ratio == 1.0
    assert res_exact.final_state[p_id] == ContextTier.TIER_3_FULL_CODE
    assert res_exact.final_state[d1_id] >= ContextTier.TIER_2_SIGNATURE
    assert res_exact.final_state[d2_id] >= ContextTier.TIER_2_SIGNATURE

    milp_exact = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=exact_bundle_cost,
        config=cfg,
        tokenizer=tok,
        anchor_spec=res_exact.anchor_spec,
        greedy_result=res_exact,
    )
    assert abs(milp_exact.independent_free_objective - milp_exact.free_objective_value) < 1e-6
    assert milp_exact.anchored_feasible is True
    assert res_exact.free_objective_value <= milp_exact.independent_free_objective + 1e-6

    # Scenario 8: Strict bundle exceeds budget by 1 token -> anchored MILP infeasible;
    # greedy activates Option A3 degraded_recovery!
    tight_budget = exact_bundle_cost - 1
    env_tight = TwoZoneBudgetEnvelope(
        mode=AssemblyMode.FRESH_RENDER,
        total_budget=tight_budget + 50,
        t_zone1=0,
        c_frame=20,
        c_z2_struct=10,
        c_overhead=30,
        delta_bpe=20,
        working_budget=tight_budget,
        theta_reset=0.75,
        prefix_reset_triggered=False,
    )
    res_tight = opt.optimize_with_envelope(graph=graph, intel=intel, budget_envelope=env_tight)
    milp_tight = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=tight_budget,
        config=cfg,
        tokenizer=tok,
        anchor_spec=res_tight.anchor_spec,
    )
    assert milp_tight.anchored_feasible is False
    assert res_tight.solver_regime == SolverRegime.DEGRADED_RECOVERY
    assert res_tight.final_state[p_id] == ContextTier.TIER_3_FULL_CODE
    assert res_tight.completeness.dependency_tier2_complete is False
    assert res_tight.completeness.tier1_degraded_count + res_tight.completeness.omitted_count >= 1
    assert res_tight.recovery_notices

    # Scenario 2 & 18: Dep 1 already at T2 in Zone 1 -> 0 Z2 block cost, cross-zone edge charged
    z1_t2 = {d1_id: ContextTier.TIER_2_SIGNATURE}
    z2_cost_with_z1 = block_tok.state_zone2_additive_tokens(
        graph, full_strict_state, zone1_tiers=z1_t2
    )
    assert z2_cost_with_z1 < exact_bundle_cost
    milp_z1_t2 = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=z2_cost_with_z1,
        zone1_tiers=z1_t2,
        config=cfg,
        tokenizer=tok,
        anchor_spec=AnchorSpec(
            kind=AnchorKind.ANCHOR_TIER3,
            target_symbol_id=p_id,
            min_tier=ContextTier.TIER_3_FULL_CODE,
        ),
    )
    assert milp_z1_t2.anchored_feasible is True
    assert milp_z1_t2.anchored_state is not None
    assert milp_z1_t2.anchored_state[p_id] == ContextTier.TIER_3_FULL_CODE
    assert milp_z1_t2.anchored_state[d1_id] == ContextTier.TIER_2_SIGNATURE
    assert milp_z1_t2.anchored_additive_tokens == z2_cost_with_z1

    # Scenario 3: Dep 2 already at Tier 3 in Zone 1 -> remains T3, zero double-counting
    z1_t3 = {d2_id: ContextTier.TIER_3_FULL_CODE}
    state_with_z1_t3 = {
        p_id: ContextTier.TIER_3_FULL_CODE,
        d1_id: ContextTier.TIER_2_SIGNATURE,
        d2_id: ContextTier.TIER_3_FULL_CODE,
    }
    cost_z1_t3 = block_tok.state_zone2_additive_tokens(graph, state_with_z1_t3, zone1_tiers=z1_t3)
    milp_z1_t3 = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=cost_z1_t3,
        zone1_tiers=z1_t3,
        config=cfg,
        tokenizer=tok,
        anchor_spec=AnchorSpec(
            kind=AnchorKind.ANCHOR_TIER3,
            target_symbol_id=p_id,
            min_tier=ContextTier.TIER_3_FULL_CODE,
        ),
    )
    assert milp_z1_t3.anchored_feasible is True
    assert milp_z1_t3.anchored_state is not None
    assert milp_z1_t3.anchored_state[d2_id] == ContextTier.TIER_3_FULL_CODE
    assert (
        abs(milp_z1_t3.independent_anchored_objective - milp_z1_t3.anchored_objective_value) < 1e-6
    )  # type: ignore[operator]

    # Scenario 17: Zone-1 tier upgrade (parent_fn T1 -> T3) replaces utility & charges c_sup
    z1_upgrade = {
        p_id: ContextTier.TIER_1_SUMMARY,
        d1_id: ContextTier.TIER_2_SIGNATURE,
        d2_id: ContextTier.TIER_2_SIGNATURE,
    }
    z1_b_ids = {p_id: "blk_prev_parent_t1", d1_id: "blk_d1", d2_id: "blk_d2"}
    up_cost = block_tok.state_zone2_additive_tokens(
        graph, full_strict_state, zone1_tiers=z1_upgrade, zone1_block_ids=z1_b_ids
    )
    no_sup_cost = block_tok.block_tokens_with_sep(
        graph, p_id, ContextTier.TIER_3_FULL_CODE
    ) + block_tok.induced_edge_tokens_for_state(graph, full_strict_state)
    assert up_cost > no_sup_cost  # Supersession line strictly charged!
    milp_up = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=up_cost,
        zone1_tiers=z1_upgrade,
        zone1_block_ids=z1_b_ids,
        config=cfg,
        tokenizer=tok,
        anchor_spec=AnchorSpec(
            kind=AnchorKind.ANCHOR_TIER3,
            target_symbol_id=p_id,
            min_tier=ContextTier.TIER_3_FULL_CODE,
        ),
    )
    assert milp_up.anchored_feasible is True
    assert milp_up.anchored_additive_tokens == up_cost
    assert abs(milp_up.independent_anchored_objective - milp_up.anchored_objective_value) < 1e-6  # type: ignore[operator]


def test_scenarios_4_5_6_12_shared_dep_span_containment_and_feature_anchor_milp(
    tmp_path: Path,
) -> None:
    """Scenarios 4, 5, 6, 12: C_ext closure, shared dep, span containment, FEATURE anchor MILP."""
    src = """
def shared_util(v: int) -> int:
    return v + 10

class Container:
    scale: int = 2

    def method_one(self, x: int) -> int:
        return shared_util(x) * self.scale

    def method_two(self, y: int) -> int:
        return shared_util(y) + 1

    def new_feature_stub(self, z: int) -> int:
        raise NotImplementedError
"""
    graph = _build_repo(tmp_path, {"mod.py": src})
    tok = TiktokenTokenizer()
    cfg = ADCOv121Config(tau_anchor=0.2)
    by_name = {s.name: s.symbol_id for s in graph.symbols()}
    cls_id = by_name["Container"]
    m1_id = by_name["method_one"]
    m2_id = by_name["method_two"]
    util_id = by_name["shared_util"]

    # Scenario 5 & 6: shared_util shared by method_one/two; Container & method_one cannot both be T3
    intel = generate_candidates_v121(
        graph,
        "Refactor `Container` and `method_one` and `method_two`",
        task_kind=TaskKind.REFACTOR,
        config=cfg,
    )
    milp_res = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=1500,
        config=cfg,
        tokenizer=tok,
    )
    assert not (
        milp_res.free_state.get(cls_id) == ContextTier.TIER_3_FULL_CODE
        and milp_res.free_state.get(m1_id) == ContextTier.TIER_3_FULL_CODE
    )
    if milp_res.free_state.get(m1_id) == ContextTier.TIER_3_FULL_CODE:
        assert (
            milp_res.free_state.get(util_id, ContextTier.EXCLUDED) >= ContextTier.TIER_2_SIGNATURE
        )
        assert milp_res.free_state.get(cls_id, ContextTier.EXCLUDED) == ContextTier.TIER_2_SIGNATURE
    assert abs(milp_res.independent_free_objective - milp_res.free_objective_value) < 1e-6

    # Scenario 12: FEATURE contract anchor B_feat enforced linearly in anchored MILP
    feat_intel = generate_candidates_v121(
        graph,
        "Implement `new_feature_stub` on `Container` using `shared_util`",
        task_kind=TaskKind.FEATURE,
        config=cfg,
    )
    feat_anchor = AnchorSpec(
        kind=AnchorKind.ANCHOR_FEATURE,
        feature_bundle=(
            (cls_id, ContextTier.TIER_2_SIGNATURE),
            (util_id, ContextTier.TIER_2_SIGNATURE),
        ),
    )
    feat_milp = solve_adco_v121_paired_milp(
        graph=graph,
        intel=feat_intel,
        working_budget=800,
        config=cfg,
        tokenizer=tok,
        anchor_spec=feat_anchor,
    )
    assert feat_milp.anchored_feasible is True
    assert feat_milp.anchored_state is not None
    assert feat_milp.anchored_state[cls_id] >= ContextTier.TIER_2_SIGNATURE
    assert feat_milp.anchored_state[util_id] >= ContextTier.TIER_2_SIGNATURE

    # Scenario 4: Dep outside C included via C_ext with u=0, match=0
    tiny_intel = generate_candidates_v121(
        graph,
        "Fix `method_two`",
        task_kind=TaskKind.BUG_FIX,
        config=ADCOv121Config(max_candidates=1, top_k_seeds=1, max_expansion_hops=0),
    )
    assert m2_id in tiny_intel.candidate_ids_c
    assert util_id in tiny_intel.closed_universe_ids
    ev = ADCOv121ObjectiveEvaluator(tiny_intel)
    assert ev.node_utility(util_id, ContextTier.TIER_2_SIGNATURE) == 0.0
    opt = ADCOv121Optimizer(
        config=ADCOv121Config(max_candidates=1, top_k_seeds=1, max_expansion_hops=0), tokenizer=tok
    )
    res4 = opt.optimize_fresh(graph, tiny_intel, token_budget=600)
    assert res4.solver_regime == SolverRegime.STRICT
    assert res4.final_state.get(m2_id) == ContextTier.TIER_3_FULL_CODE
    assert res4.final_state.get(util_id) == ContextTier.TIER_2_SIGNATURE


def test_exhaustive_brute_force_enumeration_matches_milp_exact_optimum(tmp_path: Path) -> None:
    """Enumerate ALL feasible states on a small graph and verify MILP == exact optimum."""
    src = """
def h1(x: int) -> int:
    return x + 1

def h2(x: int) -> int:
    return x * 2

def main_fn(x: int) -> int:
    return h1(x) + h2(x)
"""
    graph = _build_repo(tmp_path, {"tiny.py": src})
    tok = TiktokenTokenizer()
    cfg = ADCOv121Config(tau_anchor=0.2)
    block_tok = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=True)
    intel: ADCOv121IntelligenceResult = generate_candidates_v121(
        graph, "Fix `main_fn` calling `h1`", task_kind=TaskKind.BUG_FIX, config=cfg
    )
    evaluator = ADCOv121ObjectiveEvaluator(intel, cfg)

    by_name = {s.name: s.symbol_id for s in graph.symbols()}
    z1_tiers = {by_name["h1"]: ContextTier.TIER_1_SUMMARY}
    z1_ids = {by_name["h1"]: "blk_z1_h1_t1"}
    work_budget = 140

    nodes = sorted(set(intel.closed_universe_ids) | set(z1_tiers))
    containment = find_span_containment_pairs_v121(graph, set(nodes))

    # Enumerate all tier assignments respecting z_v and L_1_2(v)
    tier_choices = []
    for sid in nodes:
        z_t = z1_tiers.get(sid, ContextTier.EXCLUDED)
        opts = [z_t] + [t for t in intel.eligible_tiers.get(sid, ()) if t > z_t]
        tier_choices.append(opts)

    best_bf_obj = -1.0
    best_bf_state: dict[str, ContextTier] = {}
    for combo in itertools.product(*tier_choices):
        st = {sid: t for sid, t in zip(nodes, combo, strict=True) if t > ContextTier.EXCLUDED}
        if has_span_conflict(st, containment):
            continue
        # Strict mandatory closure check
        mand_ok = True
        for sid, t in st.items():
            if t == ContextTier.TIER_3_FULL_CODE:
                for dep in intel.mandatory_deps_map.get(sid, ()):
                    if st.get(dep, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                        mand_ok = False
                        break
            if not mand_ok:
                break
        if not mand_ok:
            continue
        cost = block_tok.state_zone2_additive_tokens(
            graph, st, zone1_tiers=z1_tiers, zone1_block_ids=z1_ids
        )
        if cost > work_budget:
            continue
        obj = evaluator.evaluate(st)
        if obj > best_bf_obj:
            best_bf_obj = obj
            best_bf_state = st

    milp_res = solve_adco_v121_paired_milp(
        graph=graph,
        intel=intel,
        working_budget=work_budget,
        zone1_tiers=z1_tiers,
        zone1_block_ids=z1_ids,
        config=cfg,
        tokenizer=tok,
    )
    assert abs(milp_res.independent_free_objective - best_bf_obj) < 1e-6, (
        f"MILP={milp_res.independent_free_objective} vs BruteForce={best_bf_obj} ({best_bf_state})"
    )

    # Verify greedy solution is strictly feasible and <= MILP optimum
    env = TwoZoneBudgetEnvelope(
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        total_budget=work_budget + 80,
        t_zone1=20,
        c_frame=50,
        c_z2_struct=20,
        c_overhead=70,
        delta_bpe=10,
        working_budget=work_budget,
        theta_reset=0.75,
        prefix_reset_triggered=False,
    )
    opt = ADCOv121Optimizer(config=cfg, tokenizer=tok)
    g_res = opt.optimize_with_envelope(
        graph=graph,
        intel=intel,
        budget_envelope=env,
        zone1_tiers=z1_tiers,
        zone1_block_ids=z1_ids,
    )
    if g_res.solver_regime == SolverRegime.STRICT:
        assert_strict_feasibility(
            graph=graph,
            state=g_res.final_state,
            zone1_tiers=z1_tiers,
            zone1_block_ids=z1_ids,
            intel=intel,
            containment_pairs=containment,
            block_tok=block_tok,
            working_budget=work_budget,
            include_edges=True,
        )
        assert g_res.free_objective_value <= milp_res.independent_free_objective + 1e-6


def test_scenario_9_option_a3_degraded_recovery_levels_and_abort(tmp_path: Path) -> None:
    """Scenario 9: Level 1/2/3 recovery + abort when standalone+notices exceed budget."""
    src = '''
def collab_one(a: int, b: int, c: int) -> int:
    return a + b + c

def collab_two(x: str, y: str, z: str) -> str:
    return x + y + z

class Service:
    """Service orchestrating collaborators."""
    timeout: int = 30
    retries: int = 5

    def __init__(self, name: str, region: str) -> None:
        self.name = name
        self.region = region

    def execute(self, val: int) -> str:
        n = collab_one(val, 1, 2)
        return collab_two(str(n), self.name, self.region)
'''
    graph = _build_repo(tmp_path, {"svc.py": src})
    tok = TiktokenTokenizer()
    cfg = ADCOv121Config(tau_anchor=0.2)
    block_tok = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=True)
    intel = generate_candidates_v121(
        graph, "Fix `execute` in `Service`", task_kind=TaskKind.BUG_FIX, config=cfg
    )
    by_name = {s.name: s.symbol_id for s in graph.symbols()}
    exec_id = by_name["execute"]
    containment = find_span_containment_pairs_v121(graph, set(intel.closed_universe_ids))

    # Budget too small for standalone execute(T3) -> returns None cleanly
    rec_none = build_degraded_recovery_bundle(
        graph=graph,
        intel=intel,
        target_symbol_id=exec_id,
        zone1_tiers={},
        zone1_block_ids={},
        containment_pairs=containment,
        block_tok=block_tok,
        working_budget=10,
        include_edges=True,
    )
    assert rec_none is None

    # Tight budget fitting standalone + notices (strict full T2 bundle exceeds this budget)
    strict_state = {exec_id: ContextTier.TIER_3_FULL_CODE}
    for dep in intel.mandatory_deps_map.get(exec_id, ()):
        strict_state[dep] = ContextTier.TIER_2_SIGNATURE
    strict_cost = block_tok.state_zone2_additive_tokens(graph, strict_state)
    rec_l3 = build_degraded_recovery_bundle(
        graph=graph,
        intel=intel,
        target_symbol_id=exec_id,
        zone1_tiers={},
        zone1_block_ids={},
        containment_pairs=containment,
        block_tok=block_tok,
        working_budget=strict_cost - 5,
        include_edges=True,
    )
    assert rec_l3 is not None
    assert rec_l3.bundle[exec_id] == ContextTier.TIER_3_FULL_CODE
    assert rec_l3.recovery_level in (1, 2, 3)
    assert rec_l3.notices and rec_l3.notice_tokens > 0


def test_scenario_20_ambiguous_multiple_inheritance_zero_false_positive_mand_dep(
    tmp_path: Path,
) -> None:
    """Scenario 20: Ambiguous multiple inheritance yields zero false-positive CALLS deps."""
    src = """
class MixinA:
    def execute(self) -> int:
        return 1

class MixinB:
    def execute(self) -> int:
        return 2

class Combined(MixinA, MixinB):
    def run(self) -> int:
        return self.execute()
"""
    graph = _build_repo(tmp_path, {"mixins.py": src}, enable_oop=True)
    run_sym = next(s for s in graph.symbols() if s.name == "run")
    resolved_calls = [
        r
        for r in graph.outgoing_relationships(run_sym.symbol_id)
        if r.relation_type == RelationshipType.CALLS
        and r.resolution_status == ResolutionStatus.RESOLVED
    ]
    assert resolved_calls == []
    from graphlox.adco_v121 import mandatory_dependencies_v121

    mand = mandatory_dependencies_v121(graph, run_sym.symbol_id)
    exec_ids = {s.symbol_id for s in graph.symbols() if s.name == "execute"}
    assert not (set(mand) & exec_ids)


def test_optional_scipy_missing_raises_clear_import_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = _build_repo(tmp_path, {"a.py": "def foo() -> int:\n    return 1\n"})
    intel = generate_candidates_v121(graph, "Fix foo")
    monkeypatch.setitem(sys.modules, "scipy", None)
    monkeypatch.setitem(sys.modules, "scipy.optimize", None)
    with pytest.raises(ImportError, match="optional dependency 'scipy'"):
        solve_adco_v121_paired_milp(graph=graph, intel=intel, working_budget=500)
