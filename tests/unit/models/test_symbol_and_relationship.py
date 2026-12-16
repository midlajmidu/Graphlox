"""Unit tests for Symbol and Relationship models."""

from __future__ import annotations

import pytest

from graphlox.models import (
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    Symbol,
    SymbolType,
    make_symbol_id,
)


def test_symbol_line_independent_identity_and_round_trip() -> None:
    s1 = Symbol.create(
        name="verify_jwt",
        symbol_type=SymbolType.METHOD,
        file_id="file_abc",
        language="Python",
        qualified_name="AuthService.verify_jwt",
        parent_scope_id="sym_class",
        span_id="span_1",
        signature="def verify_jwt(self, token: str) -> bool:",
    )
    # Moving the function vertically changes span_id, not symbol_id.
    s2 = Symbol.create(
        name="verify_jwt",
        symbol_type=SymbolType.METHOD,
        file_id="file_abc",
        language="python",
        qualified_name="AuthService.verify_jwt",
        parent_scope_id="sym_class",
        span_id="span_2",
        signature="def verify_jwt(self, token: str) -> bool:",
    )
    assert s1.symbol_id == s2.symbol_id
    assert s1.symbol_id == make_symbol_id("file_abc", SymbolType.METHOD, "AuthService.verify_jwt")
    assert Symbol.from_dict(s1.to_dict()) == s1

    # Unresolved symbol is explicitly representable.
    unresolved = Symbol.create(
        name="external_fn",
        symbol_type=SymbolType.UNKNOWN,
        file_id="file_abc",
        language="python",
        resolution_status=ResolutionStatus.UNRESOLVED,
    )
    assert unresolved.resolution_status == ResolutionStatus.UNRESOLVED


def test_relationship_types_validation_and_round_trip() -> None:
    for rtype in RelationshipType:
        rel = Relationship(
            source_symbol_id="sym_a",
            target_symbol_id="sym_b",
            relation_type=rtype,
            provenance="ast",
            confidence=0.95,
            confidence_level=ConfidenceLevel.EXTRACTED,
            evidence="call site",
            source_location="L42",
        )
        assert Relationship.from_dict(rel.to_dict()) == rel

    unresolved_rel = Relationship(
        source_symbol_id="sym_a",
        target_symbol_id="unresolved::unknown_helper",
        relation_type=RelationshipType.CALLS,
        provenance="ast",
        confidence=0.4,
        confidence_level=ConfidenceLevel.AMBIGUOUS,
        resolution_status=ResolutionStatus.UNRESOLVED,
    )
    assert unresolved_rel.resolution_status == ResolutionStatus.UNRESOLVED

    for bad_conf in (-0.1, 1.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            Relationship("sym_a", "sym_b", RelationshipType.CALLS, "ast", confidence=bad_conf)
