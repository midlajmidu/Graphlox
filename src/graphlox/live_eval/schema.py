"""Versioned immutable result schema and status enums for Phase 4 live evaluation.

Implements Stage 4.4A.6 (R4-03), Stage 4.4A.7 (Result Schema), and R4-04 telemetry rules:
- Uses ``None`` (JSON ``null``) strictly for unavailable metrics — NEVER substituting ``0``.
- Separates coding-agent failures from infrastructure failures explicitly.
- Keeps raw model outputs and execution logs in separate artifact files referenced by path.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

LIVE_EVAL_SCHEMA_VERSION = "4.4a.1"
RUNNER_VERSION = "0.1.0-phase4.4a"


class RunStatus(StrEnum):
    """Explicit lifecycle state for every attempted live evaluation run (R4-03)."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    INFRASTRUCTURE_ERROR = "INFRASTRUCTURE_ERROR"
    CANCELLED = "CANCELLED"


class FailureCategory(StrEnum):
    """Disjoint failure classification separating agent outcomes from infrastructure errors."""

    NONE = "none"
    AGENT_TEST_FAILED = "agent_test_failed"
    AGENT_PATCH_APPLY_FAILED = "agent_patch_apply_failed"
    AGENT_EMPTY_PATCH = "agent_empty_patch"
    AGENT_TIMEOUT = "agent_timeout"
    PROVIDER_AUTH_ERROR = "provider_auth_error"
    PROVIDER_RATE_LIMITED = "provider_rate_limited"
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    DOCKER_UNAVAILABLE = "docker_unavailable"
    CONTAINER_STARTUP_FAILED = "container_startup_failed"
    TEST_TIMEOUT = "test_timeout"
    SNAPSHOT_INTEGRITY_ERROR = "snapshot_integrity_error"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


class DockerExecutionStatus(StrEnum):
    """Explicit outcome state for SWE-bench Docker test-container validation."""

    NOT_RUN = "not_run"
    PASSED = "passed"
    TEST_FAILED = "test_failed"
    PATCH_APPLY_FAILED = "patch_apply_failed"
    CONTAINER_STARTUP_FAILED = "container_startup_failed"
    DOCKER_UNAVAILABLE = "docker_unavailable"
    TIMED_OUT = "timed_out"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


@dataclass(frozen=True, slots=True)
class ReproducibilityMetadata:
    """R4-02 full reproducibility manifest recorded on every attempted run."""

    manifest_sha256: str
    repository_snapshot_sha256: str | None
    repository_commit: str | None
    graphlox_revision: str
    python_version: str
    uv_lock_sha256: str | None
    package_versions: tuple[tuple[str, str | None], ...]
    runner_version: str
    operating_environment: str
    execution_timestamp_utc: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_sha256": self.manifest_sha256,
            "repository_snapshot_sha256": self.repository_snapshot_sha256,
            "repository_commit": self.repository_commit,
            "graphlox_revision": self.graphlox_revision,
            "python_version": self.python_version,
            "uv_lock_sha256": self.uv_lock_sha256,
            "package_versions": dict(self.package_versions),
            "runner_version": self.runner_version,
            "operating_environment": self.operating_environment,
            "execution_timestamp_utc": self.execution_timestamp_utc,
        }


