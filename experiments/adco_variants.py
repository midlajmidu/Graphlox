"""Strictly isolated experimental ADCO variants for post-acceptance investigation.

IMPORTANT:
- Frozen ADCO v1.1 in ``src/graphlox/optimization/`` is NEVER modified.
- All experimental variants live strictly inside ``experiments/`` and operate over
  the exact same CodeGraph, CandidateIntelligenceResult, and TiktokenTokenizer.
- Every variant enforces the exact hard budget invariant ``Tok(Render) <= B``.

Variants tested:
1. ``adco_h1_edit_fidelity``:
   Isolates edit-task tier fidelity calibration (eta(1)=0.15, eta(2)=0.30,
   eta(3)=1.00 for BUG_FIX/FEATURE/REFACTOR) and prevents IMPORT leaf nodes
   from occupying Tier-3 full-code slots.
2. ``adco_h2_callable_anchor``:
   Keeps frozen ADCO v1.1 fidelities (0.20/0.55/1.00), but excludes whole-file
   MODULE containers from mandatory 1-hop Tier-3->Tier-2 closure (keeping CALLS,
   INHERITS, and enclosing CLASS contracts mandatory), prevents IMPORT Tier-3
   hijacking, and anchors best-of-two on the highest-lexical callable seed
   (FUNCTION/METHOD) for edit tasks.
3. ``adco_h3_v1_2_candidate``:
   Combines H1 + H2: calibrated edit-task fidelity + callable-focused Tier-3
   anchor + non-module mandatory closure + non-import Tier-3 scope.
"""

from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass

from graphlox.benchmarks.baselines import ArmExecutionOutput
from graphlox.intelligence import CandidateIntelligenceResult, TaskKind
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextTier,
    RelationshipType,
    ResolutionStatus,
    SymbolType,
)
from graphlox.optimization import (
    ADCOConfig,
    ADCOObjectiveEvaluator,
    MemoizedBlockTokenizer,
    apply_bundle,
    mandatory_dependencies_for,
    render_complete_context,
    violates_span_containment,
)

EDIT_TASKS: frozenset[TaskKind] = frozenset({TaskKind.BUG_FIX, TaskKind.FEATURE, TaskKind.REFACTOR})

EDIT_CALIBRATED_FIDELITY: dict[TaskKind, dict[ContextTier, float]] = {
    TaskKind.BUG_FIX: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.15,
        ContextTier.TIER_2_SIGNATURE: 0.30,
        ContextTier.TIER_3_FULL_CODE: 1.00,
    },
    TaskKind.FEATURE: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.15,
        ContextTier.TIER_2_SIGNATURE: 0.30,
        ContextTier.TIER_3_FULL_CODE: 1.00,
    },
    TaskKind.REFACTOR: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.15,
        ContextTier.TIER_2_SIGNATURE: 0.30,
        ContextTier.TIER_3_FULL_CODE: 1.00,
    },
    TaskKind.TEST: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.15,
        ContextTier.TIER_2_SIGNATURE: 0.35,
        ContextTier.TIER_3_FULL_CODE: 1.00,
    },
    TaskKind.EXPLAIN: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.30,
        ContextTier.TIER_2_SIGNATURE: 0.70,
        ContextTier.TIER_3_FULL_CODE: 1.00,
    },
}


@dataclass(frozen=True)
class VariantSpec:
    name: str
    use_edit_fidelity: bool
    exclude_module_from_mandatory: bool
    callable_anchor_for_edits: bool
    block_import_tier3: bool


VARIANT_SPECS: dict[str, VariantSpec] = {
    "adco_h1_edit_fidelity": VariantSpec(
        name="adco_h1_edit_fidelity",
        use_edit_fidelity=True,
        exclude_module_from_mandatory=False,
        callable_anchor_for_edits=False,
        block_import_tier3=True,
    ),
    "adco_h2_callable_anchor": VariantSpec(
        name="adco_h2_callable_anchor",
        use_edit_fidelity=False,
        exclude_module_from_mandatory=True,
        callable_anchor_for_edits=True,
        block_import_tier3=True,
    ),
    "adco_h3_v1_2_candidate": VariantSpec(
        name="adco_h3_v1_2_candidate",
        use_edit_fidelity=True,
        exclude_module_from_mandatory=True,
        callable_anchor_for_edits=True,
        block_import_tier3=True,
    ),
}


