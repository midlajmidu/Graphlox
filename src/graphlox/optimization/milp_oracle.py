"""Optional offline Linearized MILP Oracle for ADCO v1.1 (Phase 0.5.1 Audit D).

Requires optional ``scipy`` (HiGHS solver). Core GraphLox works without SciPy.
Solves the exact linearized additive block+edge token model over a small candidate
pool ``|C| <= 100`` with continuous ``p_{r,v,ell} in [0, 1]`` max-coverage
linearization, strictly 1-hop ``Tier 3 -> Tier 2`` mandatory dependency constraints,
and hard span-containment constraints.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from graphlox.intelligence.candidates import CandidateIntelligenceResult
from graphlox.interfaces import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier, ResolutionStatus
from graphlox.optimization.bundles import (
    mandatory_dependencies_for,
    spans_conflict_at_tier3,
)
from graphlox.optimization.config import ADCOConfig
from graphlox.optimization.objective import ADCOObjectiveEvaluator
from graphlox.optimization.tokenizer import (
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    compute_working_budget,
    render_complete_context,
)


@dataclass(frozen=True, slots=True)
class MILPOracleResult:
    """Result returned by the offline Linearized MILP Oracle."""

    state: dict[str, ContextTier]
    objective_value: float
    linearized_token_cost: int
    exact_rendered_tokens: int
    working_budget: int
    solver_status: str


def solve_adco_milp_oracle(
    graph: CodeGraph,
    intelligence: CandidateIntelligenceResult,
    token_budget: int,
    *,
    config: ADCOConfig | None = None,
    tokenizer: TokenizerInterface | None = None,
    max_pool_size: int = 100,
) -> MILPOracleResult:
    """Solve the offline linearized MILP oracle for ADCO v1.1 using SciPy/HiGHS.

    Raises:
        ImportError: If optional ``scipy`` / ``numpy`` dependencies are not installed.
        ValueError: If candidate pool exceeds *max_pool_size*.
    """
    try:
        import numpy as np
        from scipy.optimize import Bounds, LinearConstraint, milp
    except ImportError as exc:
        raise ImportError(
            "Offline MILP oracle requires optional dependency `scipy` "
            "(install with `uv sync --extra experiments`)."
        ) from exc

    cfg = config or ADCOConfig()
    tok = tokenizer or TiktokenTokenizer()
    memo_tok = MemoizedBlockTokenizer(tok)

    cand_map = {c.symbol_id: c for c in intelligence.candidates}
    feat_map = {f.symbol_id: f for f in intelligence.features}
    pool: Sequence[str] = [
        f.symbol_id for f in intelligence.features if graph.has_symbol(f.symbol_id)
    ]
    if len(pool) > max_pool_size:
        raise ValueError(f"MILP oracle pool size {len(pool)} exceeds max_pool_size={max_pool_size}")
    if not pool:
        return MILPOracleResult({}, 0.0, 0, 0, token_budget, "empty_pool")

    evaluator = ADCOObjectiveEvaluator(
        candidates=cand_map,
        features=feat_map,
        requirements=intelligence.requirement_set,
        task_kind=intelligence.task_kind,
        config=cfg,
    )

    unresolved_explicit = tuple(
        r.text for r in intelligence.requirement_set.unresolved_explicit_requirements
    )
    header_tokens = memo_tok.count_rendered(
        render_complete_context(graph, {}, unresolved_explicit=unresolved_explicit)
    )
    b_work = compute_working_budget(token_budget, header_tokens, cfg.bpe_margin_ratio)

    n = len(pool)
    pool_idx = {sid: i for i, sid in enumerate(pool)}
    tiers = (ContextTier.TIER_1_SUMMARY, ContextTier.TIER_2_SIGNATURE, ContextTier.TIER_3_FULL_CODE)
    reqs = intelligence.requirement_set.matchable_requirements
    r_count = len(reqs)
    w_sum = sum(r.weight for r in reqs)

    # Induced resolved edges within pool.
    pool_edges = [
        rel
        for rel in graph.relationships()
        if rel.resolution_status != ResolutionStatus.UNRESOLVED
        and rel.source_symbol_id in pool_idx
        and rel.target_symbol_id in pool_idx
    ]
    e_count = len(pool_edges)

    # Variable layout:
    #   x_{i, t}: 0 .. 3n - 1 (binary)
    #   p_{r, i, t}: 3n .. 3n + 3*r_count*n - 1 (continuous in [0, 1])
    #   q_e: 3n + 3*r_count*n .. total - 1 (continuous in [0, 1])
    n_x = 3 * n
    n_p = 3 * r_count * n
    total_vars = n_x + n_p + e_count

    def x_idx(i: int, t_i: int) -> int:
        return 3 * i + t_i

    def p_idx(r_i: int, i: int, t_i: int) -> int:
        return n_x + r_i * (3 * n) + 3 * i + t_i

    def q_idx(e_i: int) -> int:
        return n_x + n_p + e_i

    # Objective coefficients (milp minimizes c^T y, so negate F(S)).
    c_vec = np.zeros(total_vars, dtype=float)
    for i, sid in enumerate(pool):
        for t_i, tier in enumerate(tiers):
            c_vec[x_idx(i, t_i)] = -evaluator.node_utility(sid, tier)

    if r_count > 0 and w_sum > 0.0:
        for r_i, req in enumerate(reqs):
            coeff_base = cfg.w_cov * req.weight / w_sum
            for i, sid in enumerate(pool):
                m_val = intelligence.requirement_set.match_score(sid, req.req_id)
                if m_val <= 0.0:
                    continue
                for t_i, tier in enumerate(tiers):
                    c_vec[p_idx(r_i, i, t_i)] = (
                        -coeff_base * cfg.eta(tier, intelligence.task_kind) * m_val
                    )

    integrality = np.zeros(total_vars, dtype=int)
    integrality[:n_x] = 1  # Only x_{v, ell} are binary.
    bounds = Bounds(np.zeros(total_vars), np.ones(total_vars))

    rows: list[np.ndarray] = []
    lb_list: list[float] = []
    ub_list: list[float] = []

    def add_row(entries: dict[int, float], lb: float, ub: float) -> None:
        row = np.zeros(total_vars, dtype=float)
        for idx, val in entries.items():
            row[idx] = val
        rows.append(row)
        lb_list.append(lb)
        ub_list.append(ub)

    # 1. Tier exclusivity: sum_ell x_{v, ell} <= 1, and disallow unavailable tiers.
    for i, sid in enumerate(pool):
        add_row({x_idx(i, 0): 1.0, x_idx(i, 1): 1.0, x_idx(i, 2): 1.0}, -np.inf, 1.0)
        cand = cand_map.get(sid)
        if cand is not None:
            avail = set(cand.available_tiers)
            for t_i, tier in enumerate(tiers):
                if tier not in avail:
                    add_row({x_idx(i, t_i): 1.0}, -np.inf, 0.0)

    # 2. Exact max-coverage linearization: sum p_{r,v,ell} <= 1 and p_{r,v,ell} <= x_{v,ell}.
    for r_i in range(r_count):
        add_row({p_idx(r_i, i, t_i): 1.0 for i in range(n) for t_i in range(3)}, -np.inf, 1.0)
        for i in range(n):
            for t_i in range(3):
                add_row({p_idx(r_i, i, t_i): 1.0, x_idx(i, t_i): -1.0}, -np.inf, 0.0)

    # 3. Strictly 1-hop mandatory Tier 3 -> Tier 2 constraints.
    for i, sid in enumerate(pool):
        for dep_id in mandatory_dependencies_for(graph, sid):
            if dep_id in pool_idx:
                j = pool_idx[dep_id]
                # x_{i,3} - x_{j,2} - x_{j,3} <= 0
                add_row({x_idx(i, 2): 1.0, x_idx(j, 1): -1.0, x_idx(j, 2): -1.0}, -np.inf, 0.0)
            else:
                # Mandatory dependency absent from pool => cannot select i at Tier 3.
                add_row({x_idx(i, 2): 1.0}, -np.inf, 0.0)

    # 4. Hard span-containment: x_{i,3} + x_{j,3} <= 1.
    for i in range(n):
        for j in range(i + 1, n):
            if spans_conflict_at_tier3(graph, pool[i], pool[j]):
                add_row({x_idx(i, 2): 1.0, x_idx(j, 2): 1.0}, -np.inf, 1.0)

    # 5. Induced edge indicators: q_e >= sum_ell x_{u,ell} + sum_ell x_{v,ell} - 1.
    for e_i, rel in enumerate(pool_edges):
        ui = pool_idx[rel.source_symbol_id]
        vi = pool_idx[rel.target_symbol_id]
        entries: dict[int, float] = {q_idx(e_i): -1.0}
        for t_i in range(3):
            entries[x_idx(ui, t_i)] = entries.get(x_idx(ui, t_i), 0.0) + 1.0
            entries[x_idx(vi, t_i)] = entries.get(x_idx(vi, t_i), 0.0) + 1.0
        add_row(entries, -np.inf, 1.0)

    # 6. Linearized additive token budget constraint <= b_work.
    # Note (Phase 0.5.1 Audit D §6 vs ADCO v1.1 §4.1):
    #   b_work = B - c_header - ceil(bpe_margin_ratio * B) already subtracts c_header.
    #   Therefore the LHS sums only block + edge tokens (matching ADCOOptimizer._run_greedy),
    #   equivalent to: sum(block_tokens) + sum(edge_tokens) + c_header <= B - delta_BPE.
    budget_entries: dict[int, float] = {}
    for i, sid in enumerate(pool):
        for t_i, tier in enumerate(tiers):
            budget_entries[x_idx(i, t_i)] = float(memo_tok.block_tokens(graph, sid, tier))
    for e_i, rel in enumerate(pool_edges):
        budget_entries[q_idx(e_i)] = float(memo_tok.edge_tokens(rel))
    add_row(budget_entries, -np.inf, float(b_work))

    constraint = LinearConstraint(np.vstack(rows), np.array(lb_list), np.array(ub_list))
    res = milp(c=c_vec, integrality=integrality, bounds=bounds, constraints=constraint)

    state: dict[str, ContextTier] = {}
    if res.x is not None:
        for i, sid in enumerate(pool):
            for t_i, tier in enumerate(tiers):
                if res.x[x_idx(i, t_i)] > 0.5:
                    state[sid] = tier

    lin_cost = memo_tok.incremental_bundle_cost(graph, {}, state)
    rendered = render_complete_context(graph, state, unresolved_explicit=unresolved_explicit)
    exact_toks = memo_tok.count_rendered(rendered)
    return MILPOracleResult(
        state=state,
        objective_value=evaluator.evaluate(state),
        linearized_token_cost=lin_cost,
        exact_rendered_tokens=exact_toks,
        working_budget=b_work,
        solver_status=str(res.message),
    )
