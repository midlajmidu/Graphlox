"""Unit tests for the deterministic Python repository scanner."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from graphlox.ingestion import scan_python_repository
from graphlox.models import IndexStatus


def test_scan_empty_repository(tmp_path: Path) -> None:
    res = scan_python_repository(tmp_path)
    assert res.files == ()
    assert res.errors == ()
    assert res.repository.index_status == IndexStatus.UNINDEXED
    assert res.total_bytes == 0


def test_scan_invalid_root(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        scan_python_repository(tmp_path / "does_not_exist")
    f = tmp_path / "file.py"
    f.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        scan_python_repository(f)


def test_scan_exclusions_binary_symlinks_ordering_and_hash_changes(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "b.py").write_text("b = 2\n", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (tmp_path / "pkg" / "binary.py").write_bytes(b"\x00\x01\x02binary")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignored.py").write_text("x = 0\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "cached.py").write_text("x = 0\n", encoding="utf-8")

    # Symlink escaping repository root must not be scanned.
    outside = tmp_path.parent / f"outside_{tmp_path.name}.py"
    outside.write_text("secret = 1\n", encoding="utf-8")
    try:
        (tmp_path / "escape.py").symlink_to(outside)
        res1 = scan_python_repository(tmp_path, revision="rev1")
        assert [f.relative_path for f in res1.files] == ["pkg/a.py", "pkg/b.py"]
        assert res1.repository.index_status == IndexStatus.FRESH
        old_hash = res1.files[0].content_hash

        # Modifying a.py changes its SHA-256 hash while preserving file_id.
        (tmp_path / "pkg" / "a.py").write_text("a = 99\n", encoding="utf-8")
        res2 = scan_python_repository(tmp_path, revision="rev2")
        assert res2.files[0].file_id == res1.files[0].file_id
        assert res2.files[0].content_hash != old_hash
    finally:
        outside.unlink(missing_ok=True)


def test_scan_unreadable_file_isolated(tmp_path: Path) -> None:
    good = tmp_path / "good.py"
    good.write_text("ok = True\n", encoding="utf-8")
    bad = tmp_path / "unreadable.py"
    bad.write_text("secret = True\n", encoding="utf-8")
    os.chmod(bad, 0o000)
    try:
        res = scan_python_repository(tmp_path)
        assert [f.relative_path for f in res.files] == ["good.py"]
        assert len(res.errors) == 1
        assert res.errors[0].relative_path == "unreadable.py"
        assert res.repository.index_status == IndexStatus.PARTIAL
    finally:
        os.chmod(bad, 0o644)
