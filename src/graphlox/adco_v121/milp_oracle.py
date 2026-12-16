"""Optional HiGHS/SciPy Two-Zone Paired MILP Oracle for ADCO v1.2.1 (Spec 28 §23–§24).

Solves BOTH:
1. ``S_MILP^free`` (Constraints 1–6 only), and
2. ``S_MILP^anc`` (Constraints 1–7 when an anchor exists),

over the exact same closed universe ``C_ext``, fixed Zone-1 tiers ``z_v``, linear
effective tier expressions ``y_{v,ell}``, exact max-coverage ``p_{r,v,ell}``, strict
1-hop mandatory dependency closure, hard span containment, deduplicated canonical
edge lines ``q_e in E~_C``, and mode-aware additive budget ``B_work^mode`` (including
supersession costs ``c_sup``). Applies the exact §16.2 bounded-regret decision rule
and verifies ``|ind_obj - milp_obj| < 1e-6``.

SciPy remains strictly optional: importing this module never requires SciPy; calling
:func:`solve_adco_v121_paired_milp` without SciPy raises a clear :class:`ImportError`.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from graphlox.adco_v121.anchors import apply_bounded_regret, select_anchor_v121
from graphlox.adco_v121.engine import find_span_containment_pairs_v121
from graphlox.adco_v121.intelligence import ADCOv121IntelligenceResult
from graphlox.adco_v121.models import (
    ADCOv121Config,
    ADCOv121Result,
    AnchorKind,
    AnchorSpec,
    PairedMILPOracleResult,
    SolverRegime,
)
from graphlox.adco_v121.objective import ADCOv121ObjectiveEvaluator
from graphlox.adco_v121.rendering import ADCOv121BlockTokenizer, deduplicated_edges_for_universe
from graphlox.interfaces import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization.tokenizer import TiktokenTokenizer


def _load_scipy_milp() -> tuple[Any, Any, Any, Any]:
    try:
        import numpy as np
        from scipy.optimize import Bounds, LinearConstraint, milp
    except ImportError as exc:
        raise ImportError(
            "ADCO v1.2.1 MILP oracle requires optional dependency 'scipy' (and 'numpy'). "
            "Install with: uv sync --extra experiments"
        ) from exc
    return np, milp, LinearConstraint, Bounds


def _solve_single_two_zone_milp(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    evaluator: ADCOv121ObjectiveEvaluator,
    block_tok: ADCOv121BlockTokenizer,
    working_budget: int,
    zone1_tiers: Mapping[str, ContextTier],
    zone1_block_ids: Mapping[str, str],
    include_edges: bool,
    anchor_constraint: AnchorSpec | None,
    time_limit_seconds: float,
) -> tuple[dict[str, ContextTier] | None, float | None, int | None, str]:
    """Solve one instance of Spec 28 §23 Two-Zone MILP (free or anchored)."""
    np, milp, LinearConstraint, Bounds = _load_scipy_milp()

    c_ext = sorted(intel.closed_universe_ids)
    c_ext_set = set(c_ext)
    z_map = {
        sid: t
        for sid, t in zone1_tiers.items()
        if t > ContextTier.EXCLUDED and graph.has_symbol(sid)
    }
    universe = sorted(c_ext_set | set(z_map))
    if not universe:
        if anchor_constraint is not None and anchor_constraint.kind != AnchorKind.ANCHOR_NONE:
            return None, None, None, "infeasible_empty_universe"
        return {}, 0.0, 0, "optimal_empty"

    # Build eligible Zone-2 variables x_{v,ell} for v in C_ext, ell in L_1_2^+(v), ell > z_v
    x_index: dict[tuple[str, ContextTier], int] = {}
    x_vars_for_node: dict[str, list[tuple[ContextTier, int]]] = {}
    col = 0
    for sid in c_ext:
        z_v = z_map.get(sid, ContextTier.EXCLUDED)
        for ell in intel.eligible_tiers.get(sid, ()):
            if ell > z_v:
                x_index[(sid, ell)] = col
                x_vars_for_node.setdefault(sid, []).append((ell, col))
                col += 1
    n_x = col

    # Helper representing linear expression y_{v,ell} = const + sum(coeff * x_col)
    # Spec 28 §23:
    #   if ell > z_v and (v, ell) in x_index:  y = x_{v,ell}
    #   elif ell == z_v > 0:                   y = 1 - sum_{ell' > z_v} x_{v,ell'}
    #   else:                                  y = 0
    def _y_expr(sid: str, ell: ContextTier) -> tuple[float, list[tuple[int, float]]]:
        z_v = z_map.get(sid, ContextTier.EXCLUDED)
        if ell > z_v:
            idx = x_index.get((sid, ell))
            if idx is not None:
                return 0.0, [(idx, 1.0)]
            return 0.0, []
        if ell == z_v and z_v > ContextTier.EXCLUDED:
            terms = [(c_idx, -1.0) for _, c_idx in x_vars_for_node.get(sid, ())]
            return 1.0, terms
        return 0.0, []

    def _active_expr(sid: str) -> tuple[float, list[tuple[int, float]]]:
        """Linear expression for sum_{ell >= 1} y_{sid, ell} (1 if active in Z1 U Z2)."""
        z_v = z_map.get(sid, ContextTier.EXCLUDED)
        if z_v > ContextTier.EXCLUDED:
            # Regardless of upgrade, node remains active with sum y = 1!
            return 1.0, []
        terms = [(c_idx, 1.0) for _, c_idx in x_vars_for_node.get(sid, ())]
        return 0.0, terms

    # Build continuous max-coverage variables p_{r,v,ell} in [0, 1]
    matchable = intel.base_intelligence.requirement_set.matchable_requirements
    match_weight_sum = sum(r.weight for r in matchable)
    p_index: dict[tuple[str, str, ContextTier], int] = {}
    p_meta: list[tuple[str, str, ContextTier, float]] = []  # (req_id, sid, ell, obj_coeff)
    for req in matchable:
        for sid in universe:
            m_score = evaluator.match_score(sid, req.req_id)
            if m_score <= 0.0:
                continue
            for ell in (
                ContextTier.TIER_1_SUMMARY,
                ContextTier.TIER_2_SIGNATURE,
                ContextTier.TIER_3_FULL_CODE,
            ):
                y_const, y_terms = _y_expr(sid, ell)
                if y_const == 0.0 and not y_terms:
                    continue
                coeff = (
                    evaluator.config.w_cov
                    * (req.weight / match_weight_sum)
                    * evaluator.eta(ell)
                    * m_score
                    if match_weight_sum > 0.0
                    else 0.0
                )
                p_index[(req.req_id, sid, ell)] = col
                p_meta.append((req.req_id, sid, ell, coeff))
                col += 1

    # Deduplicated induced edge variables q_e in [0, 1] over U = C_ext U V_zone1
    dedup_edges = deduplicated_edges_for_universe(graph, set(universe)) if include_edges else []
    q_index: dict[tuple[str, str, str], int] = {}
    q_costs: list[int] = []
    for triple, line in dedup_edges:
        q_index[triple] = col
        q_costs.append(block_tok.edge_line_tokens(line))
        col += 1
    n_vars = col

    # Build objective vector c (milp minimizes c @ vars, so negate maximization objective)
    c_vec = np.zeros(n_vars, dtype=float)
    obj_constant = 0.0

    for sid in universe:
        for ell in (
            ContextTier.TIER_1_SUMMARY,
            ContextTier.TIER_2_SIGNATURE,
            ContextTier.TIER_3_FULL_CODE,
        ):
            u_val = evaluator.node_utility(sid, ell)
            if u_val == 0.0:
                continue
            y_const, y_terms = _y_expr(sid, ell)
            obj_constant += u_val * y_const
            for idx, mult in y_terms:
                c_vec[idx] -= u_val * mult

    for req_id, sid, ell, coeff in p_meta:
        c_vec[p_index[(req_id, sid, ell)]] -= coeff

    # Constraints accumulated as sparse rows: lb <= sum(a_j * var_j) <= ub
    rows_A: list[dict[int, float]] = []
    lbs: list[float] = []
    ubs: list[float] = []

    def _add_constraint(coeffs: dict[int, float], lb: float, ub: float) -> bool:
        """Add linear constraint; return False immediately if trivially infeasible."""
        cleaned = {k: v for k, v in coeffs.items() if abs(v) > 1e-12}
        if not cleaned:
            if lb > 1e-9 or ub < -1e-9:
                return False
            return True
        rows_A.append(cleaned)
        lbs.append(lb)
        ubs.append(ub)
        return True

    # Constraint 1: Zone-2 tier exclusivity: sum_{ell > z_v} x_{v,ell} <= 1
    for sid in c_ext:
        x_list = x_vars_for_node.get(sid, ())
        if len(x_list) > 1:
            if not _add_constraint({c_idx: 1.0 for _, c_idx in x_list}, -np.inf, 1.0):
                return None, None, None, "infeasible_tier_exclusivity"

    # Constraint 2a: sum_{v,ell} p_{r,v,ell} <= 1 for each r in R_match
    p_by_req: dict[str, list[int]] = {}
    for req_id, sid, ell, _ in p_meta:
        p_by_req.setdefault(req_id, []).append(p_index[(req_id, sid, ell)])
    for req_id, p_cols in p_by_req.items():
        if not _add_constraint({pc: 1.0 for pc in p_cols}, -np.inf, 1.0):
            return None, None, None, f"infeasible_cov_{req_id}"

    # Constraint 2b: p_{r,v,ell} - y_{v,ell} <= 0
    for req_id, sid, ell, _ in p_meta:
        y_const, y_terms = _y_expr(sid, ell)
        row: dict[int, float] = {p_index[(req_id, sid, ell)]: 1.0}
        for idx, mult in y_terms:
            row[idx] = row.get(idx, 0.0) - mult
        if not _add_constraint(row, -np.inf, y_const):
            return None, None, None, "infeasible_cov_link"

    # Constraint 3: Strict 1-hop mandatory dependency closure y_{u,2} + y_{u,3} - y_{v,3} >= 0
    for v_sid in c_ext:
        if ContextTier.TIER_3_FULL_CODE not in intel.eligible_tiers.get(v_sid, ()):
            continue
        yv3_c, yv3_t = _y_expr(v_sid, ContextTier.TIER_3_FULL_CODE)
        if yv3_c == 0.0 and not yv3_t:
            continue
        for u_sid in intel.mandatory_deps_map.get(v_sid, ()):
            yu2_c, yu2_t = _y_expr(u_sid, ContextTier.TIER_2_SIGNATURE)
            yu3_c, yu3_t = _y_expr(u_sid, ContextTier.TIER_3_FULL_CODE)
            # (yu2 + yu3 - yv3) >= 0  ==>  var_part >= -(yu2_c + yu3_c - yv3_c)
            row = {}
            for idx, mult in yu2_t:
                row[idx] = row.get(idx, 0.0) + mult
            for idx, mult in yu3_t:
                row[idx] = row.get(idx, 0.0) + mult
            for idx, mult in yv3_t:
                row[idx] = row.get(idx, 0.0) - mult
            const_val = yu2_c + yu3_c - yv3_c
            if not _add_constraint(row, -const_val, np.inf):
                return None, None, None, "infeasible_mandatory_dep"

    # Constraint 4: Hard span containment y_{a,3} + y_{b,3} <= 1
    containment_pairs = find_span_containment_pairs_v121(graph, set(universe))
    for a_sid, b_sid in sorted(containment_pairs):
        ya_c, ya_t = _y_expr(a_sid, ContextTier.TIER_3_FULL_CODE)
        yb_c, yb_t = _y_expr(b_sid, ContextTier.TIER_3_FULL_CODE)
        if ya_c == 0.0 and not ya_t and yb_c == 0.0 and not yb_t:
            continue
        row = {}
        for idx, mult in ya_t:
            row[idx] = row.get(idx, 0.0) + mult
        for idx, mult in yb_t:
            row[idx] = row.get(idx, 0.0) + mult
        if not _add_constraint(row, -np.inf, 1.0 - ya_c - yb_c):
            return None, None, None, "infeasible_span_containment"

    # Constraint 5: Deduplicated induced edge indicators q_e >= act(u) + act(w) - 1
    for (u_sid, _, w_sid), q_col in zip(
        (t for t, _ in dedup_edges),
        (q_index[t] for t, _ in dedup_edges),
        strict=True,
    ):
        au_c, au_t = _active_expr(u_sid)
        aw_c, aw_t = _active_expr(w_sid)
        # q_e - act_var(u) - act_var(w) >= au_c + aw_c - 1
        row = {q_col: 1.0}
        for idx, mult in au_t:
            row[idx] = row.get(idx, 0.0) - mult
        for idx, mult in aw_t:
            row[idx] = row.get(idx, 0.0) - mult
        if not _add_constraint(row, au_c + aw_c - 1.0, np.inf):
            return None, None, None, "infeasible_edge_indicator"

    # Constraint 6: Mode-aware additive linearized token budget <= B_work^mode
    budget_row: dict[int, float] = {}
    for (sid, ell), idx in x_index.items():
        z_v = z_map.get(sid, ContextTier.EXCLUDED)
        cost = block_tok.zone2_block_tokens(
            graph,
            sid,
            ell,
            zone1_tier=z_v,
            zone1_block_id=zone1_block_ids.get(sid),
        )
        budget_row[idx] = float(cost)
    for (triple, _), e_cost in zip(dedup_edges, q_costs, strict=True):
        budget_row[q_index[triple]] = float(e_cost)
    if not _add_constraint(budget_row, -np.inf, float(working_budget)):
        return None, None, None, "infeasible_budget"

    # Constraint 7 (optional, anchored MILP only): Anchor constraint
    if anchor_constraint is not None:
        if anchor_constraint.kind == AnchorKind.ANCHOR_TIER3:
            assert anchor_constraint.target_symbol_id is not None
            yv_c, yv_t = _y_expr(anchor_constraint.target_symbol_id, ContextTier.TIER_3_FULL_CODE)
            row = {idx: mult for idx, mult in yv_t}
            if not _add_constraint(row, 1.0 - yv_c, 1.0 - yv_c):
                return None, None, None, "infeasible_anchor_tier3"
        elif anchor_constraint.kind == AnchorKind.ANCHOR_FEATURE:
            for u_sid, _ in anchor_constraint.feature_bundle:
                yu2_c, yu2_t = _y_expr(u_sid, ContextTier.TIER_2_SIGNATURE)
                yu3_c, yu3_t = _y_expr(u_sid, ContextTier.TIER_3_FULL_CODE)
                row = {}
                for idx, mult in yu2_t:
                    row[idx] = row.get(idx, 0.0) + mult
                for idx, mult in yu3_t:
                    row[idx] = row.get(idx, 0.0) + mult
                if not _add_constraint(row, 1.0 - yu2_c - yu3_c, np.inf):
                    return None, None, None, "infeasible_anchor_feature"

    if n_vars == 0:
        # No decision variables (e.g. only fixed Zone-1 blocks), check budget feasibility.
        z1_edge_cost = block_tok.induced_edge_tokens_for_state(graph, z_map) if include_edges else 0
        if z1_edge_cost > working_budget:
            return None, None, None, "infeasible_zone1_edges_exceed_budget"
        return dict(z_map), evaluator.evaluate(z_map), z1_edge_cost, "optimal_fixed"

    # Assemble dense/sparse matrix for scipy.optimize.milp
    from scipy.sparse import csc_matrix

    data_vals: list[float] = []
    row_inds: list[int] = []
    col_inds: list[int] = []
    for r_idx, row_dict in enumerate(rows_A):
        for c_idx, val in row_dict.items():
            row_inds.append(r_idx)
            col_inds.append(c_idx)
            data_vals.append(val)

    A_mat = csc_matrix((data_vals, (row_inds, col_inds)), shape=(len(rows_A), n_vars))
    integrality = np.zeros(n_vars, dtype=int)
    integrality[:n_x] = 1  # Only x_{v,ell} are binary; p and q are continuous in [0, 1]!
    bounds = Bounds(np.zeros(n_vars, dtype=float), np.ones(n_vars, dtype=float))
    constraints = LinearConstraint(A_mat, np.array(lbs, dtype=float), np.array(ubs, dtype=float))

    res = milp(
        c=c_vec,
        integrality=integrality,
        bounds=bounds,
        constraints=constraints,
        options={"time_limit": time_limit_seconds},
    )

    if not res.success or res.x is None:
        return None, None, None, f"status_{res.status}:{res.message}"

    sol = res.x
    final_state: dict[str, ContextTier] = dict(z_map)
    for (sid, ell), idx in x_index.items():
        if sol[idx] > 0.5:
            if ell > final_state.get(sid, ContextTier.EXCLUDED):
                final_state[sid] = ell

    milp_obj = float(obj_constant - res.fun)
    add_tokens = block_tok.state_zone2_additive_tokens(
        graph,
        final_state,
        zone1_tiers=z_map,
        zone1_block_ids=zone1_block_ids,
        include_edges=include_edges,
    )
    return final_state, milp_obj, add_tokens, "optimal"


def solve_adco_v121_paired_milp(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    working_budget: int,
    zone1_tiers: Mapping[str, ContextTier] | None = None,
    zone1_block_ids: Mapping[str, str] | None = None,
    config: ADCOv121Config | None = None,
    tokenizer: TokenizerInterface | None = None,
    anchor_spec: AnchorSpec | None = None,
    greedy_result: ADCOv121Result | None = None,
    include_edges: bool = True,
    time_limit_seconds: float = 30.0,
) -> PairedMILPOracleResult:
    """Solve paired Two-Zone MILP (``free`` + ``anc``) and apply §16.2 bounded regret (§24)."""
    t0 = time.perf_counter()
    cfg = config or ADCOv121Config()
    tok = tokenizer or TiktokenTokenizer()
    block_tok = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=cfg.use_compact_class_tier2)
    evaluator = ADCOv121ObjectiveEvaluator(intel, cfg)

    z_map = {
        sid: t
        for sid, t in (zone1_tiers or {}).items()
        if t > ContextTier.EXCLUDED and graph.has_symbol(sid)
    }
    z_ids = dict(zone1_block_ids or {})

    a_spec = anchor_spec or select_anchor_v121(
        graph=graph,
        intel=intel,
        evaluator=evaluator,
        block_tok=block_tok,
        working_budget=working_budget,
        zone1_tiers=z_map,
        zone1_block_ids=z_ids,
        config=cfg,
        include_edges=include_edges,
    )

    # 1. Unconstrained strict MILP S_MILP^free
    s_free, f_free, tok_free, status_free = _solve_single_two_zone_milp(
        graph=graph,
        intel=intel,
        evaluator=evaluator,
        block_tok=block_tok,
        working_budget=working_budget,
        zone1_tiers=z_map,
        zone1_block_ids=z_ids,
        include_edges=include_edges,
        anchor_constraint=None,
        time_limit_seconds=time_limit_seconds,
    )
    if s_free is None or f_free is None or tok_free is None:
        raise RuntimeError(f"Unconstrained ADCO v1.2.1 MILP failed: {status_free}")
    ind_free = evaluator.evaluate(s_free)
    if abs(ind_free - f_free) > 1e-6:
        raise AssertionError(
            f"MILP free objective mismatch: independent={ind_free:.9f} vs milp={f_free:.9f}"
        )

    # 2. Anchored strict MILP S_MILP^anc (when anchor exists)
    s_anc: dict[str, ContextTier] | None = None
    f_anc: float | None = None
    tok_anc: int | None = None
    ind_anc: float | None = None
    status_anc = "skipped_no_anchor"
    anc_feasible = False

    if a_spec.kind != AnchorKind.ANCHOR_NONE:
        s_anc, f_anc, tok_anc, status_anc = _solve_single_two_zone_milp(
            graph=graph,
            intel=intel,
            evaluator=evaluator,
            block_tok=block_tok,
            working_budget=working_budget,
            zone1_tiers=z_map,
            zone1_block_ids=z_ids,
            include_edges=include_edges,
            anchor_constraint=a_spec,
            time_limit_seconds=time_limit_seconds,
        )
        if s_anc is not None and f_anc is not None:
            anc_feasible = True
            ind_anc = evaluator.evaluate(s_anc)
            if abs(ind_anc - f_anc) > 1e-6:
                raise AssertionError(
                    f"MILP anchored objective mismatch: "
                    f"independent={ind_anc:.9f} vs milp={f_anc:.9f}"
                )

    # 3. Apply identical §16.2 bounded-regret decision rule
    chosen_state, chosen_obj, chosen_branch = apply_bounded_regret(
        s_free=s_free,
        f_free=ind_free,
        s_anc=s_anc,
        f_anc=ind_anc,
        anchor=a_spec,
        lambda_anchor=cfg.lambda_anchor,
    )

    # 4. Compute strict optimality ratios when greedy_result is provided (strict regime ONLY!)
    free_ratio: float | None = None
    anc_ratio: float | None = None
    aligned: bool | None = None
    if greedy_result is not None and greedy_result.solver_regime == SolverRegime.STRICT:
        free_ratio = (
            greedy_result.free_objective_value / ind_free
            if ind_free > 1e-12
            else (1.0 if greedy_result.free_objective_value <= 1e-12 else 0.0)
        )
        if (
            anc_feasible
            and ind_anc is not None
            and greedy_result.anchored_objective_value is not None
        ):
            anc_ratio = (
                greedy_result.anchored_objective_value / ind_anc
                if ind_anc > 1e-12
                else (1.0 if greedy_result.anchored_objective_value <= 1e-12 else 0.0)
            )
        aligned = greedy_result.chosen_branch == chosen_branch

    return PairedMILPOracleResult(
        free_state=s_free,
        free_objective_value=f_free,
        free_additive_tokens=tok_free,
        free_solver_status=status_free,
        anchored_feasible=anc_feasible,
        anchored_state=s_anc,
        anchored_objective_value=f_anc,
        anchored_additive_tokens=tok_anc,
        anchored_solver_status=status_anc,
        chosen_state=chosen_state,
        chosen_objective_value=chosen_obj,
        chosen_branch=chosen_branch,
        anchor_spec=a_spec,
        working_budget=working_budget,
        universe_size=len(intel.closed_universe_ids),
        independent_free_objective=ind_free,
        independent_anchored_objective=ind_anc,
        elapsed_seconds=time.perf_counter() - t0,
        free_optimality_ratio=free_ratio,
        anchored_optimality_ratio=anc_ratio,
        decision_aligned_with_greedy=aligned,
    )
