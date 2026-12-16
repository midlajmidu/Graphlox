"""Canonical ContextSelection and reporting contracts for ADCO v1.1.

Preserves the ADCO v1.1 distinction between ``matchable_coverage`` (computed over
matchable requirements) and ``total_coverage`` (computed over all requirements),
ensuring unresolved explicit requirements never allow reporting 100% total coverage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import ContextTier
from graphlox.models.repository import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class SelectedCandidate:
    """A single candidate admitted into a ContextSelection at a chosen tier."""

    candidate_id: str
    symbol_id: str
    tier: ContextTier
    token_cost: int

    def __post_init__(self) -> None:
        if not self.candidate_id.strip():
            raise ValueError("candidate_id must be non-empty")
        if not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if self.tier == ContextTier.EXCLUDED:
            raise ValueError("SelectedCandidate cannot have ContextTier.EXCLUDED")
        if self.token_cost < 0:
            raise ValueError(f"token_cost must be non-negative, got: {self.token_cost}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "symbol_id": self.symbol_id,
            "tier": int(self.tier),
            "token_cost": self.token_cost,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SelectedCandidate:
        return cls(
            candidate_id=str(data["candidate_id"]),
            symbol_id=str(data["symbol_id"]),
            tier=ContextTier(int(data["tier"])),
            token_cost=int(data["token_cost"]),
        )


@dataclass(frozen=True, slots=True)
class OmittedDependency:
    """Record of a mandatory dependency that could not fit within token budget."""

    source_symbol_id: str
    target_symbol_id: str
    reason: str = "budget"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_symbol_id": self.source_symbol_id,
            "target_symbol_id": self.target_symbol_id,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OmittedDependency:
        return cls(
            source_symbol_id=str(data["source_symbol_id"]),
            target_symbol_id=str(data["target_symbol_id"]),
            reason=str(data.get("reason", "budget")),
        )


@dataclass(frozen=True, slots=True)
class ContextSelection:
    """Canonical output contract of a budgeted context selection step."""

    token_budget: int
    estimated_token_cost: int
    selected_candidates: tuple[SelectedCandidate, ...] = ()
    matchable_coverage: float = 0.0
    total_coverage: float = 0.0
    unresolved_explicit_requirements: tuple[str, ...] = ()
    omitted_dependencies: tuple[OmittedDependency, ...] = ()
    optimization_metadata: tuple[tuple[str, Any], ...] = ()
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.token_budget <= 0:
            raise ValueError(f"token_budget must be > 0, got: {self.token_budget}")
        if self.estimated_token_cost < 0:
            raise ValueError(f"estimated_token_cost must be >= 0, got: {self.estimated_token_cost}")
        for name, val in (
            ("matchable_coverage", self.matchable_coverage),
            ("total_coverage", self.total_coverage),
        ):
            if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                raise ValueError(f"{name} must be finite in [0.0, 1.0], got: {val!r}")
        if self.total_coverage > self.matchable_coverage + 1e-9:
            raise ValueError(
                f"total_coverage ({self.total_coverage}) cannot exceed "
                f"matchable_coverage ({self.matchable_coverage})"
            )
        if self.unresolved_explicit_requirements and self.total_coverage >= 1.0:
            raise ValueError(
                "total_coverage must be < 1.0 when unresolved_explicit_requirements is non-empty"
            )

    @property
    def all_explicit_requirements_resolved(self) -> bool:
        return len(self.unresolved_explicit_requirements) == 0

    @property
    def dependency_complete(self) -> bool:
        return len(self.omitted_dependencies) == 0

    @property
    def within_budget(self) -> bool:
        return self.estimated_token_cost <= self.token_budget

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "token_budget": self.token_budget,
            "estimated_token_cost": self.estimated_token_cost,
            "selected_candidates": [c.to_dict() for c in self.selected_candidates],
            "matchable_coverage": self.matchable_coverage,
            "total_coverage": self.total_coverage,
            "unresolved_explicit_requirements": list(self.unresolved_explicit_requirements),
            "omitted_dependencies": [d.to_dict() for d in self.omitted_dependencies],
            "all_explicit_requirements_resolved": self.all_explicit_requirements_resolved,
            "dependency_complete": self.dependency_complete,
            "optimization_metadata": dict(self.optimization_metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContextSelection:
        raw_meta = data.get("optimization_metadata", {})
        meta_items = tuple(sorted((str(k), v) for k, v in raw_meta.items()))
        return cls(
            token_budget=int(data["token_budget"]),
            estimated_token_cost=int(data["estimated_token_cost"]),
            selected_candidates=tuple(
                SelectedCandidate.from_dict(c) for c in data.get("selected_candidates", ())
            ),
            matchable_coverage=float(data.get("matchable_coverage", 0.0)),
            total_coverage=float(data.get("total_coverage", 0.0)),
            unresolved_explicit_requirements=tuple(
                str(r) for r in data.get("unresolved_explicit_requirements", ())
            ),
            omitted_dependencies=tuple(
                OmittedDependency.from_dict(d) for d in data.get("omitted_dependencies", ())
            ),
            optimization_metadata=meta_items,
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
