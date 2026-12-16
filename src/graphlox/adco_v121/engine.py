"""ADCO v1.2.1 Strict Optimization Engine and Option A3 Degraded Recovery Regime.

Implements Spec 28:
- §13.2: Option A3 Two-Regime semantics (``strict`` vs isolated ``degraded_recovery``).
- §17: Strict bundle construction over closed universe ``C_ext``, hard span-containment,
  hard ``y[u,2] + y[u,3] >= y[v,3]`` closure, and internal strict feasibility assertions.
- §18: Deterministic 3-level degraded recovery ladder (anchor-only, with exact notice
  token reservation and strict fill for all non-anchors).
- §19: Exact ``StrictGreedyFill`` initialized with
  ``used = EdgeTokens(z_map) + DeltaCost(seed_bundle | z_map) + notice_reserve`` and
  deterministic tie-breaking ``(-dF/dc, -dF, dc, v, ell)``.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass

from graphlox.adco_v121.anchors import apply_bounded_regret, phi_anchor, select_anchor_v121
from graphlox.adco_v121.intelligence import (
    ADCOv121IntelligenceResult,
    mandatory_collaborators_v121,
)
from graphlox.adco_v121.models import (
    ADCOv121Config,
    ADCOv121Result,
    AlgorithmVersion,
    AnchorKind,
    SolverRegime,
    SymbolRole,
    TwoZoneBudgetEnvelope,
)
from graphlox.adco_v121.objective import ADCOv121ObjectiveEvaluator, compute_completeness_metrics
from graphlox.adco_v121.rendering import ADCOv121BlockTokenizer
from graphlox.assembly.models import AssemblyMode
from graphlox.interfaces import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    SelectedCandidate,
)
from graphlox.optimization.tokenizer import BLOCK_SEPARATOR, TiktokenTokenizer


def find_span_containment_pairs_v121(
    graph: CodeGraph,
    universe_ids: set[str],
) -> set[tuple[str, str]]:
    """Return all ordered strict/identical containment pairs ``(a, b)`` with ``a < b``."""
    by_file: dict[str, list[tuple[str, int, int]]] = {}
    for sid in sorted(universe_ids):
        sym = graph.get_symbol(sid)
        if sym is None:
            continue
        sp = graph.get_span(sid)
        if sp is None:
            continue
        by_file.setdefault(sym.file_id, []).append((sid, sp.start_byte, sp.end_byte))

    pairs: set[tuple[str, str]] = set()
    for entries in by_file.values():
        n = len(entries)
        for i in range(n):
            sid_a, sa, ea = entries[i]
            for j in range(i + 1, n):
                sid_b, sb, eb = entries[j]
                a_contains_b = sa <= sb and eb <= ea
                b_contains_a = sb <= sa and ea <= eb
                if a_contains_b or b_contains_a:
                    pair = (sid_a, sid_b) if sid_a < sid_b else (sid_b, sid_a)
                    pairs.add(pair)
    return pairs


def has_span_conflict(
    state: Mapping[str, ContextTier],
    containment_pairs: set[tuple[str, str]],
) -> bool:
    """Return True iff any containment pair ``(a, b)`` has both symbols at Tier 3."""
    for a, b in containment_pairs:
        if (
            state.get(a, ContextTier.EXCLUDED) == ContextTier.TIER_3_FULL_CODE
            and state.get(b, ContextTier.EXCLUDED) == ContextTier.TIER_3_FULL_CODE
        ):
            return True
    return False


def merge_state(
    state: Mapping[str, ContextTier],
    bundle: Mapping[str, ContextTier],
) -> dict[str, ContextTier]:
    """Monotone upgrade operator ``S oplus B``."""
    out = dict(state)
    for sid, tier in bundle.items():
        if tier > out.get(sid, ContextTier.EXCLUDED):
            out[sid] = tier
    return out


def build_strict_bundle_v121(
    intel: ADCOv121IntelligenceResult,
    symbol_id: str,
    tier: ContextTier,
    current_state: Mapping[str, ContextTier],
) -> dict[str, ContextTier]:
    """Construct strict 1-hop bundle ``StrictBundle(v, ell, S)`` (Spec 28 §17.2)."""
    bundle: dict[str, ContextTier] = {}
    if tier > current_state.get(symbol_id, ContextTier.EXCLUDED):
        bundle[symbol_id] = tier
    if tier == ContextTier.TIER_3_FULL_CODE:
        for dep_id in intel.mandatory_deps_map.get(symbol_id, ()):
            if current_state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                bundle[dep_id] = ContextTier.TIER_2_SIGNATURE
    return bundle


def assert_strict_feasibility(
    *,
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
    zone1_tiers: Mapping[str, ContextTier],
    zone1_block_ids: Mapping[str, str],
    intel: ADCOv121IntelligenceResult,
    containment_pairs: set[tuple[str, str]],
    block_tok: ADCOv121BlockTokenizer,
    working_budget: int,
    include_edges: bool,
) -> None:
    """Internal invariant check guaranteeing strict greedy stays inside ``F_strict``."""
    # 1. Zone-1 retention monotonicity: S(v) >= z_v
    for sid, z_t in zone1_tiers.items():
        if state.get(sid, ContextTier.EXCLUDED) < z_t:
            raise AssertionError(
                f"Zone-1 monotonicity violated for {sid}: {state.get(sid)} < {z_t}"
            )
    # 2. Tier eligibility for newly chosen Zone-2 upgrades
    for sid, t in state.items():
        z_t = zone1_tiers.get(sid, ContextTier.EXCLUDED)
        if t > z_t and t not in intel.eligible_tiers.get(sid, ()):
            raise AssertionError(f"Ineligible tier {t} chosen for {sid}")
    # 3. Hard mandatory dependency closure y[u,2]+y[u,3] >= y[v,3]
    for sid, t in state.items():
        if t == ContextTier.TIER_3_FULL_CODE:
            for dep_id in intel.mandatory_deps_map.get(sid, ()):
                if state.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                    raise AssertionError(
                        f"Strict mandatory dep violated: {sid}(T3) missing {dep_id}(>=T2)"
                    )
    # 4. Hard span containment y[a,3] + y[b,3] <= 1
    if has_span_conflict(state, containment_pairs):
        raise AssertionError("Span containment conflict detected in strict state")
    # 5. Additive token budget
    add_toks = block_tok.state_zone2_additive_tokens(
        graph,
        state,
        zone1_tiers=zone1_tiers,
        zone1_block_ids=zone1_block_ids,
        include_edges=include_edges,
    )
    if add_toks > working_budget:
        raise AssertionError(f"Strict additive budget exceeded: {add_toks} > {working_budget}")


@dataclass(frozen=True, slots=True)
class DegradedRecoveryOutcome:
    """Deterministic output of Option A3 recovery ladder for ``ANCHOR_TIER3(v*, 3)`` (§18)."""

    bundle: dict[str, ContextTier]
    degraded_dependencies: tuple[str, ...]
    omitted_dependencies: tuple[OmittedDependency, ...]
    notices: tuple[str, ...]
    notice_tokens: int
    recovery_level: int


def _notice_block_cost(tok: ADCOv121BlockTokenizer, notice: str) -> int:
    return tok.tokenizer.count_tokens(notice) + tok.sep_tokens


def build_degraded_recovery_bundle(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    target_symbol_id: str,
    zone1_tiers: Mapping[str, ContextTier],
    zone1_block_ids: Mapping[str, str],
    containment_pairs: set[tuple[str, str]],
    block_tok: ADCOv121BlockTokenizer,
    working_budget: int,
    include_edges: bool,
) -> DegradedRecoveryOutcome | None:
    """Option A3 deterministic 3-level degradation ladder (Spec 28 §18).

    Invoked strictly when ``StrictBundle(v*, 3)`` exceeds ``working_budget`` while
    standalone ``(v*, 3)`` is feasible without Zone-1 span conflict.
    """
    base_edge_toks = (
        block_tok.induced_edge_tokens_for_state(graph, zone1_tiers) if include_edges else 0
    )
    standalone_bundle = {target_symbol_id: ContextTier.TIER_3_FULL_CODE}
    standalone_state = merge_state(zone1_tiers, standalone_bundle)
    if has_span_conflict(standalone_state, containment_pairs):
        return None
    standalone_cost = base_edge_toks + block_tok.incremental_bundle_cost(
        graph,
        zone1_tiers,
        standalone_bundle,
        zone1_tiers=zone1_tiers,
        zone1_block_ids=zone1_block_ids,
        include_edges=include_edges,
    )
    if standalone_cost > working_budget:
        return None

    all_mand = list(intel.mandatory_deps_map.get(target_symbol_id, ()))
    encl_cls = intel.enclosing_class_map.get(target_symbol_id)
    collabs = [u for u in mandatory_collaborators_v121(graph, target_symbol_id) if u in all_mand]
    # Any remaining mandatory deps (e.g., module under A2a ablation) treated after collabs.
    extra_encl = [u for u in all_mand if u not in collabs]

    def _bundle_total_cost(bundle: Mapping[str, ContextTier]) -> int:
        st = merge_state(zone1_tiers, bundle)
        return block_tok.state_zone2_additive_tokens(
            graph,
            st,
            zone1_tiers=zone1_tiers,
            zone1_block_ids=zone1_block_ids,
            include_edges=include_edges,
        )

    # Level 1: Downgrade enclosing class(es) T2 -> T1 (if z_u < 2), keep 100% collabs at T2.
    if extra_encl:
        l1_bundle: dict[str, ContextTier] = {target_symbol_id: ContextTier.TIER_3_FULL_CODE}
        l1_degraded: list[str] = []
        l1_notices: list[str] = []
        l1_notice_toks = 0
        for u in collabs:
            if zone1_tiers.get(u, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                l1_bundle[u] = ContextTier.TIER_2_SIGNATURE
        for u in extra_encl:
            z_u = zone1_tiers.get(u, ContextTier.EXCLUDED)
            if z_u < ContextTier.TIER_2_SIGNATURE:
                if z_u < ContextTier.TIER_1_SUMMARY:
                    l1_bundle[u] = ContextTier.TIER_1_SUMMARY
                l1_degraded.append(u)
                msg = f"[DEPENDENCY_DEGRADED: {u}]"
                l1_notices.append(msg)
                l1_notice_toks += _notice_block_cost(block_tok, msg)
        if l1_degraded and _bundle_total_cost(l1_bundle) + l1_notice_toks <= working_budget:
            return DegradedRecoveryOutcome(
                bundle=l1_bundle,
                degraded_dependencies=tuple(sorted(l1_degraded)),
                omitted_dependencies=(),
                notices=tuple(sorted(l1_notices)),
                notice_tokens=l1_notice_toks,
                recovery_level=1,
            )

    # Level 2: Reverse s_dep_1_2 downgrade of non-Zone-1 collaborators T2 -> T1 one by one.
    l2_bundle: dict[str, ContextTier] = {target_symbol_id: ContextTier.TIER_3_FULL_CODE}
    l2_degraded: list[str] = []
    l2_notices: list[str] = []
    l2_notice_toks = 0
    for u in extra_encl:
        z_u = zone1_tiers.get(u, ContextTier.EXCLUDED)
        if z_u < ContextTier.TIER_2_SIGNATURE:
            if z_u < ContextTier.TIER_1_SUMMARY:
                l2_bundle[u] = ContextTier.TIER_1_SUMMARY
            l2_degraded.append(u)
            msg = f"[DEPENDENCY_DEGRADED: {u}]"
            l2_notices.append(msg)
            l2_notice_toks += _notice_block_cost(block_tok, msg)
    for u in collabs:
        if zone1_tiers.get(u, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
            l2_bundle[u] = ContextTier.TIER_2_SIGNATURE

    non_z1_collabs_asc = sorted(
        (
            u
            for u in collabs
            if zone1_tiers.get(u, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE
        ),
        key=lambda u: (intel.ppr_scores.get(u, 0.0), u),
    )
    for u in non_z1_collabs_asc:
        z_u = zone1_tiers.get(u, ContextTier.EXCLUDED)
        if z_u < ContextTier.TIER_1_SUMMARY:
            l2_bundle[u] = ContextTier.TIER_1_SUMMARY
        else:
            l2_bundle.pop(u, None)
        l2_degraded.append(u)
        msg = f"[DEPENDENCY_DEGRADED: {u}]"
        l2_notices.append(msg)
        l2_notice_toks += _notice_block_cost(block_tok, msg)
        if _bundle_total_cost(l2_bundle) + l2_notice_toks <= working_budget:
            return DegradedRecoveryOutcome(
                bundle=l2_bundle,
                degraded_dependencies=tuple(sorted(l2_degraded)),
                omitted_dependencies=(),
                notices=tuple(sorted(l2_notices)),
                notice_tokens=l2_notice_toks,
                recovery_level=2,
            )

    # Level 3: Maximal feasible collaborator subset + explicit omission notices.
    l3_bundle: dict[str, ContextTier] = {target_symbol_id: ContextTier.TIER_3_FULL_CODE}
    l3_degraded: list[str] = []
    l3_omitted: list[OmittedDependency] = []

    # Mandatory deps already present in Zone 1 at T1 remain degraded (T1) unless upgraded below.
    ordered_remaining = sorted(
        (
            u
            for u in all_mand
            if zone1_tiers.get(u, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE
        ),
        key=lambda u: (
            0 if u in collabs else 1,
            0 if u != encl_cls else 1,
            -intel.ppr_scores.get(u, 0.0),
            u,
        ),
    )

    def _omit_notice(dep_id: str) -> str:
        return f"[DEPENDENCY_OMITTED: {target_symbol_id} -> {dep_id} (budget)]"

    def _deg_notice(dep_id: str) -> str:
        return f"[DEPENDENCY_DEGRADED: {dep_id}]"

    # Track unplaced deps whose omission notice must be reserved if they end up omitted.
    unplaced: set[str] = {
        u
        for u in ordered_remaining
        if zone1_tiers.get(u, ContextTier.EXCLUDED) == ContextTier.EXCLUDED
    }
    degraded_set: set[str] = {
        u
        for u in ordered_remaining
        if zone1_tiers.get(u, ContextTier.EXCLUDED) == ContextTier.TIER_1_SUMMARY
    }

    def _current_notice_cost(
        deg_ids: set[str],
        omit_ids: set[str],
    ) -> int:
        total = 0
        for d in deg_ids:
            total += _notice_block_cost(block_tok, _deg_notice(d))
        for o in omit_ids:
            total += _notice_block_cost(block_tok, _omit_notice(o))
        return total

    # Verify standalone (v*, 3) + all necessary notices even fits!
    if (
        _bundle_total_cost(l3_bundle) + _current_notice_cost(degraded_set, unplaced)
        > working_budget
    ):
        return None

    for u in ordered_remaining:
        # Try Tier 2 first
        trial_t2 = dict(l3_bundle)
        trial_t2[u] = ContextTier.TIER_2_SIGNATURE
        trial_deg = set(degraded_set)
        trial_deg.discard(u)
        trial_omit = set(unplaced)
        trial_omit.discard(u)
        if (
            _bundle_total_cost(trial_t2) + _current_notice_cost(trial_deg, trial_omit)
            <= working_budget
        ):
            l3_bundle = trial_t2
            degraded_set = trial_deg
            unplaced = trial_omit
            continue

        # Try Tier 1 if not already at Tier 1 in Zone 1
        if zone1_tiers.get(u, ContextTier.EXCLUDED) == ContextTier.EXCLUDED:
            trial_t1 = dict(l3_bundle)
            trial_t1[u] = ContextTier.TIER_1_SUMMARY
            trial_deg_1 = set(degraded_set) | {u}
            trial_omit_1 = set(unplaced) - {u}
            if (
                _bundle_total_cost(trial_t1) + _current_notice_cost(trial_deg_1, trial_omit_1)
                <= working_budget
            ):
                l3_bundle = trial_t1
                degraded_set = trial_deg_1
                unplaced = trial_omit_1
                continue

    l3_degraded = sorted(degraded_set)
    l3_omitted = [OmittedDependency(target_symbol_id, o, "budget") for o in sorted(unplaced)]
    final_notices = sorted(
        [*(_deg_notice(d) for d in l3_degraded), *(_omit_notice(o) for o in sorted(unplaced))]
    )
    final_notice_toks = _current_notice_cost(degraded_set, unplaced)

    if _bundle_total_cost(l3_bundle) + final_notice_toks > working_budget:
        return None

    return DegradedRecoveryOutcome(
        bundle=l3_bundle,
        degraded_dependencies=tuple(l3_degraded),
        omitted_dependencies=tuple(l3_omitted),
        notices=tuple(final_notices),
        notice_tokens=final_notice_toks,
        recovery_level=3,
    )


def strict_greedy_fill(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    evaluator: ADCOv121ObjectiveEvaluator,
    block_tok: ADCOv121BlockTokenizer,
    zone1_tiers: Mapping[str, ContextTier],
    zone1_block_ids: Mapping[str, str],
    seed_bundle: Mapping[str, ContextTier],
    notice_reserve: int,
    working_budget: int,
    containment_pairs: set[tuple[str, str]],
    config: ADCOv121Config,
    include_edges: bool = True,
) -> tuple[dict[str, ContextTier], int, str]:
    """Exact ``StrictGreedyFill`` subroutine (Spec 28 §19).

    Initializes ``used = EdgeTokens(z_map) + DeltaCost(seed_bundle | z_map) + notice_reserve``
    and uses deterministic tie-breaking ``(-dF/dc, -dF, dc, v, ell)``.
    """
    state = merge_state(zone1_tiers, seed_bundle)
    base_z1_edges = (
        block_tok.induced_edge_tokens_for_state(graph, zone1_tiers) if include_edges else 0
    )
    seed_delta = block_tok.incremental_bundle_cost(
        graph,
        zone1_tiers,
        seed_bundle,
        zone1_tiers=zone1_tiers,
        zone1_block_ids=zone1_block_ids,
        include_edges=include_edges,
    )
    used = base_z1_edges + seed_delta + notice_reserve
    universe_sorted = sorted(intel.closed_universe_ids)
    stopping_reason = "no_feasible_candidates"

    while True:
        rem = working_budget - used
        if rem <= 0:
            stopping_reason = "budget_exhausted"
            break

        # Spec 28 §25 Stopping Criterion 1: Coverage sufficiency + closure + >= 1 V_call at T3
        cov = evaluator.matchable_coverage(state)
        has_call_t3 = any(
            tier == ContextTier.TIER_3_FULL_CODE
            and intel.symbol_roles.get(sid) == SymbolRole.CALLABLE
            for sid, tier in state.items()
        )
        comp = compute_completeness_metrics(state, intel.mandatory_deps_map)
        if (
            intel.base_intelligence.requirement_set.matchable_requirements
            and cov >= config.gamma_cov
            and comp.dependency_tier2_complete
            and has_call_t3
        ):
            stopping_reason = "coverage_sufficiency"
            break

        best_key: tuple[float, float, int, str, int] | None = None
        best_bundle: dict[str, ContextTier] | None = None
        best_dc = 0
        had_positive_gain_move = False
        had_budget_fitting_move = False

        for sid in universe_sorted:
            cur_t = state.get(sid, ContextTier.EXCLUDED)
            for ell in intel.eligible_tiers.get(sid, ()):
                if ell <= cur_t:
                    continue
                b_cand = build_strict_bundle_v121(intel, sid, ell, state)
                if not b_cand:
                    continue
                next_state = merge_state(state, b_cand)
                if has_span_conflict(next_state, containment_pairs):
                    continue
                dc = block_tok.incremental_bundle_cost(
                    graph,
                    state,
                    b_cand,
                    zone1_tiers=zone1_tiers,
                    zone1_block_ids=zone1_block_ids,
                    include_edges=include_edges,
                )
                if dc <= 0 or dc > rem:
                    continue
                had_budget_fitting_move = True
                df = evaluator.marginal_gain(state, b_cand)
                if df <= 0.0:
                    continue
                had_positive_gain_move = True
                density = df / dc
                if density < config.epsilon_util:
                    continue
                key = (-density, -df, dc, sid, int(ell))
                if best_key is None or key < best_key:
                    best_key = key
                    best_bundle = b_cand
                    best_dc = dc

        if best_bundle is None:
            if not had_budget_fitting_move:
                stopping_reason = "budget_exhausted"
            elif had_positive_gain_move:
                stopping_reason = "marginal_utility_floor"
            else:
                stopping_reason = "no_positive_gain"
            break

        state = merge_state(state, best_bundle)
        used += best_dc

    return state, used, stopping_reason


class ADCOv121Optimizer:
    """Authoritative ADCO v1.2.1 strict + Option A3 optimizer (Spec 28 §16–§19)."""

    def __init__(
        self,
        *,
        config: ADCOv121Config | None = None,
        tokenizer: TokenizerInterface | None = None,
    ) -> None:
        self._config = config or ADCOv121Config()
        self._tokenizer = tokenizer or TiktokenTokenizer()
        self._block_tok = ADCOv121BlockTokenizer(
            self._tokenizer,
            use_compact_class_tier2=self._config.use_compact_class_tier2,
        )

    @property
    def config(self) -> ADCOv121Config:
        return self._config

    @property
    def block_tokenizer(self) -> ADCOv121BlockTokenizer:
        return self._block_tok

    def optimize_with_envelope(
        self,
        *,
        graph: CodeGraph,
        intel: ADCOv121IntelligenceResult,
        budget_envelope: TwoZoneBudgetEnvelope,
        zone1_tiers: Mapping[str, ContextTier] | None = None,
        zone1_block_ids: Mapping[str, str] | None = None,
        include_edges: bool = True,
        verify_strict_invariants: bool = True,
    ) -> ADCOv121Result:
        """Execute ADCO v1.2.1 optimization given a precomputed mode-aware budget envelope."""
        t0 = time.perf_counter()
        z_map = {
            sid: t
            for sid, t in (zone1_tiers or {}).items()
            if t > ContextTier.EXCLUDED and graph.has_symbol(sid)
        }
        z_ids = dict(zone1_block_ids or {})
        work_budget = budget_envelope.working_budget

        evaluator = ADCOv121ObjectiveEvaluator(intel, self._config)
        universe_all = set(intel.closed_universe_ids) | set(z_map)
        containment_pairs = find_span_containment_pairs_v121(graph, universe_all)

        anchor_spec = select_anchor_v121(
            graph=graph,
            intel=intel,
            evaluator=evaluator,
            block_tok=self._block_tok,
            working_budget=work_budget,
            zone1_tiers=z_map,
            zone1_block_ids=z_ids,
            config=self._config,
            include_edges=include_edges,
        )

        # If working budget is 0 (or below Zone-1 induced edges), return Zone-1 only.
        base_z1_edges = (
            self._block_tok.induced_edge_tokens_for_state(graph, z_map) if include_edges else 0
        )
        if work_budget <= 0 or base_z1_edges > work_budget:
            empty_sel = _build_context_selection(
                graph=graph,
                intel=intel,
                state=z_map,
                evaluator=evaluator,
                omitted=(),
                token_budget=budget_envelope.total_budget,
                total_tokens=0,
            )
            comp = compute_completeness_metrics(z_map, intel.mandatory_deps_map)
            return ADCOv121Result(
                algorithm_version=AlgorithmVersion.ADCO_V1_2_1,
                selection=empty_sel,
                final_state=dict(z_map),
                zone1_state=dict(z_map),
                zone2_state={},
                objective_value=evaluator.evaluate(z_map),
                free_objective_value=evaluator.evaluate(z_map),
                anchored_objective_value=None,
                chosen_branch="free",
                solver_regime=SolverRegime.STRICT,
                anchor_spec=anchor_spec,
                anchor_satisfied=phi_anchor(z_map, anchor_spec),
                completeness=comp,
                budget_envelope=budget_envelope,
                candidate_universe_ids=intel.closed_universe_ids,
                degraded_dependencies=(),
                omitted_dependencies=(),
                downgraded_targets=(),
                recovery_notices=(),
                additive_zone2_tokens=base_z1_edges,
                exact_rendered_tokens=0,
                rendered_text="",
                stopping_reason="working_budget_zero",
                elapsed_seconds=time.perf_counter() - t0,
                enable_oop_resolution=self._config.enable_oop_resolution,
            )

        # Pass A: Strict Free
        s_free, used_free, stop_free = strict_greedy_fill(
            graph=graph,
            intel=intel,
            evaluator=evaluator,
            block_tok=self._block_tok,
            zone1_tiers=z_map,
            zone1_block_ids=z_ids,
            seed_bundle={},
            notice_reserve=0,
            working_budget=work_budget,
            containment_pairs=containment_pairs,
            config=self._config,
            include_edges=include_edges,
        )
        if verify_strict_invariants:
            assert_strict_feasibility(
                graph=graph,
                state=s_free,
                zone1_tiers=z_map,
                zone1_block_ids=z_ids,
                intel=intel,
                containment_pairs=containment_pairs,
                block_tok=self._block_tok,
                working_budget=work_budget,
                include_edges=include_edges,
            )
        f_free = evaluator.evaluate(s_free)

        # Pass B: Strict Anchored (or isolated Option A3 degraded recovery on ANCHOR_TIER3)
        s_anc: dict[str, ContextTier] | None = None
        f_anc: float | None = None
        used_anc = 0
        stop_anc = stop_free
        anc_regime = SolverRegime.STRICT
        rec_outcome: DegradedRecoveryOutcome | None = None

        if anchor_spec.kind == AnchorKind.ANCHOR_TIER3 and anchor_spec.target_symbol_id is not None:
            v_star = anchor_spec.target_symbol_id
            b_anc = build_strict_bundle_v121(intel, v_star, ContextTier.TIER_3_FULL_CODE, z_map)
            anc_seed_state = merge_state(z_map, b_anc)
            anc_delta = self._block_tok.incremental_bundle_cost(
                graph,
                z_map,
                b_anc,
                zone1_tiers=z_map,
                zone1_block_ids=z_ids,
                include_edges=include_edges,
            )
            if (
                not has_span_conflict(anc_seed_state, containment_pairs)
                and base_z1_edges + anc_delta <= work_budget
            ):
                s_anc, used_anc, stop_anc = strict_greedy_fill(
                    graph=graph,
                    intel=intel,
                    evaluator=evaluator,
                    block_tok=self._block_tok,
                    zone1_tiers=z_map,
                    zone1_block_ids=z_ids,
                    seed_bundle=b_anc,
                    notice_reserve=0,
                    working_budget=work_budget,
                    containment_pairs=containment_pairs,
                    config=self._config,
                    include_edges=include_edges,
                )
                if verify_strict_invariants:
                    assert_strict_feasibility(
                        graph=graph,
                        state=s_anc,
                        zone1_tiers=z_map,
                        zone1_block_ids=z_ids,
                        intel=intel,
                        containment_pairs=containment_pairs,
                        block_tok=self._block_tok,
                        working_budget=work_budget,
                        include_edges=include_edges,
                    )
                f_anc = evaluator.evaluate(s_anc)
            else:
                # Option A3 Regime 2 activation check (§18)
                rec_outcome = build_degraded_recovery_bundle(
                    graph=graph,
                    intel=intel,
                    target_symbol_id=v_star,
                    zone1_tiers=z_map,
                    zone1_block_ids=z_ids,
                    containment_pairs=containment_pairs,
                    block_tok=self._block_tok,
                    working_budget=work_budget,
                    include_edges=include_edges,
                )
                if rec_outcome is not None:
                    s_anc, used_anc, stop_anc = strict_greedy_fill(
                        graph=graph,
                        intel=intel,
                        evaluator=evaluator,
                        block_tok=self._block_tok,
                        zone1_tiers=z_map,
                        zone1_block_ids=z_ids,
                        seed_bundle=rec_outcome.bundle,
                        notice_reserve=rec_outcome.notice_tokens,
                        working_budget=work_budget,
                        containment_pairs=containment_pairs,
                        config=self._config,
                        include_edges=include_edges,
                    )
                    f_anc = evaluator.evaluate(s_anc)
                    anc_regime = SolverRegime.DEGRADED_RECOVERY

        elif anchor_spec.kind == AnchorKind.ANCHOR_FEATURE and anchor_spec.feature_bundle:
            b_feat = {
                sid: min_t
                for sid, min_t in anchor_spec.feature_bundle
                if z_map.get(sid, ContextTier.EXCLUDED) < min_t
            }
            feat_seed_state = merge_state(z_map, b_feat)
            feat_delta = self._block_tok.incremental_bundle_cost(
                graph,
                z_map,
                b_feat,
                zone1_tiers=z_map,
                zone1_block_ids=z_ids,
                include_edges=include_edges,
            )
            if (
                not has_span_conflict(feat_seed_state, containment_pairs)
                and base_z1_edges + feat_delta <= work_budget
            ):
                s_anc, used_anc, stop_anc = strict_greedy_fill(
                    graph=graph,
                    intel=intel,
                    evaluator=evaluator,
                    block_tok=self._block_tok,
                    zone1_tiers=z_map,
                    zone1_block_ids=z_ids,
                    seed_bundle=b_feat,
                    notice_reserve=0,
                    working_budget=work_budget,
                    containment_pairs=containment_pairs,
                    config=self._config,
                    include_edges=include_edges,
                )
                if verify_strict_invariants:
                    assert_strict_feasibility(
                        graph=graph,
                        state=s_anc,
                        zone1_tiers=z_map,
                        zone1_block_ids=z_ids,
                        intel=intel,
                        containment_pairs=containment_pairs,
                        block_tok=self._block_tok,
                        working_budget=work_budget,
                        include_edges=include_edges,
                    )
                f_anc = evaluator.evaluate(s_anc)

        # Unified Bounded-Regret Selection (§16.2)
        chosen_state, chosen_obj, chosen_branch = apply_bounded_regret(
            s_free=s_free,
            f_free=f_free,
            s_anc=s_anc,
            f_anc=f_anc,
            anchor=anchor_spec,
            lambda_anchor=self._config.lambda_anchor,
        )
        if chosen_branch == "anchored":
            final_regime = anc_regime
            used_toks = used_anc
            stop_reason = stop_anc
            degraded_deps = (
                rec_outcome.degraded_dependencies
                if (rec_outcome is not None and anc_regime == SolverRegime.DEGRADED_RECOVERY)
                else ()
            )
            omitted_deps = (
                rec_outcome.omitted_dependencies
                if (rec_outcome is not None and anc_regime == SolverRegime.DEGRADED_RECOVERY)
                else ()
            )
            rec_notices = (
                rec_outcome.notices
                if (rec_outcome is not None and anc_regime == SolverRegime.DEGRADED_RECOVERY)
                else ()
            )
        else:
            final_regime = SolverRegime.STRICT
            used_toks = used_free
            stop_reason = stop_free
            degraded_deps = ()
            omitted_deps = ()
            rec_notices = ()

        zone2_only = {
            sid: t for sid, t in chosen_state.items() if t > z_map.get(sid, ContextTier.EXCLUDED)
        }
        comp = compute_completeness_metrics(chosen_state, intel.mandatory_deps_map)
        if final_regime == SolverRegime.STRICT and not comp.dependency_tier2_complete:
            raise AssertionError(
                f"Strict regime returned incomplete mandatory dependencies: {comp}"
            )

        sel = _build_context_selection(
            graph=graph,
            intel=intel,
            state=chosen_state,
            evaluator=evaluator,
            omitted=omitted_deps,
            token_budget=budget_envelope.total_budget,
            total_tokens=used_toks,
        )

        return ADCOv121Result(
            algorithm_version=AlgorithmVersion.ADCO_V1_2_1,
            selection=sel,
            final_state=dict(chosen_state),
            zone1_state=dict(z_map),
            zone2_state=zone2_only,
            objective_value=chosen_obj,
            free_objective_value=f_free,
            anchored_objective_value=f_anc,
            chosen_branch=chosen_branch,
            solver_regime=final_regime,
            anchor_spec=anchor_spec,
            anchor_satisfied=phi_anchor(chosen_state, anchor_spec),
            completeness=comp,
            budget_envelope=budget_envelope,
            candidate_universe_ids=intel.closed_universe_ids,
            degraded_dependencies=degraded_deps,
            omitted_dependencies=omitted_deps,
            downgraded_targets=(),
            recovery_notices=rec_notices,
            additive_zone2_tokens=used_toks,
            exact_rendered_tokens=0,
            rendered_text="",
            stopping_reason=stop_reason,
            elapsed_seconds=time.perf_counter() - t0,
            enable_oop_resolution=self._config.enable_oop_resolution,
        )

    def optimize_fresh(
        self,
        graph: CodeGraph,
        intel: ADCOv121IntelligenceResult,
        *,
        token_budget: int,
        include_edges: bool = True,
        include_provenance_headers: bool = True,
    ) -> ADCOv121Result:
        """Convenience fresh-render optimization with exact Spec 28 §21 overhead."""
        if token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {token_budget}")
        banner = (
            f"# GraphLox Selected Context | repo={graph.repo_id}"
            if include_provenance_headers
            else "# GraphLox Selected Context"
        )
        unres_notices = [
            f"[UNRESOLVED_EXPLICIT_REQUIREMENT: {r.text} (not found in graph)]"
            for r in sorted(
                intel.refined_requirements.unresolved_explicit_user, key=lambda u: u.text
            )
        ]
        frame_text = BLOCK_SEPARATOR.join([banner, *unres_notices])
        c_frame = self._block_tok.count_rendered(frame_text)
        c_z2_struct = (
            self._tokenizer.count_tokens(f"{BLOCK_SEPARATOR}# Preserved Dependencies\n")
            if include_edges
            else 0
        )
        c_overhead = c_frame + c_z2_struct
        import math

        delta_bpe = math.ceil(self._config.bpe_safety_margin * token_budget)
        work_budget = max(0, token_budget - c_overhead - delta_bpe)
        envelope = TwoZoneBudgetEnvelope(
            mode=AssemblyMode.FRESH_RENDER,
            total_budget=token_budget,
            t_zone1=0,
            c_frame=c_frame,
            c_z2_struct=c_z2_struct,
            c_overhead=c_overhead,
            delta_bpe=delta_bpe,
            working_budget=work_budget,
            theta_reset=self._config.theta_reset,
            prefix_reset_triggered=False,
        )
        return self.optimize_with_envelope(
            graph=graph,
            intel=intel,
            budget_envelope=envelope,
            zone1_tiers={},
            zone1_block_ids={},
            include_edges=include_edges,
        )


def _build_context_selection(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    state: Mapping[str, ContextTier],
    evaluator: ADCOv121ObjectiveEvaluator,
    omitted: tuple[OmittedDependency, ...],
    token_budget: int,
    total_tokens: int,
) -> ContextSelection:
    cand_by_sid = {c.symbol_id: c for c in intel.base_intelligence.candidates}
    selected: list[SelectedCandidate] = []
    for sid, tier in sorted(state.items()):
        if tier == ContextTier.EXCLUDED or not graph.has_symbol(sid):
            continue
        cand = cand_by_sid.get(sid)
        cid = cand.candidate_id if cand is not None else f"dep_{sid[:12]}"
        selected.append(
            SelectedCandidate(
                candidate_id=cid,
                symbol_id=sid,
                tier=tier,
                token_cost=0,
            )
        )
    unres_explicit = tuple(
        sorted(r.text for r in intel.refined_requirements.unresolved_explicit_user)
    )
    m_cov = evaluator.matchable_coverage(state)
    t_cov = evaluator.total_coverage(state)
    if t_cov > m_cov:
        t_cov = m_cov
    if unres_explicit and t_cov >= 1.0:
        t_cov = 0.999999
    return ContextSelection(
        token_budget=token_budget,
        estimated_token_cost=max(0, total_tokens),
        selected_candidates=tuple(selected),
        matchable_coverage=m_cov,
        total_coverage=t_cov,
        unresolved_explicit_requirements=unres_explicit,
        omitted_dependencies=omitted,
        optimization_metadata=(("algorithm_version", "adco_v1_2_1"),),
    )
