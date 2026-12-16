"""SWE-bench Docker test-container execution runner (Stage 4.4A.5).

Provides isolated per-task container execution with:
- Preflight Docker daemon verification (``docker info``).
- Per-attempt isolated container naming and guaranteed ``finally`` cleanup (``docker rm -f``).
- Exact separation of infrastructure failures (Docker unavailable, container startup failed,
  test timeout) from coding-agent failures (patch apply failed, test failed).
- Never classifies missing test execution as passing and never weakens official validation.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from graphlox.live_eval.dataset import LiveEvalTask
from graphlox.live_eval.schema import (
    DockerExecutionStatus,
    FailureCategory,
    ValidationTelemetry,
)


@dataclass(frozen=True, slots=True)
class DockerCheckResult:
    """Result of verifying Docker daemon availability."""

    available: bool
    detail: str


@dataclass(frozen=True, slots=True)
class DockerValidationResult:
    """Complete result of running a SWE-bench container test validation."""

    validation: ValidationTelemetry
    stdout: str
    stderr: str
    container_name: str | None


class DockerExecutorInterface(Protocol):
    """Protocol abstracting Docker container test validation for unit testing & live runs."""

    def check_docker(self) -> DockerCheckResult: ...

    def image_for_task(self, task: LiveEvalTask) -> str: ...

    def validate_patch(
        self,
        *,
        task: LiveEvalTask,
        patch_text: str,
        timeout_seconds: float = 300.0,
    ) -> DockerValidationResult: ...


def default_swebench_image(task: LiveEvalTask) -> str:
    """Official SWE-bench per-instance Docker image naming convention."""
    safe_id = task.task_id.replace("__", "_1776_").lower()
    return f"swebench/sweb.eval.x86_64.{safe_id}:latest"


class SubprocessDockerRunner:
    """Real subprocess-based SWE-bench Docker runner with guaranteed container cleanup."""

    def __init__(
        self,
        *,
        docker_bin: str = "docker",
        image_resolver: object | None = None,
        memory_limit: str = "4g",
        cpu_limit: str = "2",
    ) -> None:
        self._docker_bin = docker_bin
        self._image_resolver = image_resolver
        self._memory_limit = memory_limit
        self._cpu_limit = cpu_limit

    def image_for_task(self, task: LiveEvalTask) -> str:
        if callable(self._image_resolver):
            return str(self._image_resolver(task))
        return default_swebench_image(task)

    def check_docker(self) -> DockerCheckResult:
        if shutil.which(self._docker_bin) is None:
            return DockerCheckResult(
                available=False,
                detail=f"Docker binary {self._docker_bin!r} not found in PATH",
            )
        try:
            proc = subprocess.run(
                [self._docker_bin, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return DockerCheckResult(available=False, detail=f"Docker check error: {exc}")
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()[:200]
            return DockerCheckResult(
                available=False,
                detail=f"Docker daemon not running: {err or 'exit ' + str(proc.returncode)}",
            )
        return DockerCheckResult(
            available=True, detail=f"Docker server {proc.stdout.strip() or 'running'}"
        )

    def _force_remove_container(self, container_name: str) -> None:
        try:
            subprocess.run(
                [self._docker_bin, "rm", "-f", container_name],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def validate_patch(
        self,
        *,
        task: LiveEvalTask,
        patch_text: str,
        timeout_seconds: float = 300.0,
    ) -> DockerValidationResult:
        """Apply *patch_text* inside an isolated per-task container and run *task.test_command*."""
        image = self.image_for_task(task)
        check = self.check_docker()
        if not check.available:
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.DOCKER_UNAVAILABLE,
                    container_image=image,
                    test_command=task.test_command,
                    exit_code=None,
                    test_outcome=None,
                    test_duration_seconds=None,
                    timed_out=False,
                    failure_classification=FailureCategory.DOCKER_UNAVAILABLE,
                    error_detail=check.detail,
                ),
                stdout="",
                stderr=check.detail,
                container_name=None,
            )

        if not patch_text or not patch_text.strip():
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.PATCH_APPLY_FAILED,
                    container_image=image,
                    test_command=task.test_command,
                    exit_code=None,
                    test_outcome=False,
                    test_duration_seconds=0.0,
                    timed_out=False,
                    failure_classification=FailureCategory.AGENT_EMPTY_PATCH,
                    error_detail="Model produced an empty unified diff",
                ),
                stdout="",
                stderr="Empty unified diff",
                container_name=None,
            )

        container_name = f"graphlox_eval_{uuid.uuid4().hex[:12]}"
        t0 = time.perf_counter()

        # Run patch application + exact task validation inside a fresh read-only-patch container.
        # Exit code 99 signals deterministic git apply failure vs container startup (125/126/127)
        # vs test failure (any other non-zero code).
        inner_script = (
            "set -e\n"
            "cd /testbed\n"
            "git apply --check /tmp/graphlox_patch.diff || exit 99\n"
            "git apply /tmp/graphlox_patch.diff || exit 99\n"
            f"{task.test_command}\n"
        )

        with tempfile.TemporaryDirectory(prefix="graphlox_patch_") as tmp_dir:
            patch_file = Path(tmp_dir) / "graphlox_patch.diff"
            patch_file.write_text(patch_text, encoding="utf-8")
            cmd = [
                self._docker_bin,
                "run",
                "--name",
                container_name,
                "--network",
                "none",
                "--memory",
                self._memory_limit,
                "--cpus",
                self._cpu_limit,
                "-v",
                f"{patch_file}:/tmp/graphlox_patch.diff:ro",
                image,
                "bash",
                "-lc",
                inner_script,
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    check=False,
                )
                duration = time.perf_counter() - t0
            except subprocess.TimeoutExpired as exc:
                duration = time.perf_counter() - t0
                stdout_str = (
                    exc.stdout.decode("utf-8", errors="replace")
                    if isinstance(exc.stdout, bytes)
                    else (exc.stdout or "")
                )
                stderr_str = (
                    exc.stderr.decode("utf-8", errors="replace")
                    if isinstance(exc.stderr, bytes)
                    else (exc.stderr or "")
                )
                return DockerValidationResult(
                    validation=ValidationTelemetry(
                        docker_execution_status=DockerExecutionStatus.TIMED_OUT,
                        container_image=image,
                        test_command=task.test_command,
                        exit_code=None,
                        test_outcome=None,
                        test_duration_seconds=duration,
                        timed_out=True,
                        failure_classification=FailureCategory.TEST_TIMEOUT,
                        error_detail=f"Container timed out after {timeout_seconds:.1f}s",
                    ),
                    stdout=stdout_str,
                    stderr=stderr_str,
                    container_name=container_name,
                )
            except OSError as exc:
                duration = time.perf_counter() - t0
                return DockerValidationResult(
                    validation=ValidationTelemetry(
                        docker_execution_status=DockerExecutionStatus.INFRASTRUCTURE_ERROR,
                        container_image=image,
                        test_command=task.test_command,
                        exit_code=None,
                        test_outcome=None,
                        test_duration_seconds=duration,
                        timed_out=False,
                        failure_classification=FailureCategory.INFRASTRUCTURE_ERROR,
                        error_detail=f"Docker execution OS error: {exc}",
                    ),
                    stdout="",
                    stderr=str(exc),
                    container_name=container_name,
                )
            finally:
                self._force_remove_container(container_name)

        rc = proc.returncode
        if rc == 0:
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.PASSED,
                    container_image=image,
                    test_command=task.test_command,
                    exit_code=0,
                    test_outcome=True,
                    test_duration_seconds=duration,
                    timed_out=False,
                    failure_classification=FailureCategory.NONE,
                ),
                stdout=proc.stdout,
                stderr=proc.stderr,
                container_name=container_name,
            )

        if rc == 99:
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.PATCH_APPLY_FAILED,
                    container_image=image,
                    test_command=task.test_command,
                    exit_code=rc,
                    test_outcome=False,
                    test_duration_seconds=duration,
                    timed_out=False,
                    failure_classification=FailureCategory.AGENT_PATCH_APPLY_FAILED,
                    error_detail="git apply failed on repository snapshot",
                ),
                stdout=proc.stdout,
                stderr=proc.stderr,
                container_name=container_name,
            )

        # Docker CLI uses exit codes 125/126/127 for daemon/image/command startup failures.
        if rc in (125, 126, 127):
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.CONTAINER_STARTUP_FAILED,
                    container_image=image,
                    test_command=task.test_command,
                    exit_code=rc,
                    test_outcome=None,
                    test_duration_seconds=duration,
                    timed_out=False,
                    failure_classification=FailureCategory.CONTAINER_STARTUP_FAILED,
                    error_detail=(
                        f"Container startup failed (exit {rc}): {proc.stderr.strip()[:200]}"
                    ),
                ),
                stdout=proc.stdout,
                stderr=proc.stderr,
                container_name=container_name,
            )

        return DockerValidationResult(
            validation=ValidationTelemetry(
                docker_execution_status=DockerExecutionStatus.TEST_FAILED,
                container_image=image,
                test_command=task.test_command,
                exit_code=rc,
                test_outcome=False,
                test_duration_seconds=duration,
                timed_out=False,
                failure_classification=FailureCategory.AGENT_TEST_FAILED,
                error_detail=f"Validation tests failed with exit code {rc}",
            ),
            stdout=proc.stdout,
            stderr=proc.stderr,
            container_name=container_name,
        )
