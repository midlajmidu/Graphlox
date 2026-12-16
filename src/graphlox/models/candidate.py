"""Canonical Candidate model for ADCO v1.1 optimization inputs."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import ContextTier, SelectionStatus
from graphlox.models.repository import SCHEMA_VERSION


def _validate_unit_float(name: str, value: float) -> None:
    if not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise ValueError(f"{name} must be finite in [0.0, 1.0], got: {value!r}")


@dataclass(frozen=True, slots=True)
class Candidate:
    """Candidate evidence unit considered during budgeted context selection."""

    candidate_id: str
    symbol_id: str
    available_tiers: tuple[ContextTier, ...] = (
        ContextTier.TIER_1_SUMMARY,
        ContextTier.TIER_2_SIGNATURE,
        ContextTier.TIER_3_FULL_CODE,
    )
    relevance_score: float = 0.0
    dependency_score: float = 0.0
    freshness_score: float = 1.0
    confidence_score: float = 1.0
    tier_token_costs: tuple[tuple[ContextTier, int], ...] = ()
    selection_status: SelectionStatus = SelectionStatus.UNSELECTED
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.candidate_id.strip():
            raise ValueError("candidate_id must be non-empty")
        if not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        _validate_unit_float("relevance_score", self.relevance_score)
        _validate_unit_float("dependency_score", self.dependency_score)
        _validate_unit_float("freshness_score", self.freshness_score)
        _validate_unit_float("confidence_score", self.confidence_score)
        for tier in self.available_tiers:
            if tier == ContextTier.EXCLUDED:
                raise ValueError("available_tiers must not include ContextTier.EXCLUDED")
        for tier, cost in self.tier_token_costs:
            if tier == ContextTier.EXCLUDED:
                raise ValueError("tier_token_costs must not include ContextTier.EXCLUDED")
            if cost < 0:
                raise ValueError(f"token cost for {tier} must be non-negative, got: {cost}")

    def token_cost_for(self, tier: ContextTier) -> int | None:
        """Return memoized token cost for *tier*, or None if not populated."""
        for t, cost in self.tier_token_costs:
            if t == tier:
                return cost
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "symbol_id": self.symbol_id,
            "available_tiers": [int(t) for t in self.available_tiers],
            "relevance_score": self.relevance_score,
            "dependency_score": self.dependency_score,
            "freshness_score": self.freshness_score,
            "confidence_score": self.confidence_score,
            "tier_token_costs": {str(int(t)): c for t, c in self.tier_token_costs},
            "selection_status": self.selection_status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Candidate:
        raw_costs = data.get("tier_token_costs", {})
        costs = tuple(sorted((ContextTier(int(k)), int(v)) for k, v in raw_costs.items()))
        return cls(
            candidate_id=str(data["candidate_id"]),
            symbol_id=str(data["symbol_id"]),
            available_tiers=tuple(ContextTier(int(t)) for t in data.get("available_tiers", ())),
            relevance_score=float(data.get("relevance_score", 0.0)),
            dependency_score=float(data.get("dependency_score", 0.0)),
            freshness_score=float(data.get("freshness_score", 1.0)),
            confidence_score=float(data.get("confidence_score", 1.0)),
            tier_token_costs=costs,
            selection_status=SelectionStatus(
                data.get("selection_status", SelectionStatus.UNSELECTED.value)
            ),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
