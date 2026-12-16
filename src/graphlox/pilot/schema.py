"""Immutable data models and schemas for the GraphLox Controlled Pilot Runner.

Isolated from frozen Phase 4 ``live_eval`` and frozen ADCO specifications while
reusing canonical GraphLox status/enum concepts. Strictly preserves ``None``
(JSON ``null``) for any unavailable provider token usage, cache count, or cost
measurement — never fabricating ``0`` values.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from graphlox.intelligence.expansion import TaskKind
from graphlox.live_eval.schema import RunStatus

PILOT_SCHEMA_VERSION = "1.1.0-pilot"

DEFAULT_PILOT_SYSTEM_PROMPT = (
    "You are an expert Python software engineer working inside an isolated repository "
    "workspace. Complete the assigned coding task cleanly and minimally using the provided "
    "repository tools (`list_files`, `search_code`, `read_file`, `edit_file`, `run_tests`). "
    "Verify your edits with `run_tests` before finishing. When done, respond with a concise "
    "final summary describing the root cause, edits made, and test results."
)


class PilotArm(StrEnum):
    """Controlled pilot experiment arm identifiers."""

    BASELINE = "arm_a_baseline"
    GRAPHLOX = "arm_b_graphlox"


@dataclass(frozen=True, slots=True)
class PilotRepoConfig:
    """Manually configured target repository for pilot development experiments."""

    repo_id: str
    repo_url: str
    local_path: str
    base_commit: str | None = None
    default_test_command: tuple[str, ...] = ("pytest", "-q")

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_id": self.repo_id,
            "repo_url": self.repo_url,
            "local_path": self.local_path,
            "base_commit": self.base_commit,
            "default_test_command": list(self.default_test_command),
        }


@dataclass(frozen=True, slots=True)
class PilotTaskConfig:
    """Manually defined pilot coding task (never drawn from the 80 held-out Phase 4 tasks)."""

    task_id: str
    title: str
    description: str
    task_kind: TaskKind = TaskKind.BUG_FIX
    test_command: tuple[str, ...] | None = None
    acceptance_test_files: tuple[str, ...] = ()
    acceptance_test_command: tuple[str, ...] | None = None
    explicit_constraints: tuple[str, ...] = ()
    acceptance_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "description": self.description,
            "task_kind": self.task_kind.value,
            "test_command": list(self.test_command) if self.test_command is not None else None,
            "acceptance_test_files": list(self.acceptance_test_files),
            "acceptance_test_command": (
                list(self.acceptance_test_command)
                if self.acceptance_test_command is not None
                else None
            ),
            "explicit_constraints": list(self.explicit_constraints),
            "acceptance_notes": self.acceptance_notes,
        }


@dataclass(frozen=True, slots=True)
class PilotModelConfig:
    """Provider-neutral LiteLLM model configuration shared identically across both arms.

    ``top_p`` and ``seed`` default to ``None`` so provider-incompatible parameter
    combinations (e.g. Anthropic Claude 4 rejecting simultaneous ``temperature``
    and ``top_p``, or unsupported ``seed``) are not sent unless explicitly configured
    and supported by the target provider.
    """

    model: str
    temperature: float | None = 0.0
    top_p: float | None = None
    max_tokens: int = 4096
    timeout_seconds: float = 120.0
    seed: int | None = None
    drop_params: bool = True
    api_key_env: str | None = None
    api_base_env: str | None = None
    extra_params: tuple[tuple[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": self.max_tokens,
            "timeout_seconds": self.timeout_seconds,
            "seed": self.seed,
            "drop_params": self.drop_params,
            "api_key_env": self.api_key_env,
            "api_base_env": self.api_base_env,
            "extra_params": dict(self.extra_params),
        }


@dataclass(frozen=True, slots=True)
class AgentLimitsConfig:
    """Identical execution guardrails enforced across Arm A and Arm B."""

    max_turns: int = 12
    max_tool_calls: int = 40
    tool_timeout_seconds: float = 60.0
    test_timeout_seconds: float = 180.0
    max_file_read_bytes: int = 200_000
    max_tool_output_chars: int = 30_000

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_turns": self.max_turns,
            "max_tool_calls": self.max_tool_calls,
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "test_timeout_seconds": self.test_timeout_seconds,
            "max_file_read_bytes": self.max_file_read_bytes,
            "max_tool_output_chars": self.max_tool_output_chars,
        }


@dataclass(frozen=True, slots=True)
class GraphLoxContextConfig:
    """ADCO v1.2.1 context generation parameters for Arm B."""

    algorithm_version: str = "adco_v1_2_1"
    token_budget: int = 2000
    assembly_mode: str = "fresh_render"
    include_edges: bool = True
    include_provenance_headers: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm_version": self.algorithm_version,
            "token_budget": self.token_budget,
            "assembly_mode": self.assembly_mode,
            "include_edges": self.include_edges,
            "include_provenance_headers": self.include_provenance_headers,
        }


@dataclass(frozen=True, slots=True)
class ObservabilityConfig:
    """Optional Langfuse trace integration settings with proprietary-code privacy guard."""

    langfuse_enabled: bool = False
    capture_prompts_and_code: bool = False
    langfuse_host_env: str = "LANGFUSE_HOST"
    langfuse_public_key_env: str = "LANGFUSE_PUBLIC_KEY"
    langfuse_secret_key_env: str = "LANGFUSE_SECRET_KEY"

    def to_dict(self) -> dict[str, Any]:
        return {
            "langfuse_enabled": self.langfuse_enabled,
            "capture_prompts_and_code": self.capture_prompts_and_code,
            "langfuse_host_env": self.langfuse_host_env,
            "langfuse_public_key_env": self.langfuse_public_key_env,
            "langfuse_secret_key_env": self.langfuse_secret_key_env,
        }


@dataclass(frozen=True, slots=True)
class PilotExperimentConfig:
    """Top-level configuration for a controlled Arm A vs Arm B coding pilot."""

    experiment_id: str
    description: str
    repo: PilotRepoConfig
    tasks: tuple[PilotTaskConfig, ...]
    model: PilotModelConfig
    limits: AgentLimitsConfig = field(default_factory=AgentLimitsConfig)
    graphlox: GraphLoxContextConfig = field(default_factory=GraphLoxContextConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)
    output_dir: str = "experiments/pilot/runs"
    system_prompt: str = DEFAULT_PILOT_SYSTEM_PROMPT
    keep_workspaces: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "description": self.description,
            "repo": self.repo.to_dict(),
            "tasks": [t.to_dict() for t in self.tasks],
            "model": self.model.to_dict(),
            "limits": self.limits.to_dict(),
            "graphlox": self.graphlox.to_dict(),
            "observability": self.observability.to_dict(),
            "output_dir": self.output_dir,
            "system_prompt": self.system_prompt,
            "keep_workspaces": self.keep_workspaces,
        }


@dataclass(frozen=True, slots=True)
class SelectedSpanRecord:
    """Exact source span selected by GraphLox ADCO v1.2.1 for Arm B."""

    symbol_id: str
    symbol_name: str
    qualified_name: str
    symbol_type: str
    relative_path: str
    start_line: int | None
    end_line: int | None
    tier: int
    source_hash: str | None
    selection_provenance: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol_id": self.symbol_id,
            "symbol_name": self.symbol_name,
            "qualified_name": self.qualified_name,
            "symbol_type": self.symbol_type,
            "relative_path": self.relative_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "tier": self.tier,
            "source_hash": self.source_hash,
            "selection_provenance": self.selection_provenance,
        }


@dataclass(frozen=True, slots=True)
class GraphLoxContextRecord:
    """Exact pre-injection GraphLox ADCO v1.2.1 context artifact for Arm B.

    ``initial_context_tokens`` is strictly a **local tokenizer count** measured
    by ``tokenizer_id`` (e.g. ``tiktoken:cl100k_base``) for ADCO budget enforcement,
    NOT a model-provider-reported input token count.
    """

    algorithm_version: str
    token_budget: int
    assembly_mode: str
    initial_context_tokens: int
    rendered_context: str
    rendered_context_sha256: str
    selected_nodes: tuple[str, ...]
    selected_tiers: tuple[tuple[str, int], ...]
    selected_spans: tuple[SelectedSpanRecord, ...]
    selected_files: tuple[str, ...]
    retrieval_latency_ms: float
    budget_compliant: bool
    tier2_complete_ratio: float | None
    omitted_dependency_count: int
    solver_regime: str
    tokenizer_id: str = "tiktoken:cl100k_base"

    def to_metadata_dict(self) -> dict[str, Any]:
        """Serialize metadata without repeating the full rendered context body."""
        return {
            "algorithm_version": self.algorithm_version,
            "token_budget": self.token_budget,
            "assembly_mode": self.assembly_mode,
            "initial_context_tokens": self.initial_context_tokens,
            "initial_context_token_source": "local_tokenizer_estimate",
            "tokenizer_id": self.tokenizer_id,
            "rendered_context_sha256": self.rendered_context_sha256,
            "selected_nodes": list(self.selected_nodes),
            "selected_tiers": dict(self.selected_tiers),
            "selected_spans": [s.to_dict() for s in self.selected_spans],
            "selected_files": list(self.selected_files),
            "retrieval_latency_ms": round(self.retrieval_latency_ms, 3),
            "budget_compliant": self.budget_compliant,
            "tier2_complete_ratio": (
                round(self.tier2_complete_ratio, 6)
                if self.tier2_complete_ratio is not None
                else None
            ),
            "omitted_dependency_count": self.omitted_dependency_count,
            "solver_regime": self.solver_regime,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.to_metadata_dict()
        data["rendered_context"] = self.rendered_context
        return data


@dataclass(frozen=True, slots=True)
class WorkspaceSnapshot:
    """Clean isolated workspace provenance captured before execution begins."""

    source_repo_path: str
    workspace_path: str
    isolation_mode: str
    commit_sha: str | None
    source_is_dirty: bool
    source_git_status: str
    workspace_git_status: str
    working_tree_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_repo_path": self.source_repo_path,
            "workspace_path": self.workspace_path,
            "isolation_mode": self.isolation_mode,
            "commit_sha": self.commit_sha,
            "source_is_dirty": self.source_is_dirty,
            "source_git_status": self.source_git_status,
            "workspace_git_status": self.workspace_git_status,
            "working_tree_sha256": self.working_tree_sha256,
        }


@dataclass(frozen=True, slots=True)
class ModelCallUsage:
    """Null-safe provider-reported usage for a single model call (never fabricates 0)."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cost_usd: float | None = None
    usage_source: str = "unavailable"
    raw_usage: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "cost_usd": self.cost_usd,
            "usage_source": self.usage_source,
            "raw_usage": self.raw_usage,
        }


