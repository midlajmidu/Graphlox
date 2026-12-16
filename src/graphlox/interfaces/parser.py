"""Technology-independent parser interface contract."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from graphlox.models.relationship import Relationship
from graphlox.models.source_file import SourceFile
from graphlox.models.source_span import SymbolSpan
from graphlox.models.symbol import Symbol


@runtime_checkable
class ParserInterface(Protocol):
    """Contract for language-specific source parsers."""

    @property
    def language(self) -> str:
        """Canonical lowercase language identifier handled by this parser."""
        ...

    def parse(self, source_bytes: bytes) -> Any:
        """Parse raw UTF-8 source bytes into an opaque syntax tree object."""
        ...

    def extract_symbols(self, parsed: Any, source_file: SourceFile) -> list[Symbol]:
        """Extract canonical symbols from a parsed syntax tree."""
        ...

    def extract_relationships(
        self,
        parsed: Any,
        source_file: SourceFile,
        symbols: list[Symbol],
    ) -> list[Relationship]:
        """Extract intra-file and unresolved cross-file relationships."""
        ...

    def extract_spans(
        self,
        parsed: Any,
        source_bytes: bytes,
        source_file: SourceFile,
        symbols: list[Symbol],
    ) -> list[SymbolSpan]:
        """Extract exact line and byte-offset source spans for *symbols*."""
        ...
