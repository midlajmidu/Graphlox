"""Deterministic Python repository scanner (Layer A — Ingestion)."""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from graphlox.models import IndexStatus, Repository, SourceFile, make_repo_id

DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "site-packages",
        "node_modules",
        "dist",
        "build",
    }
)

_HASH_CHUNK_SIZE = 65536
_BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True, slots=True)
class ScanError:
    """Isolated file-level failure encountered during repository scanning."""

    relative_path: str
    reason: str


@dataclass(frozen=True, slots=True)
class ScanResult:
    """Deterministic output of scanning a local Python repository."""

    repository: Repository
    files: tuple[SourceFile, ...]
    errors: tuple[ScanError, ...]
    total_bytes: int
    elapsed_seconds: float


def _hash_and_check_binary(file_path: Path) -> tuple[str, int, bool]:
    """Stream SHA-256 hash and detect binary NUL bytes without loading whole repo."""
    hasher = hashlib.sha256()
    total_size = 0
    is_binary = False
    first_chunk = True
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            if first_chunk:
                if b"\x00" in chunk[:_BINARY_SNIFF_BYTES]:
                    is_binary = True
                first_chunk = False
            hasher.update(chunk)
            total_size += len(chunk)
    return hasher.hexdigest(), total_size, is_binary


def _is_within_root(candidate: Path, resolved_root: Path) -> bool:
    """Return True iff *candidate* resolves inside *resolved_root*."""
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    return resolved == resolved_root or resolved.is_relative_to(resolved_root)


def scan_python_repository(
    root: Path | str,
    *,
    revision: str | None = None,
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS,
    extra_excluded_dirs: Iterable[str] = (),
) -> ScanResult:
    """Discover and hash eligible Python source files under *root* deterministically.

    Args:
        root: Path to an existing local repository directory.
        revision: Optional Git SHA or snapshot identifier.
        excluded_dirs: Directory names pruned from traversal.
        extra_excluded_dirs: Additional directory names to exclude.

    Raises:
        FileNotFoundError: If *root* does not exist.
        NotADirectoryError: If *root* is not a directory.
    """
    t0 = time.perf_counter()
    root_path = Path(root)
    if not root_path.exists():
        raise FileNotFoundError(f"Repository root does not exist: {root_path}")
    if not root_path.is_dir():
        raise NotADirectoryError(f"Repository root is not a directory: {root_path}")

    resolved_root = root_path.resolve()
    repo_id = make_repo_id(str(resolved_root))
    excluded = excluded_dirs | frozenset(extra_excluded_dirs)

    discovered: list[SourceFile] = []
    errors: list[ScanError] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current_dir = Path(dirpath)
        # Prune excluded directories and symlinks escaping root deterministically.
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname in excluded:
                continue
            sub = current_dir / dname
            if sub.is_symlink() and not _is_within_root(sub, resolved_root):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            fpath = current_dir / fname
            rel_posix = fpath.relative_to(resolved_root).as_posix()
            if fpath.is_symlink() and not _is_within_root(fpath, resolved_root):
                continue
            try:
                digest, size_bytes, is_binary = _hash_and_check_binary(fpath)
            except OSError as exc:
                errors.append(ScanError(relative_path=rel_posix, reason=str(exc)))
                continue
            if is_binary:
                continue
            total_bytes += size_bytes
            discovered.append(
                SourceFile.create(
                    repo_id=repo_id,
                    relative_path=rel_posix,
                    language="python",
                    content_hash=digest,
                    size_bytes=size_bytes,
                    last_indexed_revision=revision,
                )
            )

    discovered.sort(key=lambda sf: sf.relative_path)
    errors.sort(key=lambda err: err.relative_path)
    langs = ("python",) if discovered else ()
    status = (
        IndexStatus.PARTIAL
        if errors
        else (IndexStatus.FRESH if discovered else IndexStatus.UNINDEXED)
    )
    repo = Repository(
        repo_id=repo_id,
        root_path=str(resolved_root),
        revision=revision,
        languages=langs,
        index_status=status,
    )
    return ScanResult(
        repository=repo,
        files=tuple(discovered),
        errors=tuple(errors),
        total_bytes=total_bytes,
        elapsed_seconds=time.perf_counter() - t0,
    )
