"""Canonical Symbol model with line-number-independent identity.

Identity stability:
    :func:`make_symbol_id` derives a deterministic hash from ``(file_id, symbol_type,
    qualified_name_or_name, disambiguator)`` rather than line numbers. Moving a function
    or class vertically within the same file preserves its ``symbol_id`` across incremental
    updates. Renaming a symbol or moving it to another file produces a new ``symbol_id``.
    Overloaded or duplicate local definitions within the same scope use an optional
    ordinal/signature ``disambiguator`` to stay unique.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import ResolutionStatus, SymbolType
from graphlox.models.repository import SCHEMA_VERSION


def make_symbol_id(
    file_id: str,
    symbol_type: SymbolType,
    qualified_or_name: str,
    disambiguator: str | None = None,
) -> str:
    """Create a deterministic, line-independent symbol identifier."""
    if not file_id or not file_id.strip():
        raise ValueError("file_id must be non-empty")
    if not qualified_or_name or not qualified_or_name.strip():
        raise ValueError("qualified_or_name must be non-empty")
    raw = f"{file_id}:{symbol_type.value}:{qualified_or_name.strip()}:{disambiguator or ''}"
    return f"sym_{hashlib.sha256(raw.encode()).hexdigest()[:16]}"


@dataclass(frozen=True, slots=True)
class Symbol:
    """Canonical representation of a code symbol in a repository knowledge graph."""

    symbol_id: str
    name: str
    symbol_type: SymbolType
    file_id: str
    language: str
    qualified_name: str | None = None
    parent_scope_id: str | None = None
    span_id: str | None = None
    signature: str | None = None
    resolution_status: ResolutionStatus = ResolutionStatus.RESOLVED
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.symbol_id or not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if not self.name or not self.name.strip():
            raise ValueError("name must be non-empty")
        if not self.file_id or not self.file_id.strip():
            raise ValueError("file_id must be non-empty")
        if not self.language or not self.language.strip():
            raise ValueError("language must be non-empty")
        object.__setattr__(self, "language", self.language.strip().lower())

    @classmethod
    def create(
        cls,
        name: str,
        symbol_type: SymbolType,
        file_id: str,
        language: str,
        *,
        qualified_name: str | None = None,
        parent_scope_id: str | None = None,
        span_id: str | None = None,
        signature: str | None = None,
        resolution_status: ResolutionStatus = ResolutionStatus.RESOLVED,
        disambiguator: str | None = None,
    ) -> Symbol:
        """Construct a Symbol with its deterministic :func:`make_symbol_id`."""
        key_name = qualified_name or name
        return cls(
            symbol_id=make_symbol_id(file_id, symbol_type, key_name, disambiguator=disambiguator),
            name=name,
            symbol_type=symbol_type,
            file_id=file_id,
            language=language,
            qualified_name=qualified_name,
            parent_scope_id=parent_scope_id,
            span_id=span_id,
            signature=signature,
            resolution_status=resolution_status,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "symbol_id": self.symbol_id,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "symbol_type": self.symbol_type.value,
            "file_id": self.file_id,
            "parent_scope_id": self.parent_scope_id,
            "span_id": self.span_id,
            "language": self.language,
            "signature": self.signature,
            "resolution_status": self.resolution_status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Symbol:
        return cls(
            symbol_id=str(data["symbol_id"]),
            name=str(data["name"]),
            qualified_name=data.get("qualified_name"),
            symbol_type=SymbolType(data["symbol_type"]),
            file_id=str(data["file_id"]),
            parent_scope_id=data.get("parent_scope_id"),
            span_id=data.get("span_id"),
            language=str(data["language"]),
            signature=data.get("signature"),
            resolution_status=ResolutionStatus(
                data.get("resolution_status", ResolutionStatus.RESOLVED.value)
            ),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
