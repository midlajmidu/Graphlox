"""Comprehensive unit tests for Phase 1.7 Stage 1.7.1 assembly models, schema, and interfaces."""

from __future__ import annotations

import hashlib
import json

import pytest

from graphlox.assembly import (
    ASSEMBLY_SCHEMA_VERSION,
    SUPPORTED_ASSEMBLY_SCHEMA_VERSIONS,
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
    canonical_json,
    canonical_sha256,
    make_block_id,
    validate_assembly_schema_version,
)
from graphlox.interfaces import ContextAssemblerInterface, SourceHashProvider
from graphlox.models import (
    SCHEMA_VERSION,
    CodeGraph,
    ConfidenceLevel,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    RelationshipType,
    ResolutionStatus,
    SelectedCandidate,
    SymbolType,
)

HASH_A = hashlib.sha256(b"source-a-v1").hexdigest()
HASH_B = hashlib.sha256(b"source-b-v1").hexdigest()
HASH_A_V2 = hashlib.sha256(b"source-a-v2").hexdigest()


def _make_provenance(
    *,
    symbol_id: str = "sym_verify",
    tier: ContextTier = ContextTier.TIER_2_SIGNATURE,
    freshness: FreshnessStatus = FreshnessStatus.SNAPSHOT_ONLY,
    reqs: tuple[str, ...] = ("r2", "r1"),
) -> EvidenceProvenance:
    return EvidenceProvenance(
        repo_id="repo_demo",
        file_id="file_service",
        relative_path="pkg/service.py",
        symbol_id=symbol_id,
        symbol_name="verify",
        qualified_name="pkg.service.AuthService.verify",
        symbol_type=SymbolType.METHOD,
        selected_tier=tier,
        start_line=10,
        end_line=25,
        source_hash=HASH_A,
        freshness_status=freshness,
        selection_provenance="seed",
        matched_requirement_ids=reqs,
    )


def _make_block(
    *,
    symbol_id: str = "sym_verify",
    tier: ContextTier = ContextTier.TIER_2_SIGNATURE,
    zone: ZoneKind = ZoneKind.STABLE_PREFIX,
    content_hash: str = HASH_A,
    epoch: int = 1,
    supersedes_block_id: str | None = None,
    supersedes_tier: ContextTier | None = None,
) -> ContextBlock:
    prov = _make_provenance(symbol_id=symbol_id, tier=tier)
    blk_id = make_block_id(symbol_id, tier, content_hash, context_epoch=epoch)
    return ContextBlock(
        block_id=blk_id,
        symbol_id=symbol_id,
        tier=tier,
        zone=zone,
        provenance=prov,
        content_hash=content_hash,
        token_cost=42,
        turn_first_added=1,
        context_epoch=epoch,
        supersedes_block_id=supersedes_block_id,
        supersedes_tier=supersedes_tier,
    )


def test_enums_and_schema_version_contracts() -> None:
    assert ASSEMBLY_SCHEMA_VERSION == "1.0"
    assert ASSEMBLY_SCHEMA_VERSION in SUPPORTED_ASSEMBLY_SCHEMA_VERSIONS
    assert validate_assembly_schema_version("1.0") == "1.0"

    assert {m.value for m in AssemblyMode} == {"fresh_render", "two_zone_append_only"}
    assert {z.value for z in ZoneKind} == {"stable_prefix", "dynamic_delta"}
    assert {e.value for e in DeltaEventKind} == {
        "added",
        "updated",
        "tier_upgraded",
        "stale_invalidated",
        "removed",
        "prefix_reset",
        "notice_added",
    }
    assert {f.value for f in FreshnessStatus} == {
        "verified_fresh",
        "stale",
        "snapshot_only",
        "missing_source",
        "verification_failed",
    }

    for bad_version in ("", "0.9", "2.0", "invalid"):
        with pytest.raises(ValueError, match="Unsupported assembly schema_version"):
            validate_assembly_schema_version(bad_version)