def _variant_mandatory_deps(
    graph: CodeGraph,
    symbol_id: str,
    *,
    exclude_module: bool,
) -> tuple[str, ...]:
    if not exclude_module:
        return mandatory_dependencies_for(graph, symbol_id)
    deps: set[str] = set()
    # Enclosing parent ONLY if it is a CLASS (not whole-file MODULE)
    for rel in graph.incoming_relationships(symbol_id):
        if (
            rel.relation_type == RelationshipType.CONTAINS
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.source_symbol_id != symbol_id
            and graph.has_symbol(rel.source_symbol_id)
        ):
            parent = graph.get_symbol(rel.source_symbol_id)
            if parent.symbol_type != SymbolType.MODULE:
                deps.add(rel.source_symbol_id)
    # Outgoing resolved CALLS and INHERITS (excluding MODULE containers)
    for rel in graph.outgoing_relationships(symbol_id):
        if (
            rel.relation_type in {RelationshipType.CALLS, RelationshipType.INHERITS}
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.target_symbol_id != symbol_id
            and graph.has_symbol(rel.target_symbol_id)
        ):
            tgt = graph.get_symbol(rel.target_symbol_id)
            if tgt.symbol_type != SymbolType.MODULE:
                deps.add(rel.target_symbol_id)
    deps.discard(symbol_id)
    return tuple(sorted(deps))


def _build_variant_bundle(
    *,
    graph: CodeGraph,
    symbol_id: str,
    target_tier: ContextTier,
    state: Mapping[str, ContextTier],
    remaining_budget: int,
    seed_set: Set[str],
    dep_scores: Mapping[str, float],
    tokenizer: MemoizedBlockTokenizer,
    exclude_module: bool,
) -> tuple[dict[str, ContextTier] | None, int]:
    cur_tier = state.get(symbol_id, ContextTier.EXCLUDED)
    if target_tier <= cur_tier:
        return None, 0

    if target_tier != ContextTier.TIER_3_FULL_CODE:
        b = {symbol_id: target_tier}
        c = tokenizer.incremental_bundle_cost(graph, state, b)
        return (b, c) if c <= remaining_budget else (None, c)

    mand = _variant_mandatory_deps(graph, symbol_id, exclude_module=exclude_module)
    bundle: dict[str, ContextTier] = {symbol_id: ContextTier.TIER_3_FULL_CODE}
    for dep_id in mand:
        if state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
            bundle[dep_id] = ContextTier.TIER_2_SIGNATURE

    cost = tokenizer.incremental_bundle_cost(graph, state, bundle)
    if cost <= remaining_budget:
        return bundle, cost

    # Step 1: Degrade non-seed mandatory deps T2 -> T1 in reverse s_dep
    degradable = sorted(
        (d for d in mand if d in bundle and d not in seed_set),
        key=lambda d: (dep_scores.get(d, 0.0), d),
    )
    degraded = dict(bundle)
    for d in degradable:
        degraded[d] = ContextTier.TIER_1_SUMMARY
        cost = tokenizer.incremental_bundle_cost(graph, state, degraded)
        if cost <= remaining_budget:
            return degraded, cost

    # Step 2: If target is a callable seed anchor and standalone T3 fits, allow T3 + partial T1 deps
    # rather than silently losing the edit target body completely
    if symbol_id in seed_set:
        solo = {symbol_id: ContextTier.TIER_3_FULL_CODE}
        solo_cost = tokenizer.incremental_bundle_cost(graph, state, solo)
        if solo_cost <= remaining_budget:
            return solo, solo_cost

    # Step 3: Downgrade non-seed target T3 -> T2
    if symbol_id not in seed_set and cur_tier < ContextTier.TIER_2_SIGNATURE:
        t2 = {symbol_id: ContextTier.TIER_2_SIGNATURE}
        t2_cost = tokenizer.incremental_bundle_cost(graph, state, t2)
        if t2_cost <= remaining_budget:
            return t2, t2_cost
    return None, cost


