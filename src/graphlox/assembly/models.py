"""Canonical data models, enums, and deterministic serialization for Phase 1.7 context assembly.

Stage 1.7.1 scope: data models, validation, schema versioning, and canonical serialization
contracts only. Rendering, provenance extraction, two-zone state transitions, and budget
enforcement belong to Stages 1.7.2–1.7.5.

Approved design decisions encoded in these contracts:
- UDD-1.7-A: Append-only tier upgrades via explicit supersession metadata on Zone 2 blocks.
- UDD-1.7-B: Canonical section order (Static banner -> Zone 1 -> Turn notices -> Zone 2).
- UDD-1.7-C: Explicit ``PREFIX_RESET`` and incremented ``context_epoch`` on prefix overflow.
- UDD-1.7-D: Freshness status explicitly distinguishes live-verified vs. ``SNAPSHOT_ONLY``.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from graphlox.models.context import OmittedDependency
from graphlox.models.enums import (
    ConfidenceLevel,
    ContextTier,
    RelationshipType,
    ResolutionStatus,
    SymbolType,
)
from graphlox.models.repository import is_valid_sha256, normalize_relative_path

ASSEMBLY_SCHEMA_VERSION = "1.0"
SUPPORTED_ASSEMBLY_SCHEMA_VERSIONS: frozenset[str] = frozenset({ASSEMBLY_SCHEMA_VERSION})


def validate_assembly_schema_version(version: str) -> str:
    """Validate that *version* is a supported assembly schema version."""
    if not isinstance(version, str) or version not in SUPPORTED_ASSEMBLY_SCHEMA_VERSIONS:
        supported = ", ".join(sorted(SUPPORTED_ASSEMBLY_SCHEMA_VERSIONS))
        raise ValueError(
            f"Unsupported assembly schema_version {version!r}; supported versions: {supported}"
        )
    return version


def canonical_json(payload: Mapping[str, Any]) -> str:
    """Serialize *payload* to deterministic, compact, key-sorted JSON."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(payload: Mapping[str, Any]) -> str:
    """Compute a deterministic lowercase SHA-256 hex digest over *payload*'s canonical JSON."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def make_block_id(
    symbol_id: str,
    tier: ContextTier,
    content_hash: str,
    context_epoch: int = 1,
) -> str:
    """Derive a deterministic, cross-process stable block identifier."""
    if not symbol_id or not symbol_id.strip():
        raise ValueError("symbol_id must be non-empty")
    if tier == ContextTier.EXCLUDED:
        raise ValueError("ContextBlock tier cannot be ContextTier.EXCLUDED")
    if not is_valid_sha256(content_hash):
        raise ValueError(f"content_hash must be valid SHA-256 hex, got: {content_hash!r}")
    if context_epoch < 1:
        raise ValueError(f"context_epoch must be >= 1, got: {context_epoch}")
    digest = canonical_sha256(
        {
            "context_epoch": context_epoch,
            "content_hash": content_hash,
            "symbol_id": symbol_id,
            "tier": int(tier),
        }
    )[:16]
    return f"blk_{digest}"


class AssemblyMode(StrEnum):
    """Supported context assembly modes (ADCO v1.1 §6 & §9)."""

    FRESH_RENDER = "fresh_render"
    TWO_ZONE_APPEND_ONLY = "two_zone_append_only"


class ZoneKind(StrEnum):
    """Canonical context zone kinds (UDD-1 / UDD-1.7-B)."""

    STABLE_PREFIX = "stable_prefix"
    DYNAMIC_DELTA = "dynamic_delta"


class DeltaEventKind(StrEnum):
    """Deterministic state-transition event kinds between consecutive assembly turns."""

    ADDED = "added"
    UPDATED = "updated"
    TIER_UPGRADED = "tier_upgraded"
    STALE_INVALIDATED = "stale_invalidated"
    REMOVED = "removed"
    PREFIX_RESET = "prefix_reset"
    NOTICE_ADDED = "notice_added"


class FreshnessStatus(StrEnum):
    """Evidence freshness status relative to the live workspace (UDD-1.7-D)."""

    VERIFIED_FRESH = "verified_fresh"
    STALE = "stale"
    SNAPSHOT_ONLY = "snapshot_only"
    MISSING_SOURCE = "missing_source"
    VERIFICATION_FAILED = "verification_failed"


@dataclass(frozen=True, slots=True)
class AssemblyConfig:
    """Validated configuration contract for Phase 1.7 context assembly."""

    mode: AssemblyMode = AssemblyMode.TWO_ZONE_APPEND_ONLY
    token_budget: int = 4096
    include_edges: bool = True
    include_provenance_headers: bool = True
    include_notices: bool = True
    reset_prefix_on_overflow: bool = True
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not isinstance(self.mode, AssemblyMode):
            raise ValueError(f"mode must be an AssemblyMode, got: {self.mode!r}")
        if self.token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {self.token_budget}")
        if self.mode == AssemblyMode.TWO_ZONE_APPEND_ONLY and not self.reset_prefix_on_overflow:
            raise ValueError(
                "UDD-1.7-C requires reset_prefix_on_overflow=True for TWO_ZONE_APPEND_ONLY mode"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mode": self.mode.value,
            "token_budget": self.token_budget,
            "include_edges": self.include_edges,
            "include_provenance_headers": self.include_provenance_headers,
            "include_notices": self.include_notices,
            "reset_prefix_on_overflow": self.reset_prefix_on_overflow,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AssemblyConfig:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            mode=AssemblyMode(str(data["mode"])),
            token_budget=int(data["token_budget"]),
            include_edges=bool(data.get("include_edges", True)),
            include_provenance_headers=bool(data.get("include_provenance_headers", True)),
            include_notices=bool(data.get("include_notices", True)),
            reset_prefix_on_overflow=bool(data.get("reset_prefix_on_overflow", True)),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class EvidenceProvenance:
    """Verified repository origin and freshness metadata for a context evidence block."""

    repo_id: str
    file_id: str
    relative_path: str
    symbol_id: str
    symbol_name: str
    symbol_type: SymbolType
    selected_tier: ContextTier
    qualified_name: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    source_hash: str | None = None
    freshness_status: FreshnessStatus = FreshnessStatus.SNAPSHOT_ONLY
    selection_provenance: str | None = None
    matched_requirement_ids: tuple[str, ...] = ()
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        for field_name, value in (
            ("repo_id", self.repo_id),
            ("file_id", self.file_id),
            ("symbol_id", self.symbol_id),
            ("symbol_name", self.symbol_name),
        ):
            if not value or not value.strip():
                raise ValueError(f"{field_name} must be non-empty")
        object.__setattr__(self, "relative_path", normalize_relative_path(self.relative_path))
        if not isinstance(self.symbol_type, SymbolType):
            raise ValueError(f"symbol_type must be a SymbolType, got: {self.symbol_type!r}")
        if self.selected_tier == ContextTier.EXCLUDED:
            raise ValueError("EvidenceProvenance selected_tier cannot be ContextTier.EXCLUDED")
        if (self.start_line is None) != (self.end_line is None):
            raise ValueError("start_line and end_line must either both be set or both be None")
        if self.start_line is not None and self.end_line is not None:
            if self.start_line < 1:
                raise ValueError(f"start_line must be >= 1, got: {self.start_line}")
            if self.end_line < self.start_line:
                raise ValueError(
                    f"end_line ({self.end_line}) cannot be < start_line ({self.start_line})"
                )
        if self.source_hash is not None and not is_valid_sha256(self.source_hash):
            raise ValueError(
                f"source_hash must be a valid 64-char lowercase SHA-256 hex digest, got: "
                f"{self.source_hash!r}"
            )
        if not isinstance(self.freshness_status, FreshnessStatus):
            raise ValueError(
                f"freshness_status must be a FreshnessStatus, got: {self.freshness_status!r}"
            )
        normalized_reqs = tuple(sorted({r.strip() for r in self.matched_requirement_ids if r}))
        object.__setattr__(self, "matched_requirement_ids", normalized_reqs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "repo_id": self.repo_id,
            "file_id": self.file_id,
            "relative_path": self.relative_path,
            "symbol_id": self.symbol_id,
            "symbol_name": self.symbol_name,
            "qualified_name": self.qualified_name,
            "symbol_type": self.symbol_type.value,
            "selected_tier": int(self.selected_tier),
            "start_line": self.start_line,
            "end_line": self.end_line,
            "source_hash": self.source_hash,
            "freshness_status": self.freshness_status.value,
            "selection_provenance": self.selection_provenance,
            "matched_requirement_ids": list(self.matched_requirement_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvidenceProvenance:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            repo_id=str(data["repo_id"]),
            file_id=str(data["file_id"]),
            relative_path=str(data["relative_path"]),
            symbol_id=str(data["symbol_id"]),
            symbol_name=str(data["symbol_name"]),
            qualified_name=(
                str(data["qualified_name"]) if data.get("qualified_name") is not None else None
            ),
            symbol_type=SymbolType(str(data["symbol_type"])),
            selected_tier=ContextTier(int(data["selected_tier"])),
            start_line=int(data["start_line"]) if data.get("start_line") is not None else None,
            end_line=int(data["end_line"]) if data.get("end_line") is not None else None,
            source_hash=(str(data["source_hash"]) if data.get("source_hash") is not None else None),
            freshness_status=FreshnessStatus(
                str(data.get("freshness_status", FreshnessStatus.SNAPSHOT_ONLY.value))
            ),
            selection_provenance=(
                str(data["selection_provenance"])
                if data.get("selection_provenance") is not None
                else None
            ),
            matched_requirement_ids=tuple(str(r) for r in data.get("matched_requirement_ids", ())),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class ContextBlock:
    """Structured evidence block contract (data only; rendering belongs to Stage 1.7.2)."""

    block_id: str
    symbol_id: str
    tier: ContextTier
    zone: ZoneKind
    provenance: EvidenceProvenance
    content_hash: str
    token_cost: int = 0
    turn_first_added: int = 1
    context_epoch: int = 1
    supersedes_block_id: str | None = None
    supersedes_tier: ContextTier | None = None
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not self.block_id or not self.block_id.strip():
            raise ValueError("block_id must be non-empty")
        if not self.symbol_id or not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if self.symbol_id != self.provenance.symbol_id:
            raise ValueError("ContextBlock.symbol_id must match provenance.symbol_id")
        if self.tier == ContextTier.EXCLUDED:
            raise ValueError("ContextBlock.tier cannot be ContextTier.EXCLUDED")
        if self.tier != self.provenance.selected_tier:
            raise ValueError("ContextBlock.tier must match provenance.selected_tier")
        if not isinstance(self.zone, ZoneKind):
            raise ValueError(f"zone must be a ZoneKind, got: {self.zone!r}")
        if not is_valid_sha256(self.content_hash):
            raise ValueError(f"content_hash must be valid SHA-256 hex, got: {self.content_hash!r}")
        if self.token_cost < 0:
            raise ValueError(f"token_cost must be >= 0, got: {self.token_cost}")
        if self.turn_first_added < 1:
            raise ValueError(f"turn_first_added must be >= 1, got: {self.turn_first_added}")
        if self.context_epoch < 1:
            raise ValueError(f"context_epoch must be >= 1, got: {self.context_epoch}")

        # UDD-1.7-A: explicit supersession metadata for append-only tier upgrades.
        if (self.supersedes_block_id is None) != (self.supersedes_tier is None):
            raise ValueError(
                "supersedes_block_id and supersedes_tier must both be set or both be None"
            )
        if self.supersedes_block_id is not None and self.supersedes_tier is not None:
            if not self.supersedes_block_id.strip():
                raise ValueError("supersedes_block_id must be non-empty when set")
            if self.supersedes_block_id == self.block_id:
                raise ValueError("supersedes_block_id cannot equal block_id")
            if self.supersedes_tier == ContextTier.EXCLUDED:
                raise ValueError("supersedes_tier cannot be ContextTier.EXCLUDED")
            if self.supersedes_tier >= self.tier:
                raise ValueError(
                    f"supersedes_tier ({self.supersedes_tier}) must be < tier ({self.tier})"
                )
            if self.zone != ZoneKind.DYNAMIC_DELTA:
                raise ValueError("Superseding tier-upgrade blocks must reside in DYNAMIC_DELTA")

    @property
    def is_superseding(self) -> bool:
        """Return True iff this block explicitly supersedes an earlier Zone-1 tier."""
        return self.supersedes_block_id is not None

    def canonical_identity_hash(self) -> str:
        """Return deterministic SHA-256 digest of this block's canonical representation."""
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "block_id": self.block_id,
            "symbol_id": self.symbol_id,
            "tier": int(self.tier),
            "zone": self.zone.value,
            "provenance": self.provenance.to_dict(),
            "content_hash": self.content_hash,
            "token_cost": self.token_cost,
            "turn_first_added": self.turn_first_added,
            "context_epoch": self.context_epoch,
            "supersedes_block_id": self.supersedes_block_id,
            "supersedes_tier": (
                int(self.supersedes_tier) if self.supersedes_tier is not None else None
            ),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextBlock:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            block_id=str(data["block_id"]),
            symbol_id=str(data["symbol_id"]),
            tier=ContextTier(int(data["tier"])),
            zone=ZoneKind(str(data["zone"])),
            provenance=EvidenceProvenance.from_dict(data["provenance"]),
            content_hash=str(data["content_hash"]),
            token_cost=int(data.get("token_cost", 0)),
            turn_first_added=int(data.get("turn_first_added", 1)),
            context_epoch=int(data.get("context_epoch", 1)),
            supersedes_block_id=(
                str(data["supersedes_block_id"])
                if data.get("supersedes_block_id") is not None
                else None
            ),
            supersedes_tier=(
                ContextTier(int(data["supersedes_tier"]))
                if data.get("supersedes_tier") is not None
                else None
            ),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class EdgeRecord:
    """Preserved repository graph relationship included in assembled context."""

    source_symbol_id: str
    target_symbol_id: str
    relation_type: RelationshipType
    confidence_level: ConfidenceLevel = ConfidenceLevel.EXTRACTED
    resolution_status: ResolutionStatus = ResolutionStatus.RESOLVED
    provenance: str = "ast"
    source_location: str | None = None
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not self.source_symbol_id or not self.source_symbol_id.strip():
            raise ValueError("source_symbol_id must be non-empty")
        if not self.target_symbol_id or not self.target_symbol_id.strip():
            raise ValueError("target_symbol_id must be non-empty")
        if not isinstance(self.relation_type, RelationshipType):
            raise ValueError(f"relation_type must be RelationshipType, got: {self.relation_type!r}")
        if not isinstance(self.confidence_level, ConfidenceLevel):
            raise ValueError(
                f"confidence_level must be ConfidenceLevel, got: {self.confidence_level!r}"
            )
        if not isinstance(self.resolution_status, ResolutionStatus):
            raise ValueError(
                f"resolution_status must be ResolutionStatus, got: {self.resolution_status!r}"
            )
        if not self.provenance or not self.provenance.strip():
            raise ValueError("provenance must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_symbol_id": self.source_symbol_id,
            "target_symbol_id": self.target_symbol_id,
            "relation_type": self.relation_type.value,
            "confidence_level": self.confidence_level.value,
            "resolution_status": self.resolution_status.value,
            "provenance": self.provenance,
            "source_location": self.source_location,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EdgeRecord:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            source_symbol_id=str(data["source_symbol_id"]),
            target_symbol_id=str(data["target_symbol_id"]),
            relation_type=RelationshipType(str(data["relation_type"])),
            confidence_level=ConfidenceLevel(
                str(data.get("confidence_level", ConfidenceLevel.EXTRACTED.value))
            ),
            resolution_status=ResolutionStatus(
                str(data.get("resolution_status", ResolutionStatus.RESOLVED.value))
            ),
            provenance=str(data.get("provenance", "ast")),
            source_location=(
                str(data["source_location"]) if data.get("source_location") is not None else None
            ),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class DeltaEvent:
    """Deterministic change record between consecutive context assembly turns."""

    event_kind: DeltaEventKind
    turn_index: int
    context_epoch: int
    symbol_id: str | None = None
    previous_block_id: str | None = None
    new_block_id: str | None = None
    previous_tier: ContextTier | None = None
    new_tier: ContextTier | None = None
    previous_hash: str | None = None
    new_hash: str | None = None
    reason: str = ""
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not isinstance(self.event_kind, DeltaEventKind):
            raise ValueError(f"event_kind must be DeltaEventKind, got: {self.event_kind!r}")
        if self.turn_index < 1:
            raise ValueError(f"turn_index must be >= 1, got: {self.turn_index}")
        if self.context_epoch < 1:
            raise ValueError(f"context_epoch must be >= 1, got: {self.context_epoch}")
        if self.event_kind not in (DeltaEventKind.PREFIX_RESET, DeltaEventKind.NOTICE_ADDED):
            if not self.symbol_id or not self.symbol_id.strip():
                raise ValueError(f"symbol_id is required for event_kind={self.event_kind.value}")
        if self.previous_hash is not None and not is_valid_sha256(self.previous_hash):
            raise ValueError(f"previous_hash must be valid SHA-256, got: {self.previous_hash!r}")
        if self.new_hash is not None and not is_valid_sha256(self.new_hash):
            raise ValueError(f"new_hash must be valid SHA-256, got: {self.new_hash!r}")
        if self.event_kind == DeltaEventKind.TIER_UPGRADED:
            if self.previous_tier is None or self.new_tier is None:
                raise ValueError("TIER_UPGRADED requires both previous_tier and new_tier")
            if self.new_tier <= self.previous_tier:
                raise ValueError(
                    f"TIER_UPGRADED requires new_tier ({self.new_tier}) > "
                    f"previous_tier ({self.previous_tier})"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_kind": self.event_kind.value,
            "turn_index": self.turn_index,
            "context_epoch": self.context_epoch,
            "symbol_id": self.symbol_id,
            "previous_block_id": self.previous_block_id,
            "new_block_id": self.new_block_id,
            "previous_tier": int(self.previous_tier) if self.previous_tier is not None else None,
            "new_tier": int(self.new_tier) if self.new_tier is not None else None,
            "previous_hash": self.previous_hash,
            "new_hash": self.new_hash,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeltaEvent:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            event_kind=DeltaEventKind(str(data["event_kind"])),
            turn_index=int(data["turn_index"]),
            context_epoch=int(data["context_epoch"]),
            symbol_id=str(data["symbol_id"]) if data.get("symbol_id") is not None else None,
            previous_block_id=(
                str(data["previous_block_id"])
                if data.get("previous_block_id") is not None
                else None
            ),
            new_block_id=(
                str(data["new_block_id"]) if data.get("new_block_id") is not None else None
            ),
            previous_tier=(
                ContextTier(int(data["previous_tier"]))
                if data.get("previous_tier") is not None
                else None
            ),
            new_tier=(
                ContextTier(int(data["new_tier"])) if data.get("new_tier") is not None else None
            ),
            previous_hash=(
                str(data["previous_hash"]) if data.get("previous_hash") is not None else None
            ),
            new_hash=str(data["new_hash"]) if data.get("new_hash") is not None else None,
            reason=str(data.get("reason", "")),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class ZonePayload:
    """Structured contents and canonical identity hash for one assembly zone."""

    zone: ZoneKind
    blocks: tuple[ContextBlock, ...] = ()
    ordering_key: str = ""
    token_count: int = 0
    content_hash: str = ""
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not isinstance(self.zone, ZoneKind):
            raise ValueError(f"zone must be ZoneKind, got: {self.zone!r}")
        if self.token_count < 0:
            raise ValueError(f"token_count must be >= 0, got: {self.token_count}")
        seen_ids: set[str] = set()
        for blk in self.blocks:
            if blk.zone != self.zone:
                raise ValueError(
                    f"Block {blk.block_id!r} has zone={blk.zone.value!r}, expected "
                    f"{self.zone.value!r}"
                )
            if blk.block_id in seen_ids:
                raise ValueError(f"Duplicate block_id in ZonePayload: {blk.block_id!r}")
            seen_ids.add(blk.block_id)

        computed_hash = self._compute_canonical_hash()
        if not self.content_hash:
            object.__setattr__(self, "content_hash", computed_hash)
        elif not is_valid_sha256(self.content_hash):
            raise ValueError(f"content_hash must be valid SHA-256 hex, got: {self.content_hash!r}")

    def _compute_canonical_hash(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "zone": self.zone.value,
                "ordering_key": self.ordering_key,
                "blocks": [b.to_dict() for b in self.blocks],
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "zone": self.zone.value,
            "ordering_key": self.ordering_key,
            "token_count": self.token_count,
            "content_hash": self.content_hash,
            "blocks": [b.to_dict() for b in self.blocks],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ZonePayload:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            zone=ZoneKind(str(data["zone"])),
            blocks=tuple(ContextBlock.from_dict(b) for b in data.get("blocks", ())),
            ordering_key=str(data.get("ordering_key", "")),
            token_count=int(data.get("token_count", 0)),
            content_hash=str(data.get("content_hash", "")),
            schema_version=version,
        )


@dataclass(frozen=True, slots=True)
class SessionAssemblyState:
    """Serializable persistent UDD-1 session state across agent turns."""

    session_id: str
    repo_id: str
    stable_prefix: ZonePayload
    context_epoch: int = 1
    last_turn_index: int = 0
    evidence_hashes: tuple[tuple[str, str], ...] = ()
    delivered_to_model: bool = False
    total_prefix_resets: int = 0
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not self.session_id or not self.session_id.strip():
            raise ValueError("session_id must be non-empty")
        if not self.repo_id or not self.repo_id.strip():
            raise ValueError("repo_id must be non-empty")
        if self.stable_prefix.zone != ZoneKind.STABLE_PREFIX:
            raise ValueError("SessionAssemblyState.stable_prefix must use ZoneKind.STABLE_PREFIX")
        if self.context_epoch < 1:
            raise ValueError(f"context_epoch must be >= 1, got: {self.context_epoch}")
        if self.last_turn_index < 0:
            raise ValueError(f"last_turn_index must be >= 0, got: {self.last_turn_index}")
        if self.total_prefix_resets < 0:
            raise ValueError(f"total_prefix_resets must be >= 0, got: {self.total_prefix_resets}")

        normalized_hashes: dict[str, str] = {}
        for sid, digest in self.evidence_hashes:
            if not sid or not sid.strip():
                raise ValueError("evidence_hashes keys must be non-empty symbol IDs")
            if not is_valid_sha256(digest):
                raise ValueError(f"Invalid SHA-256 digest for {sid!r}: {digest!r}")
            normalized_hashes[sid] = digest
        object.__setattr__(self, "evidence_hashes", tuple(sorted(normalized_hashes.items())))

    def canonical_state_hash(self) -> str:
        """Return deterministic SHA-256 digest of the canonical session state."""
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "repo_id": self.repo_id,
            "context_epoch": self.context_epoch,
            "last_turn_index": self.last_turn_index,
            "stable_prefix": self.stable_prefix.to_dict(),
            "evidence_hashes": dict(self.evidence_hashes),
            "delivered_to_model": self.delivered_to_model,
            "total_prefix_resets": self.total_prefix_resets,
        }

    def to_json(self) -> str:
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SessionAssemblyState:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        raw_hashes = data.get("evidence_hashes", {})
        if not isinstance(raw_hashes, Mapping):
            raise ValueError("evidence_hashes must be a mapping of symbol_id -> sha256")
        return cls(
            session_id=str(data["session_id"]),
            repo_id=str(data["repo_id"]),
            context_epoch=int(data.get("context_epoch", 1)),
            last_turn_index=int(data.get("last_turn_index", 0)),
            stable_prefix=ZonePayload.from_dict(data["stable_prefix"]),
            evidence_hashes=tuple(sorted((str(k), str(v)) for k, v in raw_hashes.items())),
            delivered_to_model=bool(data.get("delivered_to_model", False)),
            total_prefix_resets=int(data.get("total_prefix_resets", 0)),
            schema_version=version,
        )

    @classmethod
    def from_json(cls, payload: str) -> SessionAssemblyState:
        parsed = json.loads(payload)
        if not isinstance(parsed, Mapping):
            raise ValueError("SessionAssemblyState JSON must decode to an object")
        return cls.from_dict(parsed)


@dataclass(frozen=True, slots=True)
class AssembledContext:
    """Complete deterministic context assembly output contract (UDD-1 / UDD-1.7-B).

    Canonical section order (enforced by Stage 1.7.2 renderer):
    1. Static banner
    2. ``stable_zone`` (Zone 1)
    3. ``notices`` (turn-specific notices)
    4. ``dynamic_zone`` (Zone 2) + ``edges``
    """

    assembly_mode: AssemblyMode
    repo_id: str
    context_epoch: int
    turn_index: int
    stable_zone: ZonePayload
    dynamic_zone: ZonePayload
    token_budget: int
    total_tokens: int
    session_id: str | None = None
    edges: tuple[EdgeRecord, ...] = ()
    notices: tuple[str, ...] = ()
    unresolved_explicit_requirements: tuple[str, ...] = ()
    in_band_omitted_dependencies: tuple[OmittedDependency, ...] = ()
    out_of_band_omitted_dependencies: tuple[OmittedDependency, ...] = ()
    delta_events: tuple[DeltaEvent, ...] = ()
    stable_zone_tokens: int = 0
    dynamic_zone_tokens: int = 0
    notice_tokens: int = 0
    tokenizer_id: str = "unassigned"
    matchable_coverage: float = 0.0
    total_coverage: float = 0.0
    context_hash: str = ""
    schema_version: str = ASSEMBLY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        validate_assembly_schema_version(self.schema_version)
        if not isinstance(self.assembly_mode, AssemblyMode):
            raise ValueError(f"assembly_mode must be AssemblyMode, got: {self.assembly_mode!r}")
        if not self.repo_id or not self.repo_id.strip():
            raise ValueError("repo_id must be non-empty")
        if self.session_id is not None and not self.session_id.strip():
            raise ValueError("session_id must be non-empty when set")
        if self.context_epoch < 1:
            raise ValueError(f"context_epoch must be >= 1, got: {self.context_epoch}")
        if self.turn_index < 1:
            raise ValueError(f"turn_index must be >= 1, got: {self.turn_index}")
        if self.stable_zone.zone != ZoneKind.STABLE_PREFIX:
            raise ValueError("AssembledContext.stable_zone must use ZoneKind.STABLE_PREFIX")
        if self.dynamic_zone.zone != ZoneKind.DYNAMIC_DELTA:
            raise ValueError("AssembledContext.dynamic_zone must use ZoneKind.DYNAMIC_DELTA")
        if self.token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {self.token_budget}")
        for name, val in (
            ("total_tokens", self.total_tokens),
            ("stable_zone_tokens", self.stable_zone_tokens),
            ("dynamic_zone_tokens", self.dynamic_zone_tokens),
            ("notice_tokens", self.notice_tokens),
        ):
            if val < 0:
                raise ValueError(f"{name} must be >= 0, got: {val}")
        if self.total_tokens > self.token_budget:
            raise ValueError(
                f"total_tokens ({self.total_tokens}) exceeds token_budget ({self.token_budget})"
            )
        if not self.tokenizer_id or not self.tokenizer_id.strip():
            raise ValueError("tokenizer_id must be non-empty")
        for cov_name, cov_val in (
            ("matchable_coverage", self.matchable_coverage),
            ("total_coverage", self.total_coverage),
        ):
            if not math.isfinite(cov_val) or not (0.0 <= cov_val <= 1.0):
                raise ValueError(f"{cov_name} must be finite in [0.0, 1.0], got: {cov_val!r}")
        if self.total_coverage > self.matchable_coverage + 1e-9:
            raise ValueError(
                f"total_coverage ({self.total_coverage}) cannot exceed "
                f"matchable_coverage ({self.matchable_coverage})"
            )
        if self.unresolved_explicit_requirements and self.total_coverage >= 1.0:
            raise ValueError(
                "total_coverage must be < 1.0 when unresolved_explicit_requirements is non-empty"
            )

        computed = self._compute_canonical_hash()
        if not self.context_hash:
            object.__setattr__(self, "context_hash", computed)
        elif not is_valid_sha256(self.context_hash):
            raise ValueError(f"context_hash must be valid SHA-256 hex, got: {self.context_hash!r}")

    def _compute_canonical_hash(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "assembly_mode": self.assembly_mode.value,
                "repo_id": self.repo_id,
                "session_id": self.session_id,
                "context_epoch": self.context_epoch,
                "turn_index": self.turn_index,
                "stable_zone": self.stable_zone.to_dict(),
                "notices": list(self.notices),
                "dynamic_zone": self.dynamic_zone.to_dict(),
                "edges": [e.to_dict() for e in self.edges],
                "unresolved_explicit_requirements": list(self.unresolved_explicit_requirements),
                "in_band_omitted_dependencies": [
                    d.to_dict() for d in self.in_band_omitted_dependencies
                ],
                "delta_events": [ev.to_dict() for ev in self.delta_events],
            }
        )

    @property
    def within_budget(self) -> bool:
        return self.total_tokens <= self.token_budget

    @property
    def all_explicit_requirements_resolved(self) -> bool:
        return len(self.unresolved_explicit_requirements) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "assembly_mode": self.assembly_mode.value,
            "repo_id": self.repo_id,
            "session_id": self.session_id,
            "context_epoch": self.context_epoch,
            "turn_index": self.turn_index,
            "stable_zone": self.stable_zone.to_dict(),
            "notices": list(self.notices),
            "dynamic_zone": self.dynamic_zone.to_dict(),
            "edges": [e.to_dict() for e in self.edges],
            "unresolved_explicit_requirements": list(self.unresolved_explicit_requirements),
            "in_band_omitted_dependencies": [
                d.to_dict() for d in self.in_band_omitted_dependencies
            ],
            "out_of_band_omitted_dependencies": [
                d.to_dict() for d in self.out_of_band_omitted_dependencies
            ],
            "delta_events": [ev.to_dict() for ev in self.delta_events],
            "token_budget": self.token_budget,
            "total_tokens": self.total_tokens,
            "stable_zone_tokens": self.stable_zone_tokens,
            "dynamic_zone_tokens": self.dynamic_zone_tokens,
            "notice_tokens": self.notice_tokens,
            "tokenizer_id": self.tokenizer_id,
            "matchable_coverage": self.matchable_coverage,
            "total_coverage": self.total_coverage,
            "all_explicit_requirements_resolved": self.all_explicit_requirements_resolved,
            "within_budget": self.within_budget,
            "context_hash": self.context_hash,
        }

    def to_json(self) -> str:
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AssembledContext:
        version = validate_assembly_schema_version(
            str(data.get("schema_version", ASSEMBLY_SCHEMA_VERSION))
        )
        return cls(
            assembly_mode=AssemblyMode(str(data["assembly_mode"])),
            repo_id=str(data["repo_id"]),
            session_id=str(data["session_id"]) if data.get("session_id") is not None else None,
            context_epoch=int(data["context_epoch"]),
            turn_index=int(data["turn_index"]),
            stable_zone=ZonePayload.from_dict(data["stable_zone"]),
            dynamic_zone=ZonePayload.from_dict(data["dynamic_zone"]),
            edges=tuple(EdgeRecord.from_dict(e) for e in data.get("edges", ())),
            notices=tuple(str(n) for n in data.get("notices", ())),
            unresolved_explicit_requirements=tuple(
                str(r) for r in data.get("unresolved_explicit_requirements", ())
            ),
            in_band_omitted_dependencies=tuple(
                OmittedDependency.from_dict(d) for d in data.get("in_band_omitted_dependencies", ())
            ),
            out_of_band_omitted_dependencies=tuple(
                OmittedDependency.from_dict(d)
                for d in data.get("out_of_band_omitted_dependencies", ())
            ),
            delta_events=tuple(DeltaEvent.from_dict(ev) for ev in data.get("delta_events", ())),
            token_budget=int(data["token_budget"]),
            total_tokens=int(data["total_tokens"]),
            stable_zone_tokens=int(data.get("stable_zone_tokens", 0)),
            dynamic_zone_tokens=int(data.get("dynamic_zone_tokens", 0)),
            notice_tokens=int(data.get("notice_tokens", 0)),
            tokenizer_id=str(data.get("tokenizer_id", "unassigned")),
            matchable_coverage=float(data.get("matchable_coverage", 0.0)),
            total_coverage=float(data.get("total_coverage", 0.0)),
            context_hash=str(data.get("context_hash", "")),
            schema_version=version,
        )

    @classmethod
    def from_json(cls, payload: str) -> AssembledContext:
        parsed = json.loads(payload)
        if not isinstance(parsed, Mapping):
            raise ValueError("AssembledContext JSON must decode to an object")
        return cls.from_dict(parsed)
