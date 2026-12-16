"""Unified anchor abstraction and bounded-regret decision rule for ADCO v1.2.1.

Implements Spec 28:
- §15.2: Deterministic anchor construction across all 5 canonical TaskKinds
  (``BUG_FIX``, ``REFACTOR``, ``TEST``, ``EXPLAIN``, ``FEATURE`` including formal ``B_feat``).
- §15.3: Single authoritative anchor satisfaction predicate ``phi_anchor(state, anchor)``.
- §16.2: Single authoritative bounded-regret rule ``apply_bounded_regret(...)`` shared
  identically by greedy and paired MILP oracle.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from graphlox.adco_v121.intelligence import ADCOv121IntelligenceResult
from graphlox.adco_v121.models import (
    ADCOv121Config,
    AnchorKind,
    AnchorSpec,
    StubStatus,
    SymbolRole,
)
from graphlox.adco_v121.objective import ADCOv121ObjectiveEvaluator
from graphlox.adco_v121.rendering import ADCOv121BlockTokenizer
from graphlox.intelligence.expansion import TaskKind
from graphlox.intelligence.requirements import RequirementKind
from graphlox.models import CodeGraph, ContextTier, RelationshipType, ResolutionStatus

_EXACT_REQ_KINDS = frozenset(
    {
        RequirementKind.EXPLICIT_CONSTRAINT,
        RequirementKind.FILE_PATH,
        RequirementKind.STACK_FRAME,
        RequirementKind.CODE_IDENTIFIER,
    }
)


def phi_anchor(state: Mapping[str, ContextTier], anchor: AnchorSpec) -> bool:
    """Authoritative anchor satisfaction predicate ``Phi_anc(S)`` (Spec 28 §15.3)."""
    if anchor.kind == AnchorKind.ANCHOR_NONE:
        return True
    if anchor.kind == AnchorKind.ANCHOR_TIER3:
        assert anchor.target_symbol_id is not None
        return (
            state.get(anchor.target_symbol_id, ContextTier.EXCLUDED) == ContextTier.TIER_3_FULL_CODE
        )
    if anchor.kind == AnchorKind.ANCHOR_FEATURE:
        return all(
            state.get(sid, ContextTier.EXCLUDED) >= min_tier
            for sid, min_tier in anchor.feature_bundle
        )
    return True


def apply_bounded_regret(
    *,
    s_free: dict[str, ContextTier],
    f_free: float,
    s_anc: dict[str, ContextTier] | None,
    f_anc: float | None,
    anchor: AnchorSpec,
    lambda_anchor: float,
    tol: float = 1e-9,
) -> tuple[dict[str, ContextTier], float, str]:
    """Unified bounded-regret decision rule (Spec 28 §16.2), shared by greedy & MILP.

    Returns ``(chosen_state, chosen_objective, chosen_branch)`` where ``chosen_branch`` is
    ``"anchored"`` or ``"free"``.
    """
    if s_anc is None or f_anc is None:
        return s_free, f_free, "free"

    free_satisfies = phi_anchor(s_free, anchor)
    anc_satisfies = phi_anchor(s_anc, anchor)

    if not free_satisfies and anc_satisfies and f_anc + tol >= lambda_anchor * f_free:
        return s_anc, f_anc, "anchored"

    if f_anc > f_free + tol:
        return s_anc, f_anc, "anchored"
    if f_free > f_anc + tol:
        return s_free, f_free, "free"
    # Exact tie: prefer S_anc iff Phi_anc(S_anc) == 1.
    if anc_satisfies:
        return s_anc, f_anc, "anchored"
    return s_free, f_free, "free"


def _symbol_has_req_match(
    intel: ADCOv121IntelligenceResult,
    symbol_id: str,
    *,
    allowed_kinds: frozenset[RequirementKind],
    min_score: float = 0.01,
) -> bool:
    req_by_id = {
        r.req_id: r for r in intel.base_intelligence.requirement_set.matchable_requirements
    }
    feat_map = {f.symbol_id: f for f in intel.base_intelligence.features}
    feat = feat_map.get(symbol_id)
    if feat is None:
        return False
    for rid, score in feat.requirement_matches:
        req = req_by_id.get(rid)
        if req is not None and req.kind in allowed_kinds and score >= min_score:
            return True
    return False


def _strict_tier3_bundle_fits(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    symbol_id: str,
    zone1_tiers: Mapping[str, ContextTier],
    zone1_block_ids: Mapping[str, str],
    working_budget: int,
    block_tok: ADCOv121BlockTokenizer,
    include_edges: bool,
) -> bool:
    bundle: dict[str, ContextTier] = {symbol_id: ContextTier.TIER_3_FULL_CODE}
    for dep_id in intel.mandatory_deps_map.get(symbol_id, ()):
        if zone1_tiers.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
            bundle[dep_id] = ContextTier.TIER_2_SIGNATURE
    base_edge_toks = (
        block_tok.induced_edge_tokens_for_state(graph, zone1_tiers) if include_edges else 0
    )
    delta = block_tok.incremental_bundle_cost(
        graph,
        zone1_tiers,
        bundle,
        zone1_tiers=zone1_tiers,
        zone1_block_ids=zone1_block_ids,
        include_edges=include_edges,
    )
    return base_edge_toks + delta <= working_budget


def select_anchor_v121(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    evaluator: ADCOv121ObjectiveEvaluator,
    block_tok: ADCOv121BlockTokenizer,
    working_budget: int,
    zone1_tiers: Mapping[str, ContextTier] | None = None,
    zone1_block_ids: Mapping[str, str] | None = None,
    config: ADCOv121Config | None = None,
    include_edges: bool = True,
) -> AnchorSpec:
    """Deterministically construct the unified :class:`AnchorSpec` for *intel* (Spec 28 §15.2)."""
    cfg = config or ADCOv121Config()
    z_map = zone1_tiers or {}
    z_ids = zone1_block_ids or {}
    task_kind = intel.base_intelligence.task_kind
    seeds = intel.base_intelligence.seed_symbol_ids

    def _is_t3_elig(sid: str) -> bool:
        return ContextTier.TIER_3_FULL_CODE in intel.eligible_tiers.get(sid, ())

    def _is_non_stub_call(sid: str) -> bool:
        return (
            intel.symbol_roles.get(sid) == SymbolRole.CALLABLE
            and intel.stub_statuses.get(sid) != StubStatus.CONFIRMED_STUB
            and _is_t3_elig(sid)
        )

    def _is_non_stub_test(sid: str) -> bool:
        return (
            intel.symbol_roles.get(sid) == SymbolRole.TEST
            and intel.stub_statuses.get(sid) != StubStatus.CONFIRMED_STUB
            and _is_t3_elig(sid)
        )

    def _rank_key(sid: str) -> tuple[float, float, str]:
        return (
            -intel.lexical_scores.get(sid, 0.0),
            -evaluator.node_utility(sid, ContextTier.TIER_3_FULL_CODE),
            sid,
        )

    # 1. BUG_FIX and REFACTOR
    if task_kind in (TaskKind.BUG_FIX, TaskKind.REFACTOR):
        a_call = [
            sid
            for sid in seeds
            if _is_non_stub_call(sid) and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
        ]
        if a_call:
            v_star = min(a_call, key=_rank_key)
            return AnchorSpec(
                kind=AnchorKind.ANCHOR_TIER3,
                target_symbol_id=v_star,
                min_tier=ContextTier.TIER_3_FULL_CODE,
                reason=f"{task_kind.value}_callable_anchor",
            )
        a_type = [
            sid
            for sid in seeds
            if intel.symbol_roles.get(sid) == SymbolRole.TYPE
            and _is_t3_elig(sid)
            and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
        ]
        if a_type:
            v_star = min(a_type, key=_rank_key)
            if _strict_tier3_bundle_fits(
                graph=graph,
                intel=intel,
                symbol_id=v_star,
                zone1_tiers=z_map,
                zone1_block_ids=z_ids,
                working_budget=working_budget,
                block_tok=block_tok,
                include_edges=include_edges,
            ):
                return AnchorSpec(
                    kind=AnchorKind.ANCHOR_TIER3,
                    target_symbol_id=v_star,
                    min_tier=ContextTier.TIER_3_FULL_CODE,
                    reason=f"{task_kind.value}_class_anchor",
                )
        return AnchorSpec(
            kind=AnchorKind.ANCHOR_NONE, reason=f"{task_kind.value}_no_qualifying_anchor"
        )

    # 2. TEST
    if task_kind == TaskKind.TEST:
        a_test = [
            sid
            for sid in seeds
            if _is_non_stub_test(sid)
            and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
            and _symbol_has_req_match(intel, sid, allowed_kinds=_EXACT_REQ_KINDS, min_score=1.0)
        ]
        if a_test:
            v_star = min(a_test, key=_rank_key)
            return AnchorSpec(
                kind=AnchorKind.ANCHOR_TIER3,
                target_symbol_id=v_star,
                min_tier=ContextTier.TIER_3_FULL_CODE,
                reason="test_explicit_test_anchor",
            )
        a_prod = [
            sid
            for sid in seeds
            if _is_non_stub_call(sid) and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
        ]
        if a_prod:
            v_star = min(a_prod, key=_rank_key)
            return AnchorSpec(
                kind=AnchorKind.ANCHOR_TIER3,
                target_symbol_id=v_star,
                min_tier=ContextTier.TIER_3_FULL_CODE,
                reason="test_production_callable_anchor",
            )
        return AnchorSpec(kind=AnchorKind.ANCHOR_NONE, reason="test_no_qualifying_anchor")

    # 3. EXPLAIN
    if task_kind == TaskKind.EXPLAIN:
        a_explain = [
            sid
            for sid in seeds
            if _is_non_stub_call(sid)
            and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
            and _symbol_has_req_match(intel, sid, allowed_kinds=_EXACT_REQ_KINDS, min_score=1.0)
        ]
        if a_explain:
            v_star = min(a_explain, key=_rank_key)
            return AnchorSpec(
                kind=AnchorKind.ANCHOR_TIER3,
                target_symbol_id=v_star,
                min_tier=ContextTier.TIER_3_FULL_CODE,
                reason="explain_exact_callable_anchor",
            )
        return AnchorSpec(kind=AnchorKind.ANCHOR_NONE, reason="explain_broad_no_anchor")

    # 4. FEATURE
    # Subcase 4a: Existing non-stub callable matching explicit/code req with s_rel >= tau_feat_call.
    a_feat_call = [
        sid
        for sid in seeds
        if _is_non_stub_call(sid)
        and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_feat_call
        and _symbol_has_req_match(intel, sid, allowed_kinds=_EXACT_REQ_KINDS, min_score=0.5)
    ]
    if a_feat_call:
        v_star = min(a_feat_call, key=_rank_key)
        return AnchorSpec(
            kind=AnchorKind.ANCHOR_TIER3,
            target_symbol_id=v_star,
            min_tier=ContextTier.TIER_3_FULL_CODE,
            reason="feature_existing_callable_anchor",
        )

    # Subcase 4b: Formal FEATURE contract anchor bundle B_feat (Spec 28 §15.2 (4b)).
    u_cls: str | None = None
    stub_seeds = [sid for sid in seeds if intel.stub_statuses.get(sid) == StubStatus.CONFIRMED_STUB]
    if stub_seeds:
        top_stub = min(stub_seeds, key=lambda s: (-intel.lexical_scores.get(s, 0.0), s))
        u_cls = intel.enclosing_class_map.get(top_stub)
    if u_cls is None:
        cls_seeds = [
            sid
            for sid in seeds
            if intel.symbol_roles.get(sid) == SymbolRole.TYPE
            and intel.lexical_scores.get(sid, 0.0) >= cfg.tau_anchor
        ]
        if cls_seeds:
            u_cls = min(cls_seeds, key=lambda s: (-intel.lexical_scores.get(s, 0.0), s))

    # Collaborators from u_cls outgoing CALLS/INHERITS or matching R_match.
    u_cls_neighbors: set[str] = set()
    if u_cls is not None:
        for rel in graph.outgoing_relationships(u_cls):
            if rel.resolution_status == ResolutionStatus.RESOLVED and rel.relation_type in (
                RelationshipType.CALLS,
                RelationshipType.INHERITS,
            ):
                u_cls_neighbors.add(rel.target_symbol_id)

    matched_sids = {f.symbol_id for f in intel.base_intelligence.features if f.requirement_matches}
    u_collab_list: list[str] = []
    for sid in intel.candidate_ids_c:
        if sid == u_cls:
            continue
        if intel.symbol_roles.get(sid) not in (SymbolRole.CALLABLE, SymbolRole.TYPE):
            continue
        if intel.stub_statuses.get(sid) == StubStatus.CONFIRMED_STUB:
            continue
        if sid in matched_sids or sid in u_cls_neighbors:
            u_collab_list.append(sid)

    u_collab_list.sort(
        key=lambda w: (
            -intel.lexical_scores.get(w, 0.0),
            -intel.ppr_scores.get(w, 0.0),
            w,
        )
    )

    cap_tokens = math.floor(cfg.rho_feat * working_budget)
    b_feat: list[tuple[str, ContextTier]] = []
    seen_feat: set[str] = set()
    cum_z2_tokens = 0

    def _try_add_feat(sid: str) -> bool:
        nonlocal cum_z2_tokens
        if sid in seen_feat or not graph.has_symbol(sid):
            return False
        z_t = z_map.get(sid, ContextTier.EXCLUDED)
        if z_t >= ContextTier.TIER_2_SIGNATURE:
            # Already satisfied in Zone 1 -> 0 Zone-2 cost, still recorded in Phi_anc.
            b_feat.append((sid, ContextTier.TIER_2_SIGNATURE))
            seen_feat.add(sid)
            return True
        cost = block_tok.zone2_block_tokens(
            graph,
            sid,
            ContextTier.TIER_2_SIGNATURE,
            zone1_tier=z_t,
            zone1_block_id=z_ids.get(sid),
        )
        if cum_z2_tokens + cost <= cap_tokens:
            cum_z2_tokens += cost
            b_feat.append((sid, ContextTier.TIER_2_SIGNATURE))
            seen_feat.add(sid)
            return True
        return False

    if u_cls is not None:
        _try_add_feat(u_cls)

    added_collabs = 0
    for collab_sid in u_collab_list:
        if added_collabs >= cfg.k_feat:
            break
        if _try_add_feat(collab_sid):
            added_collabs += 1

    if not b_feat:
        return AnchorSpec(kind=AnchorKind.ANCHOR_NONE, reason="feature_empty_contract_bundle")

    return AnchorSpec(
        kind=AnchorKind.ANCHOR_FEATURE,
        feature_bundle=tuple(b_feat),
        reason="feature_contract_anchor_bundle",
    )
