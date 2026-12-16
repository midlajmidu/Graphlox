"""Deterministic Fixed-Seed Personalized PageRank (ADCO v1.1 §2.2).

Computes ``s_dep(v | C_0, G, kappa)`` in ``[0.0, 1.0]`` via deterministic power
iteration over canonical task-weighted edges ``alpha_kappa(tau_E(e)) * conf(e)``
with explicit dangling-node teleportation back to the fixed seed vector ``C_0``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from graphlox.intelligence.expansion import (
    TaskKind,
    edge_weight_for_task,
    soft_degree_damping,
)
from graphlox.models import CodeGraph, ResolutionStatus


def compute_fixed_seed_ppr(
    graph: CodeGraph,
    seed_symbol_ids: Sequence[str],
    *,
    seed_weights: Mapping[str, float] | None = None,
    task_kind: TaskKind = TaskKind.BUG_FIX,
    damping: float = 0.85,
    max_iter: int = 100,
    tol: float = 1e-8,
    experimental_dest_degree_damping: bool = False,
) -> dict[str, float]:
    """Compute normalized fixed-seed Personalized PageRank scores in ``[0.0, 1.0]``.

    Canonical ADCO v1.1 behavior (``experimental_dest_degree_damping=False``):
    - Pure deterministic power iteration (zero randomness, sorted node iteration).
    - Dangling nodes teleport their probability mass back to fixed seeds ``C_0``.
    - Transition edges are weighted strictly by ``edge_weight_for_task(rel, task_kind)``
      (``alpha_kappa(tau_E(e)) * conf_scale * rel.confidence``) and out-degree normalized.
    - ``experimental_dest_degree_damping=True`` is isolated as an opt-in ablation only.
    - Returns all ``0.0`` when the graph is empty or no valid seeds are provided.
    """
    if not (0.0 < damping < 1.0):
        raise ValueError(f"damping must be in (0, 1), got: {damping}")
    if max_iter < 1:
        raise ValueError(f"max_iter must be >= 1, got: {max_iter}")

    nodes = sorted(s.symbol_id for s in graph.symbols())
    if not nodes:
        return {}

    node_set = set(nodes)
    valid_seeds = sorted({sid for sid in seed_symbol_ids if sid in node_set})
    if not valid_seeds:
        return {sid: 0.0 for sid in nodes}

    # Build deterministic normalized personalization vector over fixed seeds C_0.
    raw_p: dict[str, float] = {}
    for sid in valid_seeds:
        w = float(seed_weights.get(sid, 1.0)) if seed_weights is not None else 1.0
        raw_p[sid] = max(w, 0.0)
    total_p = sum(raw_p.values())
    if total_p <= 0.0:
        personalization = {sid: 1.0 / len(valid_seeds) for sid in valid_seeds}
    else:
        personalization = {sid: w / total_p for sid, w in raw_p.items()}

    # Canonical ADCO v1.1 transition weights: task-weighted resolved edges.
    # Optional destination-degree damping is strictly opt-in for experimental ablations.
    adj: dict[str, dict[str, float]] = {sid: {} for sid in nodes}
    for rel in graph.relationships():
        if rel.resolution_status == ResolutionStatus.UNRESOLVED:
            continue
        u = rel.source_symbol_id
        v = rel.target_symbol_id
        if u not in node_set or v not in node_set or u == v:
            continue
        w = edge_weight_for_task(rel, task_kind)
        if w <= 0.0:
            continue
        if experimental_dest_degree_damping:
            adj[u][v] = adj[u].get(v, 0.0) + w * soft_degree_damping(graph.degree(v))
            adj[v][u] = adj[v].get(u, 0.0) + w * soft_degree_damping(graph.degree(u))
        else:
            adj[u][v] = adj[u].get(v, 0.0) + w
            adj[v][u] = adj[v].get(u, 0.0) + w

    out_weight_sum: dict[str, float] = {u: sum(nbrs.values()) for u, nbrs in adj.items()}
    dangling_nodes = [u for u in nodes if out_weight_sum[u] == 0.0]

    # Initialize rank vector at personalization vector.
    rank: dict[str, float] = {u: personalization.get(u, 0.0) for u in nodes}

    for _ in range(max_iter):
        next_rank: dict[str, float] = {u: 0.0 for u in nodes}
        dangling_mass = damping * sum(rank[u] for u in dangling_nodes)

        # Teleportation + dangling mass redistribution to fixed seeds C_0.
        for sid, p_val in personalization.items():
            next_rank[sid] += (1.0 - damping) * p_val + dangling_mass * p_val

        # Transition step over sorted nodes and sorted neighbors.
        for u in nodes:
            w_sum = out_weight_sum[u]
            if w_sum == 0.0:
                continue
            r_u = rank[u]
            if r_u == 0.0:
                continue
            factor = damping * r_u / w_sum
            for v in sorted(adj[u]):
                next_rank[v] += factor * adj[u][v]

        l1_diff = sum(abs(next_rank[u] - rank[u]) for u in nodes)
        rank = next_rank
        if l1_diff < tol:
            break

    max_score = max(rank.values(), default=0.0)
    if max_score <= 0.0:
        return {u: 0.0 for u in nodes}
    return {u: rank[u] / max_score for u in nodes}
