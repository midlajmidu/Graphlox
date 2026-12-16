"""Immutable, validated data models and configuration for ADCO v1.2.1.

Strictly implements the contracts defined in ``research/28_adco_v1_2_1_specification.md``
while remaining completely isolated from frozen ADCO v1.1 (``src/graphlox/optimization/``).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from graphlox.assembly.models import AssembledContext, AssemblyMode, DeltaEvent
from graphlox.assembly.provenance import ProvenanceIssue
from graphlox.intelligence.expansion import TaskKind
from graphlox.models import ContextSelection, ContextTier, OmittedDependency


class AlgorithmVersion(StrEnum):
    """Explicitly selectable GraphLox context optimization algorithm versions."""

    ADCO_V1_1 = "adco_v1_1"
    ADCO_V1_2_1 = "adco_v1_2_1"


class StubStatus(StrEnum):
    """3-state deterministic AST stub classification (Spec 28 §7)."""

    CONFIRMED_STUB = "CONFIRMED_STUB"
    CONFIRMED_CONCRETE = "CONFIRMED_CONCRETE"
    INDETERMINATE = "INDETERMINATE"


class SolverRegime(StrEnum):
    """Explicit Option A3 optimization regime classification (Spec 28 §13.2)."""

    STRICT = "strict"
    DEGRADED_RECOVERY = "degraded_recovery"
    BPE_FALLBACK_DEGRADED = "bpe_fallback_degraded"


class AnchorKind(StrEnum):
    """Unified anchor abstraction across all five TaskKinds (Spec 28 §15)."""

    ANCHOR_TIER3 = "ANCHOR_TIER3"
    ANCHOR_FEATURE = "ANCHOR_FEATURE"
    ANCHOR_NONE = "ANCHOR_NONE"


class SymbolRole(StrEnum):
    """Disjoint partition of all nine canonical SymbolType values (Spec 28 §5)."""

    CALLABLE = "callable"
    TEST = "test"
    TYPE = "type"
    MODULE = "module"
    IMPORT = "import"
    VARIABLE = "variable"
    ATTRIBUTE = "attribute"
    UNKNOWN = "unknown"


def _validate_eta(name: str, eta: tuple[float, float, float, float]) -> None:
    if len(eta) != 4:
        raise ValueError(f"{name} must have 4 elements for tiers 0..3, got {len(eta)}")
    if eta[0] != 0.0:
        raise ValueError(f"{name}[0] must be 0.0, got {eta[0]}")
    for i in range(3):
        if not (0.0 <= eta[i] <= eta[i + 1] <= 1.0):
            raise ValueError(f"{name} must be monotone in [0, 1], got {eta}")


@dataclass(frozen=True, slots=True)
class ADCOv121Config:
    """Validated hyperparameter and ablation configuration for ADCO v1.2.1 (Spec 28)."""

    algorithm_version: AlgorithmVersion = AlgorithmVersion.ADCO_V1_2_1

    # Objective weights (Spec 28 §16.1)
    w_rel: float = 1.0
    w_dep: float = 0.5
    w_cov: float = 1.0

    # Task-conditioned tier fidelity schedule eta_1_2(ell, kappa) (Spec 28 §16.1)
    eta_bug_fix: tuple[float, float, float, float] = (0.0, 0.15, 0.30, 1.00)
    eta_refactor: tuple[float, float, float, float] = (0.0, 0.15, 0.30, 1.00)
    eta_test: tuple[float, float, float, float] = (0.0, 0.15, 0.35, 1.00)
    eta_feature: tuple[float, float, float, float] = (0.0, 0.15, 0.40, 1.00)
    eta_explain: tuple[float, float, float, float] = (0.0, 0.20, 0.45, 1.00)

    # Role-aware container PPR damping priors (Spec 28 §11.2)
    gamma_mod: float = 0.15
    gamma_cls: float = 0.35
    ppr_damping: float = 0.85
    ppr_max_iter: int = 100
    ppr_tol: float = 1e-8

    # Unified anchor & bounded-regret parameters (Spec 28 §15–§16)
    tau_anchor: float = 0.50
    tau_feat_call: float = 0.65
    k_feat: int = 4
    rho_feat: float = 0.50
    lambda_anchor: float = 0.85

    # Two-Zone budget & reset thresholds (Spec 28 §20–§21)
    theta_reset: float = 0.75
    bpe_safety_margin: float = 0.02

    # Stopping & candidate pool bounds (Spec 28 §11, §25)
    epsilon_util: float = 1e-5
    gamma_cov: float = 0.90
    max_iterations: int = 4
    max_depth: int = 3
    top_k_seeds: int = 10
    max_expansion_hops: int = 2
    max_neighbors_per_node: int = 15
    max_candidates: int = 100

    # Graph construction & single-factor ablation switches (Spec 28 §12, §28)
    enable_oop_resolution: bool = True
    include_module_in_mandatory: bool = False  # A2a_restore_mod
    use_compact_class_tier2: bool = True  # A2b_full_cls_t2
    allow_import_tier3: bool = False  # A4a_allow_imp_t3
    allow_stub_tier3: bool = False  # A4b_allow_stub_t3
    use_two_zone_budget_reservation: bool = True  # A6_no_tz_reserve
    turn1_direct_zone1: bool = False  # A7_turn1_direct_zone1

    def __post_init__(self) -> None:
        if self.algorithm_version != AlgorithmVersion.ADCO_V1_2_1:
            raise ValueError(
                f"Expected algorithm_version='adco_v1_2_1', got {self.algorithm_version}"
            )
        for name in ("w_rel", "w_dep", "w_cov"):
            val = getattr(self, name)
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"{name} must be finite and >= 0, got {val}")
        _validate_eta("eta_bug_fix", self.eta_bug_fix)
        _validate_eta("eta_refactor", self.eta_refactor)
        _validate_eta("eta_test", self.eta_test)
        _validate_eta("eta_feature", self.eta_feature)
        _validate_eta("eta_explain", self.eta_explain)
        if not (0.0 <= self.gamma_mod <= 1.0):
            raise ValueError(f"gamma_mod must be in [0, 1], got {self.gamma_mod}")
        if not (0.0 <= self.gamma_cls <= 1.0):
            raise ValueError(f"gamma_cls must be in [0, 1], got {self.gamma_cls}")
        if not (0.0 < self.ppr_damping < 1.0):
            raise ValueError(f"ppr_damping must be in (0, 1), got {self.ppr_damping}")
        if self.ppr_max_iter < 1:
            raise ValueError(f"ppr_max_iter must be >= 1, got {self.ppr_max_iter}")
        if not (0.0 < self.tau_anchor <= 1.0):
            raise ValueError(f"tau_anchor must be in (0, 1], got {self.tau_anchor}")
        if not (0.0 < self.tau_feat_call <= 1.0):
            raise ValueError(f"tau_feat_call must be in (0, 1], got {self.tau_feat_call}")
        if self.k_feat < 1:
            raise ValueError(f"k_feat must be >= 1, got {self.k_feat}")
        if not (0.0 < self.rho_feat < 1.0):
            raise ValueError(f"rho_feat must be in (0, 1), got {self.rho_feat}")
        if not (0.0 <= self.lambda_anchor <= 1.0):
            raise ValueError(f"lambda_anchor must be in [0, 1], got {self.lambda_anchor}")
        if not (0.0 < self.theta_reset <= 1.0):
            raise ValueError(f"theta_reset must be in (0, 1], got {self.theta_reset}")
        if not (0.0 <= self.bpe_safety_margin < 0.5):
            raise ValueError(f"bpe_safety_margin must be in [0, 0.5), got {self.bpe_safety_margin}")
        if self.epsilon_util < 0.0:
            raise ValueError(f"epsilon_util must be >= 0, got {self.epsilon_util}")
        if not (0.0 < self.gamma_cov <= 1.0):
            raise ValueError(f"gamma_cov must be in (0, 1], got {self.gamma_cov}")
        if self.top_k_seeds < 1 or self.max_candidates < 1:
            raise ValueError("top_k_seeds and max_candidates must be >= 1")

    def eta_for_task(self, task_kind: TaskKind) -> tuple[float, float, float, float]:
        """Return task-calibrated tier fidelity tuple ``(eta_0, eta_1, eta_2, eta_3)``."""
        mapping: dict[TaskKind, tuple[float, float, float, float]] = {
            TaskKind.BUG_FIX: self.eta_bug_fix,
            TaskKind.REFACTOR: self.eta_refactor,
            TaskKind.TEST: self.eta_test,
            TaskKind.FEATURE: self.eta_feature,
            TaskKind.EXPLAIN: self.eta_explain,
        }
        return mapping[task_kind]

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm_version": self.algorithm_version.value,
            "w_rel": self.w_rel,
            "w_dep": self.w_dep,
            "w_cov": self.w_cov,
            "eta_bug_fix": list(self.eta_bug_fix),
            "eta_refactor": list(self.eta_refactor),
            "eta_test": list(self.eta_test),
            "eta_feature": list(self.eta_feature),
            "eta_explain": list(self.eta_explain),
            "gamma_mod": self.gamma_mod,
            "gamma_cls": self.gamma_cls,
            "tau_anchor": self.tau_anchor,
            "tau_feat_call": self.tau_feat_call,
            "k_feat": self.k_feat,
            "rho_feat": self.rho_feat,
            "lambda_anchor": self.lambda_anchor,
            "theta_reset": self.theta_reset,
            "bpe_safety_margin": self.bpe_safety_margin,
            "epsilon_util": self.epsilon_util,
            "gamma_cov": self.gamma_cov,
            "enable_oop_resolution": self.enable_oop_resolution,
            "include_module_in_mandatory": self.include_module_in_mandatory,
            "use_compact_class_tier2": self.use_compact_class_tier2,
            "allow_import_tier3": self.allow_import_tier3,
            "allow_stub_tier3": self.allow_stub_tier3,
            "use_two_zone_budget_reservation": self.use_two_zone_budget_reservation,
            "turn1_direct_zone1": self.turn1_direct_zone1,
        }


@dataclass(frozen=True, slots=True)
class AnchorSpec:
    """Unified anchor specification produced by §15.2."""

    kind: AnchorKind
    target_symbol_id: str | None = None
    min_tier: ContextTier = ContextTier.EXCLUDED
    feature_bundle: tuple[tuple[str, ContextTier], ...] = ()
    reason: str = ""

    def __post_init__(self) -> None:
        if self.kind == AnchorKind.ANCHOR_TIER3:
            if not self.target_symbol_id:
                raise ValueError("ANCHOR_TIER3 requires a non-empty target_symbol_id")
            if self.min_tier != ContextTier.TIER_3_FULL_CODE:
                raise ValueError("ANCHOR_TIER3 requires min_tier=TIER_3_FULL_CODE")
        elif self.kind == AnchorKind.ANCHOR_FEATURE:
            if not self.feature_bundle:
                raise ValueError("ANCHOR_FEATURE requires a non-empty feature_bundle")
            for sid, tier in self.feature_bundle:
                if not sid or tier < ContextTier.TIER_2_SIGNATURE:
                    raise ValueError(f"Invalid feature_bundle item: ({sid!r}, {tier!r})")
        elif self.kind == AnchorKind.ANCHOR_NONE:
            if self.target_symbol_id is not None or self.feature_bundle:
                raise ValueError("ANCHOR_NONE must not set target_symbol_id or feature_bundle")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "target_symbol_id": self.target_symbol_id,
            "min_tier": int(self.min_tier),
            "feature_bundle": [[sid, int(t)] for sid, t in self.feature_bundle],
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class DependencyCompletenessMetrics:
    """Mandatory 3-part dependency completeness report (Spec 28 §13.3)."""

    tier2_complete_ratio: float
    tier1_degraded_count: int
    omitted_count: int
    dependency_tier2_complete: bool
    total_mandatory_pairs: int
    tier2_satisfied_pairs: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier2_complete_ratio": round(self.tier2_complete_ratio, 6),
            "tier1_degraded_count": self.tier1_degraded_count,
            "omitted_count": self.omitted_count,
            "dependency_tier2_complete": self.dependency_tier2_complete,
            "total_mandatory_pairs": self.total_mandatory_pairs,
            "tier2_satisfied_pairs": self.tier2_satisfied_pairs,
        }


@dataclass(frozen=True, slots=True)
class TwoZoneBudgetEnvelope:
    """Exact mode-aware token overhead & working budget envelope (Spec 28 §20–§21)."""

    mode: AssemblyMode
    total_budget: int
    t_zone1: int
    c_frame: int
    c_z2_struct: int
    c_overhead: int
    delta_bpe: int
    working_budget: int
    theta_reset: float
    prefix_reset_triggered: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "total_budget": self.total_budget,
            "t_zone1": self.t_zone1,
            "c_frame": self.c_frame,
            "c_z2_struct": self.c_z2_struct,
            "c_overhead": self.c_overhead,
            "delta_bpe": self.delta_bpe,
            "working_budget": self.working_budget,
            "theta_reset": self.theta_reset,
            "prefix_reset_triggered": self.prefix_reset_triggered,
        }


@dataclass(frozen=True, slots=True)
class ADCOv121Result:
    """Complete deterministic output of the ADCO v1.2.1 optimization engine."""

    algorithm_version: AlgorithmVersion
    selection: ContextSelection
    final_state: dict[str, ContextTier]
    zone1_state: dict[str, ContextTier]
    zone2_state: dict[str, ContextTier]
    objective_value: float
    free_objective_value: float
    anchored_objective_value: float | None
    chosen_branch: str
    solver_regime: SolverRegime
    anchor_spec: AnchorSpec
    anchor_satisfied: bool
    completeness: DependencyCompletenessMetrics
    budget_envelope: TwoZoneBudgetEnvelope
    candidate_universe_ids: tuple[str, ...]
    degraded_dependencies: tuple[str, ...]
    omitted_dependencies: tuple[OmittedDependency, ...]
    downgraded_targets: tuple[str, ...]
    recovery_notices: tuple[str, ...]
    additive_zone2_tokens: int
    exact_rendered_tokens: int
    rendered_text: str
    stopping_reason: str
    elapsed_seconds: float
    enable_oop_resolution: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm_version": self.algorithm_version.value,
            "objective_value": round(self.objective_value, 9),
            "free_objective_value": round(self.free_objective_value, 9),
            "anchored_objective_value": (
                round(self.anchored_objective_value, 9)
                if self.anchored_objective_value is not None
                else None
            ),
            "chosen_branch": self.chosen_branch,
            "solver_regime": self.solver_regime.value,
            "anchor_spec": self.anchor_spec.to_dict(),
            "anchor_satisfied": self.anchor_satisfied,
            "completeness": self.completeness.to_dict(),
            "budget_envelope": self.budget_envelope.to_dict(),
            "candidate_universe_size": len(self.candidate_universe_ids),
            "selected_count": len(self.final_state),
            "zone1_count": len(self.zone1_state),
            "zone2_count": len(self.zone2_state),
            "degraded_dependencies": list(self.degraded_dependencies),
            "omitted_dependencies": [
                {
                    "source_symbol_id": o.source_symbol_id,
                    "target_symbol_id": o.target_symbol_id,
                    "reason": o.reason,
                }
                for o in self.omitted_dependencies
            ],
            "downgraded_targets": list(self.downgraded_targets),
            "recovery_notices": list(self.recovery_notices),
            "additive_zone2_tokens": self.additive_zone2_tokens,
            "exact_rendered_tokens": self.exact_rendered_tokens,
            "stopping_reason": self.stopping_reason,
            "enable_oop_resolution": self.enable_oop_resolution,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class PairedMILPOracleResult:
    """Exact Two-Zone paired MILP oracle output (Spec 28 §23–§24)."""

    free_state: dict[str, ContextTier]
    free_objective_value: float
    free_additive_tokens: int
    free_solver_status: str
    anchored_feasible: bool
    anchored_state: dict[str, ContextTier] | None
    anchored_objective_value: float | None
    anchored_additive_tokens: int | None
    anchored_solver_status: str
    chosen_state: dict[str, ContextTier]
    chosen_objective_value: float
    chosen_branch: str
    anchor_spec: AnchorSpec
    working_budget: int
    universe_size: int
    independent_free_objective: float
    independent_anchored_objective: float | None
    elapsed_seconds: float
    free_optimality_ratio: float | None = None
    anchored_optimality_ratio: float | None = None
    decision_aligned_with_greedy: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "free_objective_value": round(self.free_objective_value, 9),
            "independent_free_objective": round(self.independent_free_objective, 9),
            "free_additive_tokens": self.free_additive_tokens,
            "free_solver_status": self.free_solver_status,
            "anchored_feasible": self.anchored_feasible,
            "anchored_objective_value": (
                round(self.anchored_objective_value, 9)
                if self.anchored_objective_value is not None
                else None
            ),
            "independent_anchored_objective": (
                round(self.independent_anchored_objective, 9)
                if self.independent_anchored_objective is not None
                else None
            ),
            "anchored_additive_tokens": self.anchored_additive_tokens,
            "anchored_solver_status": self.anchored_solver_status,
            "chosen_objective_value": round(self.chosen_objective_value, 9),
            "chosen_branch": self.chosen_branch,
            "anchor_spec": self.anchor_spec.to_dict(),
            "working_budget": self.working_budget,
            "universe_size": self.universe_size,
            "free_optimality_ratio": (
                round(self.free_optimality_ratio, 6)
                if self.free_optimality_ratio is not None
                else None
            ),
            "anchored_optimality_ratio": (
                round(self.anchored_optimality_ratio, 6)
                if self.anchored_optimality_ratio is not None
                else None
            ),
            "decision_aligned_with_greedy": self.decision_aligned_with_greedy,
        }


@dataclass(frozen=True, slots=True)
class ADCOv121TurnResult:
    """End-to-end 13-step Two-Zone / Fresh turn result for ADCO v1.2.1."""

    adco_result: ADCOv121Result
    context: AssembledContext
    rendered_text: str
    solver_regime: SolverRegime
    completeness: DependencyCompletenessMetrics
    prefix_reset_occurred: bool
    tentative_reset_unpersisted: bool
    excluded_symbol_ids: tuple[str, ...]
    provenance_issues: tuple[ProvenanceIssue, ...]
    advisory_mention_notices_emitted: tuple[str, ...]
    out_of_band_unresolved_mentions: tuple[str, ...]
    out_of_band_local_mentions: tuple[str, ...]
    delta_events: tuple[DeltaEvent, ...]