def _greedy_fill(
    *,
    graph: CodeGraph,
    intel: CandidateIntelligenceResult,
    ev: ADCOObjectiveEvaluator,
    memo: MemoizedBlockTokenizer,
    working_budget: int,
    initial_state: Mapping[str, ContextTier],
    spec: VariantSpec,
) -> dict[str, ContextTier]:
    state: dict[str, ContextTier] = dict(initial_state)
    used_tokens = memo.incremental_bundle_cost(graph, {}, state) if state else 0
    seed_ids = {f.symbol_id for f in intel.features if f.is_seed}
    dep_scores = {c.symbol_id: c.dependency_score for c in intel.candidates}
    cand_ids = [c.symbol_id for c in intel.candidates]

    while True:
        rem = working_budget - used_tokens
        if rem <= 0:
            break
        best_bundle: dict[str, ContextTier] | None = None
        best_cost = 0
        best_density = 0.0
        best_key: tuple[float, float, str] = (0.0, 0.0, "")

        for sid in cand_ids:
            sym = graph.get_symbol(sid)
            cur = state.get(sid, ContextTier.EXCLUDED)
            tiers = (
                (ContextTier.TIER_1_SUMMARY, ContextTier.TIER_2_SIGNATURE)
                if (spec.block_import_tier3 and sym.symbol_type == SymbolType.IMPORT)
                else (
                    ContextTier.TIER_1_SUMMARY,
                    ContextTier.TIER_2_SIGNATURE,
                    ContextTier.TIER_3_FULL_CODE,
                )
            )
            for tier in tiers:
                if tier <= cur:
                    continue
                bundle, cost = _build_variant_bundle(
                    graph=graph,
                    symbol_id=sid,
                    target_tier=tier,
                    state=state,
                    remaining_budget=rem,
                    seed_set=seed_ids,
                    dep_scores=dep_scores,
                    tokenizer=memo,
                    exclude_module=spec.exclude_module_from_mandatory,
                )
                if bundle is None or cost <= 0:
                    continue
                if violates_span_containment(graph, state, bundle):
                    continue
                gain = ev.marginal_gain(state, bundle)
                if gain <= 1e-6:
                    continue
                density = gain / cost
                key = (density, gain, sid)
                if density > best_density + 1e-12 or (
                    abs(density - best_density) <= 1e-12 and key > best_key
                ):
                    best_density = density
                    best_bundle = bundle
                    best_cost = cost
                    best_key = key

        if best_bundle is None:
            break
        state = apply_bundle(state, best_bundle)
        used_tokens += best_cost

    return state


