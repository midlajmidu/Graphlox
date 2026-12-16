"""ADCO v1.2.1 — Adaptive Dependency-aware Context Optimization (Version 1.2.1).

Independently selectable algorithm package (``algorithm_version="adco_v1_2_1"``) implementing
the frozen specification in ``research/28_adco_v1_2_1_specification.md`` while leaving
frozen ADCO v1.1 (``src/graphlox/optimization/``) 100% unmodified.
"""

from graphlox.adco_v121.anchors import apply_bounded_regret, phi_anchor, select_anchor_v121
from graphlox.adco_v121.assembly import ADCOv121Assembler
from graphlox.adco_v121.engine import (
    ADCOv121Optimizer,
    DegradedRecoveryOutcome,
    assert_strict_feasibility,
    build_degraded_recovery_bundle,
    build_strict_bundle_v121,
    find_span_containment_pairs_v121,
    strict_greedy_fill,
)
from graphlox.adco_v121.intelligence import (
    ADCOv121IntelligenceResult,
    RefinedRequirementResult,
    classify_symbol_role,
    compute_role_damped_ppr,
    detect_stub_status,
    eligible_tiers_v121,
    enclosing_class_for_v121,
    extract_requirements_v121,
    generate_candidates_v121,
    mandatory_collaborators_v121,
    mandatory_dependencies_v121,
)
from graphlox.adco_v121.milp_oracle import solve_adco_v121_paired_milp
from graphlox.adco_v121.models import (
    ADCOv121Config,
    ADCOv121Result,
    ADCOv121TurnResult,
    AlgorithmVersion,
    AnchorKind,
    AnchorSpec,
    DependencyCompletenessMetrics,
    PairedMILPOracleResult,
    SolverRegime,
    StubStatus,
    SymbolRole,
    TwoZoneBudgetEnvelope,
)
from graphlox.adco_v121.objective import ADCOv121ObjectiveEvaluator, compute_completeness_metrics
from graphlox.adco_v121.rendering import (
    PROFILE_V1_1_FULL,
    PROFILE_V1_2_COMPACT,
    ADCOv121BlockTokenizer,
    deduplicated_edges_for_universe,
    deduplicated_induced_edges,
    render_compact_class_tier2,
    render_supersession_prefix,
    render_symbol_block_v121,
)

__all__ = [
    "PROFILE_V1_1_FULL",
    "PROFILE_V1_2_COMPACT",
    "ADCOv121Assembler",
    "ADCOv121BlockTokenizer",
    "ADCOv121Config",
    "ADCOv121IntelligenceResult",
    "ADCOv121ObjectiveEvaluator",
    "ADCOv121Optimizer",
    "ADCOv121Result",
    "ADCOv121TurnResult",
    "AlgorithmVersion",
    "AnchorKind",
    "AnchorSpec",
    "DegradedRecoveryOutcome",
    "DependencyCompletenessMetrics",
    "PairedMILPOracleResult",
    "RefinedRequirementResult",
    "SolverRegime",
    "StubStatus",
    "SymbolRole",
    "TwoZoneBudgetEnvelope",
    "apply_bounded_regret",
    "assert_strict_feasibility",
    "build_degraded_recovery_bundle",
    "build_strict_bundle_v121",
    "classify_symbol_role",
    "compute_completeness_metrics",
    "compute_role_damped_ppr",
    "deduplicated_edges_for_universe",
    "deduplicated_induced_edges",
    "detect_stub_status",
    "eligible_tiers_v121",
    "enclosing_class_for_v121",
    "extract_requirements_v121",
    "find_span_containment_pairs_v121",
    "generate_candidates_v121",
    "mandatory_collaborators_v121",
    "mandatory_dependencies_v121",
    "phi_anchor",
    "render_compact_class_tier2",
    "render_supersession_prefix",
    "render_symbol_block_v121",
    "select_anchor_v121",
    "solve_adco_v121_paired_milp",
    "strict_greedy_fill",
]
