"""Unit tests for deterministic requirement extraction (UDD-2) and lexical scoring."""

from __future__ import annotations

from pathlib import Path

from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import (
    RequirementKind,
    char_trigrams,
    extract_requirements,
    score_lexical_relevance,
    tokenize_identifier_aware,
)
from graphlox.models import CodeGraph

FIXTURE_REPO = (
    Path(__file__).resolve().parents[2] / "fixtures" / "python_repositories" / "sample_repo"
)


def _fixture_graph() -> CodeGraph:
    return build_code_graph(extract_python_repository(FIXTURE_REPO, include_tier3_content=False))


def test_requirement_extraction_matchable_unresolved_explicit_and_keywords() -> None:
    g = _fixture_graph()
    task = (
        'Fix `AuthService.verify` in pkg/service.py when File "pkg/helpers.py", line 6, '
        "in normalize_token fails on quantumflux tokens."
    )
    r1 = extract_requirements(
        task,
        g,
        explicit_constraints=["nonexistent_explicit_target", "BaseService"],
    )
    r2 = extract_requirements(
        task,
        g,
        explicit_constraints=["nonexistent_explicit_target", "BaseService"],
    )
    assert r1 == r2  # 100% deterministic

    matchable_keys = {r.normalized_key for r in r1.matchable_requirements}
    assert "authservice.verify" in matchable_keys
    assert "pkg/service.py" in matchable_keys
    assert "normalize_token" in matchable_keys
    assert "baseservice" in matchable_keys

    # Unmatchable explicit constraint preserved in unresolved_explicit_requirements.
    unresolved_exp_keys = {r.normalized_key for r in r1.unresolved_explicit_requirements}
    assert "nonexistent_explicit_target" in unresolved_exp_keys

    # Unmatched non-explicit keyword preserved out-of-band.
    unmatched_kw_keys = {r.normalized_key for r in r1.unmatched_non_explicit_keywords}
    assert "quantumflux" in unmatched_kw_keys
    assert all(r.weight == 0.5 for r in r1.unmatched_non_explicit_keywords)
    assert all(r.weight == 1.0 for r in r1.requirements if r.kind != RequirementKind.KEYWORD)


def test_empty_task_and_empty_graph() -> None:
    empty_g = CodeGraph(repo_id="repo_empty")
    r_empty = extract_requirements("", empty_g)
    assert r_empty.requirements == ()
    assert r_empty.matchable_requirements == ()
    assert score_lexical_relevance(empty_g, "anything", r_empty) == {}


def test_lexical_scoring_exact_partial_unicode_and_normalization() -> None:
    g = _fixture_graph()
    assert tokenize_identifier_aware("AuthService.verify_jwt") == [
        "auth",
        "service",
        "verify",
        "jwt",
    ]
    assert "caf" in char_trigrams("café_helper")

    req = extract_requirements("Update café_helper in pkg/helpers.py", g)
    scores1 = score_lexical_relevance(g, "Update café_helper in pkg/helpers.py", req)
    scores2 = score_lexical_relevance(g, "Update café_helper in pkg/helpers.py", req)
    assert scores1 == scores2

    cafe_sym = next(s for s in g.symbols() if s.name == "café_helper")
    cafe_score = scores1[cafe_sym.symbol_id]
    assert cafe_score.exact_match_score == 1.0
    assert 0.0 <= cafe_score.bm25_norm <= 1.0
    assert 0.0 <= cafe_score.trigram_score <= 1.0
    assert 0.0 < cafe_score.combined_score <= 1.0
    # café_helper must rank at or near the very top.
    top_sid = max(scores1, key=lambda sid: scores1[sid].combined_score)
    assert top_sid == cafe_sym.symbol_id


def test_unmatched_words_do_not_crowd_out_repo_keywords() -> None:
    g = _fixture_graph()
    # 10 noise words absent from repo + 1 real repo keyword ("retries") with max_keywords=2.
    noise = " ".join(f"unmatchedword{i}" for i in range(10))
    req = extract_requirements(f"{noise} retries", g, max_keywords=2)
    matchable_keys = {r.normalized_key for r in req.matchable_requirements}
    assert "retries" in matchable_keys
    assert len(req.unmatched_non_explicit_keywords) == 10
