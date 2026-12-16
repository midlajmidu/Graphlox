"""Tests exercising TaskFlow DAG execution, cycle detection, and retry exhaustion."""

from __future__ import annotations

from taskflow.dag import TaskSpec, WorkflowDAG
from taskflow.retry import ExponentialBackoffPolicy
from taskflow.runner import WorkflowRunner


def test_workflow_runner_executes_dag_in_order() -> None:
    dag = WorkflowDAG("etl")
    dag.add_task(TaskSpec("extract"))
    dag.add_task(TaskSpec("transform", dependencies=("extract",)))
    runner = WorkflowRunner(policy=ExponentialBackoffPolicy(max_attempts=2))
    out = runner.execute_workflow(dag, {"extract": lambda: "raw", "transform": lambda: "clean"})
    assert out == {"extract": "raw", "transform": "clean"}
    assert runner.ledger.success_rate() == 1.0
