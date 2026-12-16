"""Tests verifying Phase 1.10 incremental updates match clean full rebuilds exactly."""

from __future__ import annotations

from pathlib import Path

from graphlox.graph import build_code_graph
from graphlox.ingestion import (
    FileExtractionCache,
    extract_python_repository,
    incremental_update_graph,
)
from graphlox.persistence import SQLiteGraphStore


def _graph_canonical_signature(graph_a_files, graph_a_syms, graph_a_rels):
    return (
        [(sf.relative_path, sf.content_hash) for sf in graph_a_files],
        [(s.symbol_id, s.qualified_name, s.symbol_type.value) for s in graph_a_syms],
        [
            (
                r.source_symbol_id,
                r.target_symbol_id,
                r.relation_type.value,
                r.resolution_status.value,
            )
            for r in graph_a_rels
        ],
    )


def test_incremental_update_matches_clean_full_rebuild_across_add_modify_rename_delete(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "mini_repo"
    pkg = repo / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "alpha.py").write_text(
        "from pkg.beta import helper\n\ndef compute(x: int) -> int:\n    return helper(x) + 1\n",
        encoding="utf-8",
    )
    (pkg / "beta.py").write_text(
        "def helper(v: int) -> int:\n    return v * 2\n",
        encoding="utf-8",
    )
    (pkg / "obsolete.py").write_text(
        "def dead_fn() -> int:\n    return 0\n",
        encoding="utf-8",
    )
    (pkg / "rename_me.py").write_text(
        "def stable_util(name: str) -> str:\n    return name.strip()\n",
        encoding="utf-8",
    )

    cache = FileExtractionCache()
    db_path = tmp_path / "graphlox.db"
    store = SQLiteGraphStore(db_path)

    # Initial index (full build populates cache & SQLite).
    init_res = incremental_update_graph(repo, None, cache=cache, store=store)
    assert init_res.full_rebuild_performed is True
    assert init_res.persisted is True
    assert init_res.files_reparsed == 5

    # No-op incremental pass reparses 0 files!
    noop = incremental_update_graph(repo, init_res.graph, cache=cache, store=store)
    assert noop.changes.has_changes is False
    assert noop.files_reparsed == 0
    assert noop.files_reused_from_cache == 5

    # Apply combined mutations:
    # 1. Modify alpha.py
    (pkg / "alpha.py").write_text(
        "from pkg.beta import helper\nfrom pkg.gamma import extra\n\n"
        "def compute(x: int) -> int:\n    return helper(x) + extra(x)\n",
        encoding="utf-8",
    )
    # 2. Add gamma.py
    (pkg / "gamma.py").write_text(
        "def extra(n: int) -> int:\n    return n + 10\n",
        encoding="utf-8",
    )
    # 3. Delete obsolete.py
    (pkg / "obsolete.py").unlink()
    # 4. Rename rename_me.py -> renamed_util.py (same content hash)
    (pkg / "rename_me.py").rename(pkg / "renamed_util.py")

    inc_res = incremental_update_graph(repo, init_res.graph, cache=cache, store=store)
    assert inc_res.full_rebuild_performed is False
    assert inc_res.persisted is True
    assert {sf.relative_path for sf in inc_res.changes.added} == {"pkg/gamma.py"}
    assert {sf.relative_path for sf in inc_res.changes.modified} == {"pkg/alpha.py"}
    assert {sf.relative_path for sf in inc_res.changes.deleted} == {"pkg/obsolete.py"}
    assert [(r.old_relative_path, r.new_relative_path) for r in inc_res.changes.renamed] == [
        ("pkg/rename_me.py", "pkg/renamed_util.py")
    ]
    # Unchanged files (__init__.py and beta.py) reused from cache; only 3 affected files reparsed!
    assert inc_res.files_reused_from_cache == 2
    assert inc_res.files_reparsed == 3

    # Exact equivalence against clean full rebuild!
    clean_graph = build_code_graph(extract_python_repository(repo, include_tier3_content=True))
    assert _graph_canonical_signature(
        inc_res.graph.source_files(), inc_res.graph.symbols(), inc_res.graph.relationships()
    ) == _graph_canonical_signature(
        clean_graph.source_files(), clean_graph.symbols(), clean_graph.relationships()
    )

    # Reload from SQLite after process restart simulation matches clean graph too!
    reloaded = SQLiteGraphStore(db_path).load_graph(clean_graph.repo_id)
    assert reloaded is not None
    assert _graph_canonical_signature(
        reloaded.source_files(), reloaded.symbols(), reloaded.relationships()
    ) == _graph_canonical_signature(
        clean_graph.source_files(), clean_graph.symbols(), clean_graph.relationships()
    )
