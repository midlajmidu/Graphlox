"""ADCO v1.1 strictly 1-hop mandatory dependency bundles and span-containment feasibility."""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass

from graphlox.models import (
    CodeGraph,
    ContextTier,
    OmittedDependency,
    RelationshipType,
    ResolutionStatus,
    SymbolType,
)
from graphlox.optimization.objective import apply_bundle
from graphlox.optimization.tokenizer import MemoizedBlockTokenizer


@dataclass(frozen=True, slots=True)
class BundleBuildResult:
    """Result of building and (if needed) degrading a candidate bundle under budget."""

    bundle: dict[str, ContextTier] | None
    cost: int
    omitted_dependencies: tuple[OmittedDependency, ...] = ()
    degraded: bool = False


def mandatory_dependencies_for(graph: CodeGraph, symbol_id: str) -> tuple[str, ...]:
    """Return strictly 1-hop mandatory dependency symbol IDs for a Tier-3 symbol.

    Per ADCO v1.1 §3.1:
    1. Enclosing class/module header (incoming ``CONTAINS`` from CLASS or MODULE).
    2. Directly referenced local ``IMPORTS``.
    3. Direct 1-hop project-local ``CALLS``.
    4. Overridden base signatures / ``INHERITS`` contracts.

    Strictly 1-hop: Tier-2 dependencies never trigger recursive closure.
    """
    deps: set[str] = set()

    # 1. Enclosing class/module header.
    for rel in graph.incoming_relationships(symbol_id, RelationshipType.CONTAINS):
        if rel.resolution_status == ResolutionStatus.RESOLVED and graph.has_symbol(
            rel.source_symbol_id
        ):
            parent = graph.get_symbol(rel.source_symbol_id)
            if parent is not None and parent.symbol_type in (SymbolType.CLASS, SymbolType.MODULE):
                deps.add(parent.symbol_id)

    # 2-4. Direct outgoing resolved IMPORTS, CALLS, INHERITS.
    mand_out_types = {
        RelationshipType.IMPORTS,
        RelationshipType.CALLS,
        RelationshipType.INHERITS,
    }
    for rel in graph.outgoing_relationships(symbol_id):
        if (
            rel.relation_type in mand_out_types
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.target_symbol_id != symbol_id
            and graph.has_symbol(rel.target_symbol_id)
        ):
            deps.add(rel.target_symbol_id)

    deps.discard(symbol_id)
    return tuple(sorted(deps))


def spans_conflict_at_tier3(graph: CodeGraph, sid_a: str, sid_b: str) -> bool:
    """Return True iff *sid_a* and *sid_b* have strictly contained or identical spans."""
    if sid_a == sid_b:
        return False
    sp_a = graph.get_span(sid_a)
    sp_b = graph.get_span(sid_b)
    if sp_a is None or sp_b is None:
        return False
    if sp_a.file_id != sp_b.file_id or sp_a.source_hash != sp_b.source_hash:
        return False
    # Identical spans or strict containment in either direction cannot coexist at Tier 3.
    if sp_a.start_byte == sp_b.start_byte and sp_a.end_byte == sp_b.end_byte:
        return True
    return sp_a.contains(sp_b) or sp_b.contains(sp_a)


def violates_span_containment(
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
    bundle: Mapping[str, ContextTier],
) -> bool:
    """Hard feasibility check: no two Tier-3 nodes may have contained/identical spans."""
    merged = apply_bundle(state, bundle)
    tier3_ids = [sid for sid, t in merged.items() if t == ContextTier.TIER_3_FULL_CODE]
    for i, a in enumerate(tier3_ids):
        for b in tier3_ids[i + 1 :]:
            if spans_conflict_at_tier3(graph, a, b):
                return True
    return False


def unresolved_mandatory_count(
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
) -> int:
    """Count mandatory 1-hop dependencies of Tier-3 nodes not satisfied at >= Tier 2."""
    unresolved = 0
    for sid, tier in state.items():
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        for dep_id in mandatory_dependencies_for(graph, sid):
            if state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                unresolved += 1
    return unresolved


