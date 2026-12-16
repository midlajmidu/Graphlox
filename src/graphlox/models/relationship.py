"""Canonical Relationship model for directed edges between symbols."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import ConfidenceLevel, RelationshipType, ResolutionStatus
from graphlox.models.repository import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class Relationship:
    """Directed typed relationship between two symbols (supports unresolved targets)."""

    source_symbol_id: str
    target_symbol_id: str
    relation_type: RelationshipType
    provenance: str
    confidence: float = 1.0
    confidence_level: ConfidenceLevel = ConfidenceLevel.EXTRACTED
    evidence: str | None = None
    source_location: str | None = None
    resolution_status: ResolutionStatus = ResolutionStatus.RESOLVED
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.source_symbol_id or not self.source_symbol_id.strip():
            raise ValueError("source_symbol_id must be non-empty")
        if not self.target_symbol_id or not self.target_symbol_id.strip():
            raise ValueError("target_symbol_id must be non-empty")
        if not self.provenance or not self.provenance.strip():
            raise ValueError("provenance must be non-empty")
        if not math.isfinite(self.confidence) or not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be finite in [0.0, 1.0], got: {self.confidence!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_symbol_id": self.source_symbol_id,
            "target_symbol_id": self.target_symbol_id,
            "relation_type": self.relation_type.value,
            "provenance": self.provenance,
            "confidence": self.confidence,
            "confidence_level": self.confidence_level.value,
            "evidence": self.evidence,
            "source_location": self.source_location,
            "resolution_status": self.resolution_status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Relationship:
        return cls(
            source_symbol_id=str(data["source_symbol_id"]),
            target_symbol_id=str(data["target_symbol_id"]),
            relation_type=RelationshipType(data["relation_type"]),
            provenance=str(data["provenance"]),
            confidence=float(data.get("confidence", 1.0)),
            confidence_level=ConfidenceLevel(
                data.get("confidence_level", ConfidenceLevel.EXTRACTED.value)
            ),
            evidence=data.get("evidence"),
            source_location=data.get("source_location"),
            resolution_status=ResolutionStatus(
                data.get("resolution_status", ResolutionStatus.RESOLVED.value)
            ),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