@dataclass(frozen=True, slots=True)
class ToolCallTrace:
    """Complete trace of a single repository tool invocation (including blocked calls)."""

    call_id: str
    turn_index: int
    tool_name: str
    arguments: dict[str, Any]
    started_at_utc: str
    finished_at_utc: str
    latency_ms: float
    ok: bool
    output: str
    error: str | None = None
    files_accessed: tuple[str, ...] = ()
    files_modified: tuple[str, ...] = ()
    blocked_by_limit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "turn_index": self.turn_index,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "started_at_utc": self.started_at_utc,
            "finished_at_utc": self.finished_at_utc,
            "latency_ms": round(self.latency_ms, 3),
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "files_accessed": list(self.files_accessed),
            "files_modified": list(self.files_modified),
            "blocked_by_limit": self.blocked_by_limit,
        }


@dataclass(frozen=True, slots=True)
class ModelCallRecord:
    """Exact pre-call request, effective params, assistant response, tool results, and usage."""

    call_index: int
    turn_index: int
    request_timestamp_utc: str
    response_timestamp_utc: str
    latency_ms: float
    model_requested: str
    model_reported: str | None
    response_id: str | None
    normalized_messages: tuple[dict[str, Any], ...]
    tool_definitions: tuple[dict[str, Any], ...]
    assistant_message: dict[str, Any] | None
    tool_results_after_call: tuple[dict[str, Any], ...]
    finish_reason: str | None
    usage: ModelCallUsage
    error: str | None = None
    request_params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_index": self.call_index,
            "turn_index": self.turn_index,
            "request_timestamp_utc": self.request_timestamp_utc,
            "response_timestamp_utc": self.response_timestamp_utc,
            "latency_ms": round(self.latency_ms, 3),
            "model_requested": self.model_requested,
            "model_reported": self.model_reported,
            "response_id": self.response_id,
            "request_params": self.request_params,
            "normalized_messages": list(self.normalized_messages),
            "tool_definitions": list(self.tool_definitions),
            "assistant_message": self.assistant_message,
            "tool_results_after_call": list(self.tool_results_after_call),
            "finish_reason": self.finish_reason,
            "usage": self.usage.to_dict(),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class TestEvaluationResult:
    """Automated evaluation outcome from running the configured test suite."""

    command: tuple[str, ...]
    exit_code: int | None
    passed: bool | None
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool
    used_independent_acceptance_tests: bool = False
    acceptance_test_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": list(self.command),
            "exit_code": self.exit_code,
            "passed": self.passed,
            "stdout_chars": len(self.stdout),
            "stderr_chars": len(self.stderr),
            "duration_seconds": round(self.duration_seconds, 3),
            "timed_out": self.timed_out,
            "used_independent_acceptance_tests": self.used_independent_acceptance_tests,
            "acceptance_test_files": list(self.acceptance_test_files),
        }


