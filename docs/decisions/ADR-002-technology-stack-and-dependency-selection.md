# ADR-002: Technology Stack and Dependency Selection

## 1. Title
ADR-002: Technology Stack and Dependency Selection for GraphLox (Python-First Phase 1)

## 2. Status
**Proposed — Awaiting User Review**

## 3. Date
2026-12-14

## 4. Context
Under approved **ADR-001 (Strategy D)**, GraphLox is developed as an independent Python framework implementing **ADCO v1.1** (`research/15_adco_v1_1_specification.md`, audited in `research/16_adco_v1_1_final_consistency_audit.md`) with **Apache License 2.0** as its outbound license and **Python-first** as its initial target language scope. This ADR selects GraphLox's concrete technology stack, defines technology-independent interfaces, verifies authoritative PyPI package versions and licenses, and specifies dependency separation and reproducibility rules.

## 5. Requirements
GraphLox's stack must support:
1. Exact AST source spans (`start_line`, `end_line`, `start_byte`, `end_byte`), Tier-2 signatures/skeletons, and Tier-3 full code blocks (`graphlox.slicing`).
2. Directed typed multigraph with Personalized PageRank (fixed-seed $C_0$), 1-hop traversal, degree damping, and deterministic serialization (`graphlox.graph`).
3. Persistent, schema-versioned graph storage with SHA-256 content-addressed incremental updates and explicit invalidation rules.
4. Deterministic local token counting for strict `Tok(Render(S, E_S)) <= B` enforcement, cleanly separated from provider telemetry.
5. Optional offline linearized MILP oracle (`|C| <= 100`) without bloating core runtime dependencies.
6. Reproducible, lightweight Python development and testing workflow (`pytest`, `ruff`, `mypy`).

## 6. Technology Alternatives Evaluated
- **Parsing:** `tree-sitter` + `tree-sitter-python` vs. Python stdlib `ast` vs. hybrid.
- **Graph representation:** `networkx` vs. custom adjacency-list graph vs. `rustworkx`.
- **Persistence:** JSON vs. SQLite (`sqlite3` stdlib) vs. hybrid JSON + SQLite.
- **Hashing & incremental cache:** Stdlib `hashlib.sha256` + custom content-addressed cache vs. `diskcache`.
- **Tokenization:** `tiktoken` vs. HuggingFace `tokenizers` vs. provider-only API counting.
- **MILP solver (optional oracle):** `scipy.optimize.milp` (HiGHS) vs. `highspy` vs. `PuLP`/CBC.
- **Testing & quality:** `pytest`, `pytest-cov`, `ruff`, `mypy`, `hypothesis`.

## 7. Evaluation Methodology
Each candidate was evaluated against six criteria (ADR-001 §9): technical suitability for ADCO v1.1, maintenance status, license compatibility with Apache-2.0, Python 3.11+/3.12+ & cross-platform wheel availability, runtime performance, and reproducibility. All package versions, Python requirements, and licenses were verified directly against live PyPI JSON metadata (`https://pypi.org/pypi/<pkg>/json`) on 2026-12-14.

## 8. Selected Technologies

### 8.1 Repository Parsing: `tree-sitter` + `tree-sitter-python`
- **Why selected:** Provides exact byte offsets (`start_byte`, `end_byte`), exact line spans, syntax-error recovery (critical on real-world SWE-bench repos), incremental re-parsing, and a unified API for future TypeScript/Go/Java adapters without rewriting `graphlox.slicing`.
- **Why single parser (not hybrid with stdlib `ast`):** Maintaining two parsers creates semantic drift between span extraction and symbol extraction. `tree-sitter-python` alone handles both AST extraction and exact byte/skeleton slicing cleanly.

### 8.2 Graph Representation: `networkx` (`nx.MultiDiGraph`)
- **Why selected:** Native directed multigraphs (supporting parallel edges like `contains` + `calls`), built-in deterministic `nx.pagerank` with `personalization` (fixed-seed PPR), rich node/edge attribute dicts, zero C-extension build friction, and simple deterministic JSON serialization.