def build_and_degrade_bundle(
    *,
    graph: CodeGraph,
    symbol_id: str,
    target_tier: ContextTier,
    state: Mapping[str, ContextTier],
    remaining_budget: int,
    seed_set: Set[str],
    dep_scores: Mapping[str, float],
    tokenizer: MemoizedBlockTokenizer,
) -> BundleBuildResult:
    """Construct an atomic bundle for ``(symbol_id, target_tier)`` and degrade if needed.

    Graceful degradation order (ADCO v1.1 §3.3):
    1. Downgrade non-seed mandatory dependencies ``Tier 2 -> Tier 1`` in reverse ``s_dep``.
    2. Downgrade non-seed target ``Tier 3 -> Tier 2`` (drops mandatory deps).
    3. Reject bundle and return explicit :class:`OmittedDependency` notices.
    """
    cur_tier = state.get(symbol_id, ContextTier.EXCLUDED)
    if target_tier <= cur_tier:
        return BundleBuildResult(bundle=None, cost=0)

    # Tier 1 or Tier 2 never triggers mandatory dependency closure (no transitive cascade).
    if target_tier != ContextTier.TIER_3_FULL_CODE:
        t12_bundle: dict[str, ContextTier] = {symbol_id: target_tier}
        cost = tokenizer.incremental_bundle_cost(graph, state, t12_bundle)
        if cost <= remaining_budget:
            return BundleBuildResult(bundle=t12_bundle, cost=cost)
        return BundleBuildResult(bundle=None, cost=cost)

    # Tier 3 atomic bundle: target at Tier 3 + 1-hop mandatory deps at Tier 2.
    mand_deps = mandatory_dependencies_for(graph, symbol_id)
    bundle: dict[str, ContextTier] = {symbol_id: ContextTier.TIER_3_FULL_CODE}
    added_deps: list[str] = []
    for dep_id in mand_deps:
        if state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
            bundle[dep_id] = ContextTier.TIER_2_SIGNATURE
            added_deps.append(dep_id)

    if violates_span_containment(graph, state, bundle):
        return BundleBuildResult(bundle=None, cost=0)

    cost = tokenizer.incremental_bundle_cost(graph, state, bundle)
    if cost <= remaining_budget:
        return BundleBuildResult(bundle=bundle, cost=cost)

    # Step 1: Downgrade non-seed mandatory dependencies Tier 2 -> Tier 1 in reverse s_dep.
    degradable_deps = sorted(
        (d for d in added_deps if d not in seed_set),
        key=lambda d: (dep_scores.get(d, 0.0), d),
    )
    degraded_bundle = dict(bundle)
    for dep_id in degradable_deps:
        if state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_1_SUMMARY:
            degraded_bundle[dep_id] = ContextTier.TIER_1_SUMMARY
            cost = tokenizer.incremental_bundle_cost(graph, state, degraded_bundle)
            if cost <= remaining_budget:
                return BundleBuildResult(bundle=degraded_bundle, cost=cost, degraded=True)

    # Step 2: Downgrade non-seed target Tier 3 -> Tier 2 (drops mandatory deps).
    if symbol_id not in seed_set and cur_tier < ContextTier.TIER_2_SIGNATURE:
        t2_bundle: dict[str, ContextTier] = {symbol_id: ContextTier.TIER_2_SIGNATURE}
        cost = tokenizer.incremental_bundle_cost(graph, state, t2_bundle)
        if cost <= remaining_budget:
            return BundleBuildResult(bundle=t2_bundle, cost=cost, degraded=True)

    # Step 3: Reject bundle with explicit OmittedDependency notices.
    omitted = tuple(
        OmittedDependency(source_symbol_id=symbol_id, target_symbol_id=d, reason="budget")
        for d in added_deps
    )
    return BundleBuildResult(bundle=None, cost=cost, omitted_dependencies=omitted, degraded=True)
