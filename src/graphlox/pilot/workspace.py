"""Isolated workspace management (git worktree or clean copy) and patch extraction.

Remediation guarantees (B4):
- Uses NUL-delimited ``git status --porcelain -uall -z`` and ``git diff --name-only -z``
  so untracked/modified filenames containing spaces, quotes, or unicode are handled
  without silent truncation or failure.
- Excludes transient tool/build artifacts (``.coverage``, ``htmlcov/``, ``build/``,
  ``dist/``, ``*.egg-info``, ``__pycache__``, ``.pytest_cache``, ``.graphlox``) from
  untracked staging, patches, and changed-file lists.
- Verifies ``git add -N`` exit codes explicitly instead of ignoring failures.
- Cleans up auto-created temporary parent directories and prunes git worktree metadata.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from graphlox.pilot.schema import WorkspaceSnapshot

_IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".graphlox",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "htmlcov",
        "build",
        "dist",
        ".tox",
        ".nox",
        ".hypothesis",
        ".eggs",
    }
)
_IGNORED_FILE_NAMES: frozenset[str] = frozenset({".git", ".DS_Store", ".coverage", "coverage.xml"})
_IGNORED_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")


def _is_transient_rel_path(rel_posix: str) -> bool:
    """Return True if *rel_posix* is a transient VCS, cache, coverage, or build artifact."""
    parts = Path(rel_posix).parts
    if not parts:
        return True
    for part in parts[:-1]:
        if part in _IGNORED_DIR_NAMES or part.endswith(".egg-info"):
            return True
    name = parts[-1]
    if (
        name in _IGNORED_DIR_NAMES
        or name in _IGNORED_FILE_NAMES
        or name.startswith(".coverage.")
        or name.endswith(_IGNORED_SUFFIXES)
        or name.endswith(".egg-info")
    ):
        return True
    return False


def compute_clean_working_tree_sha256(root: Path) -> str:
    """Deterministic working-tree SHA-256 ignoring VCS metadata (including worktree `.git` file)."""
    resolved = root.resolve()
    files: list[Path] = []
    for path in resolved.rglob("*"):
        if not path.is_symlink() and not path.is_file():
            continue
        rel_posix = path.relative_to(resolved).as_posix()
        if _is_transient_rel_path(rel_posix):
            continue
        files.append(path)
    files.sort(key=lambda p: p.relative_to(resolved).as_posix())

    hasher = hashlib.sha256()
    for path in files:
        rel_posix = path.relative_to(resolved).as_posix()
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\x00")
        if path.is_symlink():
            target = os.readlink(path).encode("utf-8")
            hasher.update(b"SYMLINK\x00")
            hasher.update(str(len(target)).encode("ascii"))
            hasher.update(b"\x00")
            hasher.update(target)
            hasher.update(b"\x00")
        else:
            raw = path.read_bytes()
            hasher.update(str(len(raw)).encode("ascii"))
            hasher.update(b"\x00")
            hasher.update(raw)
            hasher.update(b"\x00")
    return hasher.hexdigest()


def _run_git(
    repo_dir: Path, args: list[str], *, timeout: float = 30.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _is_git_repo(repo_dir: Path) -> bool:
    try:
        proc = _run_git(repo_dir, ["rev-parse", "--is-inside-work-tree"], timeout=10.0)
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


def _ignore_copy_entries(_directory: str, entries: list[str]) -> set[str]:
    return {
        e
        for e in entries
        if e in _IGNORED_DIR_NAMES or e in _IGNORED_FILE_NAMES or e.endswith(".egg-info")
    }


def _parse_porcelain_z_untracked(stdout: str) -> list[str]:
    """Parse NUL-delimited ``git status --porcelain -uall -z`` for untracked non-transient files."""
    tokens = stdout.split("\x00")
    untracked: list[str] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry or len(entry) < 4:
            continue
        status_xy = entry[:2]
        rel = entry[3:]
        # Rename/copy entries consume an extra NUL-separated source path token.
        if status_xy[0] in ("R", "C") or status_xy[1] in ("R", "C"):
            idx += 1
        if status_xy == "??" and not _is_transient_rel_path(rel):
            untracked.append(rel)
    return sorted(set(untracked))


class IsolatedWorkspace:
    """Managed isolated workspace for a single pilot arm run."""

    def __init__(
        self,
        *,
        source_repo: Path,
        workspace_path: Path,
        snapshot: WorkspaceSnapshot,
        baseline_copy_path: Path | None,
        is_git_worktree: bool,
        owned_parent_dir: Path | None = None,
        keep_workspace: bool = False,
    ) -> None:
        self._source_repo = source_repo
        self._workspace_path = workspace_path
        self._snapshot = snapshot
        self._baseline_copy_path = baseline_copy_path
        self._is_git_worktree = is_git_worktree
        self._owned_parent_dir = owned_parent_dir
        self._keep_workspace = keep_workspace
        self._cleaned = False

    @property
    def path(self) -> Path:
        return self._workspace_path

    @property
    def snapshot(self) -> WorkspaceSnapshot:
        return self._snapshot

    def capture_patch_and_changed_files(self) -> tuple[str, tuple[str, ...], str | None]:
        """Return ``(unified_diff, changed_files, patch_sha256)`` relative to initial state."""
        if self._is_git_worktree:
            status_proc = _run_git(self._workspace_path, ["status", "--porcelain", "-uall", "-z"])
            if status_proc.returncode != 0:
                raise RuntimeError(
                    f"git status failed in {self._workspace_path}: {status_proc.stderr.strip()}"
                )
            untracked = _parse_porcelain_z_untracked(status_proc.stdout)
            if untracked:
                add_proc = _run_git(self._workspace_path, ["add", "-N", "--", *untracked])
                if add_proc.returncode != 0:
                    raise RuntimeError(
                        f"git add -N failed for untracked files {untracked!r}: "
                        f"{add_proc.stderr.strip()}"
                    )

            diff_proc = _run_git(
                self._workspace_path,
                ["diff", "--no-color", "HEAD", "--", ".", ":(exclude).graphlox"],
            )
            if diff_proc.returncode != 0:
                raise RuntimeError(
                    f"git diff failed in {self._workspace_path}: {diff_proc.stderr.strip()}"
                )
            patch_text = diff_proc.stdout

            names_proc = _run_git(
                self._workspace_path,
                ["diff", "--name-only", "-z", "HEAD", "--", ".", ":(exclude).graphlox"],
            )
            if names_proc.returncode != 0:
                raise RuntimeError(
                    f"git diff --name-only failed in {self._workspace_path}: "
                    f"{names_proc.stderr.strip()}"
                )
            changed = tuple(
                sorted(
                    p
                    for p in names_proc.stdout.split("\x00")
                    if p and not _is_transient_rel_path(p)
                )
            )
            patch_hash = (
                hashlib.sha256(patch_text.encode("utf-8")).hexdigest() if patch_text else None
            )
            return patch_text, changed, patch_hash

        # Fallback clean-copy diff against pristine baseline copy
        assert self._baseline_copy_path is not None
        patch_text, changed = _diff_directories(self._baseline_copy_path, self._workspace_path)
        patch_hash = hashlib.sha256(patch_text.encode("utf-8")).hexdigest() if patch_text else None
        return patch_text, changed, patch_hash

    def cleanup(self) -> None:
        """Remove temporary isolated workspace, owned temp parent dir, and prune git worktree."""
        if self._cleaned:
            return
        self._cleaned = True
        if self._baseline_copy_path is not None and self._baseline_copy_path.exists():
            shutil.rmtree(self._baseline_copy_path, ignore_errors=True)
        if self._keep_workspace:
            return
        if self._is_git_worktree:
            _run_git(
                self._source_repo,
                ["worktree", "remove", "--force", str(self._workspace_path)],
                timeout=30.0,
            )
            _run_git(self._source_repo, ["worktree", "prune"], timeout=30.0)
        if self._workspace_path.exists():
            shutil.rmtree(self._workspace_path, ignore_errors=True)
        if self._owned_parent_dir is not None and self._owned_parent_dir.exists():
            shutil.rmtree(self._owned_parent_dir, ignore_errors=True)


def _list_relative_files(root: Path) -> set[str]:
    out: set[str] = set()
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel_posix = p.relative_to(root).as_posix()
        if _is_transient_rel_path(rel_posix):
            continue
        out.add(rel_posix)
    return out


def _diff_directories(base_dir: Path, current_dir: Path) -> tuple[str, tuple[str, ...]]:
    base_files = _list_relative_files(base_dir)
    curr_files = _list_relative_files(current_dir)
    all_files = sorted(base_files | curr_files)
    chunks: list[str] = []
    changed: list[str] = []
    for rel in all_files:
        bp = base_dir / rel
        cp = current_dir / rel
        b_bytes = bp.read_bytes() if bp.is_file() else None
        c_bytes = cp.read_bytes() if cp.is_file() else None
        if b_bytes == c_bytes:
            continue
        changed.append(rel)
        b_lines = (
            b_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
            if b_bytes is not None
            else []
        )
        c_lines = (
            c_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
            if c_bytes is not None
            else []
        )
        from_name = f"a/{rel}" if b_bytes is not None else "/dev/null"
        to_name = f"b/{rel}" if c_bytes is not None else "/dev/null"
        diff_lines = list(
            difflib.unified_diff(b_lines, c_lines, fromfile=from_name, tofile=to_name)
        )
        if diff_lines:
            chunks.append(f"diff --git a/{rel} b/{rel}\n" + "".join(diff_lines))
    return "".join(chunks), tuple(sorted(changed))


def create_isolated_workspace(
    *,
    source_repo_path: Path | str,
    base_commit: str | None = None,
    workspace_parent: Path | None = None,
    label: str = "pilot",
    keep_workspace: bool = False,
) -> IsolatedWorkspace:
    """Create a clean isolated git worktree (or clean copy) for one pilot arm run."""
    src = Path(source_repo_path).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Pilot repository path does not exist: {src}")

    owned_parent: Path | None = None
    if workspace_parent is None:
        parent = Path(tempfile.mkdtemp(prefix=f"graphlox_{label}_"))
        owned_parent = parent
    else:
        parent = workspace_parent
        parent.mkdir(parents=True, exist_ok=True)

    ws_dir = parent / f"{label}_workspace"
    if ws_dir.exists():
        shutil.rmtree(ws_dir)

    if _is_git_repo(src):
        target_ref = base_commit or "HEAD"
        rev_proc = _run_git(src, ["rev-parse", "--verify", f"{target_ref}^{{commit}}"])
        if rev_proc.returncode != 0 or not rev_proc.stdout.strip():
            if owned_parent is not None:
                shutil.rmtree(owned_parent, ignore_errors=True)
            raise RuntimeError(
                f"Unable to resolve git commit {target_ref!r} in {src}: {rev_proc.stderr.strip()}"
            )
        commit_sha = rev_proc.stdout.strip()
        src_status = _run_git(src, ["status", "--porcelain"]).stdout.strip()

        wt_proc = _run_git(src, ["worktree", "add", "--detach", str(ws_dir), commit_sha])
        if wt_proc.returncode != 0:
            if owned_parent is not None:
                shutil.rmtree(owned_parent, ignore_errors=True)
            raise RuntimeError(
                f"Failed to create git worktree at {ws_dir}: {wt_proc.stderr.strip()}"
            )
        ws_status = _run_git(ws_dir, ["status", "--porcelain"]).stdout.strip()
        tree_sha = compute_clean_working_tree_sha256(ws_dir)
        snapshot = WorkspaceSnapshot(
            source_repo_path=str(src),
            workspace_path=str(ws_dir),
            isolation_mode="git_worktree",
            commit_sha=commit_sha,
            source_is_dirty=bool(src_status),
            source_git_status=src_status,
            workspace_git_status=ws_status,
            working_tree_sha256=tree_sha,
        )
        return IsolatedWorkspace(
            source_repo=src,
            workspace_path=ws_dir,
            snapshot=snapshot,
            baseline_copy_path=None,
            is_git_worktree=True,
            owned_parent_dir=owned_parent,
            keep_workspace=keep_workspace,
        )

    # Non-git fallback: clean copy + pristine baseline copy for exact patch generation
    shutil.copytree(src, ws_dir, ignore=_ignore_copy_entries, symlinks=False)
    baseline_dir = parent / f"{label}_baseline_ref"
    if baseline_dir.exists():
        shutil.rmtree(baseline_dir)
    shutil.copytree(ws_dir, baseline_dir, symlinks=False)
    tree_sha = compute_clean_working_tree_sha256(ws_dir)
    snapshot = WorkspaceSnapshot(
        source_repo_path=str(src),
        workspace_path=str(ws_dir),
        isolation_mode="clean_copy",
        commit_sha=None,
        source_is_dirty=False,
        source_git_status="",
        workspace_git_status="",
        working_tree_sha256=tree_sha,
    )
    return IsolatedWorkspace(
        source_repo=src,
        workspace_path=ws_dir,
        snapshot=snapshot,
        baseline_copy_path=baseline_dir,
        is_git_worktree=False,
        owned_parent_dir=owned_parent,
        keep_workspace=keep_workspace,
    )
