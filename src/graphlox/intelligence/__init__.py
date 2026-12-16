"""Public exports for GraphLox Phase 1.5 Candidate Intelligence & Requirement Extraction."""

from graphlox.intelligence.candidates import (
    CandidateFeatureRecord,
    CandidateIntelligenceResult,
    generate_candidates,
)
from graphlox.intelligence.expansion import (
    CONFIDENCE_WEIGHTS,
    TASK_EDGE_WEIGHTS,
    ExpandedNeighbor,
    TaskKind,
    edge_weight_for_task,
    expand_dependencies,
    soft_degree_damping,
)
from graphlox.intelligence.lexical import (
    LexicalScoreBreakdown,
    char_trigrams,
    score_lexical_relevance,
    tokenize_identifier_aware,
)
from graphlox.intelligence.ppr import compute_fixed_seed_ppr
from graphlox.intelligence.requirements import (
    RequirementKind,
    RequirementSet,
    RequirementUnit,
    extract_requirements,
)

__all__ = [
    "CONFIDENCE_WEIGHTS",
    "TASK_EDGE_WEIGHTS",
    "CandidateFeatureRecord",
    "CandidateIntelligenceResult",
    "ExpandedNeighbor",
    "LexicalScoreBreakdown",
    "RequirementKind",
    "RequirementSet",
    "RequirementUnit",
    "TaskKind",
    "char_trigrams",
    "compute_fixed_seed_ppr",
    "edge_weight_for_task",
    "expand_dependencies",
    "extract_requirements",
    "generate_candidates",
    "score_lexical_relevance",
    "soft_degree_damping",
    "tokenize_identifier_aware",
]
