"""Incremental repository change detection and transactional graph updates (Phase 1.10).

Detects added, modified, deleted, and safely identifiable renamed files via SHA-256
content hashes, reparses only affected files (reusing cached extractions for unchanged
files), rebuilds cross-file relationships deterministically so the resulting graph is
guaranteed equivalent to a clean full rebuild, and persists atomically via SQLite.
"""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.ingestion.scanner import DEFAULT_EXCLUDED_DIRS, scan_python_repository
from graphlox.models import CodeGraph, SourceFile
from graphlox.parsing.models import (
    ExtractionStats,
    FileExtractionResult,
    ParseDiagnostic,
    ParseStatus,
    RepositoryExtractionResult,
)
from graphlox.parsing.python_parser import PythonParser
from graphlox.persistence.sqlite_store import SQLiteGraphStore


@dataclass(frozen=True, slots=True)
class RenamedFile:
    """Safely identified 1-to-1 file rename matched by identical SHA-256 content hash."""

    old_relative_path: str
    new_relative_path: str
    content_hash: str


@dataclass(frozen=True, slots=True)
class RepositoryChangeSet:
    """Deterministic diff between a previous indexed snapshot and current repository files."""

    repo_id: str
    added: tuple[SourceFile, ...]
    modified: tuple[SourceFile, ...]
    deleted: tuple[SourceFile, ...]
    renamed: tuple[RenamedFile, ...]
    unchanged: tuple[SourceFile, ...]
    scan_errors: tuple[tuple[str, str], ...] = ()

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.modified or self.deleted or self.renamed)


@dataclass(frozen=True, slots=True)
class IncrementalUpdateResult:
    """Complete result and telemetry of an incremental repository graph update."""

    graph: CodeGraph
    changes: RepositoryChangeSet
    files_reparsed: int
    files_reused_from_cache: int
    full_rebuild_performed: bool
    elapsed_seconds: float
    persisted: bool = False