def test_assembly_config_validation_and_round_trip() -> None:
    cfg = AssemblyConfig(
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        token_budget=2048,
        include_edges=True,
        include_provenance_headers=True,
        include_notices=True,
        reset_prefix_on_overflow=True,
    )
    assert AssemblyConfig.from_dict(cfg.to_dict()) == cfg

    # UDD-1.7-C: TWO_ZONE_APPEND_ONLY forbids disabling prefix reset on overflow.
    with pytest.raises(ValueError, match="UDD-1.7-C"):
        AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, reset_prefix_on_overflow=False)

    # FRESH_RENDER allows reset_prefix_on_overflow=False.
    fresh_cfg = AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, reset_prefix_on_overflow=False)
    assert AssemblyConfig.from_dict(fresh_cfg.to_dict()) == fresh_cfg

    with pytest.raises(ValueError, match="token_budget"):
        AssemblyConfig(token_budget=0)

    bad_dict = cfg.to_dict()
    bad_dict["schema_version"] = "9.9"
    with pytest.raises(ValueError, match="Unsupported assembly schema_version"):
        AssemblyConfig.from_dict(bad_dict)


def test_evidence_provenance_validation_snapshot_freshness_and_normalization() -> None:
    prov = _make_provenance(reqs=("r3", "r1", "r3", "r2"))
    # Default freshness without a live SourceHashProvider is SNAPSHOT_ONLY (UDD-1.7-D).
    assert prov.freshness_status == FreshnessStatus.SNAPSHOT_ONLY
    # Requirement IDs are deterministically sorted and deduplicated.
    assert prov.matched_requirement_ids == ("r1", "r2", "r3")
    assert EvidenceProvenance.from_dict(prov.to_dict()) == prov

    # Rejects path escape, bad hash, half-specified line range, and EXCLUDED tier.
    with pytest.raises(ValueError, match="escapes repository root"):
        EvidenceProvenance(
            repo_id="r",
            file_id="f",
            relative_path="../secret.py",
            symbol_id="s",
            symbol_name="x",
            symbol_type=SymbolType.FUNCTION,
            selected_tier=ContextTier.TIER_1_SUMMARY,
        )
    with pytest.raises(ValueError, match="start_line and end_line"):
        EvidenceProvenance(
            repo_id="r",
            file_id="f",
            relative_path="a.py",
            symbol_id="s",
            symbol_name="x",
            symbol_type=SymbolType.FUNCTION,
            selected_tier=ContextTier.TIER_1_SUMMARY,
            start_line=5,
            end_line=None,
        )
    with pytest.raises(ValueError, match="end_line"):
        EvidenceProvenance(
            repo_id="r",
            file_id="f",
            relative_path="a.py",
            symbol_id="s",
            symbol_name="x",
            symbol_type=SymbolType.FUNCTION,
            selected_tier=ContextTier.TIER_1_SUMMARY,
            start_line=10,
            end_line=5,
        )
    with pytest.raises(ValueError, match="source_hash"):
        EvidenceProvenance(
            repo_id="r",
            file_id="f",
            relative_path="a.py",
            symbol_id="s",
            symbol_name="x",
            symbol_type=SymbolType.FUNCTION,
            selected_tier=ContextTier.TIER_1_SUMMARY,
            source_hash="not-a-sha256",
        )
    with pytest.raises(ValueError, match="EXCLUDED"):
        EvidenceProvenance(
            repo_id="r",
            file_id="f",
            relative_path="a.py",
            symbol_id="s",
            symbol_name="x",
            symbol_type=SymbolType.FUNCTION,
            selected_tier=ContextTier.EXCLUDED,
        )