@dataclass(frozen=True, slots=True)
class PilotUsageTotals:
    """Aggregated token and cost metrics separating local ADCO tokens from provider usage.

    For EVERY provider-reported metric (input, output, cache_read, cache_creation, cost),
    the total is computed ONLY when ALL calls reported that metric — otherwise it stays
    strictly ``None`` (never substituting ``0`` for missing turns), while ``calls_with_*``
    counts expose partial coverage transparently.
    """

    initial_graphlox_context_tokens: int | None
    total_model_input_tokens: int | None
    total_model_output_tokens: int | None
    total_cache_read_tokens: int | None
    total_cache_creation_tokens: int | None
    total_cost_usd: float | None
    calls_total: int
    calls_with_input_usage: int
    calls_with_output_usage: int
    calls_with_cache_read: int
    calls_with_cache_creation: int
    calls_with_cost: int
    initial_context_tokenizer_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_graphlox_context_tokens": self.initial_graphlox_context_tokens,
            "initial_context_tokenizer_id": self.initial_context_tokenizer_id,
            "initial_context_token_source": (
                "local_tokenizer_estimate"
                if self.initial_graphlox_context_tokens is not None
                else None
            ),
            "total_model_input_tokens": self.total_model_input_tokens,
            "total_model_output_tokens": self.total_model_output_tokens,
            "total_cache_read_tokens": self.total_cache_read_tokens,
            "total_cache_creation_tokens": self.total_cache_creation_tokens,
            "total_cost_usd": (
                round(self.total_cost_usd, 8) if self.total_cost_usd is not None else None
            ),
            "calls_total": self.calls_total,
            "calls_with_input_usage": self.calls_with_input_usage,
            "calls_with_output_usage": self.calls_with_output_usage,
            "calls_with_cache_read": self.calls_with_cache_read,
            "calls_with_cache_creation": self.calls_with_cache_creation,
            "calls_with_cost": self.calls_with_cost,
        }


