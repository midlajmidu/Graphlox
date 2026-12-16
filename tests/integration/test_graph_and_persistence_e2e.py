"""End-to-end integration test: scan -> extract -> build -> validate -> SQLite -> JSON."""

from __future__ import annotations

from pathlib import Path

from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.persistence import SQLiteGraphStore, export_graph_json, import_graph_json

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1] / "fixtures" / "python_repositories" / "sample_repo"
)


def test_fixture_repo_end_to_end_graph_and_persistence(tmp_path: Path) -> None:
    ext = extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True)
    graph = build_code_graph(ext)
    assert graph.validate() == []

    stats = graph.stats()
    assert stats.source_file_count == 6
    assert stats.symbol_count >= 15
    assert stats.relationship_counts_by_type.get("contains", 0) > 0
    assert stats.relationship_counts_by_type.get("imports", 0) > 0
    assert stats.relationship_counts_by_type.get("inherits", 0) > 0
    assert stats.relationship_counts_by_type.get("calls", 0) > 0
    assert stats.relationship_counts_by_type.get("tests", 0) > 0

    # Persist to SQLite and reload.
    store = SQLiteGraphStore(tmp_path / "fixture.sqlite3")
    store.save_graph(graph)
    from_sqlite = store.load_graph(graph.repo_id)
    assert from_sqlite is not None
    assert from_sqlite.to_dict() == graph.to_dict()

    # Export to JSON and re-import.
    json_path = export_graph_json(from_sqlite, tmp_path / "fixture.graph.json")
    from_json = import_graph_json(json_path)
    assert from_json.to_dict() == graph.to_dict()
