"""Source-span and Tier 1/2/3 representation contracts for ADCO v1.1.

Indexing conventions:
- Line numbers (``start_line``, ``end_line``): 1-based, inclusive on both ends.
- Byte offsets (``start_byte``, ``end_byte``): 0-based, end-exclusive ``[start_byte, end_byte)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import ContextTier, SymbolType
from graphlox.models.repository import (
    SCHEMA_VERSION,
    is_valid_sha256,
    normalize_relative_path,
)


@dataclass(frozen=True, slots=True)
class SymbolSpan:
    """Exact source span of a symbol using 1-based lines and 0-based end-exclusive bytes."""

    span_id: str
    symbol_id: str
    file_id: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    source_hash: str
    language: str
    parent_span_id: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.span_id or not self.span_id.strip():
            raise ValueError("span_id must be non-empty")
        if not self.symbol_id or not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if not self.file_id or not self.file_id.strip():
            raise ValueError("file_id must be non-empty")
        if self.start_line < 1:
            raise ValueError(f"start_line must be >= 1, got: {self.start_line}")
        if self.end_line < self.start_line:
            raise ValueError(f"end_line ({self.end_line}) < start_line ({self.start_line})")
        if self.start_byte < 0:
            raise ValueError(f"start_byte must be >= 0, got: {self.start_byte}")
        if self.end_byte < self.start_byte:
            raise ValueError(f"end_byte ({self.end_byte}) < start_byte ({self.start_byte})")
        if not is_valid_sha256(self.source_hash):
            raise ValueError(f"source_hash must be valid SHA-256 hex, got: {self.source_hash!r}")
        if not self.language or not self.language.strip():
            raise ValueError("language must be non-empty")
        object.__setattr__(self, "language", self.language.strip().lower())

    def contains(self, other: SymbolSpan) -> bool:
        """Return True iff *other* lies within this span in the same file and revision."""
        if self.file_id != other.file_id or self.source_hash != other.source_hash:
            return False
        if self.span_id == other.span_id:
            return False
        return self.start_byte <= other.start_byte and other.end_byte <= self.end_byte

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "span_id": self.span_id,
            "symbol_id": self.symbol_id,
            "file_id": self.file_id,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "source_hash": self.source_hash,
            "language": self.language,
            "parent_span_id": self.parent_span_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SymbolSpan:
        return cls(
            span_id=str(data["span_id"]),
            symbol_id=str(data["symbol_id"]),
            file_id=str(data["file_id"]),
            start_line=int(data["start_line"]),
            end_line=int(data["end_line"]),
            start_byte=int(data["start_byte"]),
            end_byte=int(data["end_byte"]),
            source_hash=str(data["source_hash"]),
            language=str(data["language"]),
            parent_span_id=data.get("parent_span_id"),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )


@dataclass(frozen=True, slots=True)
class Tier1Summary:
    """Tier 1 representation: compact metadata summary for a symbol."""

    symbol_id: str
    symbol_type: SymbolType
    name: str
    file_path: str
    source_location: str
    summary_text: str | None = None
    token_cost: int | None = None
    tier: ContextTier = ContextTier.TIER_1_SUMMARY
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if not self.name.strip():
            raise ValueError("name must be non-empty")
        object.__setattr__(self, "file_path", normalize_relative_path(self.file_path))
        if self.tier != ContextTier.TIER_1_SUMMARY:
            raise ValueError("Tier1Summary must use ContextTier.TIER_1_SUMMARY")
        if self.token_cost is not None and self.token_cost < 0:
            raise ValueError("token_cost must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tier": int(self.tier),
            "symbol_id": self.symbol_id,
            "symbol_type": self.symbol_type.value,
            "name": self.name,
            "file_path": self.file_path,
            "source_location": self.source_location,
            "summary_text": self.summary_text,
            "token_cost": self.token_cost,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Tier1Summary:
        return cls(
            symbol_id=str(data["symbol_id"]),
            symbol_type=SymbolType(data["symbol_type"]),
            name=str(data["name"]),
            file_path=str(data["file_path"]),
            source_location=str(data["source_location"]),
            summary_text=data.get("summary_text"),
            token_cost=data.get("token_cost"),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )


@dataclass(frozen=True, slots=True)
class Tier2Signature:
    """Tier 2 representation: contract signature / AST skeleton without full body."""

    symbol_id: str
    span_id: str
    signature_text: str
    class_header: str | None = None
    structural_declarations: tuple[str, ...] = ()
    import_context: tuple[str, ...] = ()
    token_cost: int | None = None
    tier: ContextTier = ContextTier.TIER_2_SIGNATURE
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if not self.span_id.strip():
            raise ValueError("span_id must be non-empty")
        if not self.signature_text.strip():
            raise ValueError("signature_text must be non-empty")
        if self.tier != ContextTier.TIER_2_SIGNATURE:
            raise ValueError("Tier2Signature must use ContextTier.TIER_2_SIGNATURE")
        if self.token_cost is not None and self.token_cost < 0:
            raise ValueError("token_cost must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tier": int(self.tier),
            "symbol_id": self.symbol_id,
            "span_id": self.span_id,
            "signature_text": self.signature_text,
            "class_header": self.class_header,
            "structural_declarations": list(self.structural_declarations),
            "import_context": list(self.import_context),
            "token_cost": self.token_cost,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Tier2Signature:
        return cls(
            symbol_id=str(data["symbol_id"]),
            span_id=str(data["span_id"]),
            signature_text=str(data["signature_text"]),
            class_header=data.get("class_header"),
            structural_declarations=tuple(data.get("structural_declarations", ())),
            import_context=tuple(data.get("import_context", ())),
            token_cost=data.get("token_cost"),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )


@dataclass(frozen=True, slots=True)
class Tier3FullCode:
    """Tier 3 representation: full source span or lazy reference to retrieve it."""

    symbol_id: str
    span: SymbolSpan
    source_hash: str
    content: str | None = None
    source_ref: str | None = None
    token_cost: int | None = None
    tier: ContextTier = ContextTier.TIER_3_FULL_CODE
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.symbol_id.strip():
            raise ValueError("symbol_id must be non-empty")
        if self.symbol_id != self.span.symbol_id:
            raise ValueError("Tier3FullCode symbol_id must match span.symbol_id")
        if not is_valid_sha256(self.source_hash):
            raise ValueError("source_hash must be a valid SHA-256 hex digest")
        if self.source_hash != self.span.source_hash:
            raise ValueError("Tier3FullCode source_hash must match span.source_hash")
        if self.content is None and (self.source_ref is None or not self.source_ref.strip()):
            raise ValueError("Tier3FullCode requires either content or a non-empty source_ref")
        if self.tier != ContextTier.TIER_3_FULL_CODE:
            raise ValueError("Tier3FullCode must use ContextTier.TIER_3_FULL_CODE")
        if self.token_cost is not None and self.token_cost < 0:
            raise ValueError("token_cost must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tier": int(self.tier),
            "symbol_id": self.symbol_id,
            "span": self.span.to_dict(),
            "source_hash": self.source_hash,
            "content": self.content,
            "source_ref": self.source_ref,
            "token_cost": self.token_cost,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Tier3FullCode:
        return cls(
            symbol_id=str(data["symbol_id"]),
            span=SymbolSpan.from_dict(data["span"]),
            source_hash=str(data["source_hash"]),
            content=data.get("content"),
            source_ref=data.get("source_ref"),
            token_cost=data.get("token_cost"),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
