"""Canonical single-turn ``FRESH_RENDER`` assembler and renderer (Stage 1.7.2).

Reuses Phase 1.6 rendering primitives (:func:`render_symbol_block`,
:func:`render_edge_line`, :func:`induced_edges_for_state`, :data:`BLOCK_SEPARATOR`)
and :class:`MemoizedBlockTokenizer` so block token accounting never drifts between
ADCO optimization and context delivery.

Stage 1.7.2 scope: implements ``AssemblyMode.FRESH_RENDER`` only.
``AssemblyMode.TWO_ZONE_APPEND_ONLY`` belongs to Stage 1.7.3+ and raises
:class:`NotImplementedError` if requested here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from graphlox.assembly.models import (
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    ContextBlock,
    EdgeRecord,
    EvidenceProvenance,
    FreshnessStatus,
    SessionAssemblyState,
    ZoneKind,
    ZonePayload,
    make_block_id,
)
from graphlox.assembly.provenance import (
    ProvenanceBuildResult,
    ProvenanceIssue,
    build_edge_records,
    build_selection_provenance,
)
from graphlox.intelligence.candidates import CandidateIntelligenceResult
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    Relationship,
    Repository,
)

if TYPE_CHECKING:
    from graphlox.interfaces.assembly import SourceHashProvider
from graphlox.optimization.bundles import mandatory_dependencies_for
from graphlox.optimization.config import ADCOConfig
from graphlox.optimization.objective import ADCOObjectiveEvaluator
from graphlox.optimization.tokenizer import (
    BLOCK_SEPARATOR,
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    induced_edges_for_state,
    render_edge_line,
    render_symbol_block,
)

BUDGET_TOO_SMALL_MARKER = "[BUDGET_TOO_SMALL]"


@dataclass(frozen=True, slots=True)
class FreshRenderResult:
    """Rich output of Stage 1.7.2 single-turn ``FRESH_RENDER`` context assembly."""

    context: AssembledContext
    rendered_text: str
    provenance_issues: tuple[ProvenanceIssue, ...] = ()
    excluded_symbol_ids: tuple[str, ...] = ()
    downgraded_targets: tuple[str, ...] = ()
    degraded_dependencies: tuple[str, ...] = ()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _render_banner(repo_id: str, *, include_provenance_headers: bool) -> str:
    if include_provenance_headers:
        return f"# GraphLox Selected Context | repo={repo_id}"
    return "# GraphLox Selected Context"


def _render_edge_record_line(edge: EdgeRecord) -> str:
    """Format an :class:`EdgeRecord` using the canonical Phase 1.6 :func:`render_edge_line`."""
    rel = Relationship(
        source_symbol_id=edge.source_symbol_id,
        target_symbol_id=edge.target_symbol_id,
        relation_type=edge.relation_type,
        provenance=edge.provenance,
        confidence_level=edge.confidence_level,
        source_location=edge.source_location,
        resolution_status=edge.resolution_status,
    )
    return render_edge_line(rel)


def _block_sort_key(prov: EvidenceProvenance) -> tuple[str, int, str]:
    return (prov.relative_path, prov.start_line or 0, prov.symbol_id)


def _compose_notices(
    *,
    unresolved_explicit: Sequence[str],
    downgraded_targets: Sequence[str],
    degraded_dependencies: Sequence[str],
    in_band_omitted: Sequence[OmittedDependency],
    prov_result: ProvenanceBuildResult,
    cur_state: Mapping[str, ContextTier],
    include_advisory_notices: bool,
) -> tuple[str, ...]:
    """Assemble deterministic sorted notices following UDD-1.7-B."""
    notices: list[str] = []
    for req_text in sorted(set(unresolved_explicit)):
        notices.append(f"[UNRESOLVED_EXPLICIT_REQUIREMENT: {req_text} (not found in graph)]")
    for target_id in sorted(set(downgraded_targets)):
        notices.append(f"[PRIMARY_TARGET_DOWNGRADED: {target_id}]")
    for dep_id in sorted(set(degraded_dependencies)):
        notices.append(f"[DEPENDENCY_DEGRADED: {dep_id}]")
    seen_omit: set[tuple[str, str, str]] = set()
    for omit in sorted(
        in_band_omitted,
        key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
    ):
        key = (omit.source_symbol_id, omit.target_symbol_id, omit.reason)
        if key not in seen_omit:
            seen_omit.add(key)
            notices.append(
                f"[DEPENDENCY_OMITTED: {omit.source_symbol_id} -> "
                f"{omit.target_symbol_id} ({omit.reason})]"
            )

    # Exclusion notices for stale, missing-source, or failed-verification evidence are
    # safety-critical and emitted whenever non-empty (never silently dropped).
    for sid in prov_result.stale_symbol_ids:
        rel_path = prov_result.provenances[sid].relative_path
        notices.append(f"[STALE_EVIDENCE_EXCLUDED: {rel_path} ({sid})]")
    for sid in prov_result.missing_source_symbol_ids:
        rel_path = prov_result.provenances[sid].relative_path
        notices.append(f"[MISSING_SOURCE_EXCLUDED: {rel_path} ({sid})]")
    for sid in prov_result.verification_failed_symbol_ids:
        rel_path = prov_result.provenances[sid].relative_path
        notices.append(f"[VERIFICATION_FAILED_EXCLUDED: {rel_path} ({sid})]")

    if include_advisory_notices:
        skipped_seen: set[tuple[str, str]] = set()
        for issue in sorted(prov_result.issues, key=lambda i: (i.symbol_id, i.issue_kind)):
            if issue.symbol_id in prov_result.skipped_symbol_ids and (
                (issue.symbol_id, issue.issue_kind) not in skipped_seen
            ):
                skipped_seen.add((issue.symbol_id, issue.issue_kind))
                notices.append(
                    f"[INVALID_EVIDENCE_SKIPPED: {issue.symbol_id} ({issue.issue_kind})]"
                )
            elif issue.issue_kind == "invalid_source_span":
                if issue.symbol_id in cur_state and (
                    (issue.symbol_id, issue.issue_kind) not in skipped_seen
                ):
                    skipped_seen.add((issue.symbol_id, issue.issue_kind))
                    notices.append(f"[PROVENANCE_WARNING: {issue.symbol_id} ({issue.issue_kind})]")

    return tuple(notices)


def _render_parts(
    *,
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
    provenances: Mapping[str, EvidenceProvenance],
    notices: Sequence[str],
    include_provenance_headers: bool,
    include_edges: bool,
) -> tuple[str, tuple[str, ...], str | None]:
    """Render banner, notices, symbol blocks, and deduplicated induced edges."""
    banner = _render_banner(graph.repo_id, include_provenance_headers=include_provenance_headers)
    sections: list[str] = [banner]
    # UDD-1.7-B order: Banner -> (Zone 1 empty in FRESH_RENDER) -> Turn notices -> Dynamic Zone 2
    sections.extend(notices)

    ordered_items = sorted(
        (
            (sid, tier, provenances[sid])
            for sid, tier in state.items()
            if tier > ContextTier.EXCLUDED and sid in provenances
        ),
        key=lambda item: _block_sort_key(item[2]),
    )
    rendered_blocks: list[str] = []
    for sid, tier, _ in ordered_items:
        blk_text = render_symbol_block(graph, sid, tier)
        if blk_text:
            rendered_blocks.append(blk_text)
            sections.append(blk_text)

    edge_section: str | None = None
    if include_edges:
        raw_edges = induced_edges_for_state(graph, state)
        edge_lines: list[str] = []
        seen_lines: set[str] = set()
        for rel in raw_edges:
            line = render_edge_line(rel)
            if line not in seen_lines:
                seen_lines.add(line)
                edge_lines.append(line)
        if edge_lines:
            edge_section = "# Preserved Dependencies\n" + "\n".join(edge_lines)
            sections.append(edge_section)

    return BLOCK_SEPARATOR.join(sections), tuple(rendered_blocks), edge_section


def render_assembled_context(
    assembled: AssembledContext,
    graph: CodeGraph,
    *,
    include_provenance_headers: bool = True,
    include_edges: bool = True,
) -> str:
    """Deterministically render an existing :class:`AssembledContext` to text.

    Supports both freshly built and JSON-deserialized ``FRESH_RENDER`` contexts.
    """
    if assembled.assembly_mode != AssemblyMode.FRESH_RENDER:
        raise NotImplementedError(
            "render_assembled_context supports AssemblyMode.FRESH_RENDER only in Stage 1.7.2; "
            "two-zone rendering belongs to Stage 1.7.3+."
        )
    if (
        assembled.notices == (BUDGET_TOO_SMALL_MARKER,)
        and not assembled.stable_zone.blocks
        and not assembled.dynamic_zone.blocks
    ):
        return BUDGET_TOO_SMALL_MARKER
    if assembled.total_tokens == 0 and not assembled.dynamic_zone.blocks and not assembled.notices:
        return ""

    sections: list[str] = [
        _render_banner(assembled.repo_id, include_provenance_headers=include_provenance_headers)
    ]
    sections.extend(assembled.notices)

    for blk in sorted(
        assembled.dynamic_zone.blocks,
        key=lambda b: _block_sort_key(b.provenance),
    ):
        rendered_blk = render_symbol_block(graph, blk.symbol_id, blk.tier)
        if rendered_blk:
            sections.append(rendered_blk)

    if include_edges and assembled.edges:
        seen_lines: set[str] = set()
        edge_lines: list[str] = []
        for edge in assembled.edges:
            line = _render_edge_record_line(edge)
            if line not in seen_lines:
                seen_lines.add(line)
                edge_lines.append(line)
        if edge_lines:
            sections.append("# Preserved Dependencies\n" + "\n".join(edge_lines))

    return BLOCK_SEPARATOR.join(sections)


def assemble_fresh_context(
    graph: CodeGraph,
    selection: ContextSelection,
    config: AssemblyConfig,
    *,
    intelligence: CandidateIntelligenceResult | None = None,
    repository: Repository | None = None,
    hash_provider: SourceHashProvider | None = None,
    tokenizer: TokenizerInterface | None = None,
    seed_ids: Collection[str] | None = None,
    objective_config: ADCOConfig | None = None,
    strict_provenance: bool = False,
    turn_index: int = 1,
) -> FreshRenderResult:
    """Assemble and render a deterministic, budget-verified ``FRESH_RENDER`` context."""
    if config.mode != AssemblyMode.FRESH_RENDER:
        raise NotImplementedError(
            f"AssemblyMode.{config.mode.name} is not implemented in Stage 1.7.2; "
            "two-zone UDD-1 state management belongs to Stage 1.7.3+."
        )

    tok = tokenizer or TiktokenTokenizer()
    memo_tok = MemoizedBlockTokenizer(tok)

    prov_result = build_selection_provenance(
        graph=graph,
        selection=selection,
        intelligence=intelligence,
        repository=repository,
        hash_provider=hash_provider,
        strict=strict_provenance,
    )

    # Safe freshness eligibility policy (Stage 1.7.2 Safety Audit):
    # Only VERIFIED_FRESH and SNAPSHOT_ONLY are eligible for rendering.
    # STALE, MISSING_SOURCE, and VERIFICATION_FAILED are excluded explicitly.
    eligible_freshness = {FreshnessStatus.VERIFIED_FRESH, FreshnessStatus.SNAPSHOT_ONLY}
    exclusion_reasons: dict[str, str] = {}
    for sid in prov_result.skipped_symbol_ids:
        exclusion_reasons[sid] = "invalid_evidence"
    for sid in prov_result.stale_symbol_ids:
        exclusion_reasons[sid] = "stale_source"
    for sid in prov_result.missing_source_symbol_ids:
        exclusion_reasons[sid] = "missing_live_source"
    for sid in prov_result.verification_failed_symbol_ids:
        exclusion_reasons[sid] = "verification_failed"

    cur_state: dict[str, ContextTier] = {
        sid: prov.selected_tier
        for sid, prov in prov_result.provenances.items()
        if prov.freshness_status in eligible_freshness
    }
    seed_set: set[str] = (
        set(seed_ids)
        if seed_ids is not None
        else (set(intelligence.seed_symbol_ids) if intelligence is not None else set())
    )

    evaluator: ADCOObjectiveEvaluator | None = None
    if intelligence is not None:
        cand_map = {c.symbol_id: c for c in intelligence.candidates}
        feat_map = {f.symbol_id: f for f in intelligence.features}
        evaluator = ADCOObjectiveEvaluator(
            candidates=cand_map,
            features=feat_map,
            requirements=intelligence.requirement_set,
            task_kind=intelligence.task_kind,
            config=objective_config or ADCOConfig(),
        )

    def _victim_density_key(sid: str) -> tuple[float, float, int, str]:
        tier = cur_state[sid]
        cost = max(1, memo_tok.block_tokens(graph, sid, tier))
        util = evaluator.node_utility(sid, tier) if evaluator is not None else float(int(tier))
        return (util / cost, util, -cost, sid)

    def _seed_priority_key(sid: str) -> tuple[float, str]:
        tier = cur_state[sid]
        util = evaluator.node_utility(sid, tier) if evaluator is not None else float(int(tier))
        return (util, sid)

    in_band_omitted: list[OmittedDependency] = []
    # Report mandatory dependencies made unavailable by freshness/invalid exclusion.
    for t3_sid, tier in sorted(cur_state.items()):
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        for dep_id in mandatory_dependencies_for(graph, t3_sid):
            if dep_id in exclusion_reasons and dep_id not in cur_state:
                in_band_omitted.append(OmittedDependency(t3_sid, dep_id, exclusion_reasons[dep_id]))
    degraded_deps: list[str] = []
    downgraded_targets: list[str] = []

    def _render_snapshot(
        *, include_advisory_notices: bool = config.include_notices
    ) -> tuple[str, tuple[str, ...], tuple[str, ...], str | None, int]:
        notices = _compose_notices(
            unresolved_explicit=selection.unresolved_explicit_requirements,
            downgraded_targets=downgraded_targets,
            degraded_dependencies=degraded_deps,
            in_band_omitted=in_band_omitted,
            prov_result=prov_result,
            cur_state=cur_state,
            include_advisory_notices=include_advisory_notices,
        )
        full_text, blk_texts, edge_sec = _render_parts(
            graph=graph,
            state=cur_state,
            provenances=prov_result.provenances,
            notices=notices,
            include_provenance_headers=config.include_provenance_headers,
            include_edges=config.include_edges,
        )
        return full_text, notices, blk_texts, edge_sec, memo_tok.count_rendered(full_text)

    rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()

    # Authoritative Tok(Render) <= config.token_budget enforcement (ADCO v1.1 §4.1 6-step cascade).
    while exact_toks > config.token_budget and cur_state:
        mand_required: set[str] = set()
        for sid, tier in cur_state.items():
            if tier == ContextTier.TIER_3_FULL_CODE:
                mand_required.update(mandatory_dependencies_for(graph, sid))

        # Step 1: Drop lowest-density optional (non-mandatory, non-seed) node.
        optional_nodes = [
            sid for sid in cur_state if sid not in mand_required and sid not in seed_set
        ]
        if optional_nodes:
            victim = min(optional_nodes, key=_victim_density_key)
            del cur_state[victim]
            in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
            rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()
            continue

        # Step 2: Downgrade lowest-density non-seed mandatory dep Tier 2 -> Tier 1.
        non_seed_mand_t2 = [
            sid
            for sid in cur_state
            if sid in mand_required
            and sid not in seed_set
            and cur_state[sid] == ContextTier.TIER_2_SIGNATURE
        ]
        if non_seed_mand_t2:
            victim = min(non_seed_mand_t2, key=_victim_density_key)
            cur_state[victim] = ContextTier.TIER_1_SUMMARY
            if victim not in degraded_deps:
                degraded_deps.append(victim)
            rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()
            continue

        # Step 3: Downgrade lowest-density non-seed Tier 3 -> Tier 2.
        non_seed_t3 = [
            sid
            for sid in cur_state
            if sid not in seed_set and cur_state[sid] == ContextTier.TIER_3_FULL_CODE
        ]
        if non_seed_t3:
            victim = min(non_seed_t3, key=_victim_density_key)
            cur_state[victim] = ContextTier.TIER_2_SIGNATURE
            in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
            rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()
            continue

        # Step 4: Downgrade lowest-priority seed Tier 3 -> Tier 2 & log explicitly.
        seed_t3 = [
            sid
            for sid in cur_state
            if sid in seed_set and cur_state[sid] == ContextTier.TIER_3_FULL_CODE
        ]
        if seed_t3:
            victim = min(seed_t3, key=_seed_priority_key)
            cur_state[victim] = ContextTier.TIER_2_SIGNATURE
            in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
            if victim not in downgraded_targets:
                downgraded_targets.append(victim)
            rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()
            continue

        # Step 5: Drop lowest-density Tier-1 dep pointer first, else lowest-density node.
        t1_mand_deps = [
            sid
            for sid in cur_state
            if sid in mand_required and cur_state[sid] == ContextTier.TIER_1_SUMMARY
        ]
        pool_step5 = t1_mand_deps if t1_mand_deps else list(cur_state)
        victim = min(pool_step5, key=_victim_density_key)
        if victim in mand_required:
            for t3_sid, t in cur_state.items():
                if t == ContextTier.TIER_3_FULL_CODE and victim in mandatory_dependencies_for(
                    graph, t3_sid
                ):
                    in_band_omitted.append(OmittedDependency(t3_sid, victim, "budget"))
        del cur_state[victim]
        in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
        rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot()

    # Step 6: Extreme budget fallback when even empty state + notices exceed token_budget.
    if exact_toks > config.token_budget:
        rendered_text, notices, block_texts, edge_section, exact_toks = _render_snapshot(
            include_advisory_notices=False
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
            block_texts = ()
            edge_section = None

    # Build immutable ContextBlocks aligned with post-fallback tiers.
    ordered_active = sorted(
        (
            (sid, tier, prov_result.provenances[sid])
            for sid, tier in cur_state.items()
            if tier > ContextTier.EXCLUDED and sid in prov_result.provenances
        ),
        key=lambda item: _block_sort_key(item[2]),
    )
    context_blocks: list[ContextBlock] = []
    for sid, tier, base_prov in ordered_active:
        blk_text = render_symbol_block(graph, sid, tier)
        if not blk_text:
            continue
        adjusted_prov = (
            replace(base_prov, selected_tier=tier) if base_prov.selected_tier != tier else base_prov
        )
        content_hash = _sha256_text(blk_text)
        context_blocks.append(
            ContextBlock(
                block_id=make_block_id(sid, tier, content_hash, context_epoch=1),
                symbol_id=sid,
                tier=tier,
                zone=ZoneKind.DYNAMIC_DELTA,
                provenance=adjusted_prov,
                content_hash=content_hash,
                token_cost=memo_tok.block_tokens(graph, sid, tier),
                turn_first_added=turn_index,
                context_epoch=1,
            )
        )

    edge_records = (
        build_edge_records(graph, cur_state) if (config.include_edges and cur_state) else ()
    )

    notice_tokens = memo_tok.count_rendered(BLOCK_SEPARATOR.join(notices)) if notices else 0
    dyn_parts: list[str] = list(block_texts)
    if edge_section is not None:
        dyn_parts.append(edge_section)
    dynamic_zone_tokens = (
        memo_tok.count_rendered(BLOCK_SEPARATOR.join(dyn_parts)) if dyn_parts else 0
    )

    stable_zone = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX, blocks=(), ordering_key="", token_count=0
    )
    dynamic_zone = ZonePayload(
        zone=ZoneKind.DYNAMIC_DELTA,
        blocks=tuple(context_blocks),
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

    assembled = AssembledContext(
        assembly_mode=AssemblyMode.FRESH_RENDER,
        repo_id=prov_result.repo_id,
        context_epoch=1,
        turn_index=turn_index,
        stable_zone=stable_zone,
        dynamic_zone=dynamic_zone,
        edges=edge_records,
        notices=notices,
        unresolved_explicit_requirements=sorted_unresolved,
        in_band_omitted_dependencies=tuple(
            sorted(
                in_band_omitted,
                key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
            )
        ),
        out_of_band_omitted_dependencies=sorted_out_band,
        delta_events=(),
        token_budget=config.token_budget,
        total_tokens=exact_toks,
        stable_zone_tokens=0,
        dynamic_zone_tokens=dynamic_zone_tokens,
        notice_tokens=notice_tokens,
        tokenizer_id=tok.tokenizer_id,
        matchable_coverage=selection.matchable_coverage,
        total_coverage=selection.total_coverage,
    )

    return FreshRenderResult(
        context=assembled,
        rendered_text=rendered_text,
        provenance_issues=tuple(prov_result.issues),
        excluded_symbol_ids=tuple(sorted(exclusion_reasons)),
        downgraded_targets=tuple(sorted(set(downgraded_targets))),
        degraded_dependencies=tuple(sorted(set(degraded_deps))),
    )


class FreshContextAssembler:
    """Minimal Stage 1.7.2 :class:`ContextAssemblerInterface` adapter for ``FRESH_RENDER``.

    Explicitly rejects ``AssemblyMode.TWO_ZONE_APPEND_ONLY`` and non-None ``session_state``
    with :class:`NotImplementedError` until Stage 1.7.3+ implements the two-zone state machine.
    """

    def __init__(self, *, tokenizer: TokenizerInterface | None = None) -> None:
        self._tokenizer = tokenizer or TiktokenTokenizer()

    def assemble(
        self,
        graph: CodeGraph,
        selection: ContextSelection,
        config: AssemblyConfig,
        *,
        session_state: SessionAssemblyState | None = None,
        hash_provider: SourceHashProvider | None = None,
    ) -> AssembledContext:
        if config.mode != AssemblyMode.FRESH_RENDER:
            raise NotImplementedError(
                f"AssemblyMode.{config.mode.name} is not implemented in Stage 1.7.2; "
                "two-zone UDD-1 session assembly belongs to Stage 1.7.3+."
            )
        if session_state is not None:
            raise NotImplementedError(
                "SessionAssemblyState requires TWO_ZONE_APPEND_ONLY mode (Stage 1.7.3+)."
            )
        return assemble_fresh_context(
            graph=graph,
            selection=selection,
            config=config,
            hash_provider=hash_provider,
            tokenizer=self._tokenizer,
        ).context
