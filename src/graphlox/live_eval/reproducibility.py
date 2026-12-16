"""Runtime reproducibility metadata collector (R4-02 / Spec 28 §32).

Captures exact ``uv.lock`` SHA-256, GraphLox Git HEAD revision, Python version,
installed key dependency versions (``tiktoken``, ``scipy``, ``tree-sitter``, ``networkx``),
runner version, OS/architecture, and UTC execution timestamp.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from graphlox.live_eval.schema import RUNNER_VERSION, ReproducibilityMetadata

TRACKED_PACKAGES: tuple[str, ...] = (
    "tiktoken",
    "scipy",
    "numpy",
    "tree-sitter",
    "tree-sitter-python",
    "networkx",
)


def compute_file_sha256(path: Path | str) -> str | None:
    """Compute SHA-256 hex digest of *path*, or return ``None`` if absent."""
    p = Path(path)
    if not p.is_file():
        return None
    hasher = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def detect_git_revision(project_root: Path | str) -> str:
    """Return exact Git HEAD SHA-1 if available, else ``'unknown'``."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def collect_package_versions() -> tuple[tuple[str, str | None], ...]:
    """Collect installed versions of tracked dependencies (``None`` if optional pkg absent)."""
    out: list[tuple[str, str | None]] = []
    for pkg in TRACKED_PACKAGES:
        try:
            ver: str | None = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            ver = None
        out.append((pkg, ver))
    return tuple(out)


def collect_reproducibility_metadata(
    *,
    project_root: Path | str,
    manifest_sha256: str,
    repository_snapshot_sha256: str | None,
    repository_commit: str | None,
) -> ReproducibilityMetadata:
    """Build a complete :class:`ReproducibilityMetadata` record (R4-02)."""
    root = Path(project_root).resolve()
    uv_lock_hash = compute_file_sha256(root / "uv.lock")
    os_env = f"{platform.system()} {platform.release()} ({platform.machine()})"
    ts_utc = datetime.now(UTC).isoformat(timespec="seconds")
    return ReproducibilityMetadata(
        manifest_sha256=manifest_sha256,
        repository_snapshot_sha256=repository_snapshot_sha256,
        repository_commit=repository_commit,
        graphlox_revision=detect_git_revision(root),
        python_version=sys.version.split()[0],
        uv_lock_sha256=uv_lock_hash,
        package_versions=collect_package_versions(),
        runner_version=RUNNER_VERSION,
        operating_environment=os_env,
        execution_timestamp_utc=ts_utc,
    )