def run_experimental_variant(
    variant_name: str,
    graph: CodeGraph,
    intel: CandidateIntelligenceResult,
    *,
    token_budget: int,
    tokenizer: TokenizerInterface,
) -> ArmExecutionOutput:
    """Run an isolated experimental ADCO variant with exact ``Tok(Render) <= B`` verification."""
    spec = VARIANT_SPECS[variant_name]
    cfg = (
        ADCOConfig(tier_fidelities=EDIT_CALIBRATED_FIDELITY)
        if spec.use_edit_fidelity
        else ADCOConfig()
    )
    memo = MemoizedBlockTokenizer(tokenizer)
    ev = ADCOObjectiveEvaluator(
        candidates={c.symbol_id: c for c in intel.candidates},
        features={f.symbol_id: f for f in intel.features},
        requirements=intel.requirement_set,
        task_kind=intel.task_kind,
        config=cfg,
    )
    unresolved = tuple(r.text for r in intel.requirement_set.unresolved_explicit_requirements)
    header_rendered = render_complete_context(graph, {}, unresolved_explicit=unresolved)
    header_tokens = tokenizer.count_rendered_context(header_rendered)
    working_budget = max(0, int(token_budget * 0.96) - header_tokens)

    # Pass A: Unanchored density-greedy
    state_a = _greedy_fill(
        graph=graph,
        intel=intel,
        ev=ev,
        memo=memo,
        working_budget=working_budget,
        initial_state={},
        spec=spec,
    )
    obj_a = ev.evaluate(state_a)

    # Pass B: Anchored Tier-3 seed pass
    seed_ids = {f.symbol_id for f in intel.features if f.is_seed}
    dep_scores = {c.symbol_id: c.dependency_score for c in intel.candidates}
    cand_by_sid = {c.symbol_id: c for c in intel.candidates}
    anchor_sid: str | None = None

    if spec.callable_anchor_for_edits and intel.task_kind in EDIT_TASKS:
        callable_seeds = [
            f.symbol_id
            for f in intel.features
            if f.is_seed
            and graph.get_symbol(f.symbol_id).symbol_type
            in {SymbolType.FUNCTION, SymbolType.METHOD}
        ]
        if callable_seeds:
            callable_seeds.sort(
                key=lambda s: (
                    -cand_by_sid[s].relevance_score,
                    -cand_by_sid[s].dependency_score,
                    s,
                )
            )
            anchor_sid = callable_seeds[0]
    else:
        non_import_seeds = [
            f.symbol_id
            for f in intel.features
            if f.is_seed and graph.get_symbol(f.symbol_id).symbol_type != SymbolType.IMPORT
        ]
        if non_import_seeds:
            non_import_seeds.sort(
                key=lambda s: (-ev.node_utility(s, ContextTier.TIER_3_FULL_CODE), s)
            )
            anchor_sid = non_import_seeds[0]

    chosen_state = state_a
    chosen_obj = obj_a

    if anchor_sid is not None:
        anchor_bundle, _ = _build_variant_bundle(
            graph=graph,
            symbol_id=anchor_sid,
            target_tier=ContextTier.TIER_3_FULL_CODE,
            state={},
            remaining_budget=working_budget,
            seed_set=seed_ids,
            dep_scores=dep_scores,
            tokenizer=memo,
            exclude_module=spec.exclude_module_from_mandatory,
        )
        if anchor_bundle is not None:
            state_b = _greedy_fill(
                graph=graph,
                intel=intel,
                ev=ev,
                memo=memo,
                working_budget=working_budget,
                initial_state=anchor_bundle,
                spec=spec,
            )
            obj_b = ev.evaluate(state_b)
            # For callable_anchor_for_edits, prefer anchored state whenever it retains >= 85%
            # of unanchored objective (explicit edit-target preservation policy)
            if spec.callable_anchor_for_edits and intel.task_kind in EDIT_TASKS:
                if obj_b >= 0.85 * obj_a:
                    chosen_state, chosen_obj = state_b, obj_b
            elif obj_b >= obj_a:
                chosen_state, chosen_obj = state_b, obj_b

    # Authoritative final exact-render verification & lowest-density eviction if over B
    rendered = render_complete_context(graph, chosen_state, unresolved_explicit=unresolved)
    exact_tok = tokenizer.count_rendered_context(rendered)
    while exact_tok > token_budget and chosen_state:
        # Evict lowest-density non-anchor symbol first
        victims = [s for s in chosen_state if s != anchor_sid] or list(chosen_state)
        victims.sort(
            key=lambda s: (
                ev.node_utility(s, chosen_state[s])
                / max(1, memo.block_tokens(graph, s, chosen_state[s])),
                s,
            )
        )
        del chosen_state[victims[0]]
        rendered = render_complete_context(graph, chosen_state, unresolved_explicit=unresolved)
        exact_tok = tokenizer.count_rendered_context(rendered)

    return ArmExecutionOutput(
        selected_tiers=dict(chosen_state),
        rendered_text=rendered,
        exact_tokens=exact_tok,
        explicit_requirements_resolved=len(unresolved) == 0,
        objective_value=chosen_obj,
    )
