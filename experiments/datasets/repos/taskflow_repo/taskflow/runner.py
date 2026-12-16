"""Workflow executor integrating DAG scheduling, retry policies, and ledger tracking."""

from __future__ import annotations

from collections.abc import Callable

from taskflow.dag import WorkflowDAG
from taskflow.errors import RetryExhaustedError
from taskflow.ledger import ExecutionLedger, RunRecord
from taskflow.retry import ExponentialBackoffPolicy, RetryPolicy


class WorkflowRunner:
    """Executes a WorkflowDAG in deterministic topological order with retry handling."""

    def __init__(
        self,
        policy: RetryPolicy | None = None,
        ledger: ExecutionLedger | None = None,
    ) -> None:
        self._policy = policy or ExponentialBackoffPolicy()
        self._ledger = ledger or ExecutionLedger()

    @property
    def ledger(self) -> ExecutionLedger:
        return self._ledger

    def run_task_with_retry(self, task_id: str, handler: Callable[[], str]) -> str:
        """Execute *handler* up to ``policy.max_attempts`` times, logging every attempt."""
        last_err: Exception | None = None
        for attempt in range(1, self._policy.max_attempts + 1):
            try:
                out = handler()
                self._ledger.record(RunRecord(task_id=task_id, attempt=attempt, succeeded=True, output=out))
                return out
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self._ledger.record(
                    RunRecord(task_id=task_id, attempt=attempt, succeeded=False, error=str(exc))
                )
                _ = self._policy.compute_delay(attempt)
        raise RetryExhaustedError(f"Task {task_id!r} failed after {self._policy.max_attempts} attempts: {last_err}")

    def execute_workflow(
        self,
        dag: WorkflowDAG,
        handlers: dict[str, Callable[[], str]],
    ) -> dict[str, str]:
        """Run every task in *dag* in topological order."""
        order = dag.topological_order()
        outputs: dict[str, str] = {}
        for tid in order:
            outputs[tid] = self.run_task_with_retry(tid, handlers[tid])
        return outputs
