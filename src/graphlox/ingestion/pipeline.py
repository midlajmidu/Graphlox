"""End-to-end Python repository extraction pipeline (Phase 1.3)."""

from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path

from graphlox.ingestion.scanner import DEFAULT_EXCLUDED_DIRS, scan_python_repository
from graphlox.parsing.models import (
    ExtractionStats,
    FileExtractionResult,
    ParseDiagnostic,
    ParseStatus,
    RepositoryExtractionResult,
)
from graphlox.parsing.python_parser import PythonParser


def extract_python_repository(
    root: Path | str,
    *,
    revision: str | None = None,
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS,
    extra_excluded_dirs: Iterable[str] = (),
    include_tier3_content: bool = False,
) -> RepositoryExtractionResult:
    """Scan, parse, and extract deterministic repository intelligence for Python files.

    File-level read or parse failures are isolated so one malformed file never
    aborts extraction for the rest of the repository.
    """
    t0 = time.perf_counter()
    scan = scan_python_repository(
        root,
        revision=revision,
        excluded_dirs=excluded_dirs,
        extra_excluded_dirs=extra_excluded_dirs,
    )
    resolved_root = Path(scan.repository.root_path)
    parser = PythonParser()

    file_results: list[FileExtractionResult] = []
    parse_failures = 0
    total_symbols = 0
    total_spans = 0

    for sf in scan.files:
        fpath = resolved_root / sf.relative_path
        f_t0 = time.perf_counter()
        try:
            raw_bytes = fpath.read_bytes()
            parsed = parser.parse_file(sf, raw_bytes)
            result = parser.extract_all(parsed, include_tier3_content=include_tier3_content)
        except Exception as exc:
            parse_failures += 1
            file_results.append(
                FileExtractionResult(
                    source_file=sf,
                    parse_status=ParseStatus.FAILED,
                    diagnostics=(
                        ParseDiagnostic(
                            message=f"Extraction failed: {exc}",
                            start_line=1,
                            end_line=1,
                            start_byte=0,
                            end_byte=0,
                        ),
                    ),
                    symbols=(),
                    spans=(),
                    relationships=(),
                    tier1_summaries=(),
                    tier2_signatures=(),
                    tier3_code=(),
                    import_evidence=(),
                    call_evidence=(),
                    inheritance_evidence=(),
                    elapsed_seconds=time.perf_counter() - f_t0,
                )
            )
            continue

        if result.parse_status != ParseStatus.OK:
            parse_failures += 1
        total_symbols += len(result.symbols)
        total_spans += len(result.spans)
        file_results.append(result)

    stats = ExtractionStats(
        files_scanned=len(scan.files),
        files_parsed=sum(1 for r in file_results if r.parse_status != ParseStatus.FAILED),
        parse_failures=parse_failures,
        symbols_extracted=total_symbols,
        spans_extracted=total_spans,
        bytes_processed=scan.total_bytes,
        elapsed_seconds=time.perf_counter() - t0,
    )
    return RepositoryExtractionResult(
        repository=scan.repository,
        file_results=tuple(file_results),
        scan_errors=tuple((e.relative_path, e.reason) for e in scan.errors),
        stats=stats,
    )
