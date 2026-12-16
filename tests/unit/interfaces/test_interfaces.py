"""Unit tests verifying runtime protocol conformance for GraphLox interfaces."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from graphlox.interfaces import (
    GraphInterface,
    OptimizerInterface,
    ParserInterface,
    PersistenceInterface,
    TokenizerInterface,
)
from graphlox.models import (
    Candidate,
    CodeGraph,
    ContextSelection,
    Relationship,
    SourceFile,
    Symbol,
    SymbolSpan,
)


class _DummyParser:
    @property
    def language(self) -> str:
        return "python"

    def parse(self, source_bytes: bytes) -> Any:
        return source_bytes

    def extract_symbols(self, parsed: Any, source_file: SourceFile) -> list[Symbol]:
        return []

    def extract_relationships(
        self, parsed: Any, source_file: SourceFile, symbols: list[Symbol]
    ) -> list[Relationship]:
        return []

    def extract_spans(
        self,
        parsed: Any,
        source_bytes: bytes,
        source_file: SourceFile,
        symbols: list[Symbol],
    ) -> list[SymbolSpan]:
        return []


class _DummyPersistence:
    def save_graph(self, graph: CodeGraph) -> None:
        return None

    def load_graph(self, repo_id: str) -> CodeGraph | None:
        return None

    def detect_stale_files(self, repo_id: str, current_files: Sequence[SourceFile]) -> list[str]:
        return []

    def update_changed_files(self, repo_id: str, changed_paths: Sequence[Path]) -> None:
        return None


class _DummyTokenizer:
    @property
    def tokenizer_id(self) -> str:
        return "dummy:v1"

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def count_rendered_context(self, rendered_text: str) -> int:
        return len(rendered_text.split())


class _DummyOptimizer:
    def select(self, candidates: Sequence[Candidate], token_budget: int) -> ContextSelection:
        return ContextSelection(token_budget=token_budget, estimated_token_cost=0)


def test_interface_conformance() -> None:
    assert isinstance(CodeGraph(repo_id="repo_1"), GraphInterface)
    assert isinstance(_DummyParser(), ParserInterface)
    assert isinstance(_DummyPersistence(), PersistenceInterface)
    assert isinstance(_DummyTokenizer(), TokenizerInterface)
    assert isinstance(_DummyOptimizer(), OptimizerInterface)
