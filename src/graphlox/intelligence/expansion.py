"""ADCO v1.1 soft-damped dependency expansion (Phase 1.5).

Implements exact soft degree damping ``psi(u) = 1 / log2(2 + deg(u))`` from
ADCO v1.1 §5.1, task-conditioned edge weights, confidence scaling, and
unconditional 1-hop ``INHERITS`` traversal.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
)


class TaskKind(StrEnum):
    """ADCO v1.1 task class ``kappa`` for edge-weight conditioning."""

    BUG_FIX = "bug_fix"
    FEATURE = "feature"
    REFACTOR = "refactor"
    TEST = "test"
    EXPLAIN = "explain"


CONFIDENCE_WEIGHTS: dict[ConfidenceLevel, float] = {
    ConfidenceLevel.EXTRACTED: 1.0,
    ConfidenceLevel.INFERRED: 0.75,
    ConfidenceLevel.AMBIGUOUS: 0.35,
}

# Task-conditioned edge weights alpha_kappa(tau_E(e)) in [0.0, 1.0].
TASK_EDGE_WEIGHTS: dict[TaskKind, dict[RelationshipType, float]] = {
    TaskKind.BUG_FIX: {
        RelationshipType.CALLS: 1.0,
        RelationshipType.IMPORTS: 0.8,
        RelationshipType.INHERITS: 0.9,
        RelationshipType.CONTAINS: 0.85,
        RelationshipType.TESTS: 0.95,
    },
    TaskKind.FEATURE: {
        RelationshipType.CALLS: 0.9,
        RelationshipType.IMPORTS: 0.85,
        RelationshipType.INHERITS: 0.95,
        RelationshipType.CONTAINS: 0.9,
        RelationshipType.TESTS: 0.75,
    },
    TaskKind.REFACTOR: {
        RelationshipType.CALLS: 1.0,
        RelationshipType.IMPORTS: 0.95,
        RelationshipType.INHERITS: 1.0,
        RelationshipType.CONTAINS: 0.85,
        RelationshipType.TESTS: 0.85,
    },
    TaskKind.TEST: {
        RelationshipType.CALLS: 0.9,
        RelationshipType.IMPORTS: 0.8,
        RelationshipType.INHERITS: 0.8,
        RelationshipType.CONTAINS: 0.85,
        RelationshipType.TESTS: 1.0,
    },
    TaskKind.EXPLAIN: {
        RelationshipType.CALLS: 0.9,
        RelationshipType.IMPORTS: 0.85,
        RelationshipType.INHERITS: 0.9,
        RelationshipType.CONTAINS: 0.9,
        RelationshipType.TESTS: 0.6,
    },
}


@dataclass(frozen=True, slots=True)
class ExpandedNeighbor:
    """Record of a symbol reached via bounded dependency expansion."""

    symbol_id: str
    via_source_id: str
    relation_type: RelationshipType
    hop: int
    priority: float
    confidence: float
    resolution_status: ResolutionStatus


def soft_degree_damping(degree: int) -> float:
    """Compute ADCO v1.1 §5.1 soft degree damping ``1 / log2(2 + deg)``."""
    if degree < 0:
        raise ValueError(f"degree must be >= 0, got: {degree}")
    return 1.0 / math.log2(2.0 + degree)


def edge_weight_for_task(
    rel: Relationship,
    task_kind: TaskKind = TaskKind.BUG_FIX,
) -> float:
    """Return task-conditioned, confidence-scaled weight for *rel*."""
    alpha = TASK_EDGE_WEIGHTS[task_kind].get(rel.relation_type, 0.5)
    conf_scale = CONFIDENCE_WEIGHTS.get(rel.confidence_level, 0.5)
    return alpha * conf_scale * rel.confidence


def expand_dependencies(
    graph: CodeGraph,
    seed_symbol_ids: Sequence[str],
    *,
    task_kind: TaskKind = TaskKind.BUG_FIX,
    max_hops: int = 2,
    max_neighbors_per_node: int = 15,
    include_ambiguous: bool = True,
    skip_ambiguous_when_extracted_exists: bool = True,
) -> tuple[ExpandedNeighbor, ...]:
    """Deterministically expand resolved dependencies from *seed_symbol_ids*.

    - Applies exact soft degree damping ``1 / log2(2 + deg(u))``.
    - Always permits 1-hop ``INHERITS`` traversal regardless of node degree.
    - Prevents cycles and duplicate admissions; ignores unresolved targets.
    """
    if max_hops < 0:
        raise ValueError(f"max_hops must be >= 0, got: {max_hops}")
    if max_neighbors_per_node < 1:
        raise ValueError(f"max_neighbors_per_node must be >= 1, got: {max_neighbors_per_node}")

    valid_seeds = [sid for sid in dict.fromkeys(seed_symbol_ids) if graph.has_symbol(sid)]
    if not valid_seeds or max_hops == 0:
        return ()

    visited: set[str] = set(valid_seeds)
    frontier: list[str] = list(valid_seeds)
    expanded: list[ExpandedNeighbor] = []

    for hop in range(1, max_hops + 1):
        next_frontier: list[str] = []
        for src_id in frontier:
            deg = graph.degree(src_id)
            damping = soft_degree_damping(deg)

            # Gather both outgoing and incoming resolved edges.
            incident: list[tuple[str, Relationship]] = []
            for rel in graph.outgoing_relationships(src_id):
                if rel.resolution_status == ResolutionStatus.UNRESOLVED:
                    continue
                if not include_ambiguous and rel.confidence_level == ConfidenceLevel.AMBIGUOUS:
                    continue
                if graph.has_symbol(rel.target_symbol_id):
                    incident.append((rel.target_symbol_id, rel))
            for rel in graph.incoming_relationships(src_id):
                if rel.resolution_status == ResolutionStatus.UNRESOLVED:
                    continue
                if not include_ambiguous and rel.confidence_level == ConfidenceLevel.AMBIGUOUS:
                    continue
                if graph.has_symbol(rel.source_symbol_id):
                    incident.append((rel.source_symbol_id, rel))

            # ADCO spec: skip AMBIGUOUS edges from src_id when a stronger EXTRACTED path
            # exists from src_id; otherwise retain AMBIGUOUS edges down-weighted by 0.35.
            has_extracted_path = any(
                rel.confidence_level == ConfidenceLevel.EXTRACTED and nbr_id not in visited
                for nbr_id, rel in incident
            )

            # Score each neighbor deterministically.
            scored: list[ExpandedNeighbor] = []
            inherits_override: list[ExpandedNeighbor] = []
            for nbr_id, rel in incident:
                if nbr_id in visited:
                    continue
                if (
                    skip_ambiguous_when_extracted_exists
                    and has_extracted_path
                    and rel.confidence_level == ConfidenceLevel.AMBIGUOUS
                ):
                    continue
                ew = edge_weight_for_task(rel, task_kind)
                if ew <= 0.0:
                    continue
                prio = damping * ew
                item = ExpandedNeighbor(
                    symbol_id=nbr_id,
                    via_source_id=src_id,
                    relation_type=rel.relation_type,
                    hop=hop,
                    priority=prio,
                    confidence=rel.confidence,
                    resolution_status=rel.resolution_status,
                )
                if hop == 1 and rel.relation_type == RelationshipType.INHERITS:
                    inherits_override.append(item)
                else:
                    scored.append(item)

            scored.sort(key=lambda x: (-x.priority, x.symbol_id, x.relation_type.value))
            inherits_override.sort(key=lambda x: (-x.priority, x.symbol_id))

            # Deduplicate per-node admissions while always keeping 1-hop INHERITS.
            admitted_for_node: list[ExpandedNeighbor] = []
            local_seen: set[str] = set()
            for item in inherits_override:
                if item.symbol_id not in local_seen and item.symbol_id not in visited:
                    local_seen.add(item.symbol_id)
                    admitted_for_node.append(item)
            for item in scored:
                if len(admitted_for_node) >= max_neighbors_per_node + len(inherits_override):
                    break
                if item.symbol_id not in local_seen and item.symbol_id not in visited:
                    local_seen.add(item.symbol_id)
                    admitted_for_node.append(item)

            for item in admitted_for_node:
                visited.add(item.symbol_id)
                expanded.append(item)
                next_frontier.append(item.symbol_id)

        if not next_frontier:
            break
        frontier = sorted(next_frontier)

    expanded.sort(key=lambda x: (x.hop, -x.priority, x.symbol_id))
    return tuple(expanded)
