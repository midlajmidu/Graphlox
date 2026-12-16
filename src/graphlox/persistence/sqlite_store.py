"""SQLite persistence store for canonical GraphLox CodeGraphs (Phase 1.4).

Uses Python standard-library ``sqlite3`` with normalized tables, enforced
foreign keys, schema versioning, and atomic transactions.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    SourceFile,
    Symbol,
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)

SQLITE_SCHEMA_VERSION = 1

_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repositories (
    repo_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS graph_metadata (
    repo_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    PRIMARY KEY (repo_id, key),
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS source_files (
    file_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    language TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    last_indexed_revision TEXT,
    schema_version TEXT NOT NULL,
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS symbols (
    symbol_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    name TEXT NOT NULL,
    qualified_name TEXT,
    symbol_type TEXT NOT NULL,
    parent_scope_id TEXT,
    span_id TEXT,
    language TEXT NOT NULL,
    signature TEXT,
    resolution_status TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES source_files(file_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS relationships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id TEXT NOT NULL,
    source_symbol_id TEXT NOT NULL,
    target_symbol_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    provenance TEXT NOT NULL,
    confidence REAL NOT NULL,
    confidence_level TEXT NOT NULL,
    evidence TEXT,
    source_location TEXT,
    resolution_status TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE,
    FOREIGN KEY (source_symbol_id) REFERENCES symbols(symbol_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS symbol_spans (
    span_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    symbol_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    start_byte INTEGER NOT NULL,
    end_byte INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    language TEXT NOT NULL,
    parent_span_id TEXT,
    schema_version TEXT NOT NULL,
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE,
    FOREIGN KEY (symbol_id) REFERENCES symbols(symbol_id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES source_files(file_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tier_data (
    repo_id TEXT NOT NULL,
    symbol_id TEXT NOT NULL,
    tier INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (repo_id, symbol_id, tier),
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE,
    FOREIGN KEY (symbol_id) REFERENCES symbols(symbol_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_source_files_repo ON source_files(repo_id);
CREATE INDEX IF NOT EXISTS idx_symbols_repo_file ON symbols(repo_id, file_id);
CREATE INDEX IF NOT EXISTS idx_relationships_repo_src ON relationships(repo_id, source_symbol_id);
CREATE INDEX IF NOT EXISTS idx_relationships_repo_tgt ON relationships(repo_id, target_symbol_id);
"""


