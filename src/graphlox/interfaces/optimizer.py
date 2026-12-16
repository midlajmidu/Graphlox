"""Technology-independent context optimizer interface contract."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from graphlox.models.candidate import Candidate
from graphlox.models.context import ContextSelection


@runtime_checkable
class OptimizerInterface(Protocol):
    """Contract for budgeted context selection algorithms (e.g., ADCO v1.1)."""

    def select(
        self,
        candidates: Sequence[Candidate],
        token_budget: int,
    ) -> ContextSelection:
        """Select a subset of *candidates* and tiers obeying *token_budget*."""
        ...
