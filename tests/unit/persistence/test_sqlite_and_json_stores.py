"""Unit tests for SQLite and deterministic JSON persistence stores (Phase 1.4)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository, scan_python_repository
from graphlox.interfaces import PersistenceInterface
from graphlox.models import CodeGraph
from graphlox.persistence import (
    JSONGraphStore,
    SQLiteGraphStore,
    export_graph_json,
    import_graph_json,
)


def _sample_graph(tmp_path: Path, name: str = "r1") -> tuple[Path, CodeGraph]:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "mod.py").write_text(
        "# Unicode: café — 日本語\ndef greet(name: str) -> str:\n    return name.upper()\n",
        encoding="utf-8",
    )
    ext = extract_python_repository(repo, revision="rev1", include_tier3_content=True)
    return repo, build_code_graph(ext)


def test_sqlite_save_load_multi_repo_reopen_and_stale_detection(tmp_path: Path) -> None:
    db_path = tmp_path / "graphs.sqlite3"
    store = SQLiteGraphStore(db_path)
    assert isinstance(store, PersistenceInterface)

    repo1, g1 = _sample_graph(tmp_path, "repo1")
    _, g2 = _sample_graph(tmp_path, "repo2")
    empty_g = CodeGraph(repo_id="repo_empty")

    store.save_graph(g1)
    store.save_graph(g2)
    store.save_graph(empty_g)
    assert store.list_repositories() == sorted([g1.repo_id, g2.repo_id, "repo_empty"])

    # Reopen database from disk and verify exact round-trip.
    reopened = SQLiteGraphStore(db_path)
    loaded1 = reopened.load_graph(g1.repo_id)
    assert loaded1 is not None
    assert loaded1.to_dict() == g1.to_dict()
    assert loaded1.validate() == []

    loaded_empty = reopened.load_graph("repo_empty")
    assert loaded_empty is not None and loaded_empty.stats().symbol_count == 0
    assert reopened.load_graph("nonexistent") is None

    # Stale file detection after modifying mod.py.
    (repo1 / "mod.py").write_text(
        "def greet(name: str) -> str:\n    return name\n", encoding="utf-8"
    )
    scan_after = scan_python_repository(repo1)
    assert reopened.detect_stale_files(g1.repo_id, scan_after.files) == ["mod.py"]


def test_sqlite_foreign_keys_and_schema_version_rejection(tmp_path: Path) -> None:
    db_path = tmp_path / "fk.sqlite3"
    SQLiteGraphStore(db_path)

    # Foreign key constraint rejects orphaned source_file insert.
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO source_files VALUES "
                "('f1', 'missing_repo', 'a.py', 'python', '0', 0, NULL, '1.0')"
            )
        # Future schema version rejected cleanly.
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (999, '2026-01-01')"
        )

    with pytest.raises(ValueError, match="Unsupported SQLite schema version"):
        SQLiteGraphStore(db_path)


def test_json_deterministic_export_import_and_schema_rejection(tmp_path: Path) -> None:
    _, g = _sample_graph(tmp_path, "json_repo")
    jstore = JSONGraphStore(tmp_path / "json_store")
    assert isinstance(jstore, PersistenceInterface)

    jstore.save_graph(g)
    loaded = jstore.load_graph(g.repo_id)
    assert loaded is not None
    assert loaded.to_dict() == g.to_dict()

    # Deterministic byte-identical export across repeated runs.
    p1 = export_graph_json(g, tmp_path / "out1.json")
    p2 = export_graph_json(g, tmp_path / "out2.json")
    assert p1.read_text(encoding="utf-8") == p2.read_text(encoding="utf-8")
    assert "café" in p1.read_text(encoding="utf-8")
    assert import_graph_json(p1).to_dict() == g.to_dict()

    # Unsupported schema version raises ValueError.
    bad_json = tmp_path / "bad_schema.json"
    bad_data = json.loads(p1.read_text(encoding="utf-8"))
    bad_data["schema_version"] = "99.0"
    bad_json.write_text(json.dumps(bad_data), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported graph JSON schema_version"):
        import_graph_json(bad_json)
