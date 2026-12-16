"""Canonical source-file metadata model."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from graphlox.models.repository import (
    SCHEMA_VERSION,
    is_valid_sha256,
    normalize_relative_path,
)


def make_file_id(repo_id: str, relative_path: str) -> str:
    """Compute a deterministic file identifier from repository ID and normalized path."""
    if not repo_id or not repo_id.strip():
        raise ValueError("repo_id must be non-empty")
    norm_path = normalize_relative_path(relative_path)
    digest = hashlib.sha256(f"{repo_id}:{norm_path}".encode()).hexdigest()[:16]
    return f"file_{digest}"


@dataclass(frozen=True, slots=True)
class SourceFile:
    """Canonical metadata for a repository source file (content kept out of memory)."""

    file_id: str
    repo_id: str
    relative_path: str
    language: str
    content_hash: str
    size_bytes: int = 0
    last_indexed_revision: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.file_id or not self.file_id.strip():
            raise ValueError("file_id must be non-empty")
        if not self.repo_id or not self.repo_id.strip():
            raise ValueError("repo_id must be non-empty")
        norm_path = normalize_relative_path(self.relative_path)
        object.__setattr__(self, "relative_path", norm_path)
        if not self.language or not self.language.strip():
            raise ValueError("language must be non-empty")
        object.__setattr__(self, "language", self.language.strip().lower())
        if not is_valid_sha256(self.content_hash):
            raise ValueError(
                f"content_hash must be a 64-char lowercase SHA-256 hex digest, got: "
                f"{self.content_hash!r}"
            )
        if self.size_bytes < 0:
            raise ValueError(f"size_bytes must be non-negative, got: {self.size_bytes}")

    @classmethod
    def create(
        cls,
        repo_id: str,
        relative_path: str,
        language: str,
        content_hash: str,
        size_bytes: int = 0,
        last_indexed_revision: str | None = None,
    ) -> SourceFile:
        """Construct a SourceFile with its deterministic :func:`make_file_id`."""
        norm_path = normalize_relative_path(relative_path)
        return cls(
            file_id=make_file_id(repo_id, norm_path),
            repo_id=repo_id,
            relative_path=norm_path,
            language=language,
            content_hash=content_hash,
            size_bytes=size_bytes,
            last_indexed_revision=last_indexed_revision,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a deterministic JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "file_id": self.file_id,
            "repo_id": self.repo_id,
            "relative_path": self.relative_path,
            "language": self.language,
            "content_hash": self.content_hash,
            "size_bytes": self.size_bytes,
            "last_indexed_revision": self.last_indexed_revision,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceFile:
        """Deserialize from a dictionary produced by :meth:`to_dict`."""
        return cls(
            file_id=str(data["file_id"]),
            repo_id=str(data["repo_id"]),
            relative_path=str(data["relative_path"]),
            language=str(data["language"]),
            content_hash=str(data["content_hash"]),
            size_bytes=int(data.get("size_bytes", 0)),
            last_indexed_revision=data.get("last_indexed_revision"),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
