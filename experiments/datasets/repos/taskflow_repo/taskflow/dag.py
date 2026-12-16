"""Workflow DAG definition and topological cycle verification."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from taskflow.errors import CycleDetectedError


@dataclass(frozen=True)
class TaskSpec:
    """Declarative specification of a workflow node."""

    task_id: str
    dependencies: tuple[str, ...] = ()
    priority: int = 0
    tags: tuple[str, ...] = ()


@dataclass
class WorkflowDAG:
    """Directed acyclic graph of workflow tasks."""

    name: str
    tasks: dict[str, TaskSpec] = field(default_factory=dict)

    def add_task(self, spec: TaskSpec) -> None:
        self.tasks[spec.task_id] = spec

    def topological_order(self) -> list[str]:
        """Return deterministic topological execution order or raise CycleDetectedError."""
        indegree: dict[str, int] = {tid: 0 for tid in self.tasks}
        dependents: dict[str, list[str]] = {tid: [] for tid in self.tasks}
        for tid, spec in self.tasks.items():
            for dep in spec.dependencies:
                if dep in self.tasks:
                    indegree[tid] += 1
                    dependents[dep].append(tid)

        ready = deque(sorted(tid for tid, deg in indegree.items() if deg == 0))
        order: list[str] = []
        while ready:
            cur = ready.popleft()
            order.append(cur)
            for nxt in sorted(dependents[cur]):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    ready.append(nxt)

        if len(order) != len(self.tasks):
            raise CycleDetectedError(f"Cycle detected in workflow {self.name!r}")
        return order
