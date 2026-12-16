"""Technology-independent tokenizer interface contract."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TokenizerInterface(Protocol):
    """Contract for deterministic local token counting."""

    @property
    def tokenizer_id(self) -> str:
        """Unique identifier for tokenizer library, version, and encoding."""
        ...

    def count_tokens(self, text: str) -> int:
        """Return deterministic token count for a single text unit."""
        ...

    def count_rendered_context(self, rendered_text: str) -> int:
        """Return authoritative token count for a complete rendered prompt block."""
        ...