class SQLiteGraphStore:
    """SQLite persistence implementation conforming to :class:`PersistenceInterface`."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(self._db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            return conn
        except sqlite3.Error as exc:
            raise OSError(f"Failed to open SQLite graph database {self._db_path}: {exc}") from exc

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_DDL)
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            current = int(row["v"]) if row is not None and row["v"] is not None else 0
            if current > SQLITE_SCHEMA_VERSION:
                raise ValueError(
                    f"Unsupported SQLite schema version {current} > {SQLITE_SCHEMA_VERSION}"
                )
            if current < SQLITE_SCHEMA_VERSION:
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SQLITE_SCHEMA_VERSION, datetime.now(UTC).isoformat()),
                )

    def list_repositories(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT repo_id FROM repositories ORDER BY repo_id").fetchall()
            return [str(r["repo_id"]) for r in rows]

    def save_graph(self, graph: CodeGraph) -> None:
        """Atomically persist *graph* (replacing any prior snapshot for ``graph.repo_id``)."""
        with self._connect() as conn:
            # Foreign keys ON + ON DELETE CASCADE cleans all prior child rows atomically.
            conn.execute("DELETE FROM repositories WHERE repo_id = ?", (graph.repo_id,))
            conn.execute(
                """
                INSERT INTO repositories (repo_id, schema_version, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (graph.repo_id, graph.schema_version, graph.created_at, graph.updated_at),
            )
            conn.executemany(
                "INSERT INTO graph_metadata (repo_id, key, value_json) VALUES (?, ?, ?)",
                [
                    (graph.repo_id, k, json.dumps(v, sort_keys=True))
                    for k, v in sorted(graph.metadata.items())
                ],
            )
            conn.executemany(
                """
                INSERT INTO source_files (
                    file_id, repo_id, relative_path, language, content_hash,
                    size_bytes, last_indexed_revision, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sf.file_id,
                        sf.repo_id,
                        sf.relative_path,
                        sf.language,
                        sf.content_hash,
                        sf.size_bytes,
                        sf.last_indexed_revision,
                        sf.schema_version,
                    )
                    for sf in graph.source_files()
                ],
            )
            conn.executemany(
                """
                INSERT INTO symbols (
                    symbol_id, repo_id, file_id, name, qualified_name, symbol_type,
                    parent_scope_id, span_id, language, signature, resolution_status, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        s.symbol_id,
                        graph.repo_id,
                        s.file_id,
                        s.name,
                        s.qualified_name,
                        s.symbol_type.value,
                        s.parent_scope_id,
                        s.span_id,
                        s.language,
                        s.signature,
                        s.resolution_status.value,
                        s.schema_version,
                    )
                    for s in graph.symbols()
                ],
            )
            conn.executemany(
                """
                INSERT INTO relationships (
                    repo_id, source_symbol_id, target_symbol_id, relation_type, provenance,
                    confidence, confidence_level, evidence, source_location,
                    resolution_status, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        graph.repo_id,
                        r.source_symbol_id,
                        r.target_symbol_id,
                        r.relation_type.value,
                        r.provenance,
                        r.confidence,
                        r.confidence_level.value,
                        r.evidence,
                        r.source_location,
                        r.resolution_status.value,
                        r.schema_version,
                    )
                    for r in graph.relationships()
                ],
            )
            conn.executemany(
                """
                INSERT INTO symbol_spans (
                    span_id, repo_id, symbol_id, file_id, start_line, end_line,
                    start_byte, end_byte, source_hash, language, parent_span_id, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sp.span_id,
                        graph.repo_id,
                        sp.symbol_id,
                        sp.file_id,
                        sp.start_line,
                        sp.end_line,
                        sp.start_byte,
                        sp.end_byte,
                        sp.source_hash,
                        sp.language,
                        sp.parent_span_id,
                        sp.schema_version,
                    )
                    for sp in graph.spans()
                ],
            )
            tier_rows: list[tuple[str, str, int, str]] = []
            for t1 in graph.tier1_summaries():
                tier_rows.append(
                    (graph.repo_id, t1.symbol_id, 1, json.dumps(t1.to_dict(), sort_keys=True))
                )
            for t2 in graph.tier2_signatures():
                tier_rows.append(
                    (graph.repo_id, t2.symbol_id, 2, json.dumps(t2.to_dict(), sort_keys=True))
                )
            for t3 in graph.tier3_code():
                tier_rows.append(
                    (graph.repo_id, t3.symbol_id, 3, json.dumps(t3.to_dict(), sort_keys=True))
                )
            conn.executemany(
                """
                INSERT INTO tier_data (repo_id, symbol_id, tier, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                tier_rows,
            )

    def load_graph(self, repo_id: str) -> CodeGraph | None:
        """Load the persisted :class:`CodeGraph` for *repo_id*, or None if absent."""
        with self._connect() as conn:
            repo_row = conn.execute(
                """
                SELECT repo_id, schema_version, created_at, updated_at
                FROM repositories WHERE repo_id = ?
                """,
                (repo_id,),
            ).fetchone()
            if repo_row is None:
                return None

            meta_rows = conn.execute(
                "SELECT key, value_json FROM graph_metadata WHERE repo_id = ? ORDER BY key",
                (repo_id,),
            ).fetchall()
            metadata = {str(r["key"]): json.loads(str(r["value_json"])) for r in meta_rows}

            graph = CodeGraph(
                repo_id=str(repo_row["repo_id"]),
                schema_version=str(repo_row["schema_version"]),
                metadata=metadata,
                created_at=str(repo_row["created_at"]),
                updated_at=str(repo_row["updated_at"]),
            )

            sf_rows = conn.execute(
                """
                SELECT file_id, repo_id, relative_path, language, content_hash,
                       size_bytes, last_indexed_revision, schema_version
                FROM source_files WHERE repo_id = ? ORDER BY relative_path
                """,
                (repo_id,),
            ).fetchall()
            for r in sf_rows:
                graph.add_source_file(
                    SourceFile(
                        file_id=str(r["file_id"]),
                        repo_id=str(r["repo_id"]),
                        relative_path=str(r["relative_path"]),
                        language=str(r["language"]),
                        content_hash=str(r["content_hash"]),
                        size_bytes=int(r["size_bytes"]),
                        last_indexed_revision=r["last_indexed_revision"],
                        schema_version=str(r["schema_version"]),
                    )
                )

            sym_rows = conn.execute(
                """
                SELECT symbol_id, file_id, name, qualified_name, symbol_type,
                       parent_scope_id, span_id, language, signature,
                       resolution_status, schema_version
                FROM symbols WHERE repo_id = ? ORDER BY symbol_id
                """,
                (repo_id,),
            ).fetchall()
            for r in sym_rows:
                graph.add_symbol(
                    Symbol(
                        symbol_id=str(r["symbol_id"]),
                        file_id=str(r["file_id"]),
                        name=str(r["name"]),
                        qualified_name=r["qualified_name"],
                        symbol_type=SymbolType(str(r["symbol_type"])),
                        parent_scope_id=r["parent_scope_id"],
                        span_id=r["span_id"],
                        language=str(r["language"]),
                        signature=r["signature"],
                        resolution_status=ResolutionStatus(str(r["resolution_status"])),
                        schema_version=str(r["schema_version"]),
                    )
                )

            rel_rows = conn.execute(
                """
                SELECT source_symbol_id, target_symbol_id, relation_type, provenance,
                       confidence, confidence_level, evidence, source_location,
                       resolution_status, schema_version
                FROM relationships WHERE repo_id = ? ORDER BY id
                """,
                (repo_id,),
            ).fetchall()
            for r in rel_rows:
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=str(r["source_symbol_id"]),
                        target_symbol_id=str(r["target_symbol_id"]),
                        relation_type=RelationshipType(str(r["relation_type"])),
                        provenance=str(r["provenance"]),
                        confidence=float(r["confidence"]),
                        confidence_level=ConfidenceLevel(str(r["confidence_level"])),
                        evidence=r["evidence"],
                        source_location=r["source_location"],
                        resolution_status=ResolutionStatus(str(r["resolution_status"])),
                        schema_version=str(r["schema_version"]),
                    ),
                    require_endpoints=False,
                )

            sp_rows = conn.execute(
                """
                SELECT span_id, symbol_id, file_id, start_line, end_line,
                       start_byte, end_byte, source_hash, language, parent_span_id, schema_version
                FROM symbol_spans WHERE repo_id = ? ORDER BY symbol_id
                """,
                (repo_id,),
            ).fetchall()
            for r in sp_rows:
                graph.add_span(
                    SymbolSpan(
                        span_id=str(r["span_id"]),
                        symbol_id=str(r["symbol_id"]),
                        file_id=str(r["file_id"]),
                        start_line=int(r["start_line"]),
                        end_line=int(r["end_line"]),
                        start_byte=int(r["start_byte"]),
                        end_byte=int(r["end_byte"]),
                        source_hash=str(r["source_hash"]),
                        language=str(r["language"]),
                        parent_span_id=r["parent_span_id"],
                        schema_version=str(r["schema_version"]),
                    )
                )

            tier_rows = conn.execute(
                """
                SELECT tier, payload_json FROM tier_data
                WHERE repo_id = ? ORDER BY symbol_id, tier
                """,
                (repo_id,),
            ).fetchall()
            for r in tier_rows:
                tier_num = int(r["tier"])
                payload = json.loads(str(r["payload_json"]))
                if tier_num == 1:
                    graph.add_tier1(Tier1Summary.from_dict(payload))
                elif tier_num == 2:
                    graph.add_tier2(Tier2Signature.from_dict(payload))
                elif tier_num == 3:
                    graph.add_tier3(Tier3FullCode.from_dict(payload))

            graph._updated_at = str(repo_row["updated_at"])
            return graph

    def detect_stale_files(
        self,
        repo_id: str,
        current_files: Sequence[SourceFile],
    ) -> list[str]:
        """Return sorted relative paths of files added, modified, or deleted since save."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT relative_path, content_hash FROM source_files WHERE repo_id = ?",
                (repo_id,),
            ).fetchall()
        stored = {str(r["relative_path"]): str(r["content_hash"]) for r in rows}
        current = {sf.relative_path: sf.content_hash for sf in current_files}
        stale: set[str] = set()
        for path, digest in current.items():
            if stored.get(path) != digest:
                stale.add(path)
        for path in stored:
            if path not in current:
                stale.add(path)
        return sorted(stale)

    def update_changed_files(
        self,
        repo_id: str,
        changed_paths: Sequence[Path],
    ) -> None:
        """Incremental graph update is deferred beyond Phase 1.4."""
        raise NotImplementedError(
            "Incremental SQLite updates are deferred beyond Phase 1.4; use save_graph()."
        )
