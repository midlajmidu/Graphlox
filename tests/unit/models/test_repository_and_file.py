"""Unit tests for Repository and SourceFile models."""

from __future__ import annotations

import hashlib

import pytest

from graphlox.models import (
    IndexStatus,
    Repository,
    SourceFile,
    is_valid_sha256,
    make_file_id,
    make_repo_id,
    normalize_relative_path,
)

VALID_HASH = hashlib.sha256(b"def f(): pass\n").hexdigest()


def test_path_normalization_and_validation() -> None:
    assert normalize_relative_path("src/pkg/../app/main.py") == "src/app/main.py"
    assert normalize_relative_path("src\\pkg\\main.py") == "src/pkg/main.py"
    for bad in (
        "",
        "   ",
        "/abs/path.py",
        "../escape.py",
        "a/../../b.py",
        "C:\\win\\a.py",
        "a\x00b",
    ):
        with pytest.raises(ValueError):
            normalize_relative_path(bad)


def test_sha256_validation() -> None:
    assert is_valid_sha256(VALID_HASH)
    assert not is_valid_sha256(VALID_HASH.upper())
    assert not is_valid_sha256("not-a-hash")


def test_repository_round_trip_and_identity() -> None:
    rid = make_repo_id("/tmp/demo", "abc123")
    assert rid == make_repo_id("/tmp/demo", "abc123")
    repo = Repository(
        repo_id=rid,
        root_path="/tmp/demo",
        revision="abc123",
        languages=("Python", "python", "TypeScript"),
        index_status=IndexStatus.FRESH,
    )
    assert repo.languages == ("python", "typescript")
    assert Repository.from_dict(repo.to_dict()) == repo

    with pytest.raises(ValueError):
        Repository(repo_id="", root_path="/tmp/demo")


def test_source_file_stability_equality_and_validation() -> None:
    sf1 = SourceFile.create("repo_1", "src/app/./main.py", "Python", VALID_HASH, size_bytes=14)
    sf2 = SourceFile.create("repo_1", "src\\app\\main.py", "python", VALID_HASH, size_bytes=14)
    assert sf1 == sf2
    assert sf1.file_id == make_file_id("repo_1", "src/app/main.py")
    assert sf1.relative_path == "src/app/main.py"
    assert SourceFile.from_dict(sf1.to_dict()) == sf1

    with pytest.raises(ValueError):
        SourceFile.create("repo_1", "src/main.py", "python", "badhash")
    with pytest.raises(ValueError):
        SourceFile.create("repo_1", "src/main.py", "python", VALID_HASH, size_bytes=-1)