### 8.3 Graph Persistence: Hybrid JSON Snapshot + Stdlib SQLite Index (`sqlite3`)
- **Why selected:** Zero external dependencies (Python stdlib).
  - **SQLite** stores the persistent incremental index (file hashes, cached AST symbols/relations, `SymbolSpan` records, schema version) for fast partial updates and atomic transactions.
  - **Deterministic JSON** exports canonical, human-readable, diffable graph snapshots (`graph.json`) for reproducible experiment manifests and inspection.
- No server database (Neo4j, Postgres) is introduced.

### 8.4 Content Hashing & Incremental Updates: Stdlib `hashlib.sha256` + Custom Content-Addressed Cache
- **File identity:** Repo-relative POSIX path (`relative_path`).
- **Content hash:** `sha256(raw_file_bytes)` (normalized without mutating line endings so byte offsets remain exact).
- **Cache key:** `(schema_version, language, relative_path, content_hash)`.
- **Stale detection & invalidation rules:**
  1. On incremental update, hash all discovered files; unchanged `(relative_path, content_hash)` entries are skipped.
  2. For modified or deleted files: remove all symbols, spans, and outgoing edges owned by `relative_path`, re-parse modified files, and re-run cross-file symbol resolution for files that previously imported/called symbols in `relative_path` (1-hop reverse invalidation).
  3. On query time (ADCO freshness check): compare live `sha256(file)` against indexed `content_hash`; any mismatch sets $s_{\text{fresh}}(v) = \rho_{\text{stale}}$ and triggers Zone-1 invalidation (`cache_prefix_invalidated`).
  4. **Failure recovery:** SQLite writes run inside an atomic transaction; an interrupted parse rolls back cleanly, leaving the prior consistent index intact.

### 8.5 Token Counting: `tiktoken` (Local Authoritative Budget Counter)
- **Why selected:** Fast Rust-backed deterministic BPE tokenizer (`cl100k_base` / `o200k_base`) with prebuilt wheels and MIT license.
- **Authoritative Token-Counting Contract:**
  - `tiktoken` (with explicit encoding name & version logged in every run, e.g., `tiktoken==0.14.0 / o200k_base`) is the **authoritative local counter** for ADCO's strict `Tok(Render(S, E_S)) <= B` invariant, newline/separator accounting, and cross-arm budget parity.
  - **Explicit Caveat:** A local tokenizer does **not** produce universally exact token counts for every proprietary model (e.g., Anthropic Claude or Gemini use different tokenizers). Therefore, all experiment runs log **both** local `tiktoken` counts (for budget compliance) and **normalized provider-reported telemetry** (`uncached_input`, `cache_creation`, `cache_read`, `output`, billed USD) for cost evaluation.

### 8.6 Optional Optimization Solver: `scipy.optimize.milp` (HiGHS)
- **Why selected:** Bundles the MIT-licensed HiGHS MILP solver inside standard SciPy wheels (`scipy 1.18.1`, BSD-3-Clause) with zero external solver installation. Isolated strictly in `[project.optional-dependencies] experiments`—never required by core greedy ADCO.

### 8.7 Testing & Code Quality: `pytest`, `pytest-cov`, `ruff`, `mypy`
- Minimal, fast, standard Python tooling (MIT licensed). `hypothesis` is deferred unless property-based testing of budget/span invariants proves necessary in Phase 1.2.

## 9. Rejected Alternatives
- **Python stdlib `ast` as primary parser:** Rejected—fails on syntax errors, lacks byte offsets for comments/formatting, and cannot extend to TypeScript/Go/Java.
- **`rustworkx`:** Rejected for Phase 1—adds Rust-backed API friction while `networkx` handles ~100k-node research repos cleanly; can be swapped behind `GraphInterface` later if needed.
- **Neo4j / external graph DB:** Rejected—unnecessary server operational overhead for reproducible local benchmarks.
- **`PuLP` / `OR-Tools`:** Rejected—heavier external solver packaging than SciPy's built-in HiGHS.
- **`diskcache`:** Rejected—unnecessary third-party dependency when stdlib `sqlite3` already handles atomic content-addressed caching.

