"""Retry backoff policy hierarchy."""

from __future__ import annotations


class RetryPolicy:
    """Base retry policy computing delay in seconds."""

    def __init__(self, max_attempts: int = 3) -> None:
        self.max_attempts = max_attempts

    def compute_delay(self, attempt: int) -> float:
        del attempt
        return 0.0


class ExponentialBackoffPolicy(RetryPolicy):
    """Exponential backoff with configurable base delay and ceiling."""

    def __init__(self, max_attempts: int = 3, base_delay: float = 0.5, max_delay: float = 30.0) -> None:
        super().__init__(max_attempts=max_attempts)
        self.base_delay = base_delay
        self.max_delay = max_delay

    def compute_delay(self, attempt: int) -> float:
        raw = self.base_delay * (2.0 ** max(0, attempt - 1))
        return min(self.max_delay, raw)
