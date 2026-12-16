"""Two-zone rendering, combined token accounting, and PREFIX_RESET enforcement (Phase 1.7.4).

Implements approved design decisions:
- UDD-1.7-A: Append-only tier upgrades in Zone 2 referencing Zone 1 via supersession metadata.
- UDD-1.7-B: Exact combined section order:
    1. Static banner
    2. Zone 1 (Stable Context Prefix)
    3. Turn-specific notices
    4. Zone 2 (Dynamic Turn Delta) + Preserved Dependencies
- UDD-1.7-C: On Zone-1 prefix overflow, emit ``PREFIX_RESET`` and start a new ``context_epoch``
  instead of partially compacting the existing append-only prefix.
- Authoritative final check ``Tok(Render(combined)) <= B`` with zero double-counting.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from graphlox.assembly.models import (
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    ContextBlock,
    DeltaEvent,
    DeltaEventKind,
    EdgeRecord,
    EvidenceProvenance,
    ZoneKind,
    ZonePayload,
    make_block_id,
)
from graphlox.assembly.provenance import ProvenanceBuildResult, build_edge_records
from graphlox.assembly.renderer import (
    BUDGET_TOO_SMALL_MARKER,
    _block_sort_key,
    _compose_notices,
    _render_banner,
    _render_edge_record_line,
)
from graphlox.assembly.session import TwoZoneReconciliation
from graphlox.intelligence.candidates import CandidateIntelligenceResult
from graphlox.models import CodeGraph, ContextSelection, ContextTier, OmittedDependency
from graphlox.optimization.bundles import mandatory_dependencies_for
from graphlox.optimization.config import ADCOConfig
from graphlox.optimization.objective import ADCOObjectiveEvaluator
from graphlox.optimization.tokenizer import (
    BLOCK_SEPARATOR,
    MemoizedBlockTokenizer,
    induced_edges_for_state,
    render_edge_line,
    render_symbol_block,
)


@dataclass(frozen=True, slots=True)
class TwoZoneBudgetResult:
    """Verified two-zone assembled context and exact combined prompt text."""

    context: AssembledContext
    rendered_text: str
    prefix_reset_occurred: bool
    downgraded_targets: tuple[str, ...]
    degraded_dependencies: tuple[str, ...]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _render_zone1_section(
    graph: CodeGraph,
    stable_blocks: Sequence[ContextBlock],
) -> tuple[str | None, tuple[str, ...]]:
    """Render immutable Zone 1 in exact ``(turn_first_added, symbol_id, tier, block_id)`` order."""
    if not stable_blocks:
        return None, ()
    parts: list[str] = ["# Zone 1: Stable Context Prefix"]
    blk_texts: list[str] = []
    for blk in stable_blocks:
        rendered = render_symbol_block(graph, blk.symbol_id, blk.tier)
        if rendered:
            blk_texts.append(rendered)
            parts.append(rendered)
    if not blk_texts:
        return None, ()
    return BLOCK_SEPARATOR.join(parts), tuple(blk_texts)


def _render_zone2_section(
    *,
    graph: CodeGraph,
    turn_index: int,
    dynamic_state: Mapping[str, ContextTier],
    active_combined_state: Mapping[str, ContextTier],
    provenances: Mapping[str, EvidenceProvenance],
    supersession_map: Mapping[str, tuple[str, ContextTier]],
    include_edges: bool,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Render Zone 2 dynamic delta blocks + induced edges over active Zone 1 U Zone 2."""
    ordered_dyn = sorted(
        (
            (sid, tier, provenances[sid])
            for sid, tier in dynamic_state.items()
            if tier > ContextTier.EXCLUDED and sid in provenances
        ),
        key=lambda item: _block_sort_key(item[2]),
    )
    blk_texts: list[str] = []
    parts: list[str] = []
    if ordered_dyn:
        parts.append(f"# Zone 2: Turn {turn_index} Context Delta")
        for sid, tier, _ in ordered_dyn:
            blk_text = render_symbol_block(graph, sid, tier)
            if not blk_text:
                continue
            sup = supersession_map.get(sid)
            if sup is not None:
                blk_text = (
                    f"[SUPERSEDES: {sup[0]} (tier {int(sup[1])} -> tier {int(tier)})]\n{blk_text}"
                )
            blk_texts.append(blk_text)
            parts.append(blk_text)

    edge_section: str | None = None
    if include_edges and active_combined_state:
        raw_edges = induced_edges_for_state(graph, active_combined_state)
        seen_lines: set[str] = set()
        edge_lines: list[str] = []
        for rel in raw_edges:
            line = render_edge_line(rel)
            if line not in seen_lines:
                seen_lines.add(line)
                edge_lines.append(line)
        if edge_lines:
            edge_section = "# Preserved Dependencies\n" + "\n".join(edge_lines)
            parts.append(edge_section)

    if not parts:
        return None, (), None
    return BLOCK_SEPARATOR.join(parts), tuple(blk_texts), edge_section


