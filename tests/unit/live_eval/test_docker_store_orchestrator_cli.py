"""Unit and mocked integration tests for Docker runner, atomic store, orchestrator, and CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from graphlox.benchmarks.v121_harness import DatasetSplit
from graphlox.cli import main as cli_main
from graphlox.intelligence.expansion import TaskKind
from graphlox.live_eval import (
    DockerCheckResult,
    DockerExecutionStatus,
    DockerValidationResult,
    ExecutionConfig,
    FailureCategory,
    FrozenInferenceConfig,
    HeldOutConfirmationError,
    LiveEvalOrchestrator,
    LiveEvalResultStore,
    LiveEvalTask,
    ModelMetadata,
    ModelRequest,
    ModelResponse,
    PreflightFailureError,
    ProviderPreflightResult,
    ProviderUsage,
    RateLimitError,
    RunStatus,
    SubprocessDockerRunner,
    ValidationTelemetry,
    build_paired_schedule,
    compute_repository_tree_sha256,
    load_and_validate_manifest,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _make_task(task_id: str = "org__repo-1") -> LiveEvalTask:
    return LiveEvalTask(
        task_id=task_id,
        repository_id="org/repo",
        repo_url="https://github.com/org/repo",
        base_commit="abcdef123456",
        environment_setup_commit=None,
        expected_snapshot_sha256=None,
        task_description="Fix `compute_val` in core.py",
        task_category=TaskKind.BUG_FIX,
        validation_method="swebench",
        test_command="pytest -rA tests/test_core.py",
        fail_to_pass_tests=("tests/test_core.py::test_val",),
        pass_to_pass_count=1,
        difficulty_classification="<15 min fix",
        dataset_provenance="mock",
        split_assignment=DatasetSplit.HELD_OUT_PRIMARY_TEST,
    )


def test_docker_runner_all_outcomes_and_guaranteed_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    task = _make_task()
    patch = (
        "diff --git a/core.py b/core.py\n--- a/core.py\n+++ b/core.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"
    )
    runner = SubprocessDockerRunner()

    # 1. Docker unavailable
    monkeypatch.setattr("shutil.which", lambda _: None)
    r_unavail = runner.validate_patch(task=task, patch_text=patch)
    assert r_unavail.validation.docker_execution_status == DockerExecutionStatus.DOCKER_UNAVAILABLE
    assert r_unavail.validation.failure_classification == FailureCategory.DOCKER_UNAVAILABLE
    assert r_unavail.validation.test_outcome is None

    monkeypatch.setattr("shutil.which", lambda _: "/usr/local/bin/docker")

    def _run_case(run_rc: int | Exception) -> tuple[DockerValidationResult, list[list[str]]]:
        calls: list[list[str]] = []

        def _fake_subproc(cmd: list[str], **kwargs: Any) -> Any:
            calls.append(cmd)
            if cmd[1] == "info":
                return subprocess.CompletedProcess(cmd, 0, stdout="27.0.0\n", stderr="")
            if cmd[1] == "rm":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if isinstance(run_rc, Exception):
                raise run_rc
            return subprocess.CompletedProcess(cmd, run_rc, stdout="out", stderr="err")

        monkeypatch.setattr("subprocess.run", _fake_subproc)
        res = runner.validate_patch(task=task, patch_text=patch, timeout_seconds=5.0)
        return res, calls

    # 2. Test pass + cleanup
    res_pass, calls_pass = _run_case(0)
    assert res_pass.validation.docker_execution_status == DockerExecutionStatus.PASSED
    assert res_pass.validation.test_outcome is True
    assert any(c[1] == "rm" and "-f" in c for c in calls_pass)

    # 3. Test fail
    res_fail, _ = _run_case(1)
    assert res_fail.validation.docker_execution_status == DockerExecutionStatus.TEST_FAILED
    assert res_fail.validation.failure_classification == FailureCategory.AGENT_TEST_FAILED
    assert res_fail.validation.test_outcome is False

    # 4. Patch apply failure (exit 99)
    res_patch, _ = _run_case(99)
    assert res_patch.validation.docker_execution_status == DockerExecutionStatus.PATCH_APPLY_FAILED
    assert res_patch.validation.failure_classification == FailureCategory.AGENT_PATCH_APPLY_FAILED

    # 5. Container startup failure (exit 125) -> infra error, NOT agent failure!
    res_start, _ = _run_case(125)
    assert (
        res_start.validation.docker_execution_status
        == DockerExecutionStatus.CONTAINER_STARTUP_FAILED
    )
    assert res_start.validation.failure_classification == FailureCategory.CONTAINER_STARTUP_FAILED
    assert res_start.validation.test_outcome is None

    # 6. Timeout + guaranteed cleanup
    res_to, calls_to = _run_case(subprocess.TimeoutExpired(cmd=["docker"], timeout=5.0))
    assert res_to.validation.docker_execution_status == DockerExecutionStatus.TIMED_OUT
    assert res_to.validation.timed_out is True
    assert res_to.validation.failure_classification == FailureCategory.TEST_TIMEOUT
    assert any(c[1] == "rm" and "-f" in c for c in calls_to)


class _FlakyProvider:
    def __init__(self, fail_first_n: int = 0) -> None:
        self._fail_left = fail_first_n
        self.call_count = 0

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_identifier(self) -> str:
        return "mock-14b"

    def verify_auth(self) -> ProviderPreflightResult:
        return ProviderPreflightResult("mock", "mock-14b", True, "ok")

    def generate(self, request: ModelRequest) -> ModelResponse:
        del request
        self.call_count += 1
        if self._fail_left > 0:
            self._fail_left -= 1
            raise RateLimitError("429 mock rate limit", retry_after_seconds=0.01)
        return ModelResponse(
            text=(
                "```diff\ndiff --git a/core.py b/core.py\n"
                "--- a/core.py\n+++ b/core.py\n@@ -1 +1 @@\n-x=1\n+x=2\n```"
            ),
            model_identifier="mock-14b",
            model_version="mock-14b-rev1",
            request_id=f"req_{self.call_count}",
            usage=ProviderUsage(
                input_tokens=200,
                output_tokens=30,
                cache_read_tokens=50,
                cache_creation_tokens=0,
                billed_cost=None,
                cost_currency=None,
                usage_metadata_source="mock",
            ),
            latency_ms=5.0,
            raw_metadata={},
        )

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata:
        return ModelMetadata("mock", "mock-14b", model_version, inference.to_items(), request_ids)


class _FakeDocker:
    def __init__(self, *, available: bool = True, pass_tests: bool = True) -> None:
        self._avail = available
        self._pass = pass_tests
        self.calls = 0

    def check_docker(self) -> DockerCheckResult:
        return DockerCheckResult(self._avail, "mock docker" if self._avail else "offline")

    def image_for_task(self, task: LiveEvalTask) -> str:
        return f"mock/{task.task_id}:latest"

    def validate_patch(
        self, *, task: LiveEvalTask, patch_text: str, timeout_seconds: float = 300.0
    ) -> DockerValidationResult:
        del patch_text, timeout_seconds
        self.calls += 1
        if self._pass:
            return DockerValidationResult(
                validation=ValidationTelemetry(
                    docker_execution_status=DockerExecutionStatus.PASSED,
                    container_image=self.image_for_task(task),
                    test_command=task.test_command,
                    exit_code=0,
                    test_outcome=True,
                    test_duration_seconds=0.5,
                    timed_out=False,
                    failure_classification=FailureCategory.NONE,
                ),
                stdout="1 passed\n",
                stderr="",
                container_name="mock_c",
            )
        return DockerValidationResult(
            validation=ValidationTelemetry(
                docker_execution_status=DockerExecutionStatus.TEST_FAILED,
                container_image=self.image_for_task(task),
                test_command=task.test_command,
                exit_code=1,
                test_outcome=False,
                test_duration_seconds=0.5,
                timed_out=False,
                failure_classification=FailureCategory.AGENT_TEST_FAILED,
                error_detail="1 failed",
            ),
            stdout="1 failed\n",
            stderr="",
            container_name="mock_c",
        )


def test_orchestrator_dry_run_confirmation_retries_resume_concurrency_and_export(
    tmp_path: Path,
) -> None:
    repo1 = tmp_path / "snap_1"
    repo1.mkdir()
    (repo1 / "core.py").write_text(
        "def compute_val(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )
    h1, _ = compute_repository_tree_sha256(repo1)

    manifest_payload = {
        "schema_version": "4.1.0",
        "dataset_name": "mock_held_out",
        "split_assignment": "HELD_OUT_PRIMARY_TEST",
        "tasks": [
            {
                "task_id": "unseen__repo-1",
                "repository_id": "unseen/repo",
                "base_commit": "aaa111",
                "repository_snapshot_sha256": h1,
                "task_description": "Fix `compute_val` in core.py",
                "task_category": "bug_fix",
                "validation_method": "swebench",
                "test_command": "pytest -rA",
                "fail_to_pass_tests": ["test_core.py::test_val"],
                "split_assignment": "HELD_OUT_PRIMARY_TEST",
            }
        ],
    }
    m_path = tmp_path / "manifest.json"
    m_path.write_text(json.dumps(manifest_payload), encoding="utf-8")
    manifest = load_and_validate_manifest(m_path)

    # Deterministic schedule check
    sched1 = build_paired_schedule(
        manifest, arms=("bm25_flat", "adco_v1_2_1"), budgets=(500,), seed=42
    )
    sched2 = build_paired_schedule(
        manifest, arms=("bm25_flat", "adco_v1_2_1"), budgets=(500,), seed=42
    )
    assert sched1 == sched2

    store = LiveEvalResultStore(tmp_path / "results", "exp_01")
    prov = _FlakyProvider(fail_first_n=1)
    docker = _FakeDocker(available=True, pass_tests=True)

    # 1. Dry-run never invokes provider or Docker
    orch_dry = LiveEvalOrchestrator(
        project_root=PROJECT_ROOT,
        manifest=manifest,
        snapshot_paths={"unseen__repo-1": repo1},
        provider=prov,
        store=store,
        docker_runner=docker,
        config=ExecutionConfig(
            experiment_id="exp_01",
            arms=("bm25_flat", "adco_v1_2_1"),
            budgets=(500,),
            dry_run=True,
        ),
        sleep_fn=lambda _: None,
    )
    dry_sum = orch_dry.execute()
    assert dry_sum.dry_run is True
    assert prov.call_count == 0 and docker.calls == 0
    assert (
        "=== GraphLox Phase 4 Live Evaluation Preflight Summary ===" in dry_sum.preflight.to_text()
    )

    # 2. Live held-out run WITHOUT confirm_held_out=True raises HeldOutConfirmationError
    orch_unconfirmed = LiveEvalOrchestrator(
        project_root=PROJECT_ROOT,
        manifest=manifest,
        snapshot_paths={"unseen__repo-1": repo1},
        provider=prov,
        store=store,
        docker_runner=docker,
        config=ExecutionConfig(
            experiment_id="exp_01",
            arms=("bm25_flat", "adco_v1_2_1"),
            budgets=(500,),
            confirm_held_out=False,
        ),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(HeldOutConfirmationError):
        orch_unconfirmed.execute()

    # 3. Confirmed run with retry preserves BOTH failed att001 AND succeeded att002!
    orch_live = LiveEvalOrchestrator(
        project_root=PROJECT_ROOT,
        manifest=manifest,
        snapshot_paths={"unseen__repo-1": repo1},
        provider=prov,
        store=store,
        docker_runner=docker,
        config=ExecutionConfig(
            experiment_id="exp_01",
            arms=("bm25_flat", "adco_v1_2_1"),
            budgets=(500,),
            max_concurrency=2,
            max_retries_per_item=1,
            confirm_held_out=True,
            resume=True,
        ),
        sleep_fn=lambda _: None,
    )
    live_sum = orch_live.execute()
    assert (
        len(live_sum.attempted_records) == 3
    )  # 1 failed rate-limit attempt + 2 completed attempts
    raw_recs = store.load_raw_records()
    assert len(raw_recs) == 3
    statuses = [r["run_status"] for r in raw_recs]
    assert RunStatus.INFRASTRUCTURE_ERROR.value in statuses
    assert statuses.count(RunStatus.COMPLETED.value) == 2

    # 4. Duplicate attempt_id rejected by store
    with pytest.raises(ValueError, match="Duplicate attempt_id"):
        store.append_record(live_sum.attempted_records[0])

    # 5. Resume skips already-completed runs (duplicate-run prevention)
    calls_before = prov.call_count
    resume_sum = orch_live.execute()
    assert resume_sum.skipped_completed == 2
    assert len(resume_sum.attempted_records) == 0
    assert prov.call_count == calls_before

    # 6. Export JSON & CSV summaries
    j_out = store.export_summary(tmp_path / "summary.json", fmt="json")
    c_out = store.export_summary(tmp_path / "summary.csv", fmt="csv")
    assert json.loads(j_out.read_text())["passed_count"] == 2
    assert "unseen__repo-1" in c_out.read_text()

    # 7. PreflightFailureError if Docker offline during live run
    orch_no_docker = LiveEvalOrchestrator(
        project_root=PROJECT_ROOT,
        manifest=manifest,
        snapshot_paths={"unseen__repo-1": repo1},
        provider=prov,
        store=LiveEvalResultStore(tmp_path / "results", "exp_02"),
        docker_runner=_FakeDocker(available=False),
        config=ExecutionConfig(
            experiment_id="exp_02",
            arms=("adco_v1_2_1",),
            budgets=(500,),
            confirm_held_out=True,
        ),
    )
    with pytest.raises(PreflightFailureError, match="Docker preflight failed"):
        orch_no_docker.execute()


def test_cli_eval_commands_validate_plan_dry_run_and_provider_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_p = PROJECT_ROOT / "research/datasets/phase_4_dataset_manifest.json"
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    assert cli_main(["eval", "validate-manifest", "--manifest", str(manifest_p)]) == 0
    out_val = json.loads(capsys.readouterr().out)
    assert out_val["valid"] is True and out_val["task_count"] == 80

    assert cli_main(["eval", "check-provider", "--provider", "anthropic", "--format", "json"]) == 1
    out_prov = json.loads(capsys.readouterr().out)
    assert out_prov["ready"] is False

    assert (
        cli_main(
            [
                "eval",
                "plan",
                "--manifest",
                str(manifest_p),
                "--arms",
                "bm25_flat,adco_v1_2_1",
                "--budgets",
                "1000,4000",
            ]
        )
        == 0
    )
    out_plan = json.loads(capsys.readouterr().out)
    assert out_plan["total_planned_runs"] == 320

    assert (
        cli_main(
            [
                "eval",
                "dry-run",
                "--root",
                str(PROJECT_ROOT),
                "--manifest",
                str(manifest_p),
                "--output-dir",
                str(tmp_path / "out"),
                "--format",
                "json",
            ]
        )
        == 0
    )
    out_dry = json.loads(capsys.readouterr().out)
    assert out_dry["dry_run"] is True
    assert out_dry["attempted"] == 0
    assert out_dry["preflight"]["ready_for_live_execution"] is False
