"""Public exports for GraphLox Phase 1.6 ADCO v1.1 Optimization Engine."""

from graphlox.optimization.bundles import (
    BundleBuildResult,
    build_and_degrade_bundle,
    mandatory_dependencies_for,
    spans_conflict_at_tier3,
    unresolved_mandatory_count,
    violates_span_containment,
)
from graphlox.optimization.config import DEFAULT_TIER_FIDELITIES, ADCOConfig
from graphlox.optimization.engine import (
    ADCOOptimizer,
    ADCOResult,
    StoppingReason,
    has_code_tier3,
)
from graphlox.optimization.milp_oracle import MILPOracleResult, solve_adco_milp_oracle
from graphlox.optimization.objective import ADCOObjectiveEvaluator, apply_bundle
from graphlox.optimization.tokenizer import (
    BLOCK_SEPARATOR,
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    compute_working_budget,
    induced_edges_for_state,
    render_complete_context,
    render_edge_line,
    render_symbol_block,
)

__all__ = [
    "BLOCK_SEPARATOR",
    "DEFAULT_TIER_FIDELITIES",
    "ADCOConfig",
    "ADCOObjectiveEvaluator",
    "ADCOOptimizer",
    "ADCOResult",
    "BundleBuildResult",
    "MILPOracleResult",
    "MemoizedBlockTokenizer",
    "StoppingReason",
    "TiktokenTokenizer",
    "apply_bundle",
    "build_and_degrade_bundle",
    "compute_working_budget",
    "has_code_tier3",
    "induced_edges_for_state",
    "mandatory_dependencies_for",
    "render_complete_context",
    "render_edge_line",
    "render_symbol_block",
    "solve_adco_milp_oracle",
    "spans_conflict_at_tier3",
    "unresolved_mandatory_count",
    "violates_span_containment",
]
