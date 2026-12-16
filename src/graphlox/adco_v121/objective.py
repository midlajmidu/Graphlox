"""Single authoritative ADCO v1.2.1 objective evaluator shared by greedy and MILP.

Implements Spec 28:
- §16.1: Authoritative global objective ``F_1_2(S)``, exact marginal gain
  ``Delta F_1_2(B | S) = F_1_2(S oplus B) - F_1_2(S) >= 0``, zero utility/match for
  dependency-only nodes ``C_ext \\ C``.
- §13.3: 3-part mandatory dependency completeness metrics
  (``tier2_complete_ratio``, ``tier1_degraded_count``, ``omitted_count``,
  ``dependency_tier2_complete``).
"""

from __future__ import annotations

from collections.abc import Mapping

from graphlox.adco_v121.intelligence import ADCOv121IntelligenceResult
from graphlox.adco_v121.models import ADCOv121Config, DependencyCompletenessMetrics
from graphlox.models import ContextTier


class ADCOv121ObjectiveEvaluator:
    """Authoritative evaluator for ``F_1_2(S)`` shared identically by greedy and MILP."""

    def __init__(
        self,
        intel: ADCOv121IntelligenceResult,
        config: ADCOv121Config | None = None,
    ) -> None:
        self._intel = intel
        self._config = config or ADCOv121Config()
        self._task_kind = intel.base_intelligence.task_kind
        self._eta = self._config.eta_for_task(self._task_kind)
        self._c_set = frozenset(intel.candidate_ids_c)
        self._candidates = {c.symbol_id: c for c in intel.base_intelligence.candidates}
        self._features = {f.symbol_id: f for f in intel.base_intelligence.features}
        self._requirements = intel.base_intelligence.requirement_set

        # Precompute matchable requirements & total matchable weight.
        self._matchable = self._requirements.matchable_requirements
        self._matchable_weight_sum = sum(r.weight for r in self._matchable)
        self._total_weight_sum = sum(r.weight for r in self._requirements.requirements)

        # Map symbol_id -> {req_id: score} STRICTLY for candidates in C (zero for C_ext \ C).
        self._sym_req_scores: dict[str, dict[str, float]] = {}
        for sid, feat in self._features.items():
            if sid in self._c_set:
                self._sym_req_scores[sid] = dict(feat.requirement_matches)

    @property
    def config(self) -> ADCOv121Config:
        return self._config

    @property
    def eta_tuple(self) -> tuple[float, float, float, float]:
        return self._eta

    def eta(self, tier: ContextTier) -> float:
        return self._eta[int(tier)]

    def match_score(self, symbol_id: str, req_id: str) -> float:
        """Return ``match(v, r)`` (0.0 for dependency-only nodes in ``C_ext \\ C``)."""
        if symbol_id not in self._c_set:
            return 0.0
        return self._sym_req_scores.get(symbol_id, {}).get(req_id, 0.0)

    def node_utility(self, symbol_id: str, tier: ContextTier) -> float:
        """Compute ``u_1_2(v, ell)`` (Spec 28 §16.1; 0.0 for ``ell=0`` or ``v not in C``)."""
        if tier == ContextTier.EXCLUDED or symbol_id not in self._c_set:
            return 0.0
        cand = self._candidates.get(symbol_id)
        if cand is None:
            return 0.0
        base = (
            self._config.w_rel * cand.relevance_score + self._config.w_dep * cand.dependency_score
        )
        return self.eta(tier) * cand.confidence_score * cand.freshness_score * base

    def matchable_coverage(self, state: Mapping[str, ContextTier]) -> float:
        """Compute weighted max-coverage ``Cov_match(S, R_1_2)`` in ``[0.0, 1.0]``."""
        if not self._matchable or self._matchable_weight_sum <= 0.0:
            return 0.0
        covered_sum = 0.0
        for req in self._matchable:
            best = 0.0
            for sid, tier in state.items():
                if tier == ContextTier.EXCLUDED or sid not in self._c_set:
                    continue
                m = self._sym_req_scores.get(sid, {}).get(req.req_id, 0.0)
                if m > 0.0:
                    val = self.eta(tier) * m
                    if val > best:
                        best = val
            covered_sum += req.weight * best
        return covered_sum / self._matchable_weight_sum

    def total_coverage(self, state: Mapping[str, ContextTier]) -> float:
        """Compute ``Cov_total(S, R_1_2)`` over all matchable + explicit + keyword requirements."""
        if not self._requirements.requirements or self._total_weight_sum <= 0.0:
            return 0.0
        covered_sum = 0.0
        for req in self._requirements.requirements:
            best = 0.0
            for sid, tier in state.items():
                if tier == ContextTier.EXCLUDED or sid not in self._c_set:
                    continue
                m = self._sym_req_scores.get(sid, {}).get(req.req_id, 0.0)
                if m > 0.0:
                    val = self.eta(tier) * m
                    if val > best:
                        best = val
            covered_sum += req.weight * best
        return covered_sum / self._total_weight_sum

    def evaluate(self, state: Mapping[str, ContextTier]) -> float:
        """Evaluate authoritative global objective ``F_1_2(S)`` (Spec 28 §16.1)."""
        node_sum = sum(
            self.node_utility(sid, tier)
            for sid, tier in state.items()
            if tier > ContextTier.EXCLUDED
        )
        return node_sum + self._config.w_cov * self.matchable_coverage(state)

    def marginal_gain(
        self,
        state: Mapping[str, ContextTier],
        bundle: Mapping[str, ContextTier],
    ) -> float:
        """Exact marginal gain ``Delta F_1_2(B | S) = F_1_2(S oplus B) - F_1_2(S)``."""
        merged: dict[str, ContextTier] = dict(state)
        changed = False
        for sid, tier in bundle.items():
            cur = merged.get(sid, ContextTier.EXCLUDED)
            if tier > cur:
                merged[sid] = tier
                changed = True
        if not changed:
            return 0.0
        return self.evaluate(merged) - self.evaluate(state)


def compute_completeness_metrics(
    state: Mapping[str, ContextTier],
    mandatory_deps_map: Mapping[str, tuple[str, ...]],
) -> DependencyCompletenessMetrics:
    """Compute exact 3-part mandatory dependency completeness metrics (Spec 28 §13.3)."""
    total_pairs = 0
    t2_sat = 0
    t1_deg = 0
    omitted = 0

    for sid, tier in sorted(state.items()):
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        for dep_id in mandatory_deps_map.get(sid, ()):
            total_pairs += 1
            dep_tier = state.get(dep_id, ContextTier.EXCLUDED)
            if dep_tier >= ContextTier.TIER_2_SIGNATURE:
                t2_sat += 1
            elif dep_tier == ContextTier.TIER_1_SUMMARY:
                t1_deg += 1
            else:
                omitted += 1

    ratio = (t2_sat / total_pairs) if total_pairs > 0 else 1.0
    complete = (t1_deg == 0) and (omitted == 0)
    return DependencyCompletenessMetrics(
        tier2_complete_ratio=ratio,
        tier1_degraded_count=t1_deg,
        omitted_count=omitted,
        dependency_tier2_complete=complete,
        total_mandatory_pairs=total_pairs,
        tier2_satisfied_pairs=t2_sat,
    )
