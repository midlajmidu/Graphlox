# Knowledge Graph Construction & Persistence (`Phase 1.4`)

## 1. Architecture
Phase 1.4 introduces two decoupled modules:
- **`src/graphlox/graph/`** (`builder.py`, `queries.py`): Converts Phase 1.3 `RepositoryExtractionResult` into a canonical `CodeGraph`, resolves supported cross-file Python relationships conservatively, validates graph integrity, and provides deterministic query utilities.
- **`src/graphlox/persistence/`** (`sqlite_store.py`, `json_store.py`): Persists and reloads `CodeGraph` snapshots via stdlib SQLite (`SQLiteGraphStore`) and deterministic UTF-8 JSON (`JSONGraphStore`, `export_graph_json`, `import_graph_json`), both conforming to `PersistenceInterface`.

## 2. Node & Relationship Representation
- **Nodes:** Every extracted `Symbol` has exactly one canonical node keyed by its line-independent `symbol_id`, accompanied by `SymbolSpan` and Tier 1/2/3 representations.
- **Relationships (`RelationshipType`):** `CONTAINS`, `IMPORTS`, `INHERITS`, `CALLS`, `TESTS`. Duplicate evidence is deduplicated deterministically by `(source_symbol_id, target_symbol_id, relation_type, source_location, evidence)`.

## 3. Conservative Resolution Strategy
- **`CONTAINS`:** Direct parent→child containment from AST extraction (validated acyclic, no self-loops).
- **`IMPORTS`:** Resolves `import`, `from ... import`, aliases, relative imports, package `__init__.py`, `src.` layouts, and wildcard imports (only for known in-repo exports). External libraries and missing targets remain explicitly `ResolutionStatus.UNRESOLVED` (`unresolved::import:...`).
- **`INHERITS`:** Resolves same-file, cross-file imported, aliased, and module-qualified base classes. Unknown bases remain `UNRESOLVED`.
- **`CALLS`:** Resolves direct same-file calls, imported/aliased calls, module-qualified calls, and `self.method()` strictly when directly defined on the caller's enclosing class. Ambiguous multi-target matches are recorded as `ResolutionStatus.PARTIAL` + `ConfidenceLevel.AMBIGUOUS` (never picking arbitrarily); dynamic calls (`getattr`, `eval`, reflection) remain `UNRESOLVED`.
- **`TESTS`:** Emitted only when a test symbol has a uniquely resolved `CALLS` edge to a non-test implementation symbol (never filename heuristics).

## 4. Graph Validation (`CodeGraph.validate()`)
Verifies repository/file ownership consistency, valid resolved endpoints, absence of `unresolved::` targets marked `RESOLVED`, no self-referential `CONTAINS` edges, and acyclicity of the `CONTAINS` subgraph.

## 5. SQLite Schema (`SQLITE_SCHEMA_VERSION = 1`)
Normalized tables with `PRAGMA foreign_keys = ON` and atomic `DELETE`+`INSERT` transactions per repository:
- `schema_migrations`, `repositories`, `graph_metadata`, `source_files`, `symbols`, `relationships`, `symbol_spans`, `tier_data`.

## 6. Deterministic JSON Format
Exports `CodeGraph.to_dict()` with `sort_keys=True, indent=2, ensure_ascii=False` (UTF-8), explicit `schema_version = "1.0"`, deterministic symbol/relationship ordering, and no raw NetworkX internals. Unsupported schema versions raise `ValueError`.

## 7. Current Limitations & Future Incremental Update Strategy
- Phase 1.4 performs full-graph persistence (`save_graph`) and SHA-256 stale-file detection (`detect_stale_files`). True incremental SQLite updates (`update_changed_files`) are deferred: because `repo_id`, `file_id`, and `symbol_id` are already stable across revisions, future incremental updates will re-parse only stale files plus their 1-hop reverse importers/callers inside a single SQLite transaction.
- Cross-file attribute/receiver type inference (e.g., `obj.method()` on arbitrary typed instances) and dynamic dispatch remain out of scope.
