"""Top-level orchestrator for the GraphLox Controlled Coding Experiment Runner (Pilot).

Remediation guarantees (B3, B7, B8):
- Captures the agent's clean patch BEFORE staging any independent post-run
  acceptance tests during evaluation.
- Persists ``INFRASTRUCTURE_ERROR`` records whenever unexpected exceptions occur
  during context generation, agent execution, patch capture, or evaluation.
- Always flushes optional observability records inside ``finally`` even on error.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.live_eval.schema import RunStatus
from graphlox.pilot.agent import ControlledCodingAgent
from graphlox.pilot.context import generate_arm_b_context
from graphlox.pilot.evaluation import evaluate_workspace
from graphlox.pilot.observability import (
    ObservabilityStatus,
    PilotObserver,
    create_observer,
    inspect_langfuse_status,
)
from graphlox.pilot.provider import (
    LiteLLMProvider,
    PilotModelClient,
    ProviderReadiness,
)
from graphlox.pilot.report import write_comparison_reports
from graphlox.pilot.schema import (
    GraphLoxContextRecord,
    PilotArm,
    PilotExperimentConfig,
    PilotRunRecord,
    PilotTaskConfig,
    aggregate_usage_totals,
)
from graphlox.pilot.store import PilotResultStore
from graphlox.pilot.workspace import create_isolated_workspace


@dataclass(frozen=True, slots=True)
class PilotPreflightSummary:
    """Zero-cost preflight report verifying repo, provider, observability, and resume state."""

    experiment_id: str
    repo_path: str
    repo_exists: bool
    task_count: int
    arms: tuple[str, ...]
    total_planned_runs: int
    completed_runs_existing: int
    remaining_runs: int
    provider: ProviderReadiness
    observability: ObservabilityStatus
    ready: bool
    missing_prerequisites: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "repo_path": self.repo_path,
            "repo_exists": self.repo_exists,
            "task_count": self.task_count,
            "arms": list(self.arms),
            "total_planned_runs": self.total_planned_runs,
            "completed_runs_existing": self.completed_runs_existing,
            "remaining_runs": self.remaining_runs,
            "provider": self.provider.to_dict(),
            "observability": self.observability.to_dict(),
            "ready": self.ready,
            "missing_prerequisites": list(self.missing_prerequisites),
        }

    def to_text(self) -> str:
        lines = [
            f"=== GraphLox Pilot Preflight: {self.experiment_id} ===",
            f"Repository:        {self.repo_path} (exists={self.repo_exists})",
            f"Tasks / Arms:      {self.task_count} tasks x {len(self.arms)} arms "
            f"({', '.join(self.arms)})",
            f"Planned/Done/Rem:  {self.total_planned_runs} / "
            f"{self.completed_runs_existing} / {self.remaining_runs}",
            f"Model (LiteLLM):   {self.provider.model} (ready={self.provider.ready}: "
            f"{self.provider.detail})",
            f"Langfuse (opt):    enabled={self.observability.enabled}, "
            f"active={self.observability.active} ({self.observability.detail})",
            f"Ready to Run:      {self.ready}",
        ]
        if self.missing_prerequisites:
            lines.append("Missing Prerequisites:")
            for item in self.missing_prerequisites:
                lines.append(f"  - {item}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PilotExecutionSummary:
    """Summary returned after a pilot runner invocation completes."""

    experiment_id: str
    experiment_dir: Path
    executed_records: tuple[PilotRunRecord, ...]
    skipped_completed: int
    comparison_json_path: Path
    comparison_md_path: Path
    comparison_summary: dict[str, Any]


class PilotExperimentRunner:
    """Runs controlled Arm A vs Arm B coding trials with full trace capture and evaluation."""

    def __init__(
        self,
        config: PilotExperimentConfig,
        *,
        provider: PilotModelClient | None = None,
        observer: PilotObserver | None = None,
        store: PilotResultStore | None = None,
        tokenizer: TokenizerInterface | None = None,
        workspace_base_dir: Path | None = None,
    ) -> None:
        self._config = config
        self._provider = provider or LiteLLMProvider()
        self._observer = observer or create_observer(config.observability)
        self._store = store or PilotResultStore(config.output_dir, config.experiment_id)
        self._tokenizer = tokenizer
        self._workspace_base_dir = workspace_base_dir

    @property
    def store(self) -> PilotResultStore:
        return self._store

    def preflight(self) -> PilotPreflightSummary:
        """Inspect readiness without making any API call or modifying workspaces."""
        repo_path = Path(self._config.repo.local_path).resolve()
        repo_exists = repo_path.is_dir()
        prov_status = self._provider.check_readiness(self._config.model)
        obs_status = inspect_langfuse_status(self._config.observability)

        arms = (PilotArm.BASELINE.value, PilotArm.GRAPHLOX.value)
        total = len(self._config.tasks) * len(arms)
        completed = self._store.completed_run_keys()
        done_n = sum(1 for t in self._config.tasks for a in arms if (t.task_id, a) in completed)

        missing: list[str] = []
        if not repo_exists:
            missing.append(f"Target repository path not found: {repo_path}")
        if not prov_status.ready:
            missing.append(f"Model provider not ready: {prov_status.detail}")
        for t in self._config.tasks:
            for acc_file in t.acceptance_test_files:
                if not Path(acc_file).is_file():
                    missing.append(f"Missing acceptance test file for {t.task_id}: {acc_file}")

        return PilotPreflightSummary(
            experiment_id=self._config.experiment_id,
            repo_path=str(repo_path),
            repo_exists=repo_exists,
            task_count=len(self._config.tasks),
            arms=arms,
            total_planned_runs=total,
            completed_runs_existing=done_n,
            remaining_runs=max(0, total - done_n),
            provider=prov_status,
            observability=obs_status,
            ready=len(missing) == 0,
            missing_prerequisites=tuple(missing),
        )

    def run(
        self,
        *,
        resume: bool = True,
        task_ids: Sequence[str] | None = None,
        arms: Sequence[PilotArm] | None = None,
    ) -> PilotExecutionSummary:
        """Execute selected tasks across Arm A and Arm B and generate side-by-side reports."""
        pf = self.preflight()
        if not pf.ready:
            raise RuntimeError(
                "Pilot preflight failed:\n- " + "\n- ".join(pf.missing_prerequisites)
            )

        self._store.save_experiment_config(self._config)
        completed_keys = self._store.completed_run_keys() if resume else set()
        selected_arms = tuple(arms) if arms is not None else (PilotArm.BASELINE, PilotArm.GRAPHLOX)
        allowed_tasks = set(task_ids) if task_ids is not None else None

        executed: list[PilotRunRecord] = []
        skipped = 0

        try:
            for task in self._config.tasks:
                if allowed_tasks is not None and task.task_id not in allowed_tasks:
                    continue
                for arm in selected_arms:
                    if resume and (task.task_id, arm.value) in completed_keys:
                        skipped += 1
                        continue
                    rec = self._execute_single_arm(task=task, arm=arm)
                    executed.append(rec)
                    if rec.status == RunStatus.COMPLETED:
                        completed_keys.add(rec.run_key)
        finally:
            self._observer.flush()

        all_records = self._store.load_records()
        comp_json, comp_md, comp_summary = write_comparison_reports(
            experiment_dir=self._store.experiment_dir,
            experiment_id=self._config.experiment_id,
            records=all_records,
        )
        return PilotExecutionSummary(
            experiment_id=self._config.experiment_id,
            experiment_dir=self._store.experiment_dir,
            executed_records=tuple(executed),
            skipped_completed=skipped,
            comparison_json_path=comp_json,
            comparison_md_path=comp_md,
            comparison_summary=comp_summary,
        )

    def _execute_single_arm(
        self,
        *,
        task: PilotTaskConfig,
        arm: PilotArm,
    ) -> PilotRunRecord:
        attempt_num = self._store.attempt_count_for(task.task_id, arm.value) + 1
        attempt_id = (
            f"{self._config.experiment_id}__{task.task_id}__{arm.value}__att{attempt_num:03d}"
        )
        started_utc = datetime.now(UTC).isoformat(timespec="milliseconds")
        t0 = time.perf_counter()

        ws_parent = (
            self._workspace_base_dir / attempt_id if self._workspace_base_dir is not None else None
        )
        workspace = create_isolated_workspace(
            source_repo_path=self._config.repo.local_path,
            base_commit=self._config.repo.base_commit,
            workspace_parent=ws_parent,
            label=f"{task.task_id}_{arm.value}",
            keep_workspace=self._config.keep_workspaces,
        )

        trace_handle = self._observer.start_run(
            experiment_id=self._config.experiment_id,
            attempt_id=attempt_id,
            task_id=task.task_id,
            arm=arm,
            metadata={
                "experiment_id": self._config.experiment_id,
                "task_id": task.task_id,
                "arm": arm.value,
                "model": self._config.model.model,
                "commit_sha": workspace.snapshot.commit_sha,
                "working_tree_sha256": workspace.snapshot.working_tree_sha256,
                "token_budget": (
                    self._config.graphlox.token_budget if arm == PilotArm.GRAPHLOX else None
                ),
            },
        )

        graphlox_ctx: GraphLoxContextRecord | None = None
        try:
            graphlox_ctx = (
                generate_arm_b_context(
                    workspace_path=workspace.path,
                    task=task,
                    context_config=self._config.graphlox,
                    tokenizer=self._tokenizer,
                )
                if arm == PilotArm.GRAPHLOX
                else None
            )

            agent = ControlledCodingAgent(
                provider=self._provider,
                model_config=self._config.model,
                limits=self._config.limits,
                system_prompt=self._config.system_prompt,
                observer=self._observer,
            )
            agent_out = agent.run(
                workspace_path=workspace.path,
                task=task,
                arm=arm,
                default_test_command=self._config.repo.default_test_command,
                graphlox_context=graphlox_ctx,
                trace_handle=trace_handle,
            )

            # Capture agent patch BEFORE staging independent post-run acceptance tests.
            final_patch, changed_files, patch_sha = workspace.capture_patch_and_changed_files()
            eval_res = evaluate_workspace(
                workspace_path=workspace.path,
                test_command=task.test_command or self._config.repo.default_test_command,
                acceptance_test_files=task.acceptance_test_files,
                acceptance_test_command=task.acceptance_test_command,
                timeout_seconds=self._config.limits.test_timeout_seconds,
            )
            finished_utc = datetime.now(UTC).isoformat(timespec="milliseconds")
            elapsed = time.perf_counter() - t0

            prelim_record = PilotRunRecord(
                experiment_id=self._config.experiment_id,
                attempt_id=attempt_id,
                task_id=task.task_id,
                task_title=task.title,
                arm=arm,
                status=agent_out.status,
                termination_reason=agent_out.termination_reason,
                workspace=workspace.snapshot,
                model_config=self._config.model,
                limits=self._config.limits,
                system_prompt=self._config.system_prompt,
                user_task=task.description,
                graphlox_context=graphlox_ctx,
                model_calls=agent_out.model_calls,
                tool_traces=agent_out.tool_traces,
                initial_context_files=agent_out.initial_context_files,
                tool_accessed_files=agent_out.tool_accessed_files,
                reread_context_files=agent_out.reread_context_files,
                additional_files_accessed=agent_out.additional_files_accessed,
                all_files_accessed=agent_out.all_files_accessed,
                changed_files=changed_files,
                final_patch_sha256=patch_sha,
                final_summary=agent_out.final_summary,
                evaluation=eval_res,
                usage_totals=agent_out.usage_totals,
                agent_turns=agent_out.agent_turns,
                total_tool_calls=agent_out.total_tool_calls,
                total_execution_seconds=elapsed,
                started_at_utc=started_utc,
                finished_at_utc=finished_utc,
                error=agent_out.error,
            )
            artifact_refs = self._store.write_attempt_artifacts(
                attempt_id=attempt_id,
                record=prelim_record,
                final_patch=final_patch,
            )
            record = replace(prelim_record, artifact_paths=artifact_refs)
            self._store.append_record(record)
            self._observer.finish_run(trace_handle, record)
            return record
        except Exception as exc:  # noqa: BLE001
            finished_utc = datetime.now(UTC).isoformat(timespec="milliseconds")
            elapsed = time.perf_counter() - t0
            err_text = f"{type(exc).__name__}: {exc}"
            init_files = graphlox_ctx.selected_files if graphlox_ctx is not None else ()
            init_toks = graphlox_ctx.initial_context_tokens if graphlox_ctx is not None else None
            init_tok_id = graphlox_ctx.tokenizer_id if graphlox_ctx is not None else None
            fail_prelim = PilotRunRecord(
                experiment_id=self._config.experiment_id,
                attempt_id=attempt_id,
                task_id=task.task_id,
                task_title=task.title,
                arm=arm,
                status=RunStatus.INFRASTRUCTURE_ERROR,
                termination_reason="infrastructure_error",
                workspace=workspace.snapshot,
                model_config=self._config.model,
                limits=self._config.limits,
                system_prompt=self._config.system_prompt,
                user_task=task.description,
                graphlox_context=graphlox_ctx,
                model_calls=(),
                tool_traces=(),
                initial_context_files=init_files,
                tool_accessed_files=(),
                reread_context_files=(),
                additional_files_accessed=(),
                all_files_accessed=init_files,
                changed_files=(),
                final_patch_sha256=None,
                final_summary="",
                evaluation=None,
                usage_totals=aggregate_usage_totals(
                    (),
                    initial_graphlox_context_tokens=init_toks,
                    initial_context_tokenizer_id=init_tok_id,
                ),
                agent_turns=0,
                total_tool_calls=0,
                total_execution_seconds=elapsed,
                started_at_utc=started_utc,
                finished_at_utc=finished_utc,
                error=err_text,
            )
            artifact_refs = self._store.write_attempt_artifacts(
                attempt_id=attempt_id,
                record=fail_prelim,
                final_patch="",
            )
            fail_record = replace(fail_prelim, artifact_paths=artifact_refs)
            self._store.append_record(fail_record)
            self._observer.finish_run(trace_handle, fail_record)
            return fail_record
        finally:
            self._observer.flush()
            workspace.cleanup()
