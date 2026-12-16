"""Authoritative ADCO v1.1 objective evaluator and exact marginal gain (Phase 1.6).

Implements:
    F(S) = sum_{v: S(v) > 0} u(v, S(v)) + w_cov * Cov_match(S, R)
    u(v, ell) = eta(ell, kappa) * p_conf(v) * s_fresh(v)
                * (w_rel * s_rel(v, Q) + w_dep * s_dep(v | C_0, G, kappa))
    Delta F(B | S) = F(S oplus B) - F(S)
"""

from __future__ import annotations

from collections.abc import Mapping

from graphlox.intelligence.candidates import CandidateFeatureRecord
from graphlox.intelligence.expansion import TaskKind
from graphlox.intelligence.requirements import RequirementSet
from graphlox.models import Candidate, ContextTier
from graphlox.optimization.config import ADCOConfig


def apply_bundle(
    state: Mapping[str, ContextTier],
    bundle: Mapping[str, ContextTier],
) -> dict[str, ContextTier]:
    """Monotone tier-upgrade operator ``(S oplus B)(v) = max(S(v), B(v))``."""
    updated = dict(state)
    for sid, tier in bundle.items():
        cur = updated.get(sid, ContextTier.EXCLUDED)
        if tier > cur:
            updated[sid] = tier
    return updated


class ADCOObjectiveEvaluator:
    """Single authoritative evaluator for ADCO v1.1 objective, coverage, and marginal gain."""

    def __init__(
        self,
        *,
        candidates: Mapping[str, Candidate],
        features: Mapping[str, CandidateFeatureRecord],
        requirements: RequirementSet,
        task_kind: TaskKind,
        config: ADCOConfig,
    ) -> None:
        self._candidates = dict(candidates)
        self._features = dict(features)
        self._requirements = requirements
        self._task_kind = task_kind
        self._config = config

        # Pre-index requirement match scores for fast O(|R|) evaluation.
        self._match_table: dict[str, dict[str, float]] = {
            sid: dict(feat.requirement_matches) for sid, feat in self._features.items()
        }
        self._matchable_reqs = self._requirements.matchable_requirements
        self._all_reqs = self._requirements.requirements
        self._matchable_weight_sum = sum(r.weight for r in self._matchable_reqs)
        self._total_weight_sum = sum(r.weight for r in self._all_reqs)

    @property
    def config(self) -> ADCOConfig:
        return self._config

    @property
    def task_kind(self) -> TaskKind:
        return self._task_kind

    def node_utility(self, symbol_id: str, tier: ContextTier) -> float:
        """Compute ``u(v, ell)`` for a single node at *tier* (0.0 if excluded)."""
        if tier == ContextTier.EXCLUDED:
            return 0.0
        cand = self._candidates.get(symbol_id)
        if cand is None:
            return 0.0
        eta = self._config.eta(tier, self._task_kind)
        return (
            eta
            * cand.confidence_score
            * cand.freshness_score
            * (
                self._config.w_rel * cand.relevance_score
                + self._config.w_dep * cand.dependency_score
            )
        )

    def _weighted_coverage_numerator(self, state: Mapping[str, ContextTier]) -> float:
        num = 0.0
        selected = [(sid, t) for sid, t in state.items() if t > ContextTier.EXCLUDED]
        if not selected:
            return 0.0
        for req in self._matchable_reqs:
            best_match = 0.0
            for sid, tier in selected:
                m = self._match_table.get(sid, {}).get(req.req_id, 0.0)
                if m > 0.0:
                    val = self._config.eta(tier, self._task_kind) * m
                    if val > best_match:
                        best_match = val
            num += req.weight * best_match
        return num

    def matchable_coverage(self, state: Mapping[str, ContextTier]) -> float:
        """Compute weighted normalized ``Cov_match(S, R)`` over ``R_match``."""
        if not self._matchable_reqs or self._matchable_weight_sum <= 0.0:
            return 1.0
        return self._weighted_coverage_numerator(state) / self._matchable_weight_sum

    def total_coverage(self, state: Mapping[str, ContextTier]) -> float:
        """Compute weighted normalized ``Cov_total(S, R)`` over full ``R``."""
        if not self._all_reqs or self._total_weight_sum <= 0.0:
            return 1.0
        return self._weighted_coverage_numerator(state) / self._total_weight_sum

    def evaluate(self, state: Mapping[str, ContextTier]) -> float:
        """Compute authoritative global objective ``F(S)``."""
        node_sum = sum(
            self.node_utility(sid, tier)
            for sid, tier in state.items()
            if tier > ContextTier.EXCLUDED
        )
        cov = self.matchable_coverage(state)
        return node_sum + self._config.w_cov * cov

    def marginal_gain(
        self,
        state: Mapping[str, ContextTier],
        bundle: Mapping[str, ContextTier],
    ) -> float:
        """Compute exact discrete derivative ``Delta F(B | S) = F(S oplus B) - F(S)``."""
        upgraded = apply_bundle(state, bundle)
        return self.evaluate(upgraded) - self.evaluate(state)
