"""Safe paired run orchestrator for Phase 4 live evaluation (Stage 4.4A.8).

Implements:
- Deterministic paired task-arm permutation (fixed ``seed=42`` per preregistered protocol).
- Preflight validation summary (``preflight``).
- Full ``dry_run`` validation without calling models or Docker.
- Explicit ``confirm_held_out=True`` gate preventing accidental held-out runs.
- Configurable concurrency, rate-limit-aware pacing, per-task timeouts, resume after
  interruption, duplicate-run prevention, and immutable attempt preservation (R4-03).
"""

from __future__ import annotations

import hashlib
import random
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from graphlox.assembly import AssemblyMode
from graphlox.benchmarks.v121_harness import V121_ALL_OFFLINE_ARMS, DatasetSplit
from graphlox.live_eval.agent import AgentRunner, ArmContextExtractor
from graphlox.live_eval.dataset import (
    DatasetIntegrityError,
    LiveEvalTask,
    ValidatedDatasetManifest,
    collect_live_dev_snapshot_hashes,
    verify_task_snapshot,
)
from graphlox.live_eval.docker_runner import DockerExecutorInterface, SubprocessDockerRunner
from graphlox.live_eval.providers import (
    FrozenInferenceConfig,
    ModelProviderInterface,
    ProviderError,
    RateLimitError,
)
from graphlox.live_eval.reproducibility import collect_reproducibility_metadata
from graphlox.live_eval.schema import (
    DockerExecutionStatus,
    FailureCategory,
    LiveRunRecord,
    PreflightReport,
    ProviderUsage,
    RunStatus,
    ValidationTelemetry,
)
from graphlox.live_eval.store import LiveEvalResultStore

LIVE_CORE_ARMS: tuple[str, ...] = (
    "bm25_flat",
    "aider_repomap_style",
    "adco_v1_1",
    "adco_v1_2_1",
)
LIVE_CORE_BUDGETS: tuple[int, ...] = (1000, 4000)

STAGED_LIVE_ABLATION_ARMS: tuple[str, ...] = (
    "A0_no_oop_res",
    "A1_v11_fidelity",
    "A2b_full_cls_t2",
    "A4b_allow_stub_t3",
    "A5_no_anchor_regret",
)
STAGED_LIVE_ABLATION_BUDGETS: tuple[int, ...] = (2000,)


class HeldOutConfirmationError(PermissionError):
    """Raised when attempting held-out live execution without explicit confirmation."""


class PreflightFailureError(RuntimeError):
    """Raised when required preflight prerequisites fail before live execution."""


@dataclass(frozen=True, slots=True)
class PlannedRunItem:
    """One deterministic ``(task, arm, budget)`` unit in the paired schedule."""

    order_index: int
    task_id: str
    repository_id: str
    experiment_arm: str
    token_budget: int

    @property
    def run_key(self) -> tuple[str, str, int]:
        return (self.task_id, self.experiment_arm, self.token_budget)


@dataclass(frozen=True, slots=True)
class ExecutionConfig:
    """Safe scheduling and control parameters for :class:`LiveEvalOrchestrator`."""

    experiment_id: str
    arms: tuple[str, ...] = LIVE_CORE_ARMS
    budgets: tuple[int, ...] = LIVE_CORE_BUDGETS
    assembly_mode: AssemblyMode = AssemblyMode.FRESH_RENDER
    seed: int = 42
    max_concurrency: int = 1
    min_request_interval_seconds: float = 0.0
    max_retries_per_item: int = 0
    retry_backoff_seconds: float = 2.0
    docker_timeout_seconds: float = 300.0
    dry_run: bool = False
    confirm_held_out: bool = False
    resume: bool = True

    def __post_init__(self) -> None:
        if not self.experiment_id or not self.experiment_id.strip():
            raise ValueError("experiment_id must be non-empty")
        if self.max_concurrency < 1:
            raise ValueError(f"max_concurrency must be >= 1, got {self.max_concurrency}")
        if self.min_request_interval_seconds < 0.0:
            raise ValueError("min_request_interval_seconds must be >= 0")
        if self.max_retries_per_item < 0:
            raise ValueError("max_retries_per_item must be >= 0")
        for arm in self.arms:
            if arm not in V121_ALL_OFFLINE_ARMS:
                raise ValueError(f"Unknown experiment arm: {arm!r}")
        for b in self.budgets:
            if b <= 0:
                raise ValueError(f"Token budget must be > 0, got {b}")


