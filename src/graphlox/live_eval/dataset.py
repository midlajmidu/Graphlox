"""Strict dataset manifest validation, deterministic tree hashing, and R4-01 split guard.

Implements Stage 4.4A.2 and Readiness Audit requirement **R4-01**:
- Rejects development/calibration repositories by BOTH name AND known repository tree
  SHA-256 digests so renamed copies of dev repos cannot enter ``HELD_OUT_PRIMARY_TEST``.
- Rejects invalid manifest hashes, duplicate task IDs, unknown tasks, invalid metadata,
  missing repository checkouts, and modified repository snapshots.
- Never substitutes a manifest hash for a repository snapshot hash and never fabricates
  snapshot hashes when a local checkout is unavailable.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from graphlox.benchmarks.v121_harness import KNOWN_DEVELOPMENT_REPO_NAMES, DatasetSplit
from graphlox.intelligence.expansion import TaskKind
from graphlox.models import is_valid_sha256

# Strictly VCS / runtime / cache exclusions — NEVER excludes source, test, or config files.
EXCLUDED_TREE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".graphlox",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "venv",
        "node_modules",
        ".eggs",
    }
)
EXCLUDED_TREE_FILENAMES: frozenset[str] = frozenset({".DS_Store"})
EXCLUDED_TREE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")

# Known development/calibration repository snapshot digests (R4-01: populated from
# experiments/datasets/manifest_18task_4repo.json + Phase 3 dev smoke snapshots).
KNOWN_DEV_SNAPSHOT_SHA256S: frozenset[str] = frozenset(
    {
        "88a86af0aa9373dd6357100c7112612a53a10fee2823cdbd28532d7d65dd00c7",  # billing_demo
        "84b286e61791ff69fdeb1885442c627981e7c22705d0b008ad1d98dd6952aea2",  # graphlox_src
        "f450c9623807966b2bebfb60aef8e733f50e49d50f488eab865dcbae1cba26ba",  # sample_repo
        "3ee0bdeefca788efa5ae5fa711206ad6978c107d162df1562a222426601c8788",  # taskflow_repo
        "2c190361ecd3585fb7bb02405b053187c1c47f5596f9db27d7051cf3ed81842a",  # sample_repo v2
    }
)


class DatasetIntegrityError(ValueError):
    """Raised whenever dataset manifest, split, or repository snapshot verification fails."""


@dataclass(frozen=True, slots=True)
class LiveEvalTask:
    """Validated Phase 4 task record from ``phase_4_dataset_manifest.json``."""

    task_id: str
    repository_id: str
    repo_url: str
    base_commit: str
    environment_setup_commit: str | None
    expected_snapshot_sha256: str | None
    task_description: str
    task_category: TaskKind
    validation_method: str
    test_command: str
    fail_to_pass_tests: tuple[str, ...]
    pass_to_pass_count: int
    difficulty_classification: str
    dataset_provenance: str
    split_assignment: DatasetSplit
    expected_files_evaluation_only: tuple[str, ...] = ()
    expected_symbols_evaluation_only: tuple[str, ...] = ()
    test_files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidatedDatasetManifest:
    """Loaded, hash-verified, schema-validated Phase 4 dataset manifest."""

    manifest_path: str
    manifest_sha256: str
    schema_version: str
    dataset_name: str
    split_assignment: DatasetSplit
    tasks: tuple[LiveEvalTask, ...]
    repositories: tuple[str, ...]

    def get_task(self, task_id: str) -> LiveEvalTask:
        for t in self.tasks:
            if t.task_id == task_id:
                return t
        raise DatasetIntegrityError(f"Unknown task_id not present in manifest: {task_id!r}")


@dataclass(frozen=True, slots=True)
class VerifiedSnapshot:
    """Result of verifying a checked-out task repository directory on disk."""

    task_id: str
    repository_id: str
    checkout_path: Path
    tree_sha256: str
    py_tree_sha256: str
    file_count: int
    base_commit: str | None


def compute_repository_tree_sha256(repo_root: Path | str) -> tuple[str, int]:
    """Deterministic full-tree SHA-256 over all non-VCS/cache files in *repo_root*.

    Exclusions (``EXCLUDED_TREE_DIRS``, ``.DS_Store``, ``*.pyc``, ``*.pyo``) remove only
    VCS/runtime noise and never remove source, test, or configuration files.
    """
    root = Path(repo_root).resolve()
    if not root.exists() or not root.is_dir():
        raise DatasetIntegrityError(f"Repository snapshot directory missing: {root}")

    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_symlink() and not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in EXCLUDED_TREE_DIRS for part in rel_parts[:-1]):
            continue
        if path.name in EXCLUDED_TREE_FILENAMES or path.name.endswith(EXCLUDED_TREE_SUFFIXES):
            continue
        files.append(path)

    files.sort(key=lambda p: p.relative_to(root).as_posix())
    if not files:
        raise DatasetIntegrityError(f"Repository snapshot contains zero indexable files: {root}")

    hasher = hashlib.sha256()
    for path in files:
        rel_posix = path.relative_to(root).as_posix()
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\x00")
        if path.is_symlink():
            # Hash the symlink target string deterministically without following external links.
            link_target = os.readlink(path).encode("utf-8")
            hasher.update(b"SYMLINK\x00")
            hasher.update(str(len(link_target)).encode("ascii"))
            hasher.update(b"\x00")
            hasher.update(link_target)
            hasher.update(b"\x00")
        else:
            raw = path.read_bytes()
            hasher.update(str(len(raw)).encode("ascii"))
            hasher.update(b"\x00")
            hasher.update(raw)
            hasher.update(b"\x00")
    return hasher.hexdigest(), len(files)


def compute_python_tree_sha256(repo_root: Path | str) -> str:
    """Deterministic Python-only SHA-256 matching ``v121_harness.compute_repo_snapshot_sha256``."""
    root = Path(repo_root).resolve()
    if not root.exists() or not root.is_dir():
        raise DatasetIntegrityError(f"Repository snapshot directory missing: {root}")
    py_files = sorted(
        p
        for p in root.rglob("*.py")
        if not p.is_symlink()
        and p.is_file()
        and not any(
            part.startswith(".") or part == "__pycache__" for part in p.relative_to(root).parts
        )
    )
    hasher = hashlib.sha256()
    for path in py_files:
        rel = path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def collect_live_dev_snapshot_hashes(project_root: Path | str | None = None) -> frozenset[str]:
    """Compute current tree + python SHA-256 digests of known local dev repos for R4-01 guard."""
    hashes: set[str] = set(KNOWN_DEV_SNAPSHOT_SHA256S)
    if project_root is None:
        return frozenset(hashes)
    root = Path(project_root).resolve()
    dev_dirs = (
        root / "tests/fixtures/python_repositories/sample_repo",
        root / "examples/billing_demo",
        root / "experiments/datasets/repos/taskflow_repo",
        root / "experiments/datasets/repos/inventory_repo",
        root / "src",
    )
    for d in dev_dirs:
        if d.is_dir():
            try:
                full_h, _ = compute_repository_tree_sha256(d)
                hashes.add(full_h)
                hashes.add(compute_python_tree_sha256(d))
            except DatasetIntegrityError:
                pass
    return frozenset(hashes)


def _normalize_repo_basename(repo_id_or_path: str) -> str:
    cleaned = repo_id_or_path.strip().rstrip("/")
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    return cleaned.lower()


def load_and_validate_manifest(
    manifest_path: Path | str,
    *,
    expected_manifest_sha256: str | None = None,
    required_split: DatasetSplit = DatasetSplit.HELD_OUT_PRIMARY_TEST,
    extra_dev_repo_names: Iterable[str] = (),
) -> ValidatedDatasetManifest:
    """Load and rigorously validate a Phase 4 dataset manifest (Stage 4.4A.2)."""
    path = Path(manifest_path).resolve()
    if not path.is_file():
        raise DatasetIntegrityError(f"Dataset manifest file not found: {path}")

    raw_bytes = path.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if expected_manifest_sha256 is not None:
        if not is_valid_sha256(expected_manifest_sha256):
            raise DatasetIntegrityError(
                f"Invalid expected_manifest_sha256 format: {expected_manifest_sha256!r}"
            )
        if actual_sha != expected_manifest_sha256:
            raise DatasetIntegrityError(
                f"Manifest SHA-256 mismatch: expected {expected_manifest_sha256}, got {actual_sha}"
            )

    try:
        data: Mapping[str, Any] = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DatasetIntegrityError(f"Corrupt manifest JSON in {path}: {exc}") from exc

    if not isinstance(data, Mapping):
        raise DatasetIntegrityError("Manifest root must be a JSON object")

    raw_split = str(data.get("split_assignment", ""))
    try:
        manifest_split = DatasetSplit(raw_split)
    except ValueError as exc:
        raise DatasetIntegrityError(f"Invalid manifest split_assignment: {raw_split!r}") from exc

    if manifest_split != required_split:
        raise DatasetIntegrityError(
            f"Manifest split {manifest_split.value!r} does not match required "
            f"{required_split.value!r}"
        )

    raw_tasks = data.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise DatasetIntegrityError("Manifest must contain a non-empty 'tasks' list")

    dev_names = set(KNOWN_DEVELOPMENT_REPO_NAMES) | {n.lower() for n in extra_dev_repo_names}
    seen_ids: set[str] = set()
    parsed_tasks: list[LiveEvalTask] = []
    repo_ids: set[str] = set()

    for idx, item in enumerate(raw_tasks):
        if not isinstance(item, Mapping):
            raise DatasetIntegrityError(f"Task entry #{idx} must be a JSON object")
        for req_field in (
            "task_id",
            "repository_id",
            "base_commit",
            "task_description",
            "task_category",
            "validation_method",
            "test_command",
            "split_assignment",
        ):
            val = item.get(req_field)
            if not isinstance(val, str) or not val.strip():
                raise DatasetIntegrityError(
                    f"Task entry #{idx} missing required non-empty string field {req_field!r}"
                )

        task_id = item["task_id"].strip()
        if task_id in seen_ids:
            raise DatasetIntegrityError(f"Duplicate task_id in manifest: {task_id!r}")
        seen_ids.add(task_id)

        repo_id = item["repository_id"].strip()
        try:
            task_split = DatasetSplit(str(item["split_assignment"]))
        except ValueError as exc:
            raise DatasetIntegrityError(
                f"Task {task_id!r} has invalid split_assignment: {item['split_assignment']!r}"
            ) from exc

        if task_split != required_split:
            raise DatasetIntegrityError(
                f"Task {task_id!r} split {task_split.value!r} != required {required_split.value!r}"
            )

        if required_split == DatasetSplit.HELD_OUT_PRIMARY_TEST:
            short = _normalize_repo_basename(repo_id)
            if short in dev_names:
                raise DatasetIntegrityError(
                    f"R4-01 leakage guard: development/calibration repository {repo_id!r} "
                    f"(task {task_id!r}) is forbidden in HELD_OUT_PRIMARY_TEST"
                )

        try:
            cat = TaskKind(str(item["task_category"]).strip().lower())
        except ValueError as exc:
            raise DatasetIntegrityError(
                f"Task {task_id!r} has unsupported task_category: {item['task_category']!r}"
            ) from exc

        snap_hash = item.get("repository_snapshot_sha256")
        if snap_hash is not None:
            if not isinstance(snap_hash, str) or not is_valid_sha256(snap_hash):
                raise DatasetIntegrityError(
                    f"Task {task_id!r} has invalid repository_snapshot_sha256: {snap_hash!r}"
                )
            if snap_hash == actual_sha:
                raise DatasetIntegrityError(
                    f"Task {task_id!r} illegally substituted manifest_sha256 for snapshot hash"
                )

        f2p = item.get("fail_to_pass_tests", [])
        if not isinstance(f2p, list):
            raise DatasetIntegrityError(f"Task {task_id!r} fail_to_pass_tests must be a list")

        parsed_tasks.append(
            LiveEvalTask(
                task_id=task_id,
                repository_id=repo_id,
                repo_url=str(item.get("repo_url", f"https://github.com/{repo_id}")),
                base_commit=item["base_commit"].strip(),
                environment_setup_commit=(
                    str(item["environment_setup_commit"]).strip()
                    if item.get("environment_setup_commit")
                    else None
                ),
                expected_snapshot_sha256=snap_hash,
                task_description=item["task_description"],
                task_category=cat,
                validation_method=item["validation_method"].strip(),
                test_command=item["test_command"].strip(),
                fail_to_pass_tests=tuple(str(x) for x in f2p),
                pass_to_pass_count=int(item.get("pass_to_pass_count", 0)),
                difficulty_classification=str(item.get("difficulty_classification", "unspecified")),
                dataset_provenance=str(item.get("dataset_provenance", "")),
                split_assignment=task_split,
                expected_files_evaluation_only=tuple(
                    str(x) for x in item.get("expected_files_evaluation_only", [])
                ),
                expected_symbols_evaluation_only=tuple(
                    str(x) for x in item.get("expected_symbols_evaluation_only", [])
                ),
                test_files=tuple(str(x) for x in item.get("test_files", [])),
            )
        )
        repo_ids.add(repo_id)

    return ValidatedDatasetManifest(
        manifest_path=str(path),
        manifest_sha256=actual_sha,
        schema_version=str(data.get("schema_version", "unknown")),
        dataset_name=str(data.get("dataset_name", path.stem)),
        split_assignment=manifest_split,
        tasks=tuple(parsed_tasks),
        repositories=tuple(sorted(repo_ids)),
    )


def verify_task_snapshot(
    task: LiveEvalTask,
    checkout_path: Path | str,
    *,
    manifest_sha256: str,
    blocked_dev_hashes: frozenset[str] = KNOWN_DEV_SNAPSHOT_SHA256S,
    require_expected_hash_match: bool = True,
) -> VerifiedSnapshot:
    """Verify local checkout existence, snapshot hash integrity, and R4-01 dev-hash blocklist."""
    path = Path(checkout_path).resolve()
    if not path.exists() or not path.is_dir():
        raise DatasetIntegrityError(
            f"Missing repository snapshot for task {task.task_id!r} at {path}"
        )

    # Check basename AND content hashes against development/calibration blocklist (R4-01)
    if task.split_assignment == DatasetSplit.HELD_OUT_PRIMARY_TEST:
        if path.name.lower() in KNOWN_DEVELOPMENT_REPO_NAMES:
            raise DatasetIntegrityError(
                f"R4-01 leakage guard: checkout directory {path.name!r} matches a development repo"
            )

    tree_sha, file_count = compute_repository_tree_sha256(path)
    py_sha = compute_python_tree_sha256(path)

    if tree_sha == manifest_sha256 or py_sha == manifest_sha256:
        raise DatasetIntegrityError(
            f"Snapshot hash cannot equal manifest hash for task {task.task_id!r}"
        )

    if task.split_assignment == DatasetSplit.HELD_OUT_PRIMARY_TEST:
        if tree_sha in blocked_dev_hashes or py_sha in blocked_dev_hashes:
            raise DatasetIntegrityError(
                f"R4-01 snapshot-hash leakage guard: checkout at {path} matches a known "
                f"DEVELOPMENT_AND_CALIBRATION repository snapshot (tree={tree_sha[:12]}, "
                f"py={py_sha[:12]}) even if directory was renamed!"
            )

    if require_expected_hash_match and task.expected_snapshot_sha256 is not None:
        if tree_sha != task.expected_snapshot_sha256 and py_sha != task.expected_snapshot_sha256:
            raise DatasetIntegrityError(
                f"Modified repository snapshot detected for task {task.task_id!r}: "
                f"expected {task.expected_snapshot_sha256}, got tree={tree_sha} (py={py_sha})"
            )

    return VerifiedSnapshot(
        task_id=task.task_id,
        repository_id=task.repository_id,
        checkout_path=path,
        tree_sha256=tree_sha,
        py_tree_sha256=py_sha,
        file_count=file_count,
        base_commit=task.base_commit,
    )
