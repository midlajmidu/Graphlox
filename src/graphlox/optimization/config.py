"""Configuration and frozen ADCO v1.1 parameter definitions."""

from __future__ import annotations

from dataclasses import dataclass, field

from graphlox.intelligence.expansion import TaskKind
from graphlox.models import ContextTier

# Default strictly increasing tier fidelity factors eta(tier, task_kind) in [0, 1].
DEFAULT_TIER_FIDELITIES: dict[TaskKind, dict[ContextTier, float]] = {
    TaskKind.BUG_FIX: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.20,
        ContextTier.TIER_2_SIGNATURE: 0.55,
        ContextTier.TIER_3_FULL_CODE: 1.0,
    },
    TaskKind.FEATURE: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.20,
        ContextTier.TIER_2_SIGNATURE: 0.60,
        ContextTier.TIER_3_FULL_CODE: 1.0,
    },
    TaskKind.REFACTOR: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.20,
        ContextTier.TIER_2_SIGNATURE: 0.65,
        ContextTier.TIER_3_FULL_CODE: 1.0,
    },
    TaskKind.TEST: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.20,
        ContextTier.TIER_2_SIGNATURE: 0.55,
        ContextTier.TIER_3_FULL_CODE: 1.0,
    },
    TaskKind.EXPLAIN: {
        ContextTier.EXCLUDED: 0.0,
        ContextTier.TIER_1_SUMMARY: 0.30,
        ContextTier.TIER_2_SIGNATURE: 0.70,
        ContextTier.TIER_3_FULL_CODE: 1.0,
    },
}


@dataclass(frozen=True, slots=True)
class ADCOConfig:
    """Explicit, reproducible hyperparameter configuration for ADCO v1.1."""

    w_rel: float = 0.50
    w_dep: float = 0.50
    w_cov: float = 1.00
    gamma_cov: float = 0.90
    epsilon_util: float = 1e-5
    max_iterations: int = 4
    max_depth: int = 3
    bpe_margin_ratio: float = 0.02
    freshness_stale_factor: float = 0.50
    tier_fidelities: dict[TaskKind, dict[ContextTier, float]] = field(
        default_factory=lambda: {k: dict(v) for k, v in DEFAULT_TIER_FIDELITIES.items()}
    )

    def __post_init__(self) -> None:
        if self.w_rel < 0.0 or self.w_dep < 0.0 or self.w_cov < 0.0:
            raise ValueError("ADCO weights must be non-negative")
        if not (0.0 < self.gamma_cov <= 1.0):
            raise ValueError(f"gamma_cov must be in (0, 1], got: {self.gamma_cov}")
        if self.epsilon_util < 0.0:
            raise ValueError(f"epsilon_util must be >= 0, got: {self.epsilon_util}")
        if self.max_iterations < 1:
            raise ValueError(f"max_iterations must be >= 1, got: {self.max_iterations}")
        if self.max_depth < 0:
            raise ValueError(f"max_depth must be >= 0, got: {self.max_depth}")
        if not (0.0 <= self.bpe_margin_ratio < 0.5):
            raise ValueError(f"bpe_margin_ratio must be in [0, 0.5), got: {self.bpe_margin_ratio}")

    def eta(self, tier: ContextTier, task_kind: TaskKind) -> float:
        """Return strictly increasing tier fidelity eta(tier, task_kind)."""
        return self.tier_fidelities[task_kind][tier]
