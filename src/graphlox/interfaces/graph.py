"""Technology-independent knowledge graph interface contract."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from graphlox.models.enums import RelationshipType
from graphlox.models.graph import GraphStats
from graphlox.models.relationship import Relationship
from graphlox.models.symbol import Symbol


@runtime_checkable
class GraphInterface(Protocol):
    """Contract for GraphLox knowledge-graph containers."""

    @property
    def repo_id(self) -> str: ...

    def add_symbol(self, symbol: Symbol, *, allow_overwrite: bool = False) -> None: ...

    def get_symbol(self, symbol_id: str) -> Symbol | None: ...

    def has_symbol(self, symbol_id: str) -> bool: ...

    def add_relationship(
        self,
        relationship: Relationship,
        *,
        require_endpoints: bool = True,
    ) -> None: ...

    def outgoing_relationships(
        self,
        symbol_id: str,
        relation_type: RelationshipType | None = None,
    ) -> list[Relationship]: ...

    def incoming_relationships(
        self,
        symbol_id: str,
        relation_type: RelationshipType | None = None,
    ) -> list[Relationship]: ...

    def stats(self) -> GraphStats: ...

    def validate(self) -> list[str]: ...