## 10. Verified Dependency Version Table *(PyPI Verified 2026-12-14)*

| Package | Purpose | Latest Stable (PyPI) | Proposed Constraint | Python Compatibility | Licence | Category |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `tree-sitter` | Core incremental AST parser | `0.27.0` | `>=0.25,<0.28` | `>=3.11` | MIT | Core |
| `tree-sitter-python` | Python grammar (ABI 15) | `0.25.0` | `>=0.25,<0.26` | `>=3.10` | MIT | Core |
| `networkx` | Directed multigraph & PPR | `3.7` | `>=3.7,<4.0` | `>=3.12,!=3.14.1` | BSD-3-Clause | Core |
| `numpy` | Numerical scoring & PPR arrays | `2.5.5` | `>=2.0,<2.8` | `>=3.12` | BSD-3-Clause (multi-permissive) | Core |
| `tiktoken` | Deterministic local BPE tokenizer | `0.14.0` | `>=0.14,<1.0` | `>=3.9` | MIT | Core |
| `scipy` | Offline HiGHS MILP oracle | `1.18.1` | `>=1.16,<2.0` | `>=3.12` | BSD-3-Clause (HiGHS: MIT) | Optional (`experiments`) |
| `pytest` | Unit & integration testing | `9.2.0` | `>=9.0,<10.0` | `>=3.10` | MIT | Dev |
| `pytest-cov` | Test coverage reporting | `7.1.0` | `>=7.0,<8.0` | `>=3.9` | MIT | Dev |
| `ruff` | Linting & formatting | `0.17.7` | `>=0.17,<1.0` | `>=3.7` | MIT | Dev |
| `mypy` | Static type checking | `2.4.1` | `>=2.0,<3.0` | `>=3.10` | MIT | Dev |

*(Transitive core deps verified: `tiktoken` requires `regex` and `requests`; `tree-sitter`, `tree-sitter-python`, `networkx`, and `numpy` have zero runtime transitive dependencies; `scipy 1.18.1` requires `numpy>=2.0.0,<2.8`.)*

## 11. Runtime / Development / Optional Dependency Separation
- **`dependencies` (Core):** `tree-sitter`, `tree-sitter-python`, `networkx`, `numpy`, `tiktoken` (only 5 direct packages).
- **`[project.optional-dependencies] dev`:** `pytest`, `pytest-cov`, `ruff`, `mypy`.
- **`[project.optional-dependencies] experiments`:** `scipy` (HiGHS MILP oracle) + future benchmark runners.
- **External baselines** (e.g., optional Graphify baseline): installed in separate isolated environments under `experiments/baselines/`, never in GraphLox's `pyproject.toml`.

## 12. Python-First Scope & Future Language Extension Points
- **Phase 1.2–1.3 Scope (Python only):** `.py` discovery, `tree-sitter-python` AST extraction, module/class/function/method/test identification, `import` & `from ... import` resolution, `contains`/`imports`/`calls`/`inherits`/`tests` edges, exact `SymbolSpan` (lines + byte offsets + SHA-256), Tier-1 summaries, Tier-2 AST skeletons (decorators, signatures, type annotations, docstrings, body elided as `...`), and Tier-3 full code spans.
- **Future Extension Points (Not Implemented Now):** Language adapters implementing `ParserInterface` (`tree-sitter-typescript`, `tree-sitter-go`, `tree-sitter-java`) plug into `src/graphlox/ingestion/languages/` without modifying `CodeGraph`, `SymbolSpan`, or `ADCO v1.1`.

