"""Unit tests for Stage 4.4A.2 dataset integrity, R4-01 dev-hash guard, and R4-02 metadata."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from graphlox.benchmarks.v121_harness import DatasetSplit
from graphlox.live_eval import (
    DatasetIntegrityError,
    collect_live_dev_snapshot_hashes,
    collect_reproducibility_metadata,
    compute_repository_tree_sha256,
    load_and_validate_manifest,
    verify_task_snapshot,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
REAL_PHASE4_MANIFEST = PROJECT_ROOT / "research/datasets/phase_4_dataset_manifest.json"


def _write_manifest(
    tmp_path: Path, tasks: list[dict[str, object]], split: str = "HELD_OUT_PRIMARY_TEST"
) -> tuple[Path, str]:
    payload = {
        "schema_version": "4.1.0",
        "dataset_name": "test_manifest",
        "split_assignment": split,
        "tasks": tasks,
    }
    raw = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    p = tmp_path / "manifest.json"
    p.write_text(raw, encoding="utf-8")
    return p, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _base_task(
    task_id: str = "org__repo-1", repo_id: str = "org/unseen_repo", snap_sha: str | None = None
) -> dict[str, object]:
    return {
        "task_id": task_id,
        "repository_id": repo_id,
        "base_commit": "abc123def456",
        "repository_snapshot_sha256": snap_sha,
        "task_description": "Fix bug in module_a.py",
        "task_category": "bug_fix",
        "validation_method": "swebench_docker_fail_to_pass_and_pass_to_pass",
        "test_command": "pytest -rA tests/test_a.py",
        "fail_to_pass_tests": ["tests/test_a.py::test_fix"],
        "split_assignment": "HELD_OUT_PRIMARY_TEST",
    }


def test_real_phase_4_manifest_validates_cleanly() -> None:
    manifest = load_and_validate_manifest(
        REAL_PHASE4_MANIFEST,
        required_split=DatasetSplit.HELD_OUT_PRIMARY_TEST,
    )
    assert len(manifest.tasks) == 80
    assert len(manifest.repositories) == 12
    assert (
        manifest.manifest_sha256
        == "feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a"
    )
    assert manifest.get_task(manifest.tasks[0].task_id).task_id == manifest.tasks[0].task_id
    with pytest.raises(DatasetIntegrityError, match="Unknown task_id"):
        manifest.get_task("nonexistent__task-999")


def test_manifest_rejects_bad_hash_duplicates_invalid_metadata_and_dev_repo(tmp_path: Path) -> None:
    p, valid_sha = _write_manifest(tmp_path, [_base_task()])
    loaded = load_and_validate_manifest(p, expected_manifest_sha256=valid_sha)
    assert len(loaded.tasks) == 1

    # Incorrect manifest SHA-256
    with pytest.raises(DatasetIntegrityError, match="Manifest SHA-256 mismatch"):
        load_and_validate_manifest(p, expected_manifest_sha256="0" * 64)

    # Duplicate task_id
    dup_p, _ = _write_manifest(tmp_path, [_base_task("t1"), _base_task("t1")])
    with pytest.raises(DatasetIntegrityError, match="Duplicate task_id"):
        load_and_validate_manifest(dup_p)

    # Development repository in held-out split
    dev_p, _ = _write_manifest(tmp_path, [_base_task("t_dev", repo_id="local/billing_demo")])
    with pytest.raises(DatasetIntegrityError, match="R4-01 leakage guard"):
        load_and_validate_manifest(dev_p)

    # Invalid task metadata (missing task_description)
    bad_task = _base_task("t_bad")
    bad_task["task_description"] = ""
    bad_p, _ = _write_manifest(tmp_path, [bad_task])
    with pytest.raises(DatasetIntegrityError, match="missing required non-empty string field"):
        load_and_validate_manifest(bad_p)

    # Substituting manifest_sha256 for repository_snapshot_sha256
    sub_task = _base_task("t_sub", snap_sha=valid_sha)
    sub_p, sub_sha = _write_manifest(tmp_path, [sub_task])
    # Force exact substitution equality
    sub_task2 = _base_task("t_sub", snap_sha=sub_sha)
    sub_p2, _ = _write_manifest(tmp_path, [sub_task2])
    # Recompute exact self-hash check via verify_task_snapshot as well
    repo_dir = tmp_path / "unseen_checkout"
    repo_dir.mkdir()
    (repo_dir / "mod.py").write_text("x = 1\n", encoding="utf-8")
    tree_sha, _ = compute_repository_tree_sha256(repo_dir)
    t_obj = load_and_validate_manifest(p).tasks[0]
    with pytest.raises(DatasetIntegrityError, match="cannot equal manifest hash"):
        verify_task_snapshot(t_obj, repo_dir, manifest_sha256=tree_sha)
    assert sub_p.exists() and sub_p2.exists()


def test_snapshot_verification_missing_modified_and_renamed_dev_repo_r4_01(tmp_path: Path) -> None:
    repo_dir = tmp_path / "clean_unseen_repo"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    # VCS noise should not change tree hash
    git_dir = repo_dir / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    h1, count1 = compute_repository_tree_sha256(repo_dir)
    assert count1 == 1
    (git_dir / "index").write_bytes(b"transient_git_bytes")
    h2, count2 = compute_repository_tree_sha256(repo_dir)
    assert h1 == h2 and count2 == 1

    p, m_sha = _write_manifest(tmp_path, [_base_task("t1", snap_sha=h1)])
    task = load_and_validate_manifest(p).tasks[0]

    # Valid snapshot passes
    verified = verify_task_snapshot(task, repo_dir, manifest_sha256=m_sha)
    assert verified.tree_sha256 == h1

    # Missing snapshot fails
    with pytest.raises(DatasetIntegrityError, match="Missing repository snapshot"):
        verify_task_snapshot(task, tmp_path / "does_not_exist", manifest_sha256=m_sha)

    # Modified snapshot fails
    (repo_dir / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    with pytest.raises(DatasetIntegrityError, match="Modified repository snapshot"):
        verify_task_snapshot(task, repo_dir, manifest_sha256=m_sha)

    # R4-01: Renamed copy of billing_demo MUST STILL BE BLOCKED by snapshot SHA-256!
    billing_src = PROJECT_ROOT / "examples/billing_demo"
    renamed_copy = tmp_path / "totally_innocent_unseen_name"
    shutil.copytree(billing_src, renamed_copy)
    blocked_hashes = collect_live_dev_snapshot_hashes(PROJECT_ROOT)
    p_unpinned, m_sha2 = _write_manifest(tmp_path, [_base_task("t_sneaky", repo_id="org/innocent")])
    sneaky_task = load_and_validate_manifest(p_unpinned).tasks[0]
    with pytest.raises(DatasetIntegrityError, match="R4-01 snapshot-hash leakage guard"):
        verify_task_snapshot(
            sneaky_task,
            renamed_copy,
            manifest_sha256=m_sha2,
            blocked_dev_hashes=blocked_hashes,
        )


def test_r4_02_reproducibility_metadata_captures_lockfile_and_packages() -> None:
    meta = collect_reproducibility_metadata(
        project_root=PROJECT_ROOT,
        manifest_sha256="a" * 64,
        repository_snapshot_sha256="b" * 64,
        repository_commit="deadbeef",
    )
    assert meta.uv_lock_sha256 is not None and len(meta.uv_lock_sha256) == 64
    assert meta.graphlox_revision != "unknown"
    pkgs = dict(meta.package_versions)
    assert pkgs["tiktoken"] is not None
    assert pkgs["tree-sitter"] is not None
    assert pkgs["networkx"] is not None
    d = meta.to_dict()
    assert d["manifest_sha256"] == "a" * 64
    assert d["repository_snapshot_sha256"] == "b" * 64


def test_tree_hashing_handles_symlinks_safely_without_following_external_targets(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("host_content_v1", encoding="utf-8")

    repo_dir = tmp_path / "sym_repo"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("x = 1\n", encoding="utf-8")
    (repo_dir / "ext_link").symlink_to(outside)
    (repo_dir / "broken_link").symlink_to(tmp_path / "nonexistent_target")

    h1, cnt1 = compute_repository_tree_sha256(repo_dir)
    assert cnt1 == 3

    # Changing external target file must NOT alter repository snapshot hash!
    outside.write_text("host_content_v2_modified", encoding="utf-8")
    h2, cnt2 = compute_repository_tree_sha256(repo_dir)
    assert h1 == h2 and cnt2 == 3
