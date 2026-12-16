"""Post-run automated test suite evaluation for isolated pilot workspaces.

Remediation guarantees (B1, B3):
- Runs evaluation subprocesses with a sanitized environment stripped of API keys,
  secret keys, tokens, and Langfuse credentials.
- Supports independent post-run acceptance tests (``acceptance_test_files``) that
  are staged into the workspace ONLY AFTER the agent finishes and its patch has
  been captured, ensuring zero-edit or trivial-test agent solutions cannot pass
  acceptance evaluation, and cleaned up immediately afterward.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from graphlox.pilot.schema import TestEvaluationResult
from graphlox.pilot.tools import build_sanitized_subprocess_env

_STAGED_ACCEPTANCE_DIR = "_graphlox_pilot_acceptance_tests"


def evaluate_workspace(
    *,
    workspace_path: Path,
    test_command: tuple[str, ...],
    acceptance_test_files: tuple[str, ...] = (),
    acceptance_test_command: tuple[str, ...] | None = None,
    timeout_seconds: float = 180.0,
) -> TestEvaluationResult:
    """Run configured tests (and optional independent acceptance tests) in *workspace_path*."""
    staged_dir = workspace_path / _STAGED_ACCEPTANCE_DIR
    staged_paths: list[str] = []
    used_acceptance = bool(acceptance_test_files)

    try:
        if acceptance_test_files:
            staged_dir.mkdir(parents=True, exist_ok=True)
            for raw_src in acceptance_test_files:
                src = Path(raw_src).resolve()
                if not src.is_file():
                    raise FileNotFoundError(f"Configured acceptance test file not found: {src}")
                dest = staged_dir / src.name
                shutil.copy2(src, dest)
                staged_paths.append(dest.relative_to(workspace_path).as_posix())

        if acceptance_test_command is not None:
            cmd = tuple(acceptance_test_command)
        elif staged_paths:
            # Run both the configured task test suite AND the independent acceptance tests!
            if (
                len(test_command) >= 1
                and Path(test_command[0]).name in ("pytest", "python", "python3")
                and ("pytest" in test_command)
            ):
                cmd = (*test_command, *staged_paths)
            else:
                cmd = (sys.executable, "-m", "pytest", "-q", *staged_paths)
        else:
            cmd = tuple(test_command)

        safe_env = build_sanitized_subprocess_env()
        # Ensure `src/` layout repos (like pallets/itsdangerous) resolve workspace code first.
        src_dir = workspace_path / "src"
        existing_py = safe_env.get("PYTHONPATH", "")
        py_parts = [str(src_dir)] if src_dir.is_dir() else []
        py_parts.append(str(workspace_path))
        if existing_py:
            py_parts.append(existing_py)
        safe_env["PYTHONPATH"] = ":".join(py_parts)

        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                list(cmd),
                cwd=str(workspace_path),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            duration = time.perf_counter() - t0
            return TestEvaluationResult(
                command=cmd,
                exit_code=proc.returncode,
                passed=(proc.returncode == 0),
                stdout=proc.stdout,
                stderr=proc.stderr,
                duration_seconds=duration,
                timed_out=False,
                used_independent_acceptance_tests=used_acceptance,
                acceptance_test_files=tuple(acceptance_test_files),
            )
        except subprocess.TimeoutExpired as exc:
            duration = time.perf_counter() - t0
            stdout_txt = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else str(exc.stdout or "")
            )
            stderr_txt = (
                exc.stderr.decode("utf-8", errors="replace")
                if isinstance(exc.stderr, bytes)
                else str(exc.stderr or "")
            )
            return TestEvaluationResult(
                command=cmd,
                exit_code=None,
                passed=False,
                stdout=stdout_txt,
                stderr=stderr_txt + f"\n[TEST EVALUATION TIMED OUT AFTER {timeout_seconds:.1f}s]",
                duration_seconds=duration,
                timed_out=True,
                used_independent_acceptance_tests=used_acceptance,
                acceptance_test_files=tuple(acceptance_test_files),
            )
        except OSError as exc:
            duration = time.perf_counter() - t0
            return TestEvaluationResult(
                command=cmd,
                exit_code=None,
                passed=None,
                stdout="",
                stderr=f"Failed to launch test command {' '.join(cmd)!r}: {exc}",
                duration_seconds=duration,
                timed_out=False,
                used_independent_acceptance_tests=used_acceptance,
                acceptance_test_files=tuple(acceptance_test_files),
            )
    finally:
        if staged_dir.exists():
            shutil.rmtree(staged_dir, ignore_errors=True)
