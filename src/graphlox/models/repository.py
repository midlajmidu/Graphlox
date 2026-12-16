"""Repository model and shared path/hash validation utilities."""

from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass
from typing import Any

from graphlox.models.enums import IndexStatus

SCHEMA_VERSION = "1.0"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def is_valid_sha256(value: str) -> bool:
    """Return True iff *value* is a lowercase 64-character hex SHA-256 digest."""
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


def normalize_relative_path(raw_path: str) -> str:
    """Normalize a repository-relative path to POSIX form and reject escapes.

    Raises:
        ValueError: If *raw_path* is empty, absolute, contains NUL bytes, or
            escapes the repository root via ``..``.
    """
    if not raw_path or not raw_path.strip():
        raise ValueError("relative_path must be a non-empty string")
    if "\x00" in raw_path:
        raise ValueError("relative_path must not contain NUL bytes")
    if raw_path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", raw_path):
        raise ValueError(f"relative_path must be repository-relative, got: {raw_path!r}")
    replaced = raw_path.replace("\\", "/")
    normalized = posixpath.normpath(replaced)
    if normalized in (".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        raise ValueError(f"relative_path escapes repository root: {raw_path!r}")
    return normalized


def make_repo_id(root_path: str, revision: str | None = None) -> str:
    """Derive a deterministic repository identifier from root path and optional revision."""
    if not root_path or not root_path.strip():
        raise ValueError("root_path must be non-empty")
    payload = f"{root_path.strip()}@{revision or ''}".encode()
    return f"repo_{hashlib.sha256(payload).hexdigest()[:16]}"


@dataclass(frozen=True, slots=True)
class Repository:
    """Canonical representation of an indexed software repository snapshot."""

    repo_id: str
    root_path: str
    revision: str | None = None
    languages: tuple[str, ...] = ()
    index_status: IndexStatus = IndexStatus.UNINDEXED
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.repo_id or not self.repo_id.strip():
            raise ValueError("repo_id must be non-empty")
        if not self.root_path or not self.root_path.strip():
            raise ValueError("root_path must be non-empty")
        if not self.schema_version:
            raise ValueError("schema_version must be non-empty")
        normalized_langs = tuple(
            sorted({lang.strip().lower() for lang in self.languages if lang.strip()})
        )
        object.__setattr__(self, "languages", normalized_langs)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a deterministic JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "repo_id": self.repo_id,
            "root_path": self.root_path,
            "revision": self.revision,
            "languages": list(self.languages),
            "index_status": self.index_status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Repository:
        """Deserialize from a dictionary produced by :meth:`to_dict`."""
        return cls(
            repo_id=str(data["repo_id"]),
            root_path=str(data["root_path"]),
            revision=data.get("revision"),
            languages=tuple(data.get("languages", ())),
            index_status=IndexStatus(data.get("index_status", IndexStatus.UNINDEXED.value)),
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
        )
