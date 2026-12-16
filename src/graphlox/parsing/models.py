"""Typed data models for Python parsing, syntactic evidence, and extraction results."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from graphlox.models import (
    Relationship,
    Repository,
    ResolutionStatus,
    SourceFile,
    Symbol,
    SymbolSpan,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)


class ParseStatus(StrEnum):
    """Explicit syntax parse outcome for a source file."""

    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ParseDiagnostic:
    """Syntax error or missing-token diagnostic reported by Tree-sitter."""

    message: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int


@dataclass(frozen=True, slots=True)
class ParsedPythonFile:
    """Parsed syntax tree wrapper preserving original source bytes and diagnostics."""

    source_file: SourceFile
    source_bytes: bytes
    tree: Any
    status: ParseStatus
    diagnostics: tuple[ParseDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class ImportEvidence:
    """Syntactic import statement fact (unresolved cross-file target)."""

    source_symbol_id: str
    module_name: str | None
    imported_names: tuple[str, ...]
    alias: str | None
    relative_level: int
    is_wildcard: bool
    source_location: str
    imported_aliases: tuple[tuple[str, str], ...] = ()
    resolution_status: ResolutionStatus = ResolutionStatus.UNRESOLVED


@dataclass(frozen=True, slots=True)
class CallEvidence:
    """Syntactic call expression fact (unresolved callee target)."""

    source_symbol_id: str
    callee_expression: str
    source_location: str
    resolution_status: ResolutionStatus = ResolutionStatus.UNRESOLVED


@dataclass(frozen=True, slots=True)
class InheritanceEvidence:
    """Syntactic class base expression fact (unresolved superclass target)."""

    source_symbol_id: str
    base_expression: str
    source_location: str
    resolution_status: ResolutionStatus = ResolutionStatus.UNRESOLVED


@dataclass(frozen=True, slots=True)
class FileExtractionResult:
    """Complete deterministic extraction output for a single Python source file."""

    source_file: SourceFile
    parse_status: ParseStatus
    diagnostics: tuple[ParseDiagnostic, ...]
    symbols: tuple[Symbol, ...]
    spans: tuple[SymbolSpan, ...]
    relationships: tuple[Relationship, ...]
    tier1_summaries: tuple[Tier1Summary, ...]
    tier2_signatures: tuple[Tier2Signature, ...]
    tier3_code: tuple[Tier3FullCode, ...]
    import_evidence: tuple[ImportEvidence, ...]
    call_evidence: tuple[CallEvidence, ...]
    inheritance_evidence: tuple[InheritanceEvidence, ...]
    elapsed_seconds: float


@dataclass(frozen=True, slots=True)
class ExtractionStats:
    """Aggregate performance and count instrumentation for a repository run."""

    files_scanned: int
    files_parsed: int
    parse_failures: int
    symbols_extracted: int
    spans_extracted: int
    bytes_processed: int
    elapsed_seconds: float


@dataclass(frozen=True, slots=True)
class RepositoryExtractionResult:
    """Complete repository intelligence output from Phase 1.3 pipeline."""

    repository: Repository
    file_results: tuple[FileExtractionResult, ...]
    scan_errors: tuple[tuple[str, str], ...]
    stats: ExtractionStats
