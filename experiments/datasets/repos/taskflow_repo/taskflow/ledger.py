"""In-memory execution ledger recording run outcomes and timings."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RunRecord:
    """Immutable audit record of a single task execution attempt."""

    task_id: str
    attempt: int
    succeeded: bool
    output: str = ""
    error: str | None = None


class ExecutionLedger:
    """Stores task run records and computes summary pass rates."""

    def __init__(self) -> None:
        self._records: list[RunRecord] = []

    def record(self, entry: RunRecord) -> None:
        self._records.append(entry)

    def history_for(self, task_id: str) -> list[RunRecord]:
        return [r for r in self._records if r.task_id == task_id]

    def success_rate(self) -> float:
        if not self._records:
            return 1.0
        return sum(1 for r in self._records if r.succeeded) / len(self._records)