def test_context_block_supersession_metadata_and_canonical_identity() -> None:
    # Original Tier-2 block in Zone 1.
    b_t2 = _make_block(tier=ContextTier.TIER_2_SIGNATURE, zone=ZoneKind.STABLE_PREFIX)
    assert not b_t2.is_superseding

    # UDD-1.7-A: Tier-3 upgrade lives in Zone 2 with explicit supersession of b_t2.
    b_t3 = _make_block(
        tier=ContextTier.TIER_3_FULL_CODE,
        zone=ZoneKind.DYNAMIC_DELTA,
        supersedes_block_id=b_t2.block_id,
        supersedes_tier=ContextTier.TIER_2_SIGNATURE,
    )
    assert b_t3.is_superseding
    assert b_t3.supersedes_block_id == b_t2.block_id
    assert b_t3.supersedes_tier == ContextTier.TIER_2_SIGNATURE
    assert ContextBlock.from_dict(b_t3.to_dict()) == b_t3

    # Canonical identity hash is deterministic SHA-256 and independent of Python hash().
    assert (
        b_t3.canonical_identity_hash()
        == ContextBlock.from_dict(b_t3.to_dict()).canonical_identity_hash()
    )
    assert len(b_t3.canonical_identity_hash()) == 64

    # Invalid supersession cases:
    # 1. Superseding block cannot be placed in STABLE_PREFIX.
    with pytest.raises(ValueError, match="DYNAMIC_DELTA"):
        _make_block(
            tier=ContextTier.TIER_3_FULL_CODE,
            zone=ZoneKind.STABLE_PREFIX,
            supersedes_block_id=b_t2.block_id,
            supersedes_tier=ContextTier.TIER_2_SIGNATURE,
        )
    # 2. supersedes_tier must be strictly < tier (no silent downgrade).
    with pytest.raises(ValueError, match="must be < tier"):
        _make_block(
            tier=ContextTier.TIER_2_SIGNATURE,
            zone=ZoneKind.DYNAMIC_DELTA,
            supersedes_block_id=b_t3.block_id,
            supersedes_tier=ContextTier.TIER_3_FULL_CODE,
        )
    # 3. Supersession fields must be paired.
    with pytest.raises(ValueError, match="both be set"):
        _make_block(
            tier=ContextTier.TIER_3_FULL_CODE,
            zone=ZoneKind.DYNAMIC_DELTA,
            supersedes_block_id=b_t2.block_id,
            supersedes_tier=None,
        )
    # 4. Self-supersession rejected.
    with pytest.raises(ValueError, match="cannot equal block_id"):
        _make_block(
            tier=ContextTier.TIER_3_FULL_CODE,
            zone=ZoneKind.DYNAMIC_DELTA,
            supersedes_block_id=make_block_id(
                "sym_verify", ContextTier.TIER_3_FULL_CODE, HASH_A, context_epoch=1
            ),
            supersedes_tier=ContextTier.TIER_2_SIGNATURE,
        )


def test_edge_record_delta_event_and_prefix_reset_epoch() -> None:
    edge = EdgeRecord(
        source_symbol_id="sym_verify",
        target_symbol_id="sym_normalize",
        relation_type=RelationshipType.CALLS,
        confidence_level=ConfidenceLevel.EXTRACTED,
        resolution_status=ResolutionStatus.RESOLVED,
        provenance="ast",
        source_location="pkg/service.py:18",
    )
    assert EdgeRecord.from_dict(edge.to_dict()) == edge

    ev_upgrade = DeltaEvent(
        event_kind=DeltaEventKind.TIER_UPGRADED,
        turn_index=2,
        context_epoch=1,
        symbol_id="sym_verify",
        previous_block_id="blk_old",
        new_block_id="blk_new",
        previous_tier=ContextTier.TIER_2_SIGNATURE,
        new_tier=ContextTier.TIER_3_FULL_CODE,
        previous_hash=HASH_A,
        new_hash=HASH_A,
        reason="adco_tier_upgrade",
    )
    assert DeltaEvent.from_dict(ev_upgrade.to_dict()) == ev_upgrade

    # UDD-1.7-C: PREFIX_RESET does not require symbol_id and tracks the new context_epoch.
    ev_reset = DeltaEvent(
        event_kind=DeltaEventKind.PREFIX_RESET,
        turn_index=4,
        context_epoch=2,
        reason="prefix_overflow",
    )
    assert DeltaEvent.from_dict(ev_reset.to_dict()) == ev_reset

    # Non-reset/non-notice events require symbol_id.
    with pytest.raises(ValueError, match="symbol_id is required"):
        DeltaEvent(event_kind=DeltaEventKind.ADDED, turn_index=1, context_epoch=1)

    # TIER_UPGRADED rejects non-increasing tiers.
    with pytest.raises(ValueError, match="new_tier"):
        DeltaEvent(
            event_kind=DeltaEventKind.TIER_UPGRADED,
            turn_index=2,
            context_epoch=1,
            symbol_id="sym_verify",
            previous_tier=ContextTier.TIER_2_SIGNATURE,
            new_tier=ContextTier.TIER_2_SIGNATURE,
        )


