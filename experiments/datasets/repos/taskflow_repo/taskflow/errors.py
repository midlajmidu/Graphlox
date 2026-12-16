"""Domain exceptions for TaskFlow scheduling and execution."""

from __future__ import annotations


class TaskFlowError(Exception):
    """Base error for TaskFlow operations."""


class CycleDetectedError(TaskFlowError):
    """Raised when a workflow DAG contains a dependency cycle."""


class RetryExhaustedError(TaskFlowError):
    """Raised when a task exceeds its maximum retry attempts."""
