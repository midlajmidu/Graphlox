"""Canonical enumerations for GraphLox data models."""

from __future__ import annotations

from enum import IntEnum, StrEnum


class SymbolType(StrEnum):
    """Canonical software symbol categories."""

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    IMPORT = "import"
    VARIABLE = "variable"
    ATTRIBUTE = "attribute"
    TEST = "test"
    UNKNOWN = "unknown"


class RelationshipType(StrEnum):
    """Canonical directed relationship types between symbols."""

    CALLS = "calls"
    IMPORTS = "imports"
    INHERITS = "inherits"
    CONTAINS = "contains"
    TESTS = "tests"


class ConfidenceLevel(StrEnum):
    """Categorical provenance confidence for extracted facts."""

    EXTRACTED = "EXTRACTED"
    INFERRED = "INFERRED"
    AMBIGUOUS = "AMBIGUOUS"


class ResolutionStatus(StrEnum):
    """Resolution state for symbols and relationships."""

    RESOLVED = "resolved"
    PARTIAL = "partial"
    UNRESOLVED = "unresolved"


class ContextTier(IntEnum):
    """ADCO v1.1 context representation tiers."""

    EXCLUDED = 0
    TIER_1_SUMMARY = 1
    TIER_2_SIGNATURE = 2
    TIER_3_FULL_CODE = 3


class SelectionStatus(StrEnum):
    """Lifecycle status of a candidate during context selection."""

    UNSELECTED = "unselected"
    SELECTED = "selected"
    DOWNGRADED = "downgraded"
    REJECTED = "rejected"


class IndexStatus(StrEnum):
    """Indexing freshness state of a repository."""

    UNINDEXED = "unindexed"
    FRESH = "fresh"
    STALE = "stale"
    PARTIAL = "partial"
