"""Unit tests for Candidate and ContextSelection contracts."""

from __future__ import annotations

import pytest

from graphlox.models import (
    Candidate,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    SelectedCandidate,
    SelectionStatus,
)


def test_candidate_validation_and_round_trip() -> None:
    cand = Candidate(
        candidate_id="cand_1",
        symbol_id="sym_1",
        relevance_score=0.85,
        dependency_score=0.40,
        freshness_score=1.0,
        confidence_score=1.0,
        tier_token_costs=(
            (ContextTier.TIER_1_SUMMARY, 15),
            (ContextTier.TIER_2_SIGNATURE, 40),
            (ContextTier.TIER_3_FULL_CODE, 180),
        ),
        selection_status=SelectionStatus.SELECTED,
    )
    assert cand.token_cost_for(ContextTier.TIER_2_SIGNATURE) == 40
    assert Candidate.from_dict(cand.to_dict()) == cand

    with pytest.raises(ValueError):
        Candidate("c", "s", relevance_score=1.5)
    with pytest.raises(ValueError):
        Candidate("c", "s", tier_token_costs=((ContextTier.TIER_1_SUMMARY, -5),))


def test_context_selection_dual_coverage_and_unresolved_invariants() -> None:
    sel = ContextSelection(
        token_budget=500,
        estimated_token_cost=320,
        selected_candidates=(
            SelectedCandidate("cand_1", "sym_1", ContextTier.TIER_3_FULL_CODE, 220),
            SelectedCandidate("cand_2", "sym_2", ContextTier.TIER_2_SIGNATURE, 45),
        ),
        matchable_coverage=1.0,
        total_coverage=0.75,
        unresolved_explicit_requirements=("missing_symbol_foo",),
        omitted_dependencies=(OmittedDependency("sym_1", "sym_9", "budget"),),
        optimization_metadata=(("stopping_reason", "budget_exhausted"),),
    )
    assert sel.within_budget
    assert not sel.all_explicit_requirements_resolved
    assert not sel.dependency_complete
    assert ContextSelection.from_dict(sel.to_dict()) == sel

    # Unresolved explicit requirements MUST NOT allow reporting 100% total_coverage.
    with pytest.raises(ValueError):
        ContextSelection(
            token_budget=500,
            estimated_token_cost=100,
            matchable_coverage=1.0,
            total_coverage=1.0,
            unresolved_explicit_requirements=("missing_req",),
        )

    # total_coverage cannot exceed matchable_coverage.
    with pytest.raises(ValueError):
        ContextSelection(
            token_budget=500,
            estimated_token_cost=100,
            matchable_coverage=0.5,
            total_coverage=0.8,
        )