@dataclass(frozen=True, slots=True)
class OrchestrationSummary:
    """Summary returned after a dry-run or live execution sweep."""

    experiment_id: str
    dry_run: bool
    preflight: PreflightReport
    planned_items: tuple[PlannedRunItem, ...]
    skipped_completed: int
    attempted_records: tuple[LiveRunRecord, ...]


def build_paired_schedule(
    manifest: ValidatedDatasetManifest,
    *,
    arms: tuple[str, ...],
    budgets: tuple[int, ...],
    seed: int = 42,
) -> tuple[PlannedRunItem, ...]:
    """Build deterministic paired task-arm schedule permuted with fixed *seed* (Spec 28 §30.2).

    Every task is paired across all requested ``arms`` and ``budgets``; arm ordering within
    each ``(task, budget)`` block is deterministically shuffled with ``random.Random(seed)``.
    """
    rng = random.Random(seed)
    tasks_ordered = list(manifest.tasks)
    rng.shuffle(tasks_ordered)

    items: list[PlannedRunItem] = []
    idx = 0
    for task in tasks_ordered:
        for budget in budgets:
            arm_order = list(arms)
            rng.shuffle(arm_order)
            for arm in arm_order:
                items.append(
                    PlannedRunItem(
                        order_index=idx,
                        task_id=task.task_id,
                        repository_id=task.repository_id,
                        experiment_arm=arm,
                        token_budget=budget,
                    )
                )
                idx += 1
    return tuple(items)


def _make_run_id(experiment_id: str, task_id: str, arm: str, budget: int) -> str:
    raw = f"{experiment_id}:{task_id}:{arm}:{budget}"
    return f"run_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]}"


class _RateLimiter:
    """Thread-safe minimum-interval rate limiter honoring provider Retry-After backoffs."""

    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = min_interval_seconds
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait_turn(self) -> None:
        if self._min_interval <= 0.0:
            with self._lock:
                wait = self._next_allowed - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            return
        with self._lock:
            now = time.monotonic()
            target = max(now, self._next_allowed)
            self._next_allowed = target + self._min_interval
            wait = target - now
        if wait > 0:
            time.sleep(wait)

    def penalize(self, delay_seconds: float) -> None:
        if delay_seconds <= 0:
            return
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + delay_seconds)


