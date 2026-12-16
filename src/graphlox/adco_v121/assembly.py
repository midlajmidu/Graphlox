"""ADCO v1.2.1 13-Step Two-Zone & Fresh Context Assembly with Authoritative 8-Step BPE Fallback.

Implements Spec 28:
- §20: Exact 13-step Two-Zone execution order (stale freshness check & eviction BEFORE
  exact ``T_zone1 = Tok(RenderZone1(retained_blocks))`` and ``PREFIX_RESET`` threshold
  ``theta_reset = 0.75``; tentative unpersisted ``PREFIX_RESET`` preserving
  ``Generation != Model Delivery``).
- §21: Complete mode-aware token accounting ``c_overhead = c_frame + c_z2_struct`` (zero
  double-subtraction of ``c_header``).
- §22: Authoritative 8-step BPE fallback cascade guaranteeing ``Tok(Render) <= B`` for every
  ``B >= 1`` (including ``B = 1, 5, 6``).
- §26: Bounded advisory ``UNRESOLVED_QUALIFIED_MENTION`` notice policy
  (``<= min(40, floor(0.05 * B))``).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from graphlox.adco_v121.engine import ADCOv121Optimizer
from graphlox.adco_v121.intelligence import (
    ADCOv121IntelligenceResult,
    generate_candidates_v121,
)
from graphlox.adco_v121.models import (
    ADCOv121Config,
    ADCOv121TurnResult,
    AnchorKind,
    SolverRegime,
    TwoZoneBudgetEnvelope,
)
from graphlox.adco_v121.objective import ADCOv121ObjectiveEvaluator, compute_completeness_metrics
from graphlox.adco_v121.rendering import (
    ADCOv121BlockTokenizer,
    deduplicated_induced_edges,
    render_supersession_prefix,
)
from graphlox.assembly.models import (
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    ContextBlock,
    DeltaEvent,
    DeltaEventKind,
    EdgeRecord,
    EvidenceProvenance,
    FreshnessStatus,
    SessionAssemblyState,
    ZoneKind,
    ZonePayload,
    make_block_id,
)
from graphlox.assembly.provenance import ProvenanceIssue, build_edge_records
from graphlox.assembly.renderer import BUDGET_TOO_SMALL_MARKER, _block_sort_key, _render_banner
from graphlox.assembly.session import (
    acknowledge_delivery as _acknowledge_delivery_base,
)
from graphlox.assembly.session import (
    restore_or_reset_session_state,
)
from graphlox.intelligence.expansion import TaskKind
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextTier,
    OmittedDependency,
    is_valid_sha256,
)
from graphlox.optimization.tokenizer import BLOCK_SEPARATOR, TiktokenTokenizer

if TYPE_CHECKING:
    from graphlox.interfaces.assembly import SourceHashProvider


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _verify_file_freshness(
    *,
    repo_id: str,
    relative_path: str,
    indexed_hash: str,
    hash_provider: SourceHashProvider | None,
    provider_cache: dict[tuple[str, str], tuple[FreshnessStatus, str | None]],
) -> tuple[FreshnessStatus, str | None]:
    if hash_provider is None:
        return FreshnessStatus.SNAPSHOT_ONLY, None
    key = (repo_id, relative_path)
    cached = provider_cache.get(key)
    if cached is not None:
        return cached
    try:
        live = hash_provider.get_source_hash(repo_id, relative_path)
    except Exception as exc:  # noqa: BLE001
        res: tuple[FreshnessStatus, str | None] = (
            FreshnessStatus.VERIFICATION_FAILED,
            f"provider_error:{exc}",
        )
        provider_cache[key] = res
        return res
    if live is None:
        res = (FreshnessStatus.MISSING_SOURCE, "missing_live_source")
    elif not is_valid_sha256(live):
        res = (FreshnessStatus.VERIFICATION_FAILED, "provider_malformed_hash")
    elif live != indexed_hash:
        res = (FreshnessStatus.STALE, "live_source_hash_mismatch")
    else:
        res = (FreshnessStatus.VERIFIED_FRESH, None)
    provider_cache[key] = res
    return res


def _check_zone1_block_validity_v121(
    *,
    graph: CodeGraph,
    block: ContextBlock,
    block_tok: ADCOv121BlockTokenizer,
    hash_provider: SourceHashProvider | None,
    provider_cache: dict[tuple[str, str], tuple[FreshnessStatus, str | None]],
) -> tuple[str | None, str | None]:
    sym = graph.get_symbol(block.symbol_id)
    if sym is None:
        return "deleted", "deleted_from_graph"
    sf = graph.get_source_file(sym.file_id)
    if sf is None:
        return "deleted", "source_file_removed"
    if block.provenance.source_hash is not None and sf.content_hash != block.provenance.source_hash:
        return "stale", "graph_snapshot_hash_changed"
    current_rendered = block_tok.render_block(graph, block.symbol_id, block.tier)
    if not current_rendered:
        return "deleted", "rendered_block_empty"
    if _sha256_text(current_rendered) != block.content_hash:
        return "stale", "rendered_block_hash_changed"
    if hash_provider is not None:
        status, detail = _verify_file_freshness(
            repo_id=graph.repo_id,
            relative_path=sf.relative_path,
            indexed_hash=sf.content_hash,
            hash_provider=hash_provider,
            provider_cache=provider_cache,
        )
        if status == FreshnessStatus.MISSING_SOURCE:
            return "deleted", detail or "missing_live_source"
        if status in (FreshnessStatus.STALE, FreshnessStatus.VERIFICATION_FAILED):
            return "stale", detail or status.value
    return None, None


def _render_zone1_v121(
    graph: CodeGraph,
    stable_blocks: Sequence[ContextBlock],
    block_tok: ADCOv121BlockTokenizer,
) -> str | None:
    if not stable_blocks:
        return None
    parts: list[str] = ["# Zone 1: Stable Context Prefix"]
    any_blk = False
    for blk in stable_blocks:
        txt = block_tok.render_block(graph, blk.symbol_id, blk.tier)
        if txt:
            parts.append(txt)
            any_blk = True
    if not any_blk:
        return None
    return BLOCK_SEPARATOR.join(parts)


def _build_provenance_for_symbol(
    *,
    graph: CodeGraph,
    intel: ADCOv121IntelligenceResult,
    symbol_id: str,
    tier: ContextTier,
    freshness: FreshnessStatus,
) -> EvidenceProvenance | None:
    sym = graph.get_symbol(symbol_id)
    if sym is None:
        return None
    sf = graph.get_source_file(sym.file_id)
    rel_path = sf.relative_path if sf is not None else sym.file_id
    src_hash = sf.content_hash if sf is not None else None
    sp = graph.get_span(symbol_id)
    start_line = sp.start_line if sp is not None else None
    end_line = sp.end_line if sp is not None else None
    feat_map = {f.symbol_id: f for f in intel.base_intelligence.features}
    feat = feat_map.get(symbol_id)
    matched_rids = tuple(rid for rid, _ in feat.requirement_matches) if feat is not None else ()
    cand_prov = feat.provenance if feat is not None else "adco_v1_2_1_mandatory_dep"
    return EvidenceProvenance(
        repo_id=graph.repo_id,
        file_id=sym.file_id,
        relative_path=rel_path,
        symbol_id=symbol_id,
        symbol_name=sym.name,
        qualified_name=sym.qualified_name or sym.name,
        symbol_type=sym.symbol_type,
        start_line=start_line,
        end_line=end_line,
        source_hash=src_hash,
        selected_tier=tier,
        selection_provenance=cand_prov,
        matched_requirement_ids=matched_rids,
        freshness_status=freshness,
    )


def _filter_intel_for_freshness(
    intel: ADCOv121IntelligenceResult,
    excluded_sids: set[str],
) -> ADCOv121IntelligenceResult:
    if not excluded_sids:
        return intel
    base = intel.base_intelligence
    new_cands = tuple(c for c in base.candidates if c.symbol_id not in excluded_sids)
    new_feats = tuple(f for f in base.features if f.symbol_id not in excluded_sids)
    new_seeds = tuple(s for s in base.seed_symbol_ids if s not in excluded_sids)
    new_base = replace(
        base,
        seed_symbol_ids=new_seeds,
        candidates=new_cands,
        features=new_feats,
    )
    new_c = tuple(s for s in intel.candidate_ids_c if s not in excluded_sids)
    new_ext = tuple(s for s in intel.closed_universe_ids if s not in excluded_sids)
    new_elig = {s: t for s, t in intel.eligible_tiers.items() if s not in excluded_sids}
    return ADCOv121IntelligenceResult(
        base_intelligence=new_base,
        refined_requirements=intel.refined_requirements,
        candidate_ids_c=new_c,
        closed_universe_ids=new_ext,
        dependency_only_ids=frozenset(intel.dependency_only_ids - excluded_sids),
        stub_statuses=intel.stub_statuses,
        symbol_roles=intel.symbol_roles,
        eligible_tiers=new_elig,
        mandatory_deps_map=intel.mandatory_deps_map,
        enclosing_class_map=intel.enclosing_class_map,
        lexical_scores=intel.lexical_scores,
        ppr_scores=intel.ppr_scores,
    )


class ADCOv121Assembler:
    """Exact 13-step ADCO v1.2.1 Two-Zone & Fresh context assembler (Spec 28 §20–§22)."""

    def __init__(
        self,
        *,
        config: ADCOv121Config | None = None,
        tokenizer: TokenizerInterface | None = None,
    ) -> None:
        self._config = config or ADCOv121Config()
        self._tokenizer = tokenizer or TiktokenTokenizer()
        self._optimizer = ADCOv121Optimizer(config=self._config, tokenizer=self._tokenizer)
        self._block_tok = self._optimizer.block_tokenizer

    @property
    def config(self) -> ADCOv121Config:
        return self._config

    @property
    def optimizer(self) -> ADCOv121Optimizer:
        return self._optimizer

    @property
    def block_tokenizer(self) -> ADCOv121BlockTokenizer:
        return self._block_tok

    def acknowledge_delivery(
        self,
        state: SessionAssemblyState,
        assembled: AssembledContext,
    ) -> SessionAssemblyState:
        """Explicitly acknowledge model delivery (Step 13: ``Generation != Model Delivery``)."""
        return _acknowledge_delivery_base(state, assembled)

    def assemble_turn(
        self,
        *,
        graph: CodeGraph,
        task_text: str,
        assembly_config: AssemblyConfig,
        task_kind: TaskKind = TaskKind.BUG_FIX,
        explicit_constraints: Sequence[str] = (),
        intelligence: ADCOv121IntelligenceResult | None = None,
        session_state: SessionAssemblyState | None = None,
        raw_session_payload: str | None = None,
        session_id: str | None = None,
        turn_index: int | None = None,
        hash_provider: SourceHashProvider | None = None,
    ) -> ADCOv121TurnResult:
        """Execute all 13 deterministic steps of ADCO v1.2.1 (§20) and 8-step BPE fallback (§22)."""
        cfg = self._config
        mode = assembly_config.mode
        budget = assembly_config.token_budget
        include_edges = assembly_config.include_edges
        include_headers = assembly_config.include_provenance_headers
        include_notices = assembly_config.include_notices

        # ------------------------------------------------------------------
        # Step 1: Load persisted session state (recover corrupt JSON cleanly)
        # ------------------------------------------------------------------
        delta_events: list[DeltaEvent] = []
        session_notices: list[str] = []
        prefix_reset_occurred = False
        tentative_reset_unpersisted = False

        loaded_state = session_state
        if loaded_state is None and raw_session_payload is not None:
            loaded_state, recover_ev = restore_or_reset_session_state(
                raw_session_payload,
                fallback_session_id=session_id or f"sess_{graph.repo_id[:12]}",
                repo_id=graph.repo_id,
            )
            if recover_ev is not None:
                delta_events.append(recover_ev)
                session_notices.append("[PREFIX_RESET: epoch=1 (corrupt_session_recovered)]")
                prefix_reset_occurred = True
                tentative_reset_unpersisted = True

        if mode == AssemblyMode.FRESH_RENDER or loaded_state is None:
            epoch = 1
            turn = turn_index if turn_index is not None else 1
            prior_blocks: tuple[ContextBlock, ...] = ()
        elif loaded_state.repo_id != graph.repo_id:
            epoch = loaded_state.context_epoch + 1
            turn = turn_index if turn_index is not None else loaded_state.last_turn_index + 1
            prior_blocks = ()
            prefix_reset_occurred = True
            tentative_reset_unpersisted = True
            delta_events.append(
                DeltaEvent(
                    event_kind=DeltaEventKind.PREFIX_RESET,
                    turn_index=max(1, turn),
                    context_epoch=epoch,
                    reason="repository_changed",
                )
            )
            session_notices.append(f"[PREFIX_RESET: epoch={epoch} (repository_changed)]")
        elif not loaded_state.delivered_to_model:
            epoch = loaded_state.context_epoch
            turn = (
                turn_index if turn_index is not None else max(1, loaded_state.last_turn_index + 1)
            )
            prior_blocks = ()
        else:
            epoch = loaded_state.context_epoch
            turn = turn_index if turn_index is not None else loaded_state.last_turn_index + 1
            prior_blocks = loaded_state.stable_prefix.blocks

        # Build candidate intelligence (or use pre-supplied)
        raw_intel = intelligence or generate_candidates_v121(
            graph,
            task_text,
            task_kind=task_kind,
            explicit_constraints=explicit_constraints,
            config=cfg,
        )

        # ------------------------------------------------------------------
        # Steps 2 & 3: Freshness verify & evict stale/deleted Zone-1 blocks
        #              BEFORE T_zone1 and BEFORE PREFIX_RESET!
        # ------------------------------------------------------------------
        provider_cache: dict[tuple[str, str], tuple[FreshnessStatus, str | None]] = {}
        retained_blocks: list[ContextBlock] = []
        invalidated_z1_sids: set[str] = set()

        for blk in prior_blocks:
            inv_kind, detail = _check_zone1_block_validity_v121(
                graph=graph,
                block=blk,
                block_tok=self._block_tok,
                hash_provider=hash_provider,
                provider_cache=provider_cache,
            )
            if inv_kind == "deleted":
                delta_events.append(
                    DeltaEvent(
                        event_kind=DeltaEventKind.REMOVED,
                        turn_index=turn,
                        context_epoch=epoch,
                        symbol_id=blk.symbol_id,
                        previous_block_id=blk.block_id,
                        previous_tier=blk.tier,
                        previous_hash=blk.provenance.source_hash,
                        reason=detail or "removed",
                    )
                )
                session_notices.append(
                    f"[EVIDENCE_REMOVED: {blk.symbol_id} ({detail or 'removed'})]"
                )
            elif inv_kind == "stale":
                invalidated_z1_sids.add(blk.symbol_id)
                delta_events.append(
                    DeltaEvent(
                        event_kind=DeltaEventKind.STALE_INVALIDATED,
                        turn_index=turn,
                        context_epoch=epoch,
                        symbol_id=blk.symbol_id,
                        previous_block_id=blk.block_id,
                        previous_tier=blk.tier,
                        previous_hash=blk.provenance.source_hash,
                        reason=detail or "stale_hash",
                    )
                )
                session_notices.append(
                    f"[STALE_EVIDENCE_INVALIDATED: "
                    f"{blk.provenance.relative_path} ({blk.symbol_id})]"
                )
            else:
                if (
                    hash_provider is not None
                    and blk.provenance.freshness_status != FreshnessStatus.VERIFIED_FRESH
                ):
                    retained_blocks.append(
                        replace(
                            blk,
                            provenance=replace(
                                blk.provenance, freshness_status=FreshnessStatus.VERIFIED_FRESH
                            ),
                        )
                    )
                else:
                    retained_blocks.append(blk)

        # Verify candidate universe freshness (fail-closed exclusion of STALE/MISSING/FAILED).
        cand_freshness: dict[str, FreshnessStatus] = {}
        excluded_reasons: dict[str, str] = {}
        provenance_issues: list[ProvenanceIssue] = []
        exclusion_notices: list[str] = []

        for sid in sorted(raw_intel.closed_universe_ids):
            sym = graph.get_symbol(sid)
            if sym is None:
                excluded_reasons[sid] = "invalid_evidence"
                provenance_issues.append(
                    ProvenanceIssue(sid, "missing_symbol", "Not found in graph")
                )
                continue
            sf = graph.get_source_file(sym.file_id)
            if sf is None:
                excluded_reasons[sid] = "invalid_evidence"
                provenance_issues.append(
                    ProvenanceIssue(sid, "missing_source_file", "No SourceFile")
                )
                continue
            f_status, f_detail = _verify_file_freshness(
                repo_id=graph.repo_id,
                relative_path=sf.relative_path,
                indexed_hash=sf.content_hash,
                hash_provider=hash_provider,
                provider_cache=provider_cache,
            )
            cand_freshness[sid] = f_status
            if f_status == FreshnessStatus.STALE:
                excluded_reasons[sid] = "stale_source"
                exclusion_notices.append(f"[STALE_EVIDENCE_EXCLUDED: {sf.relative_path} ({sid})]")
                provenance_issues.append(
                    ProvenanceIssue(sid, "stale_source", f_detail or "stale_source")
                )
            elif f_status == FreshnessStatus.MISSING_SOURCE:
                excluded_reasons[sid] = "missing_live_source"
                exclusion_notices.append(f"[MISSING_SOURCE_EXCLUDED: {sf.relative_path} ({sid})]")
                provenance_issues.append(
                    ProvenanceIssue(sid, "missing_live_source", f_detail or "missing_live_source")
                )
            elif f_status == FreshnessStatus.VERIFICATION_FAILED:
                excluded_reasons[sid] = "verification_failed"
                exclusion_notices.append(
                    f"[VERIFICATION_FAILED_EXCLUDED: {sf.relative_path} ({sid})]"
                )
                provenance_issues.append(
                    ProvenanceIssue(sid, "verification_failed", f_detail or "verification_failed")
                )

        intel = _filter_intel_for_freshness(raw_intel, set(excluded_reasons))

        # ------------------------------------------------------------------
        # Step 4: Collect reconciliation notices & explicit unresolved notices
        # ------------------------------------------------------------------
        explicit_unres_texts = tuple(
            sorted(r.text for r in intel.refined_requirements.unresolved_explicit_user)
        )
        explicit_unres_notices = [
            f"[UNRESOLVED_EXPLICIT_REQUIREMENT: {txt} (not found in graph)]"
            for txt in explicit_unres_texts
        ]
        banner = _render_banner(graph.repo_id, include_provenance_headers=include_headers)

        # ------------------------------------------------------------------
        # Step 5: Compute exact rendered Zone-1 prefix token count T_zone1
        # ------------------------------------------------------------------
        z1_rendered_pre = _render_zone1_v121(graph, retained_blocks, self._block_tok)
        t_zone1 = self._block_tok.count_rendered(z1_rendered_pre) if z1_rendered_pre else 0

        # ------------------------------------------------------------------
        # Steps 6 & 7: Evaluate PREFIX_RESET threshold theta_reset (tentative!)
        # ------------------------------------------------------------------
        c_z2_struct = 0
        if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY:
            c_z2_struct += self._tokenizer.count_tokens(
                f"{BLOCK_SEPARATOR}# Zone 2: Turn {turn} Context Delta"
            )
        if include_edges:
            c_z2_struct += self._tokenizer.count_tokens(
                f"{BLOCK_SEPARATOR}# Preserved Dependencies\n"
            )

        fixed_frame_no_z1 = BLOCK_SEPARATOR.join(
            [
                banner,
                *sorted(set(session_notices)),
                *sorted(set(exclusion_notices)),
                *explicit_unres_notices,
            ]
        )
        c_fixed = self._block_tok.count_rendered(fixed_frame_no_z1) + c_z2_struct

        if (
            mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
            and assembly_config.reset_prefix_on_overflow
            and retained_blocks
            and (t_zone1 + c_fixed) > cfg.theta_reset * budget
        ):
            # Step 7: Tentative reset in memory ONLY — never mutate persisted SessionAssemblyState!
            epoch += 1
            retained_blocks = []
            t_zone1 = 0
            prefix_reset_occurred = True
            tentative_reset_unpersisted = True
            delta_events.append(
                DeltaEvent(
                    event_kind=DeltaEventKind.PREFIX_RESET,
                    turn_index=max(1, turn),
                    context_epoch=epoch,
                    reason="prefix_overflow",
                )
            )
            session_notices.append(f"[PREFIX_RESET: epoch={epoch} (prefix_overflow)]")

        # Build retained Zone-1 active tier map & block IDs for supersession accounting.
        highest_z1_block: dict[str, ContextBlock] = {}
        for blk in retained_blocks:
            prev = highest_z1_block.get(blk.symbol_id)
            if prev is None or blk.tier > prev.tier:
                highest_z1_block[blk.symbol_id] = blk
        z_map: dict[str, ContextTier] = {sid: b.tier for sid, b in highest_z1_block.items()}
        z_block_ids: dict[str, str] = {sid: b.block_id for sid, b in highest_z1_block.items()}

        # ------------------------------------------------------------------
        # Step 8: Calculate exact mode-aware working budget B_work^mode (§21)
        # ------------------------------------------------------------------
        z1_rendered_active = _render_zone1_v121(graph, retained_blocks, self._block_tok)
        t_zone1 = self._block_tok.count_rendered(z1_rendered_active) if z1_rendered_active else 0

        frame_sections: list[str] = [banner]
        if z1_rendered_active is not None:
            frame_sections.append(z1_rendered_active)
        frame_notices_pre = list(
            dict.fromkeys(
                [
                    *explicit_unres_notices,
                    *sorted(set(exclusion_notices)),
                    *sorted(set(session_notices)),
                ]
            )
        )
        frame_sections.extend(frame_notices_pre)
        c_frame = self._block_tok.count_rendered(BLOCK_SEPARATOR.join(frame_sections))
        delta_bpe = math.ceil(cfg.bpe_safety_margin * budget)

        if cfg.use_two_zone_budget_reservation or mode == AssemblyMode.FRESH_RENDER:
            c_overhead = c_frame + c_z2_struct
            working_budget = max(0, budget - c_overhead - delta_bpe)
        else:
            # Single-factor ablation A6_no_tz_reserve: ignore Zone-1 & Two-Zone header overhead
            fresh_only = BLOCK_SEPARATOR.join([banner, *explicit_unres_notices])
            c_overhead = self._block_tok.count_rendered(fresh_only)
            working_budget = max(0, budget - c_overhead - delta_bpe)

        envelope = TwoZoneBudgetEnvelope(
            mode=mode,
            total_budget=budget,
            t_zone1=t_zone1,
            c_frame=c_frame,
            c_z2_struct=c_z2_struct,
            c_overhead=c_overhead,
            delta_bpe=delta_bpe,
            working_budget=working_budget,
            theta_reset=cfg.theta_reset,
            prefix_reset_triggered=prefix_reset_occurred,
        )

        # ------------------------------------------------------------------
        # Steps 9 & 10: Run strict ADCO v1.2.1 (+ Option A3 recovery if auth)
        # ------------------------------------------------------------------
        opt_res = self._optimizer.optimize_with_envelope(
            graph=graph,
            intel=intel,
            budget_envelope=envelope,
            zone1_tiers=z_map,
            zone1_block_ids=z_block_ids,
            include_edges=include_edges,
        )

        # ------------------------------------------------------------------
        # Steps 11 & 12: Canonical UDD-1.7-B Assembly + 8-Step BPE Fallback
        # ------------------------------------------------------------------
        evaluator = ADCOv121ObjectiveEvaluator(intel, cfg)
        stable_blocks_cur: list[ContextBlock] = list(retained_blocks)
        dynamic_state: dict[str, ContextTier] = dict(opt_res.zone2_state)
        supersession_map: dict[str, tuple[str, ContextTier]] = {}
        for sid, tier in dynamic_state.items():
            z_blk = highest_z1_block.get(sid)
            if z_blk is not None and tier > z_blk.tier:
                supersession_map[sid] = (z_blk.block_id, z_blk.tier)

        solver_regime = opt_res.solver_regime
        degraded_deps: list[str] = list(opt_res.degraded_dependencies)
        downgraded_targets: list[str] = list(opt_res.downgraded_targets)
        in_band_omitted: list[OmittedDependency] = list(opt_res.omitted_dependencies)

        # Also report any mandatory dependency excluded due to stale/missing freshness
        for sid, tier in sorted(opt_res.final_state.items()):
            if tier == ContextTier.TIER_3_FULL_CODE:
                for dep_id in raw_intel.mandatory_deps_map.get(sid, ()):
                    if dep_id in excluded_reasons and dep_id not in opt_res.final_state:
                        in_band_omitted.append(
                            OmittedDependency(sid, dep_id, excluded_reasons[dep_id])
                        )

        anchor_target_id = (
            opt_res.anchor_spec.target_symbol_id
            if opt_res.anchor_spec.kind == AnchorKind.ANCHOR_TIER3
            else None
        )
        anchor_feature_ids = (
            {sid for sid, _ in opt_res.anchor_spec.feature_bundle}
            if opt_res.anchor_spec.kind == AnchorKind.ANCHOR_FEATURE
            else set()
        )
        seed_set = set(intel.base_intelligence.seed_symbol_ids)

        # Provenance lookup for sorting blocks deterministically
        prov_map: dict[str, EvidenceProvenance] = {}
        all_involved_sids = (
            set(dynamic_state) | {b.symbol_id for b in stable_blocks_cur} | set(opt_res.final_state)
        )
        for sid in sorted(all_involved_sids):
            f_stat = cand_freshness.get(
                sid,
                FreshnessStatus.VERIFIED_FRESH
                if hash_provider is not None
                else FreshnessStatus.SNAPSHOT_ONLY,
            )
            t_cur = opt_res.final_state.get(sid, ContextTier.TIER_1_SUMMARY)
            p_obj = _build_provenance_for_symbol(
                graph=graph,
                intel=intel,
                symbol_id=sid,
                tier=t_cur,
                freshness=f_stat,
            )
            if p_obj is not None:
                prov_map[sid] = p_obj

        def _active_combined() -> dict[str, ContextTier]:
            comb: dict[str, ContextTier] = {}
            for blk in stable_blocks_cur:
                if blk.tier > comb.get(blk.symbol_id, ContextTier.EXCLUDED):
                    comb[blk.symbol_id] = blk.tier
            for sid, tier in dynamic_state.items():
                if tier > comb.get(sid, ContextTier.EXCLUDED):
                    comb[sid] = tier
            return comb

        def _compose_all_notices(
            *,
            include_advisory: bool,
            advisory_mentions: Sequence[str] = (),
        ) -> tuple[str, ...]:
            out: list[str] = []
            for txt in explicit_unres_texts:
                out.append(f"[UNRESOLVED_EXPLICIT_REQUIREMENT: {txt} (not found in graph)]")
            for tid in sorted(set(downgraded_targets)):
                out.append(f"[PRIMARY_TARGET_DOWNGRADED: {tid}]")
            for did in sorted(set(degraded_deps)):
                out.append(f"[DEPENDENCY_DEGRADED: {did}]")
            seen_omit: set[tuple[str, str, str]] = set()
            for om in sorted(
                in_band_omitted,
                key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
            ):
                k = (om.source_symbol_id, om.target_symbol_id, om.reason)
                if k not in seen_omit:
                    seen_omit.add(k)
                    out.append(
                        f"[DEPENDENCY_OMITTED: {om.source_symbol_id} -> "
                        f"{om.target_symbol_id} ({om.reason})]"
                    )
            out.extend(sorted(set(exclusion_notices)))
            out.extend(sorted(set(session_notices)))
            if include_advisory:
                out.extend(advisory_mentions)
            return tuple(dict.fromkeys(out))

        def _render_combined(
            *,
            include_advisory: bool = include_notices,
            advisory_mentions: Sequence[str] = (),
            emit_turn1_in_zone1: bool = False,
        ) -> tuple[str, tuple[str, ...], str | None, str | None, int]:
            active = _active_combined()
            notices = _compose_all_notices(
                include_advisory=include_advisory,
                advisory_mentions=advisory_mentions,
            )
            # UDD-1.7-B: 1. Banner -> 2. Zone 1 -> 3. Notices -> 4. Zone 2 + Edges
            sections: list[str] = [banner]

            z1_txt = _render_zone1_v121(graph, stable_blocks_cur, self._block_tok)
            if emit_turn1_in_zone1 and z1_txt is None and dynamic_state:
                # A7_turn1_direct_zone1 ablation: render Turn-1 blocks directly in Zone 1.
                ordered_t1 = sorted(
                    (
                        (sid, tier, prov_map[sid])
                        for sid, tier in dynamic_state.items()
                        if tier > ContextTier.EXCLUDED and sid in prov_map
                    ),
                    key=lambda item: _block_sort_key(item[2]),
                )
                z1_parts = ["# Zone 1: Stable Context Prefix"]
                for sid, tier, _ in ordered_t1:
                    bt = self._block_tok.render_block(graph, sid, tier)
                    if bt:
                        z1_parts.append(bt)
                if len(z1_parts) > 1:
                    z1_txt = BLOCK_SEPARATOR.join(z1_parts)

            if z1_txt is not None:
                sections.append(z1_txt)
            sections.extend(notices)

            z2_parts: list[str] = []
            if not emit_turn1_in_zone1:
                ordered_dyn = sorted(
                    (
                        (sid, tier, prov_map[sid])
                        for sid, tier in dynamic_state.items()
                        if tier > ContextTier.EXCLUDED and sid in prov_map
                    ),
                    key=lambda item: _block_sort_key(item[2]),
                )
                if ordered_dyn:
                    if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY:
                        z2_parts.append(f"# Zone 2: Turn {turn} Context Delta")
                    for sid, tier, _ in ordered_dyn:
                        bt = self._block_tok.render_block(graph, sid, tier)
                        if not bt:
                            continue
                        sup = supersession_map.get(sid)
                        if sup is not None and sup[1] < tier:
                            bt = render_supersession_prefix(sup[0], sup[1], tier) + bt
                        z2_parts.append(bt)

            if include_edges and active:
                edge_pairs = deduplicated_induced_edges(graph, active)
                if edge_pairs:
                    z2_parts.append(
                        "# Preserved Dependencies\n" + "\n".join(line for _, line in edge_pairs)
                    )

            z2_txt = BLOCK_SEPARATOR.join(z2_parts) if z2_parts else None
            if z2_txt is not None:
                sections.append(z2_txt)

            full_txt = BLOCK_SEPARATOR.join(sections)
            return full_txt, notices, z1_txt, z2_txt, self._block_tok.count_rendered(full_txt)

        def _victim_density_key(sid: str) -> tuple[float, float, int, str]:
            t = dynamic_state[sid]
            z_t = z_map.get(sid, ContextTier.EXCLUDED)
            cost = max(
                1,
                self._block_tok.zone2_block_tokens(
                    graph, sid, t, zone1_tier=z_t, zone1_block_id=z_block_ids.get(sid)
                ),
            )
            util = evaluator.node_utility(sid, t)
            return (util / cost, util, -cost, sid)

        use_t1_z1 = (
            cfg.turn1_direct_zone1
            and mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
            and not stable_blocks_cur
        )

        def _prune_stale_degraded_deps() -> None:
            cur_active = _active_combined()
            active_t3_mand: set[str] = set()
            for s_id, t_v in cur_active.items():
                if t_v == ContextTier.TIER_3_FULL_CODE:
                    active_t3_mand.update(intel.mandatory_deps_map.get(s_id, ()))
            degraded_deps[:] = [
                d
                for d in degraded_deps
                if d in active_t3_mand
                and cur_active.get(d, ContextTier.EXCLUDED) == ContextTier.TIER_1_SUMMARY
            ]

        def _run_bpe_steps_1_to_6() -> tuple[str, tuple[str, ...], str | None, str | None, int]:
            nonlocal solver_regime, in_band_omitted
            full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                include_advisory=include_notices,
                emit_turn1_in_zone1=use_t1_z1,
            )
            while exact > budget and dynamic_state:
                active = _active_combined()
                mand_encl: set[str] = set()
                mand_collab: set[str] = set()
                for sid, t in active.items():
                    if t == ContextTier.TIER_3_FULL_CODE:
                        encl = intel.enclosing_class_map.get(sid)
                        for dep in intel.mandatory_deps_map.get(sid, ()):
                            if dep == encl:
                                mand_encl.add(dep)
                            else:
                                mand_collab.add(dep)
                mand_all = mand_encl | mand_collab

                # Step 1: Drop lowest-density optional Zone-2 node
                optional = [
                    sid
                    for sid in dynamic_state
                    if sid != anchor_target_id
                    and sid not in anchor_feature_ids
                    and sid not in mand_all
                ]
                if optional:
                    victim = min(optional, key=_victim_density_key)
                    del dynamic_state[victim]
                    supersession_map.pop(victim, None)
                    in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                    full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                        include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                    )
                    continue

                # Step 2: Downgrade lowest-density non-seed enclosing-class mandatory dep T2 -> T1
                encl_t2 = [
                    sid
                    for sid in dynamic_state
                    if sid in mand_encl
                    and sid not in seed_set
                    and dynamic_state[sid] == ContextTier.TIER_2_SIGNATURE
                ]
                if encl_t2:
                    victim = min(encl_t2, key=_victim_density_key)
                    dynamic_state[victim] = ContextTier.TIER_1_SUMMARY
                    supersession_map.pop(victim, None)
                    if victim not in degraded_deps:
                        degraded_deps.append(victim)
                    solver_regime = SolverRegime.BPE_FALLBACK_DEGRADED
                    full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                        include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                    )
                    continue

                # Step 3: Downgrade lowest-density non-seed collaborator mandatory dep T2 -> T1
                collab_t2 = [
                    sid
                    for sid in dynamic_state
                    if sid in mand_collab
                    and sid not in seed_set
                    and dynamic_state[sid] == ContextTier.TIER_2_SIGNATURE
                ]
                if collab_t2:
                    victim = min(collab_t2, key=_victim_density_key)
                    dynamic_state[victim] = ContextTier.TIER_1_SUMMARY
                    supersession_map.pop(victim, None)
                    if victim not in degraded_deps:
                        degraded_deps.append(victim)
                    solver_regime = SolverRegime.BPE_FALLBACK_DEGRADED
                    full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                        include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                    )
                    continue

                # Step 4: Downgrade lowest-density non-anchor Zone-2 Tier-3 node T3 -> T2
                non_anc_t3 = [
                    sid
                    for sid in dynamic_state
                    if sid != anchor_target_id
                    and dynamic_state[sid] == ContextTier.TIER_3_FULL_CODE
                ]
                if non_anc_t3:
                    victim = min(non_anc_t3, key=_victim_density_key)
                    dynamic_state[victim] = ContextTier.TIER_2_SIGNATURE
                    if (
                        victim in supersession_map
                        and supersession_map[victim][1] >= ContextTier.TIER_2_SIGNATURE
                    ):
                        supersession_map.pop(victim, None)
                    in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                    _prune_stale_degraded_deps()
                    full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                        include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                    )
                    continue

                # Step 5: Downgrade anchor v* T3 -> T2 ([PRIMARY_TARGET_DOWNGRADED: v*])
                if (
                    anchor_target_id is not None
                    and dynamic_state.get(anchor_target_id) == ContextTier.TIER_3_FULL_CODE
                ):
                    dynamic_state[anchor_target_id] = ContextTier.TIER_2_SIGNATURE
                    if (
                        anchor_target_id in supersession_map
                        and supersession_map[anchor_target_id][1] >= ContextTier.TIER_2_SIGNATURE
                    ):
                        supersession_map.pop(anchor_target_id, None)
                    in_band_omitted = [
                        o for o in in_band_omitted if o.source_symbol_id != anchor_target_id
                    ]
                    _prune_stale_degraded_deps()
                    if anchor_target_id not in downgraded_targets:
                        downgraded_targets.append(anchor_target_id)
                    full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                        include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                    )
                    continue

                # Step 6: Drop lowest-density Zone-2 Tier-1 dep pointer first, else any node
                t1_deps = [
                    sid
                    for sid in dynamic_state
                    if sid in mand_all and dynamic_state[sid] == ContextTier.TIER_1_SUMMARY
                ]
                pool = t1_deps if t1_deps else list(dynamic_state)
                victim = min(pool, key=_victim_density_key)
                if victim in mand_all:
                    for t3_sid, t_val in active.items():
                        if (
                            t_val == ContextTier.TIER_3_FULL_CODE
                            and victim in intel.mandatory_deps_map.get(t3_sid, ())
                        ):
                            in_band_omitted.append(OmittedDependency(t3_sid, victim, "budget"))
                            solver_regime = SolverRegime.BPE_FALLBACK_DEGRADED
                del dynamic_state[victim]
                supersession_map.pop(victim, None)
                in_band_omitted = [o for o in in_band_omitted if o.source_symbol_id != victim]
                _prune_stale_degraded_deps()
                full_txt, notices, z1_txt, z2_txt, exact = _render_combined(
                    include_advisory=include_notices, emit_turn1_in_zone1=use_t1_z1
                )

            return full_txt, notices, z1_txt, z2_txt, exact

        rendered_text, notices, z1_text, z2_text, exact_toks = _run_bpe_steps_1_to_6()

        # Step 7: Post-trim Zone-1 overflow reset (Two-Zone only)
        if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY and exact_toks > budget and stable_blocks_cur:
            epoch += 1
            prefix_reset_occurred = True
            tentative_reset_unpersisted = True
            stable_blocks_cur = []
            z_map = {}
            z_block_ids = {}
            dynamic_state = dict(opt_res.final_state)
            supersession_map = {}
            degraded_deps.clear()
            downgraded_targets.clear()
            in_band_omitted = list(opt_res.omitted_dependencies)
            delta_events.append(
                DeltaEvent(
                    event_kind=DeltaEventKind.PREFIX_RESET,
                    turn_index=max(1, turn),
                    context_epoch=epoch,
                    reason="prefix_overflow_bpe_fallback",
                )
            )
            session_notices.append(f"[PREFIX_RESET: epoch={epoch} (prefix_overflow)]")
            rendered_text, notices, z1_text, z2_text, exact_toks = _run_bpe_steps_1_to_6()

        # Step 8: Tiny budget termination (guarantees Tok(Render) <= B for every B >= 1!)
        if exact_toks > budget:
            rendered_text, notices, z1_text, z2_text, exact_toks = _render_combined(
                include_advisory=False,
                emit_turn1_in_zone1=use_t1_z1,
            )
            if exact_toks > budget:
                marker_toks = self._block_tok.count_rendered(BUDGET_TOO_SMALL_MARKER)
                if marker_toks <= budget:
                    rendered_text = BUDGET_TOO_SMALL_MARKER
                    notices = (BUDGET_TOO_SMALL_MARKER,)
                    exact_toks = marker_toks
                else:
                    rendered_text = ""
                    notices = ()
                    exact_toks = 0
                z1_text = None
                z2_text = None
                stable_blocks_cur = []
                dynamic_state = {}
                supersession_map = {}

        # Spec 28 §26: Bounded advisory UNRESOLVED_QUALIFIED_MENTION notices
        # Emitted in-band iff total mention tokens <= min(40, floor(0.05 * B)) AND Tok(Render) <= B.
        advisory_cap = min(40, math.floor(0.05 * budget))
        emitted_mentions: list[str] = []
        oob_mentions: list[str] = []
        if (
            include_notices
            and exact_toks <= budget
            and rendered_text not in ("", BUDGET_TOO_SMALL_MARKER)
        ):
            mention_toks_used = 0
            for req_u in sorted(
                intel.refined_requirements.unresolved_qualified_mentions, key=lambda r: r.text
            ):
                m_notice = f"[UNRESOLVED_SYMBOL_MENTION: {req_u.text}]"
                m_cost = self._tokenizer.count_tokens(m_notice) + self._block_tok.sep_tokens
                if mention_toks_used + m_cost <= advisory_cap:
                    trial_mentions = [*emitted_mentions, m_notice]
                    t_txt, t_notices, t_z1, t_z2, t_exact = _render_combined(
                        include_advisory=True,
                        advisory_mentions=trial_mentions,
                        emit_turn1_in_zone1=use_t1_z1,
                    )
                    if t_exact <= budget:
                        emitted_mentions = trial_mentions
                        mention_toks_used += m_cost
                        rendered_text, notices, z1_text, z2_text, exact_toks = (
                            t_txt,
                            t_notices,
                            t_z1,
                            t_z2,
                            t_exact,
                        )
                        continue
                oob_mentions.append(req_u.text)
        else:
            oob_mentions = sorted(
                r.text for r in intel.refined_requirements.unresolved_qualified_mentions
            )

        assert exact_toks <= budget, f"Authoritative Tok(Render)={exact_toks} exceeded B={budget}"

        # Build immutable Zone-1 & Zone-2 ContextBlocks
        final_active = _active_combined()
        final_completeness = compute_completeness_metrics(final_active, intel.mandatory_deps_map)

        ordered_dyn = sorted(
            (
                (sid, tier, prov_map[sid])
                for sid, tier in dynamic_state.items()
                if tier > ContextTier.EXCLUDED and sid in prov_map
            ),
            key=lambda item: _block_sort_key(item[2]),
        )
        built_blocks: list[ContextBlock] = []
        for sid, tier, base_prov in ordered_dyn:
            blk_text = self._block_tok.render_block(graph, sid, tier)
            if not blk_text:
                continue
            adj_prov = (
                replace(base_prov, selected_tier=tier)
                if base_prov.selected_tier != tier
                else base_prov
            )
            c_hash = _sha256_text(blk_text)
            sup = supersession_map.get(sid)
            sup_id = sup[0] if (sup is not None and sup[1] < tier) else None
            sup_tier = sup[1] if (sup is not None and sup[1] < tier) else None
            blk_zone = ZoneKind.STABLE_PREFIX if use_t1_z1 else ZoneKind.DYNAMIC_DELTA
            built_blocks.append(
                ContextBlock(
                    block_id=make_block_id(sid, tier, c_hash, context_epoch=epoch),
                    symbol_id=sid,
                    tier=tier,
                    zone=blk_zone,
                    provenance=adj_prov,
                    content_hash=c_hash,
                    token_cost=self._block_tok.block_tokens_with_sep(graph, sid, tier),
                    turn_first_added=turn,
                    context_epoch=epoch,
                    supersedes_block_id=None if use_t1_z1 else sup_id,
                    supersedes_tier=None if use_t1_z1 else sup_tier,
                )
            )
            if sid in invalidated_z1_sids:
                ev_kind = DeltaEventKind.UPDATED
                ev_reason = "refreshed_after_invalidation"
            elif sup_id is not None:
                ev_kind = DeltaEventKind.TIER_UPGRADED
                ev_reason = "append_only_tier_upgrade"
            else:
                ev_kind = DeltaEventKind.ADDED
                ev_reason = "new_selection"
            delta_events.append(
                DeltaEvent(
                    event_kind=ev_kind,
                    turn_index=turn,
                    context_epoch=epoch,
                    symbol_id=sid,
                    previous_block_id=sup_id,
                    previous_tier=sup_tier,
                    new_tier=tier,
                    new_hash=adj_prov.source_hash,
                    reason=ev_reason,
                )
            )

        if use_t1_z1:
            final_stable_blocks = tuple(built_blocks)
            final_dynamic_blocks: tuple[ContextBlock, ...] = ()
        else:
            final_stable_blocks = tuple(stable_blocks_cur)
            final_dynamic_blocks = tuple(built_blocks)

        edge_records: tuple[EdgeRecord, ...] = (
            build_edge_records(graph, final_active) if (include_edges and final_active) else ()
        )

        stable_zone_tokens = self._block_tok.count_rendered(z1_text) if z1_text is not None else 0
        dynamic_zone_tokens = self._block_tok.count_rendered(z2_text) if z2_text is not None else 0
        notice_tokens = (
            self._block_tok.count_rendered(BLOCK_SEPARATOR.join(notices)) if notices else 0
        )

        assembled = AssembledContext(
            assembly_mode=mode,
            repo_id=graph.repo_id,
            session_id=session_id if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY else None,
            context_epoch=epoch,
            turn_index=turn,
            stable_zone=ZonePayload(
                zone=ZoneKind.STABLE_PREFIX,
                blocks=final_stable_blocks,
                ordering_key="(turn_first_added, symbol_id)" if final_stable_blocks else "",
                token_count=stable_zone_tokens,
            ),
            dynamic_zone=ZonePayload(
                zone=ZoneKind.DYNAMIC_DELTA,
                blocks=final_dynamic_blocks,
                ordering_key="(relative_path, start_line, symbol_id)",
                token_count=dynamic_zone_tokens,
            ),
            edges=edge_records,
            notices=notices,
            unresolved_explicit_requirements=explicit_unres_texts,
            in_band_omitted_dependencies=tuple(
                sorted(
                    in_band_omitted,
                    key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
                )
            ),
            out_of_band_omitted_dependencies=opt_res.omitted_dependencies,
            delta_events=tuple(delta_events) if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY else (),
            token_budget=budget,
            total_tokens=exact_toks,
            stable_zone_tokens=stable_zone_tokens,
            dynamic_zone_tokens=dynamic_zone_tokens,
            notice_tokens=notice_tokens,
            tokenizer_id=self._tokenizer.tokenizer_id,
            matchable_coverage=evaluator.matchable_coverage(final_active),
            total_coverage=evaluator.total_coverage(final_active),
        )

        updated_adco = replace(
            opt_res,
            final_state=final_active,
            zone2_state=dict(dynamic_state),
            solver_regime=solver_regime,
            completeness=final_completeness,
            degraded_dependencies=tuple(sorted(set(degraded_deps))),
            omitted_dependencies=tuple(
                sorted(
                    in_band_omitted,
                    key=lambda o: (o.source_symbol_id, o.target_symbol_id, o.reason),
                )
            ),
            downgraded_targets=tuple(sorted(set(downgraded_targets))),
            exact_rendered_tokens=exact_toks,
            rendered_text=rendered_text,
        )

        return ADCOv121TurnResult(
            adco_result=updated_adco,
            context=assembled,
            rendered_text=rendered_text,
            solver_regime=solver_regime,
            completeness=final_completeness,
            prefix_reset_occurred=prefix_reset_occurred,
            tentative_reset_unpersisted=tentative_reset_unpersisted,
            excluded_symbol_ids=tuple(sorted(excluded_reasons)),
            provenance_issues=tuple(provenance_issues),
            advisory_mention_notices_emitted=tuple(emitted_mentions),
            out_of_band_unresolved_mentions=tuple(sorted(oob_mentions)),
            out_of_band_local_mentions=tuple(
                sorted(r.text for r in intel.refined_requirements.unmatched_local_mentions)
            ),
            delta_events=tuple(delta_events),
        )