def render_two_zone_assembled_context(
    assembled: AssembledContext,
    graph: CodeGraph,
    *,
    include_provenance_headers: bool = True,
    include_edges: bool = True,
) -> str:
    """Deterministically re-render a ``TWO_ZONE_APPEND_ONLY`` :class:`AssembledContext`."""
    if (
        assembled.notices == (BUDGET_TOO_SMALL_MARKER,)
        and not assembled.stable_zone.blocks
        and not assembled.dynamic_zone.blocks
    ):
        return BUDGET_TOO_SMALL_MARKER
    if (
        assembled.total_tokens == 0
        and not assembled.stable_zone.blocks
        and not assembled.dynamic_zone.blocks
        and not assembled.notices
    ):
        return ""

    # UDD-1.7-B canonical order: 1. Banner -> 2. Zone 1 -> 3. Notices -> 4. Zone 2 + Edges.
    sections: list[str] = [
        _render_banner(assembled.repo_id, include_provenance_headers=include_provenance_headers)
    ]

    z1_text, _ = _render_zone1_section(graph, assembled.stable_zone.blocks)
    if z1_text is not None:
        sections.append(z1_text)

    sections.extend(assembled.notices)

    z2_parts: list[str] = []
    if assembled.dynamic_zone.blocks:
        z2_parts.append(f"# Zone 2: Turn {assembled.turn_index} Context Delta")
        for blk in sorted(
            assembled.dynamic_zone.blocks,
            key=lambda b: _block_sort_key(b.provenance),
        ):
            rendered_blk = render_symbol_block(graph, blk.symbol_id, blk.tier)
            if not rendered_blk:
                continue
            if blk.supersedes_block_id is not None and blk.supersedes_tier is not None:
                rendered_blk = (
                    f"[SUPERSEDES: {blk.supersedes_block_id} "
                    f"(tier {int(blk.supersedes_tier)} -> tier {int(blk.tier)})]\n{rendered_blk}"
                )
            z2_parts.append(rendered_blk)

    if include_edges and assembled.edges:
        seen_lines: set[str] = set()
        edge_lines: list[str] = []
        for edge in assembled.edges:
            line = _render_edge_record_line(edge)
            if line not in seen_lines:
                seen_lines.add(line)
                edge_lines.append(line)
        if edge_lines:
            z2_parts.append("# Preserved Dependencies\n" + "\n".join(edge_lines))

    if z2_parts:
        sections.append(BLOCK_SEPARATOR.join(z2_parts))

    return BLOCK_SEPARATOR.join(sections)


