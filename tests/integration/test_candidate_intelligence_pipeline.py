"""Integration tests for the complete Phase 1.5 candidate intelligence pipeline."""

from __future__ import annotations

from pathlib import Path

from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import TaskKind, generate_candidates

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1] / "fixtures" / "python_repositories" / "sample_repo"
)


def test_full_candidate_intelligence_pipeline_on_fixture_repo() -> None:
    graph = build_code_graph(
        extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=False)
    )
    task = (
        "Fix AuthService.verify in pkg/service.py so it handles invalid tokens "
        "and calls normalize_token safely."
    )
    res1 = generate_candidates(
        graph,
        task,
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=["missing_constraint_xyz"],
    )
    res2 = generate_candidates(
        graph,
        task,
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=["missing_constraint_xyz"],
    )

    # Full determinism across repeated runs.
    assert res1.requirement_set == res2.requirement_set
    assert res1.seed_symbol_ids == res2.seed_symbol_ids
    assert res1.candidates == res2.candidates
    assert res1.features == res2.features
    assert res1.ppr_scores == res2.ppr_scores

    # Every candidate must reference an actual symbol in CodeGraph.
    assert len(res1.candidates) > 0
    for cand in res1.candidates:
        assert graph.has_symbol(cand.symbol_id)
        assert 0.0 <= cand.relevance_score <= 1.0
        assert 0.0 <= cand.dependency_score <= 1.0

    # Unresolved explicit constraint is preserved.
    assert any(
        r.normalized_key == "missing_constraint_xyz"
        for r in res1.requirement_set.unresolved_explicit_requirements
    )

    # Key symbols (AuthService / verify / normalize_token) must appear in the candidate pool.
    cand_names = {
        graph.get_symbol(c.symbol_id).name
        for c in res1.candidates
        if graph.get_symbol(c.symbol_id) is not None
    }
    assert "AuthService" in cand_names
    assert "verify" in cand_names
    assert "normalize_token" in cand_names