## 13. Technology-Independent Interface Contracts *(Conceptual — Pre-Implementation)*
1. **`ParserInterface`:** `parse_file(path, content_bytes) -> SyntaxTree`; `extract_symbols(tree, file_meta) -> list[Symbol]`; `extract_imports(tree, file_meta) -> list[ImportSpec]`; `extract_spans(tree, content_bytes, symbols) -> list[SymbolSpan]`.
2. **`GraphInterface`:** `add_node(symbol)`; `add_relationship(rel)`; `neighbors(symbol_id, rel_types, direction)`; `degree(symbol_id)`; `personalized_pagerank(seeds, edge_weights) -> dict[str, float]`; `to_json() / from_json()`.
3. **`PersistenceInterface`:** `save_graph(graph, spans)`; `load_graph() -> (CodeGraph, SpanIndex)`; `detect_stale_files(repo_root) -> StaleReport`; `update_files(changed_paths)`.
4. **`TokenizerInterface`:** `tokenizer_id() -> str`; `count_tokens(text) -> int`; `count_rendered(assembled_text) -> int`.
5. **`OptimizerInterface`:** `select(graph, spans, requirements, candidates, budget_tokens, config) -> ContextSelection`.

## 14. Compatibility Constraints & Important Python 3.12 Finding
- **Verified PyPI Compatibility Finding:** Latest stable `networkx 3.7` (`>=3.12,!=3.14.1`), `numpy 2.5.5` (`>=3.12`), and `scipy 1.18.1` (`>=3.12`) require **Python 3.12+**, whereas our initial placeholder `pyproject.toml` declares `requires-python = ">=3.11"`. Local workspace Python is **3.13.3**.
- **Recommendation (for Phase 1.2 `pyproject.toml` update):** Bump `requires-python` to `">=3.12,<3.15"` (with `!=3.14.1` note) to stay on current maintained releases of `networkx`, `numpy`, and `scipy` without legacy version caps.

## 15. Licensing Assessment
- All 10 selected packages use permissive OSI-approved licenses (**MIT** or **BSD-3-Clause**), fully compatible with GraphLox's approved **Apache License 2.0** outbound license.
- **Missing Copyright Holder Info:** Standard Apache-2.0 `LICENSE` text has been installed at repository root; the legal copyright holder name for the Appendix notice (`Copyright [yyyy] [name of copyright owner]`) remains to be confirmed by the user.
- `THIRD_PARTY_NOTICES` will be created in Phase 1.2 when dependencies are actually declared and installed (no speculative notices created now).

## 16. Reproducibility Strategy
Defined in full in [docs/development.md](../development.md): direct bounded constraints in `pyproject.toml`, exact transitive pinning via `uv.lock` (or `pip-compile` lockfile) in Phase 1.2, pinned tokenizer encoding ID, and experiment manifest recording Python version, OS, commit SHA, and exact resolved package versions.

## 17. Risks and Mitigations
- **Python 3.11 vs. 3.12+ mismatch:** Mitigated by confirming `>=3.12` before Phase 1.2 `pyproject.toml` edits.
- **Tree-sitter ABI drift:** Mitigated by bounding `tree-sitter>=0.25,<0.28` alongside `tree-sitter-python>=0.25,<0.26` and locking in `uv.lock`.
- **Tokenizer divergence across LLM providers:** Mitigated by reporting both local `tiktoken` counts and normalized provider telemetry.

## 18. Deferred Decisions
- Multi-language grammar selection (TypeScript, Go, Java) — deferred until Python ADCO v1.1 validation completes.
- `hypothesis` property-based testing — deferred to Phase 1.2+ if needed.
- Optional MCP server SDK (`mcp`) — deferred until Layer G integration phase.

## 19. Conditions Before Phase 1.2 Implementation
1. User approval of **ADR-002** (selected stack and version constraints).
2. User confirmation of **Python `>=3.12`** floor (matching local Python 3.13.3 and latest `networkx`/`numpy`/`scipy`).
3. User confirmation of legal copyright holder name for the Apache-2.0 notice.
4. Approval to update `pyproject.toml`, create `.venv`, generate lockfile, and begin implementing Layers A–C.