class FileExtractionCache:
    """Content-addressed in-memory cache of :class:`FileExtractionResult` keyed by path+hash."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, bool], FileExtractionResult] = {}

    def get(
        self,
        relative_path: str,
        content_hash: str,
        *,
        include_tier3_content: bool = True,
    ) -> FileExtractionResult | None:
        return self._entries.get((relative_path, content_hash, include_tier3_content))

    def put(
        self,
        result: FileExtractionResult,
        *,
        include_tier3_content: bool = True,
    ) -> None:
        sf = result.source_file
        self._entries[(sf.relative_path, sf.content_hash, include_tier3_content)] = result

    def invalidate_path(self, relative_path: str) -> None:
        to_remove = [k for k in self._entries if k[0] == relative_path]
        for k in to_remove:
            del self._entries[k]

    def __len__(self) -> int:
        return len(self._entries)


def detect_repository_changes(
    root: Path | str,
    previous_files: Mapping[str, SourceFile],
    *,
    revision: str | None = None,
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS,
    extra_excluded_dirs: Iterable[str] = (),
) -> RepositoryChangeSet:
    """Compare current repository files against *previous_files* (keyed by relative_path)."""
    scan = scan_python_repository(
        root,
        revision=revision,
        excluded_dirs=excluded_dirs,
        extra_excluded_dirs=extra_excluded_dirs,
    )
    current_map: dict[str, SourceFile] = {sf.relative_path: sf for sf in scan.files}

    unchanged: list[SourceFile] = []
    modified: list[SourceFile] = []
    raw_added: list[SourceFile] = []
    raw_deleted: list[SourceFile] = []

    for rel_path, cur_sf in sorted(current_map.items()):
        prev_sf = previous_files.get(rel_path)
        if prev_sf is None:
            raw_added.append(cur_sf)
        elif prev_sf.content_hash == cur_sf.content_hash:
            unchanged.append(cur_sf)
        else:
            modified.append(cur_sf)

    for rel_path, prev_sf in sorted(previous_files.items()):
        if rel_path not in current_map:
            raw_deleted.append(prev_sf)

    # Safe 1-to-1 rename detection: only pair deleted/added files when a content_hash appears
    # exactly once in raw_deleted AND exactly once in raw_added (avoids false matches on
    # empty __init__.py or duplicated boilerplate files).
    del_by_hash: dict[str, list[SourceFile]] = defaultdict(list)
    add_by_hash: dict[str, list[SourceFile]] = defaultdict(list)
    for sf in raw_deleted:
        del_by_hash[sf.content_hash].append(sf)
    for sf in raw_added:
        add_by_hash[sf.content_hash].append(sf)

    renamed: list[RenamedFile] = []
    matched_deleted_paths: set[str] = set()
    matched_added_paths: set[str] = set()

    for digest, del_list in sorted(del_by_hash.items()):
        add_list = add_by_hash.get(digest)
        if len(del_list) == 1 and add_list is not None and len(add_list) == 1:
            old_sf = del_list[0]
            new_sf = add_list[0]
            renamed.append(
                RenamedFile(
                    old_relative_path=old_sf.relative_path,
                    new_relative_path=new_sf.relative_path,
                    content_hash=digest,
                )
            )
            matched_deleted_paths.add(old_sf.relative_path)
            matched_added_paths.add(new_sf.relative_path)

    final_added = tuple(sf for sf in raw_added if sf.relative_path not in matched_added_paths)
    final_deleted = tuple(sf for sf in raw_deleted if sf.relative_path not in matched_deleted_paths)

    return RepositoryChangeSet(
        repo_id=scan.repository.repo_id,
        added=final_added,
        modified=tuple(modified),
        deleted=final_deleted,
        renamed=tuple(renamed),
        unchanged=tuple(unchanged),
        scan_errors=tuple((e.relative_path, e.reason) for e in scan.errors),
    )


def _extract_single_file(
    parser: PythonParser,
    resolved_root: Path,
    sf: SourceFile,
    *,
    include_tier3_content: bool,
) -> FileExtractionResult:
    fpath = resolved_root / sf.relative_path
    t0 = time.perf_counter()
    try:
        raw_bytes = fpath.read_bytes()
        parsed = parser.parse_file(sf, raw_bytes)
        return parser.extract_all(parsed, include_tier3_content=include_tier3_content)
    except Exception as exc:  # noqa: BLE001
        return FileExtractionResult(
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
            elapsed_seconds=time.perf_counter() - t0,
        )


def incremental_update_graph(
    root: Path | str,
    previous_graph: CodeGraph | None = None,
    *,
    cache: FileExtractionCache | None = None,
    store: SQLiteGraphStore | None = None,
    revision: str | None = None,
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS,
    extra_excluded_dirs: Iterable[str] = (),
    include_tier3_content: bool = True,
    force_full_rebuild: bool = False,
    enable_oop_resolution: bool = False,
) -> IncrementalUpdateResult:
    """Incrementally update a repository :class:`CodeGraph` with full-rebuild equivalence.

    - Reparses only added, modified, renamed, or cache-missed files.
    - Invalidates cache entries for deleted, modified, and renamed paths.
    - Falls back to a clean full rebuild when *previous_graph* is absent, mismatched, or
      *force_full_rebuild* is True.
    - Persists atomically inside a SQLite transaction when *store* is supplied.
    """
    t0 = time.perf_counter()
    active_cache = cache if cache is not None else FileExtractionCache()

    if force_full_rebuild or previous_graph is None:
        extraction = extract_python_repository(
            root,
            revision=revision,
            excluded_dirs=excluded_dirs,
            extra_excluded_dirs=extra_excluded_dirs,
            include_tier3_content=include_tier3_content,
        )
        for fr in extraction.file_results:
            active_cache.put(fr, include_tier3_content=include_tier3_content)
        graph = build_code_graph(extraction, enable_oop_resolution=enable_oop_resolution)
        persisted = False
        if store is not None:
            store.save_graph(graph)
            persisted = True
        empty_changes = RepositoryChangeSet(
            repo_id=graph.repo_id,
            added=tuple(graph.source_files()),
            modified=(),
            deleted=(),
            renamed=(),
            unchanged=(),
            scan_errors=extraction.scan_errors,
        )
        return IncrementalUpdateResult(
            graph=graph,
            changes=empty_changes,
            files_reparsed=len(extraction.file_results),
            files_reused_from_cache=0,
            full_rebuild_performed=True,
            elapsed_seconds=time.perf_counter() - t0,
            persisted=persisted,
        )

    prev_files = {sf.relative_path: sf for sf in previous_graph.source_files()}
    changes = detect_repository_changes(
        root,
        prev_files,
        revision=revision,
        excluded_dirs=excluded_dirs,
        extra_excluded_dirs=extra_excluded_dirs,
    )

    if changes.repo_id != previous_graph.repo_id:
        return incremental_update_graph(
            root,
            None,
            cache=active_cache,
            store=store,
            revision=revision,
            excluded_dirs=excluded_dirs,
            extra_excluded_dirs=extra_excluded_dirs,
            include_tier3_content=include_tier3_content,
            force_full_rebuild=True,
            enable_oop_resolution=enable_oop_resolution,
        )

    if not changes.has_changes:
        return IncrementalUpdateResult(
            graph=previous_graph,
            changes=changes,
            files_reparsed=0,
            files_reused_from_cache=len(changes.unchanged),
            full_rebuild_performed=False,
            elapsed_seconds=time.perf_counter() - t0,
            persisted=False,
        )

    # Invalidate stale cache entries for deleted, modified, and renamed paths.
    for sf in changes.deleted:
        active_cache.invalidate_path(sf.relative_path)
    for sf in changes.modified:
        active_cache.invalidate_path(sf.relative_path)
    for ren in changes.renamed:
        active_cache.invalidate_path(ren.old_relative_path)

    scan = scan_python_repository(
        root,
        revision=revision,
        excluded_dirs=excluded_dirs,
        extra_excluded_dirs=extra_excluded_dirs,
    )
    resolved_root = Path(scan.repository.root_path)
    parser = PythonParser()

    file_results: list[FileExtractionResult] = []
    reparsed = 0
    reused = 0
    parse_failures = 0
    total_symbols = 0
    total_spans = 0

    for sf in scan.files:
        cached = active_cache.get(
            sf.relative_path, sf.content_hash, include_tier3_content=include_tier3_content
        )
        if cached is not None:
            fr = cached
            reused += 1
        else:
            fr = _extract_single_file(
                parser, resolved_root, sf, include_tier3_content=include_tier3_content
            )
            active_cache.put(fr, include_tier3_content=include_tier3_content)
            reparsed += 1

        if fr.parse_status != ParseStatus.OK:
            parse_failures += 1
        total_symbols += len(fr.symbols)
        total_spans += len(fr.spans)
        file_results.append(fr)

    stats = ExtractionStats(
        files_scanned=len(scan.files),
        files_parsed=sum(1 for r in file_results if r.parse_status != ParseStatus.FAILED),
        parse_failures=parse_failures,
        symbols_extracted=total_symbols,
        spans_extracted=total_spans,
        bytes_processed=scan.total_bytes,
        elapsed_seconds=time.perf_counter() - t0,
    )
    extraction = RepositoryExtractionResult(
        repository=scan.repository,
        file_results=tuple(file_results),
        scan_errors=changes.scan_errors,
        stats=stats,
    )
    updated_graph = build_code_graph(extraction, enable_oop_resolution=enable_oop_resolution)
    persisted = False
    if store is not None:
        store.save_graph(updated_graph)
        persisted = True

    return IncrementalUpdateResult(
        graph=updated_graph,
        changes=changes,
        files_reparsed=reparsed,
        files_reused_from_cache=reused,
        full_rebuild_performed=False,
        elapsed_seconds=time.perf_counter() - t0,
        persisted=persisted,
    )