def enforce_two_zone_budget(
    *,
    graph: CodeGraph,
    selection: ContextSelection,
    config: AssemblyConfig,
    prov_result: ProvenanceBuildResult,
    eligible_tiers: Mapping[str, ContextTier],
    exclusion_reasons: Mapping[str, str],
    reconciliation: TwoZoneReconciliation,
    memo_tok: MemoizedBlockTokenizer,
    session_id: str | None = None,
    intelligence: CandidateIntelligenceResult | None = None,
    seed_ids: Collection[str] | None = None,
    objective_config: ADCOConfig | None = None,
) -> TwoZoneBudgetResult:
    """Enforce authoritative ``Tok(Render(combined)) <= B`` with ``PREFIX_RESET`` on overflow."""
    seed_set: set[str] = (
        set(seed_ids)
        if seed_ids is not None
        else (set(intelligence.seed_symbol_ids) if intelligence is not None else set())
    )
    evaluator: ADCOObjectiveEvaluator | None = None
    if intelligence is not None:
        evaluator = ADCOObjectiveEvaluator(
            candidates={c.symbol_id: c for c in intelligence.candidates},
            features={f.symbol_id: f for f in intelligence.features},
            requirements=intelligence.requirement_set,
            task_kind=intelligence.task_kind,
            config=objective_config or ADCOConfig(),
        )

    epoch = reconciliation.context_epoch
    turn_index = reconciliation.turn_index
    stable_blocks: tuple[ContextBlock, ...] = reconciliation.stable_blocks
    dynamic_state: dict[str, ContextTier] = dict(reconciliation.dynamic_tiers)
    supersession_map: dict[str, tuple[str, ContextTier]] = dict(reconciliation.supersession_map)
    events: list[DeltaEvent] = list(reconciliation.delta_events)
    session_notices: list[str] = list(reconciliation.session_notices)
    prefix_reset_occurred = reconciliation.prefix_reset_occurred

    def _active_combined() -> dict[str, ContextTier]:
        combined: dict[str, ContextTier] = {}
        for blk in stable_blocks:
            cur = combined.get(blk.symbol_id, ContextTier.EXCLUDED)
            if blk.tier > cur:
                combined[blk.symbol_id] = blk.tier
        for sid, tier in dynamic_state.items():
            cur = combined.get(sid, ContextTier.EXCLUDED)
            if tier > cur:
                combined[sid] = tier
        return combined

    def _compute_initial_omitted(active: Mapping[str, ContextTier]) -> list[OmittedDependency]:
        out: list[OmittedDependency] = []
        for t3_sid, tier in sorted(active.items()):
            if tier != ContextTier.TIER_3_FULL_CODE:
                continue
            for dep_id in mandatory_dependencies_for(graph, t3_sid):
                if dep_id in exclusion_reasons and dep_id not in active:
                    out.append(OmittedDependency(t3_sid, dep_id, exclusion_reasons[dep_id]))
        return out

    in_band_omitted: list[OmittedDependency] = _compute_initial_omitted(_active_combined())
    degraded_deps: list[str] = []
    downgraded_targets: list[str] = []

    def _victim_density_key(sid: str) -> tuple[float, float, int, str]:
        tier = dynamic_state[sid]
        cost = max(1, memo_tok.block_tokens(graph, sid, tier))
        util = evaluator.node_utility(sid, tier) if evaluator is not None else float(int(tier))
        return (util / cost, util, -cost, sid)

    def _seed_priority_key(sid: str) -> tuple[float, str]:
        tier = dynamic_state[sid]
        util = evaluator.node_utility(sid, tier) if evaluator is not None else float(int(tier))
        return (util, sid)

    def _render_combined(
        *, include_advisory: bool = config.include_notices
    ) -> tuple[str, tuple[str, ...], str | None, str | None, int]:
        active = _active_combined()
        base_notices = _compose_notices(
            unresolved_explicit=selection.unresolved_explicit_requirements,
            downgraded_targets=downgraded_targets,
            degraded_dependencies=degraded_deps,
            in_band_omitted=in_band_omitted,
            prov_result=prov_result,
            cur_state=active,
            include_advisory_notices=include_advisory,
        )
        all_notices = tuple(dict.fromkeys([*base_notices, *sorted(set(session_notices))]))

        # UDD-1.7-B: 1. Static banner -> 2. Zone 1 -> 3. Turn notices -> 4. Zone 2 + Edges.
        sections: list[str] = [
            _render_banner(
                graph.repo_id, include_provenance_headers=config.include_provenance_headers
            )
        ]
        z1_text, _ = _render_zone1_section(graph, stable_blocks)
        if z1_text is not None:
            sections.append(z1_text)
        sections.extend(all_notices)

        z2_text, _, _ = _render_zone2_section(
            graph=graph,
            turn_index=turn_index,
            dynamic_state=dynamic_state,
            active_combined_state=active,
            provenances=prov_result.provenances,
            supersession_map=supersession_map,
            include_edges=config.include_edges,
        )
        if z2_text is not None:
            sections.append(z2_text)

        full_text = BLOCK_SEPARATOR.join(sections)
        return full_text, all_notices, z1_text, z2_text, memo_tok.count_rendered(full_text)

    def _trim_dynamic_zone() -> tuple[str, tuple[str, ...], str | None, str | None, int]:
        nonlocal in_band_omitted
        full_text, notices, z1_text, z2_text, exact_toks = _render_combined()
        while exact_toks > config.token_budget and dynamic_state:
            active = _active_combined()
            mand_required: set[str] = set()
            for sid, tier in active.items():
                if tier == ContextTier.TIER_3_FULL_CODE:
                    mand_required.update(mandatory_dependencies_for(graph, sid))

            # Step 1: Drop lowest-density optional Zone-2 node.
            optional_nodes = [
                sid for sid in dynamic_state if sid not in mand_required and sid not in seed_set
            ]
            if optional_nodes:
                victim = min(optional_nodes, key=_victim_density_key)
                del dynamic_state[victim]
                supersession_map.pop(victim, None)
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                full_text, notices, z1_text, z2_text, exact_toks = _render_combined()
                continue

            # Step 2: Downgrade lowest-density non-seed mandatory dep Tier 2 -> Tier 1 in Zone 2.
            non_seed_mand_t2 = [
                sid
                for sid in dynamic_state
                if sid in mand_required
                and sid not in seed_set
                and dynamic_state[sid] == ContextTier.TIER_2_SIGNATURE
            ]
            if non_seed_mand_t2:
                victim = min(non_seed_mand_t2, key=_victim_density_key)
                dynamic_state[victim] = ContextTier.TIER_1_SUMMARY
                supersession_map.pop(victim, None)
                if victim not in degraded_deps:
                    degraded_deps.append(victim)
                full_text, notices, z1_text, z2_text, exact_toks = _render_combined()
                continue

            # Step 3: Downgrade lowest-density non-seed Zone-2 Tier 3 -> Tier 2.
            non_seed_t3 = [
                sid
                for sid in dynamic_state
                if sid not in seed_set and dynamic_state[sid] == ContextTier.TIER_3_FULL_CODE
            ]
            if non_seed_t3:
                victim = min(non_seed_t3, key=_victim_density_key)
                dynamic_state[victim] = ContextTier.TIER_2_SIGNATURE
                if (
                    victim in supersession_map
                    and supersession_map[victim][1] >= ContextTier.TIER_2_SIGNATURE
                ):
                    supersession_map.pop(victim, None)
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                full_text, notices, z1_text, z2_text, exact_toks = _render_combined()
                continue

            # Step 4: Downgrade lowest-priority seed Zone-2 Tier 3 -> Tier 2 & log explicitly.
            seed_t3 = [
                sid
                for sid in dynamic_state
                if sid in seed_set and dynamic_state[sid] == ContextTier.TIER_3_FULL_CODE
            ]
            if seed_t3:
                victim = min(seed_t3, key=_seed_priority_key)
                dynamic_state[victim] = ContextTier.TIER_2_SIGNATURE
                if (
                    victim in supersession_map
                    and supersession_map[victim][1] >= ContextTier.TIER_2_SIGNATURE
                ):
                    supersession_map.pop(victim, None)
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                if victim not in downgraded_targets:
                    downgraded_targets.append(victim)
                full_text, notices, z1_text, z2_text, exact_toks = _render_combined()
                continue

            # Step 5: Drop lowest-density Zone-2 Tier-1 dep pointer first, else lowest-density node.
            t1_deps = [
                sid
                for sid in dynamic_state
                if sid in mand_required and dynamic_state[sid] == ContextTier.TIER_1_SUMMARY
            ]
            pool_step5 = t1_deps if t1_deps else list(dynamic_state)
            victim = min(pool_step5, key=_victim_density_key)
            if victim in mand_required:
                for t3_sid, t in active.items():
                    if t == ContextTier.TIER_3_FULL_CODE and victim in mandatory_dependencies_for(
                        graph, t3_sid
                    ):
                        in_band_omitted.append(OmittedDependency(t3_sid, victim, "budget"))
            del dynamic_state[victim]
            supersession_map.pop(victim, None)
            in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
            full_text, notices, z1_text, z2_text, exact_toks = _render_combined()

        return full_text, notices, z1_text, z2_text, exact_toks

    # Phase A: Preserve Zone 1 byte-identical by trimming Zone 2 first if needed.
    rendered_text, notices, z1_text, z2_text, exact_toks = _trim_dynamic_zone()

    # Phase B (UDD-1.7-C): If Zone 1 + banner + notices STILL exceed B, execute explicit
    # PREFIX_RESET (new context_epoch, clear Zone 1, rebuild cleanly from current selection).
    if exact_toks > config.token_budget and stable_blocks:
        epoch += 1
        prefix_reset_occurred = True
        stable_blocks = ()
        dynamic_state = dict(eligible_tiers)
        supersession_map = {}
        degraded_deps.clear()
        downgraded_targets.clear()
        in_band_omitted = _compute_initial_omitted(dynamic_state)
        reset_event = DeltaEvent(
            event_kind=DeltaEventKind.PREFIX_RESET,
            turn_index=turn_index,
            context_epoch=epoch,
            reason="prefix_overflow",
        )
        events.append(reset_event)
        session_notices.append(f"[PREFIX_RESET: epoch={epoch} (prefix_overflow)]")
        rendered_text, notices, z1_text, z2_text, exact_toks = _trim_dynamic_zone()

    # Phase C (Step 6): Extreme tight budget where even empty evidence + notices exceed B.
    if exact_toks > config.token_budget:
        rendered_text, notices, z1_text, z2_text, exact_toks = _render_combined(
            include_advisory=False
        )
        if exact_toks > config.token_budget:
            marker_toks = memo_tok.count_rendered(BUDGET_TOO_SMALL_MARKER)
            if marker_toks <= config.token_budget:
                rendered_text = BUDGET_TOO_SMALL_MARKER
                notices = (BUDGET_TOO_SMALL_MARKER,)
                exact_toks = marker_toks
            else:
                rendered_text = ""
                notices = ()
                exact_toks = 0
            z1_text = None
            z2_text = None
            stable_blocks = ()
            dynamic_state = {}
            supersession_map = {}

    # Build immutable Zone-2 ContextBlocks aligned with post-budget tiers and epoch.
    ordered_dyn = sorted(
        (
            (sid, tier, prov_result.provenances[sid])
            for sid, tier in dynamic_state.items()
            if tier > ContextTier.EXCLUDED and sid in prov_result.provenances
        ),
        key=lambda item: _block_sort_key(item[2]),
    )
    dynamic_blocks: list[ContextBlock] = []
    for sid, tier, base_prov in ordered_dyn:
        blk_text = render_symbol_block(graph, sid, tier)
        if not blk_text:
            continue
        adjusted_prov = (
            replace(base_prov, selected_tier=tier) if base_prov.selected_tier != tier else base_prov
        )
        c_hash = _sha256_text(blk_text)
        sup = supersession_map.get(sid)
        sup_id = sup[0] if (sup is not None and sup[1] < tier) else None
        sup_tier = sup[1] if (sup is not None and sup[1] < tier) else None
        dynamic_blocks.append(
            ContextBlock(
                block_id=make_block_id(sid, tier, c_hash, context_epoch=epoch),
                symbol_id=sid,
                tier=tier,
                zone=ZoneKind.DYNAMIC_DELTA,
                provenance=adjusted_prov,
                content_hash=c_hash,
                token_cost=memo_tok.block_tokens(graph, sid, tier),
                turn_first_added=turn_index,
                context_epoch=epoch,
                supersedes_block_id=sup_id,
                supersedes_tier=sup_tier,
            )
        )

    active_final = _active_combined()
    edge_records: tuple[EdgeRecord, ...] = (
        build_edge_records(graph, active_final) if (config.include_edges and active_final) else ()
    )

    stable_zone_tokens = memo_tok.count_rendered(z1_text) if z1_text is not None else 0
    dynamic_zone_tokens = memo_tok.count_rendered(z2_text) if z2_text is not None else 0
    notice_tokens = memo_tok.count_rendered(BLOCK_SEPARATOR.join(notices)) if notices else 0

    stable_zone = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX,
        blocks=stable_blocks,
        ordering_key="(turn_first_added, symbol_id)",
        token_count=stable_zone_tokens,
    )
    dynamic_zone = ZonePayload(
        zone=ZoneKind.DYNAMIC_DELTA,
        blocks=tuple(dynamic_blocks),
        ordering_key="(relative_path, start_line, symbol_id)",
        token_count=dynamic_zone_tokens,
    )

    sorted_unresolved = tuple(sorted(set(selection.unresolved_explicit_requirements)))
    sorted_out_band = tuple(
        sorted(
            selection.omitted_dependencies,
            key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
        )
    )
    sorted_in_band = tuple(
        sorted(
            in_band_omitted,
            key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
        )
    )

    assembled = AssembledContext(
        assembly_mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        repo_id=prov_result.repo_id,
        session_id=session_id,
        context_epoch=epoch,
        turn_index=turn_index,
        stable_zone=stable_zone,
        dynamic_zone=dynamic_zone,
        edges=edge_records,
        notices=notices,
        unresolved_explicit_requirements=sorted_unresolved,
        in_band_omitted_dependencies=sorted_in_band,
        out_of_band_omitted_dependencies=sorted_out_band,
        delta_events=tuple(events),
        token_budget=config.token_budget,
        total_tokens=exact_toks,
        stable_zone_tokens=stable_zone_tokens,
        dynamic_zone_tokens=dynamic_zone_tokens,
        notice_tokens=notice_tokens,
        tokenizer_id=memo_tok.tokenizer.tokenizer_id,
        matchable_coverage=selection.matchable_coverage,
        total_coverage=selection.total_coverage,
    )
    return TwoZoneBudgetResult(
        context=assembled,
        rendered_text=rendered_text,
        prefix_reset_occurred=prefix_reset_occurred,
        downgraded_targets=tuple(sorted(set(downgraded_targets))),
        degraded_dependencies=tuple(sorted(set(degraded_deps))),
    )