def test_zone_payload_session_state_and_assembled_context_serialization() -> None:
    b_stable = _make_block(
        symbol_id="sym_verify",
        tier=ContextTier.TIER_2_SIGNATURE,
        zone=ZoneKind.STABLE_PREFIX,
        content_hash=HASH_A,
        epoch=2,
    )
    b_dynamic = _make_block(
        symbol_id="sym_verify",
        tier=ContextTier.TIER_3_FULL_CODE,
        zone=ZoneKind.DYNAMIC_DELTA,
        content_hash=HASH_A,
        epoch=2,
        supersedes_block_id=b_stable.block_id,
        supersedes_tier=ContextTier.TIER_2_SIGNATURE,
    )
    z1 = ZonePayload(
        zone=ZoneKind.STABLE_PREFIX,
        blocks=(b_stable,),
        ordering_key="(turn_first_added, symbol_id)",
        token_count=42,
    )
    z2 = ZonePayload(
        zone=ZoneKind.DYNAMIC_DELTA,
        blocks=(b_dynamic,),
        ordering_key="(relative_path, start_line, symbol_id)",
        token_count=90,
    )

    # Zone mismatch and duplicate block_id rejected.
    with pytest.raises(ValueError, match="expected 'stable_prefix'"):
        ZonePayload(zone=ZoneKind.STABLE_PREFIX, blocks=(b_dynamic,))
    with pytest.raises(ValueError, match="Duplicate block_id"):
        ZonePayload(zone=ZoneKind.STABLE_PREFIX, blocks=(b_stable, b_stable))

    # SessionAssemblyState normalizes evidence_hashes deterministically regardless of input order.
    s1 = SessionAssemblyState(
        session_id="sess_01",
        repo_id="repo_demo",
        stable_prefix=z1,
        context_epoch=2,
        last_turn_index=3,
        evidence_hashes=(("sym_z", HASH_B), ("sym_a", HASH_A)),
        delivered_to_model=True,
        total_prefix_resets=1,
    )
    s2 = SessionAssemblyState(
        session_id="sess_01",
        repo_id="repo_demo",
        stable_prefix=z1,
        context_epoch=2,
        last_turn_index=3,
        evidence_hashes=(("sym_a", HASH_A), ("sym_z", HASH_B)),
        delivered_to_model=True,
        total_prefix_resets=1,
    )
    assert s1.to_json() == s2.to_json()
    assert s1.canonical_state_hash() == s2.canonical_state_hash()
    assert SessionAssemblyState.from_json(s1.to_json()) == s1

    # AssembledContext full serialization round-trip + deterministic JSON + coverage invariants.
    edge = EdgeRecord("sym_verify", "sym_helper", RelationshipType.CALLS)
    ev_reset = DeltaEvent(
        DeltaEventKind.PREFIX_RESET, turn_index=3, context_epoch=2, reason="overflow"
    )
    ctx = AssembledContext(
        assembly_mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        repo_id="repo_demo",
        session_id="sess_01",
        context_epoch=2,
        turn_index=3,
        stable_zone=z1,
        dynamic_zone=z2,
        edges=(edge,),
        notices=("[UNRESOLVED_EXPLICIT_REQUIREMENT: missing_fn (not found in graph)]",),
        unresolved_explicit_requirements=("missing_fn",),
        in_band_omitted_dependencies=(),
        out_of_band_omitted_dependencies=(OmittedDependency("sym_x", "sym_y", "budget"),),
        delta_events=(ev_reset,),
        token_budget=250,
        total_tokens=160,
        stable_zone_tokens=42,
        dynamic_zone_tokens=90,
        notice_tokens=18,
        tokenizer_id="tiktoken:0.14.0:cl100k_base",
        matchable_coverage=0.95,
        total_coverage=0.75,
    )
    assert ctx.within_budget
    assert not ctx.all_explicit_requirements_resolved
    raw_json = ctx.to_json()
    assert AssembledContext.from_json(raw_json) == ctx
    assert AssembledContext.from_dict(ctx.to_dict()) == ctx
    # Canonical JSON has sorted keys.
    parsed = json.loads(raw_json)
    assert list(parsed.keys()) == sorted(parsed.keys())

    # Rejects total_tokens > token_budget, total_coverage >= 1.0 with unresolved explicit reqs,
    # and unsupported schema_version on deserialization.
    with pytest.raises(ValueError, match="exceeds token_budget"):
        AssembledContext(
            assembly_mode=AssemblyMode.FRESH_RENDER,
            repo_id="repo_demo",
            context_epoch=1,
            turn_index=1,
            stable_zone=z1,
            dynamic_zone=z2,
            token_budget=100,
            total_tokens=101,
        )
    with pytest.raises(ValueError, match="total_coverage must be < 1.0"):
        AssembledContext(
            assembly_mode=AssemblyMode.FRESH_RENDER,
            repo_id="repo_demo",
            context_epoch=1,
            turn_index=1,
            stable_zone=z1,
            dynamic_zone=z2,
            token_budget=200,
            total_tokens=100,
            unresolved_explicit_requirements=("missing_fn",),
            matchable_coverage=1.0,
            total_coverage=1.0,
        )
    bad_ctx = ctx.to_dict()
    bad_ctx["schema_version"] = "2.0"
    with pytest.raises(ValueError, match="Unsupported assembly schema_version"):
        AssembledContext.from_dict(bad_ctx)

    with pytest.raises(ValueError, match="must decode to an object"):
        AssembledContext.from_json("[]")
    with pytest.raises(ValueError, match="must decode to an object"):
        SessionAssemblyState.from_json("[]")