class LiveEvalOrchestrator:
    """Coordinates preflight, dry-run, paired live execution, resume, and atomic persistence."""

    def __init__(
        self,
        *,
        project_root: Path | str,
        manifest: ValidatedDatasetManifest,
        snapshot_paths: Mapping[str, Path | str],
        provider: ModelProviderInterface,
        store: LiveEvalResultStore,
        config: ExecutionConfig,
        inference: FrozenInferenceConfig | None = None,
        docker_runner: DockerExecutorInterface | None = None,
        context_extractor: ArmContextExtractor | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._project_root = Path(project_root).resolve()
        self._manifest = manifest
        self._snapshot_paths = {k: Path(v) for k, v in snapshot_paths.items()}
        self._provider = provider
        self._store = store
        self._config = config
        self._inference = inference or FrozenInferenceConfig()
        self._docker = docker_runner or SubprocessDockerRunner()
        self._extractor = context_extractor or ArmContextExtractor()
        self._sleep = sleep_fn
        self._blocked_dev_hashes = collect_live_dev_snapshot_hashes(self._project_root)
        self._limiter = _RateLimiter(config.min_request_interval_seconds)

    def build_plan(self) -> tuple[PlannedRunItem, ...]:
        return build_paired_schedule(
            self._manifest,
            arms=self._config.arms,
            budgets=self._config.budgets,
            seed=self._config.seed,
        )

    def preflight(self) -> PreflightReport:
        """Inspect dataset, snapshots, provider auth, and Docker without running models/tests."""
        plan = self.build_plan()
        completed = self._store.completed_run_keys() if self._config.resume else set()
        remaining = sum(1 for item in plan if item.run_key not in completed)

        prov_check = self._provider.verify_auth()
        docker_check = self._docker.check_docker()

        verified_snaps = 0
        missing_snaps = 0
        missing_prereqs: list[str] = []

        if not prov_check.ready:
            missing_prereqs.append(f"model_provider: {prov_check.detail}")
        if not docker_check.available:
            missing_prereqs.append(f"docker_runtime: {docker_check.detail}")

        for task in self._manifest.tasks:
            snap_p = self._snapshot_paths.get(task.task_id)
            if snap_p is None or not snap_p.is_dir():
                missing_snaps += 1
                continue
            try:
                verify_task_snapshot(
                    task,
                    snap_p,
                    manifest_sha256=self._manifest.manifest_sha256,
                    blocked_dev_hashes=self._blocked_dev_hashes,
                )
                verified_snaps += 1
            except DatasetIntegrityError as exc:
                missing_snaps += 1
                missing_prereqs.append(f"snapshot[{task.task_id}]: {exc}")

        if missing_snaps > 0 and not any(m.startswith("snapshot[") for m in missing_prereqs):
            missing_prereqs.append(
                f"snapshots: {missing_snaps}/{len(self._manifest.tasks)} local checkouts missing"
            )

        ready = prov_check.ready and docker_check.available and missing_snaps == 0
        return PreflightReport(
            manifest_path=self._manifest.manifest_path,
            manifest_sha256=self._manifest.manifest_sha256,
            dataset_split=self._manifest.split_assignment.value,
            task_count=len(self._manifest.tasks),
            repository_count=len(self._manifest.repositories),
            experiment_arms=self._config.arms,
            budgets=self._config.budgets,
            total_planned_runs=len(plan),
            completed_runs_existing=len(completed),
            remaining_runs=remaining,
            provider_name=prov_check.provider_name,
            model_identifier=prov_check.model_identifier,
            provider_ready=prov_check.ready,
            provider_detail=prov_check.detail,
            docker_available=docker_check.available,
            docker_detail=docker_check.detail,
            snapshots_verified=verified_snaps,
            snapshots_missing=missing_snaps,
            missing_prerequisites=tuple(missing_prereqs),
            estimated_max_output_tokens=remaining * self._inference.max_tokens,
            ready_for_live_execution=ready,
        )

    def execute(self) -> OrchestrationSummary:
        """Execute dry-run validation or explicitly confirmed live experiment runs."""
        plan = self.build_plan()
        pf = self.preflight()

        if self._config.dry_run:
            return OrchestrationSummary(
                experiment_id=self._config.experiment_id,
                dry_run=True,
                preflight=pf,
                planned_items=plan,
                skipped_completed=pf.completed_runs_existing,
                attempted_records=(),
            )

        if (
            self._manifest.split_assignment == DatasetSplit.HELD_OUT_PRIMARY_TEST
            and not self._config.confirm_held_out
        ):
            raise HeldOutConfirmationError(
                "Held-out live execution requires explicit confirmation "
                "(confirm_held_out=True / --confirm-held-out)."
            )

        if not pf.provider_ready:
            raise PreflightFailureError(f"Model provider preflight failed: {pf.provider_detail}")
        if not pf.docker_available:
            raise PreflightFailureError(f"Docker preflight failed: {pf.docker_detail}")

        completed_keys = self._store.completed_run_keys() if self._config.resume else set()
        to_run = [item for item in plan if item.run_key not in completed_keys]
        skipped = len(plan) - len(to_run)

        records: list[LiveRunRecord] = []
        if self._config.max_concurrency == 1:
            for item in to_run:
                records.extend(self._execute_item_with_retries(item))
        else:
            with ThreadPoolExecutor(max_workers=self._config.max_concurrency) as pool:
                futs = [pool.submit(self._execute_item_with_retries, item) for item in to_run]
                for fut in as_completed(futs):
                    records.extend(fut.result())

        return OrchestrationSummary(
            experiment_id=self._config.experiment_id,
            dry_run=False,
            preflight=pf,
            planned_items=plan,
            skipped_completed=skipped,
            attempted_records=tuple(records),
        )

    def _execute_item_with_retries(self, item: PlannedRunItem) -> list[LiveRunRecord]:
        """Run one item; retries write a NEW attempt_id without overwriting prior attempts."""
        out: list[LiveRunRecord] = []
        base_attempt = self._store.attempt_count_for(
            item.task_id, item.experiment_arm, item.token_budget
        )
        for retry_idx in range(self._config.max_retries_per_item + 1):
            attempt_num = base_attempt + retry_idx + 1
            rec, retryable, backoff = self._execute_single_attempt(item, attempt_num)
            self._store.append_record(rec)
            out.append(rec)
            if rec.run_status == RunStatus.COMPLETED or not retryable:
                break
            if retry_idx < self._config.max_retries_per_item:
                delay = backoff if backoff is not None else self._config.retry_backoff_seconds
                self._limiter.penalize(delay)
                if delay > 0:
                    self._sleep(delay)
        return out

    def _execute_single_attempt(
        self,
        item: PlannedRunItem,
        attempt_num: int,
    ) -> tuple[LiveRunRecord, bool, float | None]:
        task: LiveEvalTask = self._manifest.get_task(item.task_id)
        run_id = _make_run_id(
            self._config.experiment_id, item.task_id, item.experiment_arm, item.token_budget
        )
        attempt_id = f"{run_id}_att{attempt_num:03d}"

        # 1. Verify repository snapshot integrity (R4-01)
        snap_path = self._snapshot_paths.get(task.task_id)
        try:
            if snap_path is None:
                raise DatasetIntegrityError(
                    f"No checkout path configured for task {task.task_id!r}"
                )
            verified = verify_task_snapshot(
                task,
                snap_path,
                manifest_sha256=self._manifest.manifest_sha256,
                blocked_dev_hashes=self._blocked_dev_hashes,
            )
        except DatasetIntegrityError as exc:
            repro = collect_reproducibility_metadata(
                project_root=self._project_root,
                manifest_sha256=self._manifest.manifest_sha256,
                repository_snapshot_sha256=None,
                repository_commit=task.base_commit,
            )
            return (
                LiveRunRecord(
                    experiment_id=self._config.experiment_id,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    task_id=task.task_id,
                    repository_id=task.repository_id,
                    experiment_arm=item.experiment_arm,
                    algorithm_version="unknown",
                    dataset_split=task.split_assignment.value,
                    run_status=RunStatus.INFRASTRUCTURE_ERROR,
                    failure_category=FailureCategory.SNAPSHOT_INTEGRITY_ERROR,
                    reproducibility=repro,
                    model=self._provider.to_model_metadata(self._inference),
                    retrieval=None,
                    agent=None,
                    usage=ProviderUsage(),
                    validation=None,
                    error_message=str(exc),
                ),
                False,
                None,
            )

        repro = collect_reproducibility_metadata(
            project_root=self._project_root,
            manifest_sha256=self._manifest.manifest_sha256,
            repository_snapshot_sha256=verified.tree_sha256,
            repository_commit=verified.base_commit,
        )

        # 2. Extract arm context read-only
        try:
            extracted = self._extractor.extract(
                arm_name=item.experiment_arm,
                task=task,
                checkout_path=verified.checkout_path,
                token_budget=item.token_budget,
                assembly_mode=self._config.assembly_mode,
            )
        except Exception as exc:  # noqa: BLE001
            return (
                LiveRunRecord(
                    experiment_id=self._config.experiment_id,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    task_id=task.task_id,
                    repository_id=task.repository_id,
                    experiment_arm=item.experiment_arm,
                    algorithm_version="unknown",
                    dataset_split=task.split_assignment.value,
                    run_status=RunStatus.INFRASTRUCTURE_ERROR,
                    failure_category=FailureCategory.INFRASTRUCTURE_ERROR,
                    reproducibility=repro,
                    model=self._provider.to_model_metadata(self._inference),
                    retrieval=None,
                    agent=None,
                    usage=ProviderUsage(),
                    validation=None,
                    error_message=f"Context extraction failed: {exc}",
                ),
                False,
                None,
            )

        # 3. Execute model under rate-limit pacing
        self._limiter.wait_turn()
        agent_runner = AgentRunner(self._provider, self._inference)
        try:
            agent_out = agent_runner.execute_task(task=task, extracted=extracted)
        except ProviderError as exc:
            status = (
                RunStatus.TIMED_OUT
                if exc.category == FailureCategory.PROVIDER_TIMEOUT
                else RunStatus.INFRASTRUCTURE_ERROR
            )
            artifacts = self._store.write_attempt_artifacts(
                attempt_id=attempt_id,
                delivered_context=extracted.rendered_context,
            )
            backoff = exc.retry_after_seconds if isinstance(exc, RateLimitError) else None
            return (
                LiveRunRecord(
                    experiment_id=self._config.experiment_id,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    task_id=task.task_id,
                    repository_id=task.repository_id,
                    experiment_arm=item.experiment_arm,
                    algorithm_version=extracted.algorithm_version,
                    dataset_split=task.split_assignment.value,
                    run_status=status,
                    failure_category=exc.category,
                    reproducibility=repro,
                    model=self._provider.to_model_metadata(self._inference),
                    retrieval=extracted.retrieval,
                    agent=None,
                    usage=ProviderUsage(),
                    validation=None,
                    artifacts=artifacts,
                    error_message=str(exc),
                ),
                exc.retryable,
                backoff,
            )

        # 4. Run isolated Docker SWE-bench test validation
        docker_res = self._docker.validate_patch(
            task=task,
            patch_text=agent_out.extracted_patch,
            timeout_seconds=self._config.docker_timeout_seconds,
        )
        val: ValidationTelemetry = docker_res.validation

        # Classify run status cleanly (NEVER classify infra failure as coding-agent failure!)
        if val.docker_execution_status == DockerExecutionStatus.PASSED:
            run_status = RunStatus.COMPLETED
            fail_cat = FailureCategory.NONE
        elif val.docker_execution_status in (
            DockerExecutionStatus.TEST_FAILED,
            DockerExecutionStatus.PATCH_APPLY_FAILED,
        ):
            run_status = RunStatus.COMPLETED
            fail_cat = val.failure_classification
        elif val.docker_execution_status == DockerExecutionStatus.TIMED_OUT:
            run_status = RunStatus.TIMED_OUT
            fail_cat = FailureCategory.TEST_TIMEOUT
        else:
            run_status = RunStatus.INFRASTRUCTURE_ERROR
            fail_cat = val.failure_classification

        artifacts = self._store.write_attempt_artifacts(
            attempt_id=attempt_id,
            delivered_context=agent_out.delivered_prompt,
            raw_model_output=agent_out.raw_model_output,
            patch_text=agent_out.extracted_patch,
            docker_stdout=docker_res.stdout,
            docker_stderr=docker_res.stderr,
        )
        model_meta = self._provider.to_model_metadata(
            self._inference,
            model_version=agent_out.model_version,
            request_ids=agent_out.request_ids,
        )
        return (
            LiveRunRecord(
                experiment_id=self._config.experiment_id,
                run_id=run_id,
                attempt_id=attempt_id,
                task_id=task.task_id,
                repository_id=task.repository_id,
                experiment_arm=item.experiment_arm,
                algorithm_version=extracted.algorithm_version,
                dataset_split=task.split_assignment.value,
                run_status=run_status,
                failure_category=fail_cat,
                reproducibility=repro,
                model=model_meta,
                retrieval=extracted.retrieval,
                agent=agent_out.agent,
                usage=agent_out.usage,
                validation=val,
                artifacts=artifacts,
                error_message=val.error_detail,
            ),
            False,
            None,
        )
