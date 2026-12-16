"""ADCO v1.1 Optimization Engine (Phase 1.6).

Implements:
- Bundle-aware marginal density greedy with deterministic tie-breaking.
- Best-of-two / Tier-3 seed anchor safeguard comparing F(S_greedy) vs F(S_single).
- All four explicit stopping conditions (coverage_sufficient + has_code_tier3,
  marginal_utility_floor, budget_exhausted, max_iterations / max_depth).
- Authoritative complete-render verification ``Tok(Render(S, E_S)) <= B`` with
  the deterministic 6-step fallback cascade from Phase 0.5.1 Audit C.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from graphlox.intelligence.candidates import CandidateIntelligenceResult
from graphlox.interfaces import TokenizerInterface
from graphlox.models import (
    Candidate,
    CodeGraph,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    SelectedCandidate,
    SymbolType,
)
from graphlox.optimization.bundles import (
    build_and_degrade_bundle,
    mandatory_dependencies_for,
    unresolved_mandatory_count,
)
from graphlox.optimization.config import ADCOConfig
from graphlox.optimization.objective import ADCOObjectiveEvaluator, apply_bundle
from graphlox.optimization.tokenizer import (
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    compute_working_budget,
    render_complete_context,
)


class StoppingReason(StrEnum):
    """Explicit ADCO v1.1 stopping triggers."""

    COVERAGE_SUFFICIENT = "coverage_sufficient"
    MARGINAL_UTILITY_FLOOR = "marginal_utility_floor"
    BUDGET_EXHAUSTED = "budget_exhausted"
    MAX_ITERATIONS = "max_iterations"
    MAX_DEPTH = "max_depth"
    EMPTY_CANDIDATES = "empty_candidates"


@dataclass(frozen=True, slots=True)
class ADCOResult:
    """Rich output of ADCO v1.1 optimization including verified render and telemetry."""

    selection: ContextSelection
    rendered_text: str
    exact_rendered_tokens: int
    working_budget: int
    objective_value: float
    stopping_reason: StoppingReason
    chosen_branch: str
    bundles_evaluated: int
    cache_hits: int
    cache_misses: int
    downgraded_targets: tuple[str, ...]
    elapsed_seconds: float


def has_code_tier3(graph: CodeGraph, state: Mapping[str, ContextTier]) -> bool:
    """Return True iff at least one non-test, non-doc code node is selected at Tier 3."""
    non_test_code_types = {
        SymbolType.CLASS,
        SymbolType.FUNCTION,
        SymbolType.METHOD,
        SymbolType.MODULE,
        SymbolType.VARIABLE,
        SymbolType.ATTRIBUTE,
    }
    for sid, tier in state.items():
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        sym = graph.get_symbol(sid)
        if sym is None or sym.symbol_type not in non_test_code_types:
            continue
        sf = graph.get_source_file(sym.file_id)
        if sf is not None:
            fname = sf.relative_path.rsplit("/", 1)[-1]
            if fname.startswith("test_") or fname.endswith("_test.py"):
                continue
            if not sf.relative_path.endswith((".py", ".pyi")):
                continue
        return True
    return False


class ADCOOptimizer:
    """Authoritative ADCO v1.1 optimizer conforming to :class:`OptimizerInterface`."""

    def __init__(
        self,
        *,
        config: ADCOConfig | None = None,
        tokenizer: TokenizerInterface | None = None,
    ) -> None:
        self._config = config or ADCOConfig()
        self._tokenizer = tokenizer or TiktokenTokenizer()

    @property
    def config(self) -> ADCOConfig:
        return self._config

    @property
    def tokenizer(self) -> TokenizerInterface:
        return self._tokenizer

    def select(
        self,
        candidates: Sequence[Candidate],
        token_budget: int,
    ) -> ContextSelection:
        """Minimal :class:`OptimizerInterface` fallback when called without graph context."""
        if token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {token_budget}")
        selected: list[SelectedCandidate] = []
        used = 0
        ordered = sorted(
            candidates,
            key=lambda c: (-(c.relevance_score + c.dependency_score), c.symbol_id),
        )
        for cand in ordered:
            cost = cand.token_cost_for(ContextTier.TIER_1_SUMMARY) or 0
            if used + cost <= token_budget:
                selected.append(
                    SelectedCandidate(
                        candidate_id=cand.candidate_id,
                        symbol_id=cand.symbol_id,
                        tier=ContextTier.TIER_1_SUMMARY,
                        token_cost=cost,
                    )
                )
                used += cost
        return ContextSelection(
            token_budget=token_budget,
            estimated_token_cost=used,
            selected_candidates=tuple(selected),
            matchable_coverage=1.0 if selected else 0.0,
            total_coverage=1.0 if selected else 0.0,
        )

    def optimize(
        self,
        graph: CodeGraph,
        intelligence: CandidateIntelligenceResult,
        token_budget: int,
    ) -> ADCOResult:
        """Run full ADCO v1.1 optimization (greedy + best-of-two + strict final verification)."""
        if token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {token_budget}")
        t0 = time.perf_counter()

        memo_tok = MemoizedBlockTokenizer(self._tokenizer)
        cand_map = {c.symbol_id: c for c in intelligence.candidates}
        feat_map = {f.symbol_id: f for f in intelligence.features}
        avail_tiers_map = {c.symbol_id: set(c.available_tiers) for c in intelligence.candidates}
        seed_set = set(intelligence.seed_symbol_ids)
        dep_scores = {c.symbol_id: c.dependency_score for c in intelligence.candidates}
        unresolved_explicit = tuple(
            r.text for r in intelligence.requirement_set.unresolved_explicit_requirements
        )

        evaluator = ADCOObjectiveEvaluator(
            candidates=cand_map,
            features=feat_map,
            requirements=intelligence.requirement_set,
            task_kind=intelligence.task_kind,
            config=self._config,
        )

        # Header + unresolved explicit requirement notices overhead.
        empty_header = render_complete_context(
            graph,
            {},
            unresolved_explicit=unresolved_explicit,
        )
        header_tokens = memo_tok.count_rendered(empty_header)
        b_work = compute_working_budget(
            token_budget,
            header_tokens,
            self._config.bpe_margin_ratio,
        )

        # Pool of candidate symbol IDs (filtered by max_depth).
        eligible_sids = tuple(
            f.symbol_id
            for f in intelligence.features
            if f.expansion_hop <= self._config.max_depth and graph.has_symbol(f.symbol_id)
        )
        if not eligible_sids:
            rendered = empty_header
            exact_toks = memo_tok.count_rendered(rendered)
            if exact_toks > token_budget:
                rendered = "[BUDGET_TOO_SMALL]"
                exact_toks = min(token_budget, memo_tok.count_rendered(rendered))
            sel = ContextSelection(
                token_budget=token_budget,
                estimated_token_cost=exact_toks,
                matchable_coverage=evaluator.matchable_coverage({}),
                total_coverage=min(
                    evaluator.total_coverage({}),
                    0.999999 if unresolved_explicit else 1.0,
                ),
                unresolved_explicit_requirements=unresolved_explicit,
                optimization_metadata=(
                    ("stopping_reason", StoppingReason.EMPTY_CANDIDATES.value),
                    ("tokenizer_id", self._tokenizer.tokenizer_id),
                ),
            )
            return ADCOResult(
                selection=sel,
                rendered_text=rendered,
                exact_rendered_tokens=exact_toks,
                working_budget=b_work,
                objective_value=evaluator.evaluate({}),
                stopping_reason=StoppingReason.EMPTY_CANDIDATES,
                chosen_branch="empty",
                bundles_evaluated=0,
                cache_hits=memo_tok.cache_hits,
                cache_misses=memo_tok.cache_misses,
                downgraded_targets=(),
                elapsed_seconds=time.perf_counter() - t0,
            )

        bundles_evaluated = 0

        # Alternative A: Bundle-aware marginal density greedy.
        state_g, stop_g, omit_g, eval_g = self._run_greedy(
            graph=graph,
            initial_state={},
            eligible_sids=eligible_sids,
            b_work=b_work,
            seed_set=seed_set,
            dep_scores=dep_scores,
            evaluator=evaluator,
            memo_tok=memo_tok,
            max_rounds=self._config.max_iterations,
            hop_map={f.symbol_id: f.expansion_hop for f in intelligence.features},
            avail_tiers_map=avail_tiers_map,
        )
        bundles_evaluated += eval_g

        # Alternative B: Best feasible single Tier-3 seed bundle + greedy fill.
        best_anchor_state: dict[str, ContextTier] | None = None
        best_anchor_val = -1.0
        for sid in sorted(seed_set):
            if sid not in cand_map or not graph.has_symbol(sid):
                continue
            bundles_evaluated += 1
            b_res = build_and_degrade_bundle(
                graph=graph,
                symbol_id=sid,
                target_tier=ContextTier.TIER_3_FULL_CODE,
                state={},
                remaining_budget=b_work,
                seed_set=seed_set,
                dep_scores=dep_scores,
                tokenizer=memo_tok,
            )
            if (
                b_res.bundle is not None
                and b_res.bundle.get(sid) == ContextTier.TIER_3_FULL_CODE
                and b_res.cost <= b_work
            ):
                val = evaluator.evaluate(b_res.bundle)
                if val > best_anchor_val:
                    best_anchor_val = val
                    best_anchor_state = dict(b_res.bundle)

        state_s: dict[str, ContextTier] | None = None
        stop_s = stop_g
        omit_s: list[OmittedDependency] = []
        if best_anchor_state is not None:
            state_s, stop_s, omit_s, eval_s = self._run_greedy(
                graph=graph,
                initial_state=best_anchor_state,
                eligible_sids=eligible_sids,
                b_work=b_work,
                seed_set=seed_set,
                dep_scores=dep_scores,
                evaluator=evaluator,
                memo_tok=memo_tok,
                max_rounds=self._config.max_iterations,
                hop_map={f.symbol_id: f.expansion_hop for f in intelligence.features},
                avail_tiers_map=avail_tiers_map,
            )
            bundles_evaluated += eval_s

        # Final authoritative render verification on BOTH alternatives.
        ver_g = self._verify_and_enforce_budget(
            graph=graph,
            state=state_g,
            token_budget=token_budget,
            seed_set=seed_set,
            evaluator=evaluator,
            memo_tok=memo_tok,
            unresolved_explicit=unresolved_explicit,
            initial_omitted=omit_g,
        )
        obj_g = evaluator.evaluate(ver_g[0])

        chosen_branch = "greedy"
        final_state, final_text, final_toks, final_omitted, final_downgraded = ver_g
        final_stop = stop_g
        final_obj = obj_g

        if state_s is not None:
            ver_s = self._verify_and_enforce_budget(
                graph=graph,
                state=state_s,
                token_budget=token_budget,
                seed_set=seed_set,
                evaluator=evaluator,
                memo_tok=memo_tok,
                unresolved_explicit=unresolved_explicit,
                initial_omitted=omit_s,
            )
            obj_s = evaluator.evaluate(ver_s[0])
            if obj_s > obj_g:
                chosen_branch = "tier3_anchor"
                final_state, final_text, final_toks, final_omitted, final_downgraded = ver_s
                final_stop = stop_s
                final_obj = obj_s

        selected_cands = tuple(
            SelectedCandidate(
                candidate_id=cand_map[sid].candidate_id if sid in cand_map else f"dep_{sid}",
                symbol_id=sid,
                tier=tier,
                token_cost=memo_tok.block_tokens(graph, sid, tier),
            )
            for sid, tier in sorted(final_state.items(), key=lambda kv: (-int(kv[1]), kv[0]))
            if tier > ContextTier.EXCLUDED
        )

        cov_match = evaluator.matchable_coverage(final_state)
        cov_total = evaluator.total_coverage(final_state)
        if unresolved_explicit and cov_total >= 1.0:
            cov_total = min(cov_total, 0.999999)

        selection = ContextSelection(
            token_budget=token_budget,
            estimated_token_cost=final_toks,
            selected_candidates=selected_cands,
            matchable_coverage=cov_match,
            total_coverage=cov_total,
            unresolved_explicit_requirements=unresolved_explicit,
            omitted_dependencies=tuple(final_omitted),
            optimization_metadata=(
                ("chosen_branch", chosen_branch),
                ("objective_value", round(final_obj, 9)),
                ("stopping_reason", final_stop.value),
                ("tokenizer_id", self._tokenizer.tokenizer_id),
                ("working_budget", b_work),
            ),
        )
        return ADCOResult(
            selection=selection,
            rendered_text=final_text,
            exact_rendered_tokens=final_toks,
            working_budget=b_work,
            objective_value=final_obj,
            stopping_reason=final_stop,
            chosen_branch=chosen_branch,
            bundles_evaluated=bundles_evaluated,
            cache_hits=memo_tok.cache_hits,
            cache_misses=memo_tok.cache_misses,
            downgraded_targets=tuple(final_downgraded),
            elapsed_seconds=time.perf_counter() - t0,
        )

    def _run_greedy(
        self,
        *,
        graph: CodeGraph,
        initial_state: Mapping[str, ContextTier],
        eligible_sids: Sequence[str],
        b_work: int,
        seed_set: set[str],
        dep_scores: Mapping[str, float],
        evaluator: ADCOObjectiveEvaluator,
        memo_tok: MemoizedBlockTokenizer,
        max_rounds: int,
        hop_map: Mapping[str, int],
        avail_tiers_map: Mapping[str, set[ContextTier]],
    ) -> tuple[dict[str, ContextTier], StoppingReason, list[OmittedDependency], int]:
        state: dict[str, ContextTier] = dict(initial_state)
        used_work = memo_tok.incremental_bundle_cost(graph, {}, state) if state else 0
        omitted: list[OmittedDependency] = []
        bundles_eval = 0
        rounds = 0

        while True:
            # Stopping check A: Coverage sufficiency + structural closure + has_code_tier3.
            if (
                evaluator.matchable_coverage(state) >= self._config.gamma_cov
                and unresolved_mandatory_count(graph, state) == 0
                and has_code_tier3(graph, state)
            ):
                return state, StoppingReason.COVERAGE_SUFFICIENT, omitted, bundles_eval

            # Stopping check D: Iteration cap.
            if rounds >= max_rounds * max(1, len(eligible_sids)):
                return state, StoppingReason.MAX_ITERATIONS, omitted, bundles_eval

            remaining = b_work - used_work
            if remaining <= 0:
                return state, StoppingReason.BUDGET_EXHAUSTED, omitted, bundles_eval

            best_key: tuple[float, float, int, str, int] | None = None
            best_bundle: dict[str, ContextTier] | None = None
            best_cost = 0
            best_density = -1.0
            any_feasible = False
            round_omitted: list[OmittedDependency] = []

            for sid in eligible_sids:
                if hop_map.get(sid, 0) > self._config.max_depth:
                    continue
                cur_tier = state.get(sid, ContextTier.EXCLUDED)
                allowed_tiers = avail_tiers_map.get(sid)
                for target_tier in (
                    ContextTier.TIER_3_FULL_CODE,
                    ContextTier.TIER_2_SIGNATURE,
                    ContextTier.TIER_1_SUMMARY,
                ):
                    if target_tier <= cur_tier:
                        continue
                    if allowed_tiers is not None and target_tier not in allowed_tiers:
                        continue
                    bundles_eval += 1
                    b_res = build_and_degrade_bundle(
                        graph=graph,
                        symbol_id=sid,
                        target_tier=target_tier,
                        state=state,
                        remaining_budget=remaining,
                        seed_set=seed_set,
                        dep_scores=dep_scores,
                        tokenizer=memo_tok,
                    )
                    if b_res.omitted_dependencies:
                        round_omitted.extend(b_res.omitted_dependencies)
                    if b_res.bundle is None or b_res.cost <= 0 or b_res.cost > remaining:
                        continue
                    any_feasible = True
                    delta_f = evaluator.marginal_gain(state, b_res.bundle)
                    density = delta_f / b_res.cost
                    # Deterministic tie-breaking: (-density, -delta_F, cost, symbol_id, tier)
                    cand_key = (-density, -delta_f, b_res.cost, sid, int(target_tier))
                    if best_key is None or cand_key < best_key:
                        best_key = cand_key
                        best_bundle = b_res.bundle
                        best_cost = b_res.cost
                        best_density = density

            if not any_feasible or best_bundle is None:
                # Deduplicate omitted notices before returning.
                seen_om: set[tuple[str, str]] = {
                    (o.source_symbol_id, o.target_symbol_id) for o in omitted
                }
                for o in round_omitted:
                    k = (o.source_symbol_id, o.target_symbol_id)
                    if k not in seen_om:
                        seen_om.add(k)
                        omitted.append(o)
                return state, StoppingReason.BUDGET_EXHAUSTED, omitted, bundles_eval

            # Stopping check B: Marginal utility floor.
            if best_density < self._config.epsilon_util:
                return state, StoppingReason.MARGINAL_UTILITY_FLOOR, omitted, bundles_eval

            state = apply_bundle(state, best_bundle)
            used_work += best_cost
            rounds += 1

    def _verify_and_enforce_budget(
        self,
        *,
        graph: CodeGraph,
        state: Mapping[str, ContextTier],
        token_budget: int,
        seed_set: set[str],
        evaluator: ADCOObjectiveEvaluator,
        memo_tok: MemoizedBlockTokenizer,
        unresolved_explicit: Sequence[str],
        initial_omitted: Sequence[OmittedDependency],
    ) -> tuple[dict[str, ContextTier], str, int, list[OmittedDependency], list[str]]:
        """Authoritative complete-render check ``Tok(Render(S, E_S)) <= B`` + 6-step fallback.

        Note (ADCO v1.1 §3.3 & §4.1):
        - ``initial_omitted`` are rejected-bundle notices for the out-of-band explanation log
          ``X`` (returned in ``ContextSelection.omitted_dependencies``) and are NOT injected
          into the prompt-facing rendered text.
        - ``in_band_omitted`` contains ONLY mandatory dependencies dropped from *currently
          selected* Tier-3 nodes during Step 5 of the fallback cascade; these are rendered
          in-band and counted inside ``Tok(Render(S, E_S)) <= B``.
        """
        cur = dict(state)
        in_band_omitted: list[OmittedDependency] = []
        degraded_deps: list[str] = []
        downgraded_targets: list[str] = []

        def _combine_omitted() -> list[OmittedDependency]:
            seen: set[tuple[str, str]] = set()
            merged: list[OmittedDependency] = []
            for o in (*in_band_omitted, *initial_omitted):
                key = (o.source_symbol_id, o.target_symbol_id)
                if key not in seen:
                    seen.add(key)
                    merged.append(o)
            return merged

        def _render() -> tuple[str, int]:
            txt = render_complete_context(
                graph,
                cur,
                unresolved_explicit=unresolved_explicit,
                omitted_dependencies=in_band_omitted,
                degraded_dependencies=degraded_deps,
                downgraded_targets=downgraded_targets,
            )
            return txt, memo_tok.count_rendered(txt)

        rendered, exact_toks = _render()
        if exact_toks <= token_budget:
            return cur, rendered, exact_toks, _combine_omitted(), downgraded_targets

        def _victim_density_key(sid: str) -> tuple[float, float, int, str]:
            """Deterministic lowest-density eviction key: (density, utility, -cost, symbol_id)."""
            tier = cur[sid]
            util = evaluator.node_utility(sid, tier)
            cost = max(1, memo_tok.block_tokens(graph, sid, tier))
            return (util / cost, util, -cost, sid)

        # Deterministic 6-step fallback cascade (ADCO v1.1 §4.1 / Phase 0.5.1 Audit C).
        while exact_toks > token_budget and cur:
            # Identify mandatory deps currently required by Tier-3 nodes.
            mand_required: set[str] = set()
            for sid, t in cur.items():
                if t == ContextTier.TIER_3_FULL_CODE:
                    mand_required.update(mandatory_dependencies_for(graph, sid))

            # Step 1: Drop lowest-density optional (non-mandatory, non-seed) node.
            optional_nodes = [
                sid for sid in cur if sid not in mand_required and sid not in seed_set
            ]
            if optional_nodes:
                victim = min(optional_nodes, key=_victim_density_key)
                del cur[victim]
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                rendered, exact_toks = _render()
                continue

            # Step 2: Downgrade lowest-density non-seed mandatory dep Tier 2 -> Tier 1.
            non_seed_mand_t2 = [
                sid
                for sid in cur
                if sid in mand_required
                and sid not in seed_set
                and cur[sid] == ContextTier.TIER_2_SIGNATURE
            ]
            if non_seed_mand_t2:
                victim = min(non_seed_mand_t2, key=_victim_density_key)
                cur[victim] = ContextTier.TIER_1_SUMMARY
                if victim not in degraded_deps:
                    degraded_deps.append(victim)
                rendered, exact_toks = _render()
                continue

            # Step 3: Downgrade lowest-density non-seed Tier 3 -> Tier 2.
            non_seed_t3 = [
                sid
                for sid in cur
                if sid not in seed_set and cur[sid] == ContextTier.TIER_3_FULL_CODE
            ]
            if non_seed_t3:
                victim = min(non_seed_t3, key=_victim_density_key)
                cur[victim] = ContextTier.TIER_2_SIGNATURE
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                rendered, exact_toks = _render()
                continue

            # Step 4: Downgrade lowest-priority seed Tier 3 -> Tier 2 & log explicitly.
            seed_t3 = [
                sid for sid in cur if sid in seed_set and cur[sid] == ContextTier.TIER_3_FULL_CODE
            ]
            if seed_t3:
                victim = min(seed_t3, key=lambda s: (evaluator.node_utility(s, cur[s]), s))
                cur[victim] = ContextTier.TIER_2_SIGNATURE
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                if victim not in downgraded_targets:
                    downgraded_targets.append(victim)
                rendered, exact_toks = _render()
                continue

            # Step 5: Drop lowest-density Tier-1 dep pointer first, else lowest-density node.
            t1_mand_deps = [
                sid
                for sid in cur
                if sid in mand_required and cur[sid] == ContextTier.TIER_1_SUMMARY
            ]
            pool_step5 = t1_mand_deps if t1_mand_deps else list(cur)
            victim = min(pool_step5, key=_victim_density_key)
            if victim in mand_required:
                for t3_sid, t in cur.items():
                    if t == ContextTier.TIER_3_FULL_CODE and victim in mandatory_dependencies_for(
                        graph, t3_sid
                    ):
                        in_band_omitted.append(OmittedDependency(t3_sid, victim, "budget"))
            del cur[victim]
            in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
            rendered, exact_toks = _render()

        # Step 6: Budget too small even for minimal notices/header.
        if exact_toks > token_budget:
            minimal = "[BUDGET_TOO_SMALL]"
            min_toks = memo_tok.count_rendered(minimal)
            if min_toks <= token_budget:
                return {}, minimal, min_toks, _combine_omitted(), downgraded_targets
            return {}, "", 0, _combine_omitted(), downgraded_targets

        return cur, rendered, exact_toks, _combine_omitted(), downgraded_targets