@dataclass(frozen=True, slots=True)
class ModelMetadata:
    """Frozen model identity and inference settings applied identically across all arms."""

    provider: str
    model_identifier: str
    model_version: str | None
    inference_config: tuple[tuple[str, Any], ...]
    request_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model_identifier": self.model_identifier,
            "model_version": self.model_version,
            "inference_config": dict(self.inference_config),
            "request_ids": list(self.request_ids),
        }


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    """Null-safe provider usage and cost telemetry (NEVER substitutes 0 for unavailable)."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    billed_cost: float | None = None
    cost_currency: str | None = None
    usage_metadata_source: str = "unavailable"

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "billed_cost": self.billed_cost,
            "cost_currency": self.cost_currency,
            "usage_metadata_source": self.usage_metadata_source,
        }


@dataclass(frozen=True, slots=True)
class RetrievalTelemetry:
    """Retrieval & context-selection measurements for the evaluated arm."""

    token_budget: int
    selected_nodes: tuple[str, ...]
    selected_files: tuple[str, ...]
    context_block_count: int
    retrieval_latency_ms: float
    retrieval_token_count: int
    model_visible_context_tokens: int
    tier2_complete_ratio: float | None
    tier1_degraded_count: int | None
    omitted_dependency_count: int | None
    dependency_tier2_complete: bool | None
    budget_compliant: bool
    solver_regime: str | None = None
    enable_oop_resolution: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "token_budget": self.token_budget,
            "selected_nodes": list(self.selected_nodes),
            "selected_files": list(self.selected_files),
            "context_block_count": self.context_block_count,
            "retrieval_latency_ms": round(self.retrieval_latency_ms, 3),
            "retrieval_token_count": self.retrieval_token_count,
            "model_visible_context_tokens": self.model_visible_context_tokens,
            "tier2_complete_ratio": (
                round(self.tier2_complete_ratio, 6)
                if self.tier2_complete_ratio is not None
                else None
            ),
            "tier1_degraded_count": self.tier1_degraded_count,
            "omitted_dependency_count": self.omitted_dependency_count,
            "dependency_tier2_complete": self.dependency_tier2_complete,
            "budget_compliant": self.budget_compliant,
            "solver_regime": self.solver_regime,
            "enable_oop_resolution": self.enable_oop_resolution,
        }


@dataclass(frozen=True, slots=True)
class AgentTelemetry:
    """Agent execution telemetry separating retrieved, read, visible, and edited files."""

    agent_turns: int
    tool_calls: int
    filesystem_read_files: tuple[str, ...]
    filesystem_read_tokens: int
    model_visible_files: tuple[str, ...]
    files_modified: tuple[str, ...]
    patch_non_empty: bool
    patch_sha256: str | None
    usage_drop: float | None
    usage_drop_status: str
    execution_status: RunStatus
    inference_latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_turns": self.agent_turns,
            "tool_calls": self.tool_calls,
            "filesystem_read_files": list(self.filesystem_read_files),
            "filesystem_read_tokens": self.filesystem_read_tokens,
            "model_visible_files": list(self.model_visible_files),
            "files_modified": list(self.files_modified),
            "patch_non_empty": self.patch_non_empty,
            "patch_sha256": self.patch_sha256,
            "usage_drop": round(self.usage_drop, 6) if self.usage_drop is not None else None,
            "usage_drop_status": self.usage_drop_status,
            "execution_status": self.execution_status.value,
            "inference_latency_ms": (
                round(self.inference_latency_ms, 3)
                if self.inference_latency_ms is not None
                else None
            ),
        }


@dataclass(frozen=True, slots=True)
class ValidationTelemetry:
    """SWE-bench Docker container test validation outcome."""

    docker_execution_status: DockerExecutionStatus
    container_image: str | None
    test_command: str
    exit_code: int | None
    test_outcome: bool | None
    test_duration_seconds: float | None
    timed_out: bool
    failure_classification: FailureCategory
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "docker_execution_status": self.docker_execution_status.value,
            "container_image": self.container_image,
            "test_command": self.test_command,
            "exit_code": self.exit_code,
            "test_outcome": self.test_outcome,
            "test_duration_seconds": (
                round(self.test_duration_seconds, 3)
                if self.test_duration_seconds is not None
                else None
            ),
            "timed_out": self.timed_out,
            "failure_classification": self.failure_classification.value,
            "error_detail": self.error_detail,
        }


@dataclass(frozen=True, slots=True)
class AttemptArtifactRefs:
    """Relative paths to separate raw output, context, patch, and Docker log artifacts."""

    delivered_context_path: str | None = None
    raw_model_output_path: str | None = None
    patch_path: str | None = None
    docker_stdout_path: str | None = None
    docker_stderr_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "delivered_context_path": self.delivered_context_path,
            "raw_model_output_path": self.raw_model_output_path,
            "patch_path": self.patch_path,
            "docker_stdout_path": self.docker_stdout_path,
            "docker_stderr_path": self.docker_stderr_path,
        }


@dataclass(frozen=True, slots=True)
class LiveRunRecord:
    """Authoritative versioned record for a single live evaluation attempt (Stage 4.4A.7)."""

    experiment_id: str
    run_id: str
    attempt_id: str
    task_id: str
    repository_id: str
    experiment_arm: str
    algorithm_version: str
    dataset_split: str
    run_status: RunStatus
    failure_category: FailureCategory
    reproducibility: ReproducibilityMetadata
    model: ModelMetadata
    retrieval: RetrievalTelemetry | None
    agent: AgentTelemetry | None
    usage: ProviderUsage
    validation: ValidationTelemetry | None
    artifacts: AttemptArtifactRefs = AttemptArtifactRefs()
    error_message: str | None = None
    schema_version: str = LIVE_EVAL_SCHEMA_VERSION

    @property
    def run_key(self) -> tuple[str, str, int]:
        budget = self.retrieval.token_budget if self.retrieval is not None else 0
        return (self.task_id, self.experiment_arm, budget)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "identity": {
                "experiment_id": self.experiment_id,
                "run_id": self.run_id,
                "attempt_id": self.attempt_id,
                "task_id": self.task_id,
                "repository_id": self.repository_id,
                "experiment_arm": self.experiment_arm,
                "algorithm_version": self.algorithm_version,
                "dataset_split": self.dataset_split,
            },
            "run_status": self.run_status.value,
            "failure_category": self.failure_category.value,
            "error_message": self.error_message,
            "reproducibility": self.reproducibility.to_dict(),
            "model": self.model.to_dict(),
            "retrieval": self.retrieval.to_dict() if self.retrieval is not None else None,
            "agent": self.agent.to_dict() if self.agent is not None else None,
            "usage": self.usage.to_dict(),
            "validation": self.validation.to_dict() if self.validation is not None else None,
            "artifacts": self.artifacts.to_dict(),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """Structured preflight readiness summary printed before any held-out execution."""

    manifest_path: str
    manifest_sha256: str
    dataset_split: str
    task_count: int
    repository_count: int
    experiment_arms: tuple[str, ...]
    budgets: tuple[int, ...]
    total_planned_runs: int
    completed_runs_existing: int
    remaining_runs: int
    provider_name: str
    model_identifier: str
    provider_ready: bool
    provider_detail: str
    docker_available: bool
    docker_detail: str
    snapshots_verified: int
    snapshots_missing: int
    missing_prerequisites: tuple[str, ...]
    estimated_max_output_tokens: int
    ready_for_live_execution: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_path": self.manifest_path,
            "manifest_sha256": self.manifest_sha256,
            "dataset_split": self.dataset_split,
            "task_count": self.task_count,
            "repository_count": self.repository_count,
            "experiment_arms": list(self.experiment_arms),
            "budgets": list(self.budgets),
            "total_planned_runs": self.total_planned_runs,
            "completed_runs_existing": self.completed_runs_existing,
            "remaining_runs": self.remaining_runs,
            "provider_name": self.provider_name,
            "model_identifier": self.model_identifier,
            "provider_ready": self.provider_ready,
            "provider_detail": self.provider_detail,
            "docker_available": self.docker_available,
            "docker_detail": self.docker_detail,
            "snapshots_verified": self.snapshots_verified,
            "snapshots_missing": self.snapshots_missing,
            "missing_prerequisites": list(self.missing_prerequisites),
            "estimated_max_output_tokens": self.estimated_max_output_tokens,
            "ready_for_live_execution": self.ready_for_live_execution,
        }

    def to_text(self) -> str:
        lines = [
            "=== GraphLox Phase 4 Live Evaluation Preflight Summary ===",
            f"Manifest:             {self.manifest_path}",
            f"Manifest SHA-256:     {self.manifest_sha256}",
            f"Dataset Split:        {self.dataset_split}",
            f"Tasks / Repositories: {self.task_count} tasks across {self.repository_count} repos",
            f"Experiment Arms ({len(self.experiment_arms)}): {', '.join(self.experiment_arms)}",
            f"Token Budgets:        {list(self.budgets)}",
            f"Planned / Done / Rem: {self.total_planned_runs} / "
            f"{self.completed_runs_existing} / {self.remaining_runs}",
            f"Model Provider:       {self.provider_name} / {self.model_identifier} "
            f"(ready={self.provider_ready}: {self.provider_detail})",
            f"Docker Runtime:       available={self.docker_available} ({self.docker_detail})",
            f"Snapshots:            verified={self.snapshots_verified}, "
            f"missing={self.snapshots_missing}",
            f"Est. Max Output Toks: {self.estimated_max_output_tokens}",
            f"Ready for Live Run:   {self.ready_for_live_execution}",
        ]
        if self.missing_prerequisites:
            lines.append("Missing Prerequisites:")
            for item in self.missing_prerequisites:
                lines.append(f"  - {item}")
        return "\n".join(lines)
