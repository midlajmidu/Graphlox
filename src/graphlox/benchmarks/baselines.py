"""Offline deterministic baseline arms and ADCO v1.1 ablations (Phase 1.13).

All comparison baselines are clean-room deterministic implementations operating over the
exact same canonical :class:`CodeGraph`, task text, and :class:`TokenizerInterface`.
Zero Graphify source code is copied or imported. External upstream Graphify remains
strictly isolated outside ``src/graphlox/``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from graphlox.assembly import (
    AssemblyConfig,
    AssemblyMode,
    ContextAssembler,
    create_session_state,
)
from graphlox.intelligence import CandidateIntelligenceResult, TaskKind, generate_candidates
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier, ResolutionStatus
from graphlox.optimization import (
    ADCOConfig,
    ADCOObjectiveEvaluator,
    ADCOOptimizer,
    MemoizedBlockTokenizer,
    render_complete_context,
    solve_adco_milp_oracle,
)

DEFAULT_OFFLINE_ARMS: tuple[str, ...] = (
    "naive_file_scan",
    "bm25_flat",
    "aider_repomap_style",
    "pacms_flat_submodular",
    "graphify_bfs_style",
    "adco_v1_1_fresh",
    "adco_v1_1_two_zone",
    "adco_ablation_no_ppr",
    "adco_ablation_no_bundling",
)


@dataclass(frozen=True, slots=True)
class ArmExecutionOutput:
    """Uniform output of running one comparison arm on one (graph, task, budget)."""

    selected_tiers: dict[str, ContextTier]
    rendered_text: str
    exact_tokens: int
    explicit_requirements_resolved: bool
    objective_value: float | None = None


def _render_state_and_count(
    graph: CodeGraph,
    state: dict[str, ContextTier],
    tokenizer: TokenizerInterface,
    unresolved_explicit: tuple[str, ...] = (),
) -> tuple[str, int]:
    rendered = render_complete_context(graph, state, unresolved_explicit=unresolved_explicit)
    return rendered, tokenizer.count_rendered_context(rendered)


def run_arm(
    arm_name: str,
    graph: CodeGraph,
    task_text: str,
    *,
    task_kind: TaskKind,
    token_budget: int,
    tokenizer: TokenizerInterface,
    explicit_constraints: tuple[str, ...] = (),
    intelligence: CandidateIntelligenceResult | None = None,
) -> ArmExecutionOutput:
    """Execute a named offline comparison arm under identical repository and budget controls."""
    intel = intelligence or generate_candidates(
        graph,
        task_text,
        task_kind=task_kind,
        explicit_constraints=explicit_constraints,
    )
    unresolved = tuple(r.text for r in intel.requirement_set.unresolved_explicit_requirements)
    memo_tok = MemoizedBlockTokenizer(tokenizer)

    if arm_name == "adco_v1_1_fresh":
        adco = ADCOOptimizer(tokenizer=tokenizer).optimize(graph, intel, token_budget=token_budget)
        asm = ContextAssembler(tokenizer=tokenizer).assemble_turn(
            graph,
            adco.selection,
            AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=token_budget),
            intelligence=intel,
        )
        tiers = {b.symbol_id: b.tier for b in asm.context.dynamic_zone.blocks}
        return ArmExecutionOutput(
            selected_tiers=tiers,
            rendered_text=asm.rendered_text,
            exact_tokens=asm.context.total_tokens,
            explicit_requirements_resolved=asm.context.all_explicit_requirements_resolved,
            objective_value=adco.objective_value,
        )

    if arm_name == "adco_v1_1_two_zone":
        adco = ADCOOptimizer(tokenizer=tokenizer).optimize(graph, intel, token_budget=token_budget)
        sess = create_session_state(f"bench_{graph.repo_id}", graph.repo_id)
        asm = ContextAssembler(tokenizer=tokenizer).assemble_turn(
            graph,
            adco.selection,
            AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=token_budget),
            intelligence=intel,
            session_state=sess,
        )
        tiers = {
            **{b.symbol_id: b.tier for b in asm.context.stable_zone.blocks},
            **{b.symbol_id: b.tier for b in asm.context.dynamic_zone.blocks},
        }
        return ArmExecutionOutput(
            selected_tiers=tiers,
            rendered_text=asm.rendered_text,
            exact_tokens=asm.context.total_tokens,
            explicit_requirements_resolved=asm.context.all_explicit_requirements_resolved,
            objective_value=adco.objective_value,
        )

    if arm_name == "adco_ablation_no_ppr":
        cfg = ADCOConfig(w_rel=1.0, w_dep=0.0, w_cov=1.0)
        adco = ADCOOptimizer(config=cfg, tokenizer=tokenizer).optimize(
            graph, intel, token_budget=token_budget
        )
        tiers = {sc.symbol_id: sc.tier for sc in adco.selection.selected_candidates}
        return ArmExecutionOutput(
            selected_tiers=tiers,
            rendered_text=adco.rendered_text,
            exact_tokens=adco.exact_rendered_tokens,
            explicit_requirements_resolved=adco.selection.all_explicit_requirements_resolved,
            objective_value=adco.objective_value,
        )

    if arm_name in ("pacms_flat_submodular", "adco_ablation_no_bundling"):
        # Monotone submodular coverage + node utility greedy WITHOUT mandatory 1-hop bundling.
        cfg = ADCOConfig()
        ev = ADCOObjectiveEvaluator(
            candidates={c.symbol_id: c for c in intel.candidates},
            features={f.symbol_id: f for f in intel.features},
            requirements=intel.requirement_set,
            task_kind=intel.task_kind,
            config=cfg,
        )
        _, hdr_toks = _render_state_and_count(graph, {}, tokenizer, unresolved)
        work_budget = max(0, token_budget - hdr_toks)
        used = 0
        state: dict[str, ContextTier] = {}
        while True:
            best_choice: tuple[float, int, str, ContextTier] | None = None
            for cand in intel.candidates:
                cur_t = state.get(cand.symbol_id, ContextTier.EXCLUDED)
                for t in cand.available_tiers:
                    if t <= cur_t:
                        continue
                    cost = memo_tok.incremental_bundle_cost(graph, state, {cand.symbol_id: t})
                    if cost <= 0 or used + cost > work_budget:
                        continue
                    gain = ev.marginal_gain(state, {cand.symbol_id: t})
                    density = gain / cost
                    if best_choice is None or density > best_choice[0]:
                        best_choice = (density, cost, cand.symbol_id, t)
            if best_choice is None or best_choice[0] <= 1e-6:
                break
            state[best_choice[2]] = best_choice[3]
            used += best_choice[1]
        rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        while exact_toks > token_budget and state:
            victim = min(state, key=lambda s: (ev.node_utility(s, state[s]), s))
            del state[victim]
            rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=state,
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
            objective_value=ev.evaluate(state),
        )

    if arm_name == "aider_repomap_style":
        # Fixed-seed PPR ranking + binary-search signature-only (Tier 2) packing under token_budget.
        ranked_sids = [
            c.symbol_id
            for c in sorted(
                intel.candidates,
                key=lambda c: (-c.dependency_score, -c.relevance_score, c.symbol_id),
            )
        ]
        lo, hi = 0, len(ranked_sids)
        best_state: dict[str, ContextTier] = {}
        while lo <= hi:
            mid = (lo + hi) // 2
            trial = {sid: ContextTier.TIER_2_SIGNATURE for sid in ranked_sids[:mid]}
            _, toks = _render_state_and_count(graph, trial, tokenizer, unresolved)
            if toks <= token_budget:
                best_state = trial
                lo = mid + 1
            else:
                hi = mid - 1
        rendered, exact_toks = _render_state_and_count(graph, best_state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=best_state,
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
        )

    if arm_name == "bm25_flat":
        # Conventional BM25 lexical ranking packing Tier 3 full-code greedily until budget.
        ranked = sorted(intel.candidates, key=lambda c: (-c.relevance_score, c.symbol_id))
        _, hdr_toks = _render_state_and_count(graph, {}, tokenizer, unresolved)
        used = hdr_toks
        state = {}
        for cand in ranked:
            tier = (
                ContextTier.TIER_3_FULL_CODE
                if ContextTier.TIER_3_FULL_CODE in cand.available_tiers
                else ContextTier.TIER_1_SUMMARY
            )
            cost = memo_tok.incremental_bundle_cost(graph, state, {cand.symbol_id: tier})
            if used + cost <= token_budget:
                state[cand.symbol_id] = tier
                used += cost
        rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        while exact_toks > token_budget and state:
            state.popitem()
            rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=state,
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
        )

    if arm_name == "naive_file_scan":
        # Native-agent-style sequential scan of repository symbols until token budget.
        _, hdr_toks = _render_state_and_count(graph, {}, tokenizer, unresolved)
        used = hdr_toks
        state = {}
        for sym in graph.symbols():
            cost = memo_tok.incremental_bundle_cost(
                graph, state, {sym.symbol_id: ContextTier.TIER_3_FULL_CODE}
            )
            if used + cost <= token_budget:
                state[sym.symbol_id] = ContextTier.TIER_3_FULL_CODE
                used += cost
            elif used >= token_budget - 16:
                break
        rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        while exact_toks > token_budget and state:
            state.popitem()
            rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=state,
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
        )

    if arm_name == "graphify_bfs_style":
        # Clean-room simulation of fixed-depth=2 BFS + post-hoc char_budget (~4 chars/token)
        # without copying any Graphify code.
        seeds = list(intel.seed_symbol_ids[:3])
        visited: list[str] = []
        seen: set[str] = set()
        queue: deque[tuple[str, int]] = deque((s, 0) for s in seeds)
        while queue:
            sid, depth = queue.popleft()
            if sid in seen or not graph.has_symbol(sid):
                continue
            seen.add(sid)
            visited.append(sid)
            if depth >= 2:
                continue
            for rel in graph.outgoing_relationships(sid):
                if (
                    rel.resolution_status != ResolutionStatus.UNRESOLVED
                    and rel.target_symbol_id not in seen
                ):
                    queue.append((rel.target_symbol_id, depth + 1))

        char_budget = token_budget * 4
        state = {}
        for sid in visited:
            trial = dict(state)
            trial[sid] = ContextTier.TIER_1_SUMMARY
            rendered_try, _ = _render_state_and_count(graph, trial, tokenizer, unresolved)
            if len(rendered_try) <= char_budget:
                state = trial
            else:
                break
        rendered, exact_toks = _render_state_and_count(graph, state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=state,
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
        )

    if arm_name == "milp_oracle":
        oracle = solve_adco_milp_oracle(
            graph, intel, token_budget=token_budget, tokenizer=tokenizer
        )
        rendered, exact_toks = _render_state_and_count(graph, oracle.state, tokenizer, unresolved)
        return ArmExecutionOutput(
            selected_tiers=dict(oracle.state),
            rendered_text=rendered,
            exact_tokens=exact_toks,
            explicit_requirements_resolved=len(unresolved) == 0,
            objective_value=oracle.objective_value,
        )

    raise ValueError(f"Unknown benchmark arm: {arm_name!r}")