def aggregate_usage_totals(
    calls: tuple[ModelCallRecord, ...],
    *,
    initial_graphlox_context_tokens: int | None,
    initial_context_tokenizer_id: str | None = None,
) -> PilotUsageTotals:
    """Aggregate provider-reported usage across calls without fabricating missing values."""
    total_calls = len(calls)
    in_vals = [c.usage.input_tokens for c in calls if c.usage.input_tokens is not None]
    out_vals = [c.usage.output_tokens for c in calls if c.usage.output_tokens is not None]
    cr_vals = [c.usage.cache_read_tokens for c in calls if c.usage.cache_read_tokens is not None]
    cc_vals = [
        c.usage.cache_creation_tokens for c in calls if c.usage.cache_creation_tokens is not None
    ]
    cost_vals = [c.usage.cost_usd for c in calls if c.usage.cost_usd is not None]

    return PilotUsageTotals(
        initial_graphlox_context_tokens=initial_graphlox_context_tokens,
        initial_context_tokenizer_id=initial_context_tokenizer_id,
        total_model_input_tokens=(
            sum(in_vals) if total_calls > 0 and len(in_vals) == total_calls else None
        ),
        total_model_output_tokens=(
            sum(out_vals) if total_calls > 0 and len(out_vals) == total_calls else None
        ),
        total_cache_read_tokens=(
            sum(cr_vals) if total_calls > 0 and len(cr_vals) == total_calls else None
        ),
        total_cache_creation_tokens=(
            sum(cc_vals) if total_calls > 0 and len(cc_vals) == total_calls else None
        ),
        total_cost_usd=(
            sum(cost_vals) if total_calls > 0 and len(cost_vals) == total_calls else None
        ),
        calls_total=total_calls,
        calls_with_input_usage=len(in_vals),
        calls_with_output_usage=len(out_vals),
        calls_with_cache_read=len(cr_vals),
        calls_with_cache_creation=len(cc_vals),
        calls_with_cost=len(cost_vals),
    )


