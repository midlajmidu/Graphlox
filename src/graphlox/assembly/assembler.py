"""Unified Phase 1.7 ContextAssembler (FRESH_RENDER and TWO_ZONE_APPEND_ONLY)."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from graphlox.assembly.budget import enforce_two_zone_budget, render_two_zone_assembled_context
from graphlox.assembly.models import (
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    FreshnessStatus,
    SessionAssemblyState,
)
from graphlox.assembly.provenance import ProvenanceIssue, build_selection_provenance
from graphlox.assembly.renderer import assemble_fresh_context, render_assembled_context
from graphlox.assembly.session import (
    acknowledge_delivery,
    create_session_state,
    reconcile_two_zone_turn,
)
from graphlox.intelligence.candidates import CandidateIntelligenceResult
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, ContextSelection, ContextTier, Repository
from graphlox.optimization.config import ADCOConfig
from graphlox.optimization.tokenizer import MemoizedBlockTokenizer, TiktokenTokenizer

if TYPE_CHECKING:
    from graphlox.interfaces.assembly import SourceHashProvider


@dataclass(frozen=True, slots=True)
class AssemblyTurnResult:
    """Complete result of assembling a single turn in either FRESH_RENDER or TWO_ZONE mode."""

    context: AssembledContext
    rendered_text: str
    session_state: SessionAssemblyState | None
    provenance_issues: tuple[ProvenanceIssue, ...] = ()
    excluded_symbol_ids: tuple[str, ...] = ()
    prefix_reset_occurred: bool = False
    downgraded_targets: tuple[str, ...] = ()
    degraded_dependencies: tuple[str, ...] = ()


def render_any_assembled_context(
    assembled: AssembledContext,
    graph: CodeGraph,
    *,
    include_provenance_headers: bool = True,
    include_edges: bool = True,
) -> str:
    """Deterministically render any :class:`AssembledContext` (FRESH_RENDER or TWO_ZONE)."""
    if assembled.assembly_mode == AssemblyMode.FRESH_RENDER:
        return render_assembled_context(
            assembled,
            graph,
            include_provenance_headers=include_provenance_headers,
            include_edges=include_edges,
        )
    return render_two_zone_assembled_context(
        assembled,
        graph,
        include_provenance_headers=include_provenance_headers,
        include_edges=include_edges,
    )


class ContextAssembler:
    """Unified Phase 1.7 assembler implementing :class:`ContextAssemblerInterface`.

    Supports both:
    - ``AssemblyMode.FRESH_RENDER`` (single-turn experimental control arm)
    - ``AssemblyMode.TWO_ZONE_APPEND_ONLY`` (UDD-1 multi-turn stable prefix + dynamic delta)

    Note: ``assemble`` / ``assemble_turn`` NEVER assume the output was delivered to an AI model.
    Callers must invoke :meth:`acknowledge_delivery` once the model actually receives the prompt
    to promote delivered Zone-2 blocks into Zone 1 for subsequent turns.
    """

    def __init__(self, *, tokenizer: TokenizerInterface | None = None) -> None:
        self._tokenizer = tokenizer or TiktokenTokenizer()

    @property
    def tokenizer(self) -> TokenizerInterface:
        return self._tokenizer

    def assemble(
        self,
        graph: CodeGraph,
        selection: ContextSelection,
        config: AssemblyConfig,
        *,
        session_state: SessionAssemblyState | None = None,
        hash_provider: SourceHashProvider | None = None,
    ) -> AssembledContext:
        """Assemble context conforming strictly to :class:`ContextAssemblerInterface`."""
        return self.assemble_turn(
            graph=graph,
            selection=selection,
            config=config,
            session_state=session_state,
            hash_provider=hash_provider,
        ).context

    def assemble_turn(
        self,
        graph: CodeGraph,
        selection: ContextSelection,
        config: AssemblyConfig,
        *,
        intelligence: CandidateIntelligenceResult | None = None,
        repository: Repository | None = None,
        session_state: SessionAssemblyState | None = None,
        session_id: str | None = None,
        hash_provider: SourceHashProvider | None = None,
        seed_ids: Collection[str] | None = None,
        objective_config: ADCOConfig | None = None,
        strict_provenance: bool = False,
        turn_index: int | None = None,
    ) -> AssemblyTurnResult:
        """Run complete end-to-end context assembly and return structured + rendered output."""
        if config.mode == AssemblyMode.FRESH_RENDER:
            fresh = assemble_fresh_context(
                graph=graph,
                selection=selection,
                config=config,
                intelligence=intelligence,
                repository=repository,
                hash_provider=hash_provider,
                tokenizer=self._tokenizer,
                seed_ids=seed_ids,
                objective_config=objective_config,
                strict_provenance=strict_provenance,
                turn_index=turn_index if turn_index is not None else 1,
            )
            return AssemblyTurnResult(
                context=fresh.context,
                rendered_text=fresh.rendered_text,
                session_state=session_state,
                provenance_issues=fresh.provenance_issues,
                excluded_symbol_ids=fresh.excluded_symbol_ids,
                prefix_reset_occurred=False,
                downgraded_targets=fresh.downgraded_targets,
                degraded_dependencies=fresh.degraded_dependencies,
            )

        # AssemblyMode.TWO_ZONE_APPEND_ONLY
        memo_tok = MemoizedBlockTokenizer(self._tokenizer)
        prov_result = build_selection_provenance(
            graph=graph,
            selection=selection,
            intelligence=intelligence,
            repository=repository,
            hash_provider=hash_provider,
            strict=strict_provenance,
        )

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

        eligible_tiers: dict[str, ContextTier] = {
            sid: prov.selected_tier
            for sid, prov in prov_result.provenances.items()
            if prov.freshness_status in eligible_freshness
        }

        active_session = session_state
        effective_session_id = (
            session_state.session_id
            if session_state is not None
            else (session_id or f"sess_{graph.repo_id}")
        )
        if active_session is None:
            active_session = create_session_state(effective_session_id, graph.repo_id)

        reconciliation = reconcile_two_zone_turn(
            graph=graph,
            prov_result=prov_result,
            eligible_tiers=eligible_tiers,
            prev_state=active_session,
            turn_index=turn_index,
            hash_provider=hash_provider,
            memo_tok=memo_tok,
        )

        budget_res = enforce_two_zone_budget(
            graph=graph,
            selection=selection,
            config=config,
            prov_result=prov_result,
            eligible_tiers=eligible_tiers,
            exclusion_reasons=exclusion_reasons,
            reconciliation=reconciliation,
            memo_tok=memo_tok,
            session_id=effective_session_id,
            intelligence=intelligence,
            seed_ids=seed_ids,
            objective_config=objective_config,
        )

        # Return active_session unmutated (not yet acknowledged as delivered to model!).
        return AssemblyTurnResult(
            context=budget_res.context,
            rendered_text=budget_res.rendered_text,
            session_state=active_session,
            provenance_issues=tuple(prov_result.issues),
            excluded_symbol_ids=tuple(sorted(exclusion_reasons)),
            prefix_reset_occurred=budget_res.prefix_reset_occurred,
            downgraded_targets=budget_res.downgraded_targets,
            degraded_dependencies=budget_res.degraded_dependencies,
        )

    def acknowledge_delivery(
        self,
        session_state: SessionAssemblyState,
        assembled: AssembledContext,
    ) -> SessionAssemblyState:
        """Promote delivered Zone-2 blocks into Zone 1 after confirmed model delivery."""
        return acknowledge_delivery(session_state, assembled)
