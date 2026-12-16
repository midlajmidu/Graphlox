"""UDD-1 Two-Zone Session State Machine and incremental reconciliation (Phase 1.7.3).

Implements persistent, deterministic multi-turn session state management:
- Zone 1 (``STABLE_PREFIX``): append-only evidence explicitly acknowledged as delivered
  to an AI model via :func:`acknowledge_delivery`. Ordered strictly by
  ``(turn_first_added, symbol_id)``.
- Zone 2 (``DYNAMIC_DELTA``): newly added blocks, append-only tier upgrades with explicit
  supersession metadata (UDD-1.7-A), stale-invalidated refreshes, removals, and turn notices.
- Explicit ``PREFIX_RESET`` and incremented ``context_epoch`` on repository switches or
  prefix-budget overflow (UDD-1.7-C).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from graphlox.assembly.models import (
    AssembledContext,
    ContextBlock,
    DeltaEvent,
    DeltaEventKind,
    EvidenceProvenance,
    FreshnessStatus,
    SessionAssemblyState,
    ZoneKind,
    ZonePayload,
    make_block_id,
)
from graphlox.assembly.provenance import ProvenanceBuildResult
from graphlox.models import CodeGraph, ContextTier, is_valid_sha256
from graphlox.optimization.tokenizer import MemoizedBlockTokenizer, render_symbol_block

if TYPE_CHECKING:
    from graphlox.interfaces.assembly import SourceHashProvider


class SessionStateError(ValueError):
    """Raised when persisted or supplied session state is corrupt or invalid."""


@dataclass(frozen=True, slots=True)
class TwoZoneReconciliation:
    """Intermediate deterministic state before final combined token-budget verification."""

    context_epoch: int
    turn_index: int
    total_prefix_resets: int
    stable_blocks: tuple[ContextBlock, ...]
    dynamic_tiers: Mapping[str, ContextTier]
    supersession_map: Mapping[str, tuple[str, ContextTier]]
    delta_events: tuple[DeltaEvent, ...]
    session_notices: tuple[str, ...]
    prefix_reset_occurred: bool


def create_session_state(
    session_id: str,
    repo_id: str,
    *,
    context_epoch: int = 1,
) -> SessionAssemblyState:
    """Create an empty, unacknowledged initial :class:`SessionAssemblyState`."""
    empty_prefix = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX,
        blocks=(),
        ordering_key="(turn_first_added, symbol_id)",
        token_count=0,
    )
    return SessionAssemblyState(
        session_id=session_id,
        repo_id=repo_id,
        stable_prefix=empty_prefix,
        context_epoch=context_epoch,
        last_turn_index=0,
        evidence_hashes=(),
        delivered_to_model=False,
        total_prefix_resets=0,
    )


def restore_session_state(payload: str | Mapping[str, Any]) -> SessionAssemblyState:
    """Restore and validate a serialized :class:`SessionAssemblyState`."""
    try:
        if isinstance(payload, str):
            return SessionAssemblyState.from_json(payload)
        return SessionAssemblyState.from_dict(payload)
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SessionStateError(f"Corrupt or unsupported SessionAssemblyState: {exc}") from exc


def restore_or_reset_session_state(
    payload: str | Mapping[str, Any],
    *,
    fallback_session_id: str,
    repo_id: str,
) -> tuple[SessionAssemblyState, DeltaEvent | None]:
    """Attempt to restore *payload*; on corruption, recover cleanly via a fresh epoch."""
    try:
        state = restore_session_state(payload)
    except SessionStateError as exc:
        fresh = create_session_state(fallback_session_id, repo_id, context_epoch=1)
        ev = DeltaEvent(
            event_kind=DeltaEventKind.PREFIX_RESET,
            turn_index=1,
            context_epoch=1,
            reason=f"corrupt_session_recovered: {exc}",
        )
        return fresh, ev
    return state, None


def reset_session_epoch(
    state: SessionAssemblyState,
    *,
    turn_index: int,
    repo_id: str | None = None,
    reason: str = "prefix_reset",
) -> tuple[SessionAssemblyState, DeltaEvent]:
    """Reset the stable prefix and start a new incremented ``context_epoch`` (UDD-1.7-C)."""
    new_epoch = state.context_epoch + 1
    empty_prefix = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX,
        blocks=(),
        ordering_key="(turn_first_added, symbol_id)",
        token_count=0,
    )
    new_state = SessionAssemblyState(
        session_id=state.session_id,
        repo_id=repo_id or state.repo_id,
        stable_prefix=empty_prefix,
        context_epoch=new_epoch,
        last_turn_index=max(state.last_turn_index, turn_index - 1),
        evidence_hashes=(),
        delivered_to_model=False,
        total_prefix_resets=state.total_prefix_resets + 1,
    )
    event = DeltaEvent(
        event_kind=DeltaEventKind.PREFIX_RESET,
        turn_index=max(1, turn_index),
        context_epoch=new_epoch,
        reason=reason,
    )
    return new_state, event


def acknowledge_delivery(
    state: SessionAssemblyState,
    assembled: AssembledContext,
) -> SessionAssemblyState:
    """Explicitly acknowledge that *assembled* was delivered to an AI model (UDD-1).

    Filesystem reads and context generation never mutate ``stable_prefix``. Only this
    explicit acknowledgment promotes delivered Zone-2 blocks into the append-only Zone-1
    prefix for subsequent turns.
    """
    if assembled.repo_id != state.repo_id:
        raise SessionStateError(
            f"Cannot acknowledge context for repo {assembled.repo_id!r} against session "
            f"for repo {state.repo_id!r}"
        )
    if assembled.session_id is not None and assembled.session_id != state.session_id:
        raise SessionStateError(
            f"Cannot acknowledge context for session {assembled.session_id!r} against "
            f"session {state.session_id!r}"
        )

    epoch_reset = assembled.context_epoch > state.context_epoch
    base_blocks: list[ContextBlock] = (
        list(assembled.stable_zone.blocks)
        if not epoch_reset
        else list(assembled.stable_zone.blocks)
    )
    seen_ids = {b.block_id for b in base_blocks}

    # Append newly delivered Zone-2 blocks into Zone 1 (preserving original turn_first_added).
    for dyn_blk in assembled.dynamic_zone.blocks:
        promoted_id = make_block_id(
            dyn_blk.symbol_id,
            dyn_blk.tier,
            dyn_blk.content_hash,
            context_epoch=assembled.context_epoch,
        )
        if promoted_id in seen_ids:
            continue
        seen_ids.add(promoted_id)
        base_blocks.append(
            ContextBlock(
                block_id=promoted_id,
                symbol_id=dyn_blk.symbol_id,
                tier=dyn_blk.tier,
                zone=ZoneKind.STABLE_PREFIX,
                provenance=dyn_blk.provenance,
                content_hash=dyn_blk.content_hash,
                token_cost=dyn_blk.token_cost,
                turn_first_added=assembled.turn_index,
                context_epoch=assembled.context_epoch,
                supersedes_block_id=None,
                supersedes_tier=None,
            )
        )

    # Strictly append-only canonical order: (turn_first_added, symbol_id, int(tier), block_id).
    ordered_blocks = tuple(
        sorted(
            base_blocks,
            key=lambda b: (b.turn_first_added, b.symbol_id, int(b.tier), b.block_id),
        )
    )
    prefix_tokens = sum(b.token_cost for b in ordered_blocks)
    next_prefix = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX,
        blocks=ordered_blocks,
        ordering_key="(turn_first_added, symbol_id)",
        token_count=prefix_tokens,
    )

    ev_hashes: dict[str, str] = {}
    for blk in ordered_blocks:
        if blk.provenance.source_hash is not None:
            ev_hashes[blk.symbol_id] = blk.provenance.source_hash

    resets = state.total_prefix_resets + (
        1
        if epoch_reset
        or any(ev.event_kind == DeltaEventKind.PREFIX_RESET for ev in assembled.delta_events)
        else 0
    )

    return SessionAssemblyState(
        session_id=state.session_id,
        repo_id=state.repo_id,
        stable_prefix=next_prefix,
        context_epoch=assembled.context_epoch,
        last_turn_index=assembled.turn_index,
        evidence_hashes=tuple(sorted(ev_hashes.items())),
        delivered_to_model=True,
        total_prefix_resets=resets,
    )


def _check_zone1_block_validity(
    *,
    graph: CodeGraph,
    block: ContextBlock,
    hash_provider: SourceHashProvider | None,
    provider_cache: dict[tuple[str, str], tuple[str | None, str | None]],
) -> tuple[str | None, str | None]:
    """Return ``(invalidation_kind, detail)`` if *block* is deleted/stale, else ``(None, None)``."""
    sym = graph.get_symbol(block.symbol_id)
    if sym is None:
        return "deleted", "deleted_from_graph"
    sf = graph.get_source_file(sym.file_id)
    if sf is None:
        return "deleted", "source_file_removed"

    # Graph snapshot hash changed compared to what was previously delivered.
    if block.provenance.source_hash is not None and sf.content_hash != block.provenance.source_hash:
        return "stale", "graph_snapshot_hash_changed"

    # Rendered block bytes changed even within same file revision.
    current_rendered = render_symbol_block(graph, block.symbol_id, block.tier)
    if not current_rendered:
        return "deleted", "rendered_block_empty"
    if hashlib.sha256(current_rendered.encode("utf-8")).hexdigest() != block.content_hash:
        return "stale", "rendered_block_hash_changed"

    # Optional live hash verification via injected SourceHashProvider (zero disk I/O here).
    if hash_provider is not None:
        cache_key = (graph.repo_id, sf.relative_path)
        if cache_key not in provider_cache:
            try:
                live = hash_provider.get_source_hash(graph.repo_id, sf.relative_path)
            except Exception as exc:  # noqa: BLE001
                provider_cache[cache_key] = (None, f"provider_error:{exc}")
            else:
                if live is not None and not is_valid_sha256(live):
                    provider_cache[cache_key] = (None, "provider_malformed_hash")
                else:
                    provider_cache[cache_key] = (live, None)

        live_hash, err = provider_cache[cache_key]
        if err is not None:
            return "stale", err
        if live_hash is None:
            return "deleted", "missing_live_source"
        if live_hash != sf.content_hash:
            return "stale", "live_source_hash_mismatch"

    return None, None


def reconcile_two_zone_turn(
    *,
    graph: CodeGraph,
    prov_result: ProvenanceBuildResult,
    eligible_tiers: Mapping[str, ContextTier],
    prev_state: SessionAssemblyState | None,
    turn_index: int | None,
    hash_provider: SourceHashProvider | None,
    memo_tok: MemoizedBlockTokenizer,
) -> TwoZoneReconciliation:
    """Reconcile previous Zone-1 prefix with Turn *t* eligible selection (UDD-1 / UDD-1.7-A)."""
    del memo_tok
    events: list[DeltaEvent] = []
    notices: list[str] = []
    prefix_reset_occurred = False

    if prev_state is None:
        epoch = 1
        turn = turn_index if turn_index is not None else 1
        resets = 0
        prior_blocks: tuple[ContextBlock, ...] = ()
    elif prev_state.repo_id != graph.repo_id:
        turn = turn_index if turn_index is not None else prev_state.last_turn_index + 1
        reset_state, reset_ev = reset_session_epoch(
            prev_state, turn_index=turn, repo_id=graph.repo_id, reason="repository_changed"
        )
        epoch = reset_state.context_epoch
        resets = reset_state.total_prefix_resets
        prior_blocks = ()
        events.append(reset_ev)
        notices.append(f"[PREFIX_RESET: epoch={epoch} (repository_changed)]")
        prefix_reset_occurred = True
    elif not prev_state.delivered_to_model:
        # Unacknowledged previous state must NEVER enter Zone 1!
        epoch = prev_state.context_epoch
        turn = turn_index if turn_index is not None else max(1, prev_state.last_turn_index + 1)
        resets = prev_state.total_prefix_resets
        prior_blocks = ()
    else:
        epoch = prev_state.context_epoch
        turn = turn_index if turn_index is not None else prev_state.last_turn_index + 1
        resets = prev_state.total_prefix_resets
        prior_blocks = prev_state.stable_prefix.blocks

    # Step 1: Validate every previously delivered Zone-1 block against current graph & live hashes.
    provider_cache: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    retained_blocks: list[ContextBlock] = []
    invalidated_sids: set[str] = set()
    removed_sids: set[str] = set()

    for blk in prior_blocks:
        inv_kind, detail = _check_zone1_block_validity(
            graph=graph,
            block=blk,
            hash_provider=hash_provider,
            provider_cache=provider_cache,
        )
        if inv_kind == "deleted":
            removed_sids.add(blk.symbol_id)
            events.append(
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
            notices.append(f"[EVIDENCE_REMOVED: {blk.symbol_id} ({detail or 'removed'})]")
        elif inv_kind == "stale":
            invalidated_sids.add(blk.symbol_id)
            new_prov = prov_result.provenances.get(blk.symbol_id)
            events.append(
                DeltaEvent(
                    event_kind=DeltaEventKind.STALE_INVALIDATED,
                    turn_index=turn,
                    context_epoch=epoch,
                    symbol_id=blk.symbol_id,
                    previous_block_id=blk.block_id,
                    previous_tier=blk.tier,
                    previous_hash=blk.provenance.source_hash,
                    new_hash=new_prov.source_hash if new_prov is not None else None,
                    reason=detail or "stale_hash",
                )
            )
            notices.append(
                f"[STALE_EVIDENCE_INVALIDATED: {blk.provenance.relative_path} ({blk.symbol_id})]"
            )
        else:
            # Refresh freshness_status metadata only when live-verified, keeping block bytes exact.
            if (
                hash_provider is not None
                and blk.provenance.freshness_status != FreshnessStatus.VERIFIED_FRESH
            ):
                updated_prov = replace(
                    blk.provenance, freshness_status=FreshnessStatus.VERIFIED_FRESH
                )
                retained_blocks.append(replace(blk, provenance=updated_prov))
            else:
                retained_blocks.append(blk)

    # Track highest retained Zone-1 block per symbol_id for supersession & deduplication.
    highest_z1: dict[str, ContextBlock] = {}
    for blk in retained_blocks:
        cur = highest_z1.get(blk.symbol_id)
        if cur is None or blk.tier > cur.tier:
            highest_z1[blk.symbol_id] = blk

    # Step 2: Classify Turn-t eligible symbols into Zone 2 (ADDED / UPDATED / TIER_UPGRADED).
    dynamic_tiers: dict[str, ContextTier] = {}
    supersession_map: dict[str, tuple[str, ContextTier]] = {}

    for sid, target_tier in sorted(eligible_tiers.items()):
        z1_blk = highest_z1.get(sid)
        cand_prov: EvidenceProvenance | None = prov_result.provenances.get(sid)
        new_hash = cand_prov.source_hash if cand_prov is not None else None

        if z1_blk is None:
            dynamic_tiers[sid] = target_tier
            if sid in invalidated_sids:
                events.append(
                    DeltaEvent(
                        event_kind=DeltaEventKind.UPDATED,
                        turn_index=turn,
                        context_epoch=epoch,
                        symbol_id=sid,
                        new_tier=target_tier,
                        new_hash=new_hash,
                        reason="refreshed_after_invalidation",
                    )
                )
            else:
                events.append(
                    DeltaEvent(
                        event_kind=DeltaEventKind.ADDED,
                        turn_index=turn,
                        context_epoch=epoch,
                        symbol_id=sid,
                        new_tier=target_tier,
                        new_hash=new_hash,
                        reason="new_selection",
                    )
                )
        elif target_tier > z1_blk.tier:
            # UDD-1.7-A: Keep Zone-1 block intact; emit upgraded block in Zone 2 with supersession.
            dynamic_tiers[sid] = target_tier
            supersession_map[sid] = (z1_blk.block_id, z1_blk.tier)
            events.append(
                DeltaEvent(
                    event_kind=DeltaEventKind.TIER_UPGRADED,
                    turn_index=turn,
                    context_epoch=epoch,
                    symbol_id=sid,
                    previous_block_id=z1_blk.block_id,
                    previous_tier=z1_blk.tier,
                    new_tier=target_tier,
                    previous_hash=z1_blk.provenance.source_hash,
                    new_hash=new_hash,
                    reason="append_only_tier_upgrade",
                )
            )
        # Else: target_tier <= z1_blk.tier -> already covered in Zone 1, omit from Zone 2!

    return TwoZoneReconciliation(
        context_epoch=epoch,
        turn_index=turn,
        total_prefix_resets=resets,
        stable_blocks=tuple(retained_blocks),
        dynamic_tiers=dynamic_tiers,
        supersession_map=supersession_map,
        delta_events=tuple(events),
        session_notices=tuple(sorted(set(notices))),
        prefix_reset_occurred=prefix_reset_occurred,
    )