@dataclass(frozen=True, slots=True)
class PilotRunRecord:
    """Authoritative record for a single pilot run of ``(task_id, arm)``."""

    experiment_id: str
    attempt_id: str
    task_id: str
    task_title: str
    arm: PilotArm
    status: RunStatus
    workspace: WorkspaceSnapshot
    model_config: PilotModelConfig
    limits: AgentLimitsConfig
    system_prompt: str
    user_task: str
    graphlox_context: GraphLoxContextRecord | None
    model_calls: tuple[ModelCallRecord, ...]
    tool_traces: tuple[ToolCallTrace, ...]
    initial_context_files: tuple[str, ...]
    additional_files_accessed: tuple[str, ...]
    all_files_accessed: tuple[str, ...]
    changed_files: tuple[str, ...]
    final_patch_sha256: str | None
    final_summary: str
    evaluation: TestEvaluationResult | None
    usage_totals: PilotUsageTotals
    agent_turns: int
    total_tool_calls: int
    total_execution_seconds: float
    started_at_utc: str
    finished_at_utc: str
    error: str | None = None
    artifact_paths: tuple[tuple[str, str], ...] = ()
    termination_reason: str = "final_response"
    tool_accessed_files: tuple[str, ...] = ()
    reread_context_files: tuple[str, ...] = ()
    schema_version: str = PILOT_SCHEMA_VERSION

    @property
    def run_key(self) -> tuple[str, str]:
        return (self.task_id, self.arm.value)

    def to_dict(self, *, include_full_traces: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "experiment_id": self.experiment_id,
            "attempt_id": self.attempt_id,
            "task_id": self.task_id,
            "task_title": self.task_title,
            "arm": self.arm.value,
            "status": self.status.value,
            "termination_reason": self.termination_reason,
            "error": self.error,
            "started_at_utc": self.started_at_utc,
            "finished_at_utc": self.finished_at_utc,
            "workspace": self.workspace.to_dict(),
            "model_config": self.model_config.to_dict(),
            "limits": self.limits.to_dict(),
            "system_prompt": self.system_prompt,
            "user_task": self.user_task,
            "graphlox_context": (
                self.graphlox_context.to_metadata_dict()
                if self.graphlox_context is not None
                else None
            ),
            "initial_context_files": list(self.initial_context_files),
            "tool_accessed_files": list(self.tool_accessed_files),
            "reread_context_files": list(self.reread_context_files),
            "additional_files_accessed": list(self.additional_files_accessed),
            "all_files_accessed": list(self.all_files_accessed),
            "changed_files": list(self.changed_files),
            "final_patch_sha256": self.final_patch_sha256,
            "final_summary": self.final_summary,
            "evaluation": self.evaluation.to_dict() if self.evaluation is not None else None,
            "usage_totals": self.usage_totals.to_dict(),
            "agent_turns": self.agent_turns,
            "total_tool_calls": self.total_tool_calls,
            "total_execution_seconds": round(self.total_execution_seconds, 3),
            "artifact_paths": dict(self.artifact_paths),
        }
        if include_full_traces:
            payload["model_calls"] = [c.to_dict() for c in self.model_calls]
            payload["tool_traces"] = [t.to_dict() for t in self.tool_traces]
            if self.graphlox_context is not None:
                payload["graphlox_context"] = self.graphlox_context.to_dict()
        return payload

    def to_json(self, *, include_full_traces: bool = True) -> str:
        return json.dumps(
            self.to_dict(include_full_traces=include_full_traces),
            sort_keys=True,
            ensure_ascii=False,
        )