def test_protocols_and_existing_model_backward_compatibility() -> None:
    # Structural conformance for SourceHashProvider (UDD-1.7-D) and ContextAssemblerInterface.
    class _InMemoryHashProvider:
        def __init__(self, hashes: dict[tuple[str, str], str]) -> None:
            self._hashes = hashes

        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            return self._hashes.get((repo_id, relative_path))

    class _DummyAssembler:
        def assemble(
            self,
            graph: CodeGraph,
            selection: ContextSelection,
            config: AssemblyConfig,
            *,
            session_state: SessionAssemblyState | None = None,
            hash_provider: SourceHashProvider | None = None,
        ) -> AssembledContext:
            del graph, selection, session_state, hash_provider
            return AssembledContext(
                assembly_mode=config.mode,
                repo_id="repo_demo",
                context_epoch=1,
                turn_index=1,
                stable_zone=ZonePayload(zone=ZoneKind.STABLE_PREFIX),
                dynamic_zone=ZonePayload(zone=ZoneKind.DYNAMIC_DELTA),
                token_budget=config.token_budget,
                total_tokens=0,
            )

    provider = _InMemoryHashProvider({("repo_demo", "pkg/service.py"): HASH_A_V2})
    assert isinstance(provider, SourceHashProvider)
    assert provider.get_source_hash("repo_demo", "pkg/service.py") == HASH_A_V2
    assert provider.get_source_hash("repo_demo", "missing.py") is None
    assert not isinstance(object(), SourceHashProvider)

    assembler = _DummyAssembler()
    assert isinstance(assembler, ContextAssemblerInterface)
    assert not isinstance(object(), ContextAssemblerInterface)

    # Canonical SHA-256 helper is key-order invariant.
    assert canonical_json({"b": 2, "a": 1}) == '{"a":1,"b":2}'
    assert canonical_sha256({"b": 2, "a": 1}) == canonical_sha256({"a": 1, "b": 2})

    # Backward compatibility: core ContextSelection and SCHEMA_VERSION remain untouched.
    sel = ContextSelection(
        token_budget=200,
        estimated_token_cost=50,
        selected_candidates=(
            SelectedCandidate("c1", "sym_verify", ContextTier.TIER_2_SIGNATURE, 50),
        ),
        matchable_coverage=0.8,
        total_coverage=0.8,
    )
    assert sel.schema_version == SCHEMA_VERSION
    assert ContextSelection.from_dict(sel.to_dict()) == sel
