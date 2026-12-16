# GraphLox Architecture

> **Status:** Complete Framework Implemented (Phases 1.0–1.15: `models/`, `interfaces/`, `ingestion/`, `parsing/`, `graph/`, `persistence/`, `intelligence/`, `optimization/`, `assembly/`, `api.py`, `cli.py`, `integrations/`, `benchmarks/`); live-LLM SWE-bench runs require external model API credentials.  
> **Authoritative Algorithm Spec:** [research/15_adco_v1_1_specification.md](../research/15_adco_v1_1_specification.md) (Frozen ADCO v1.1)  
> **Foundation Decisions:** [ADR-001](decisions/ADR-001-graphify-foundation.md) (Strategy D) | [ADR-002](decisions/ADR-002-technology-stack-and-dependency-selection.md) | [Python Parsing](python_parsing.md) | [Knowledge Graph](knowledge_graph.md) | [Candidate Intelligence](candidate_intelligence.md) | [Optimization Engine](optimization_engine.md)

### Current Implementation Boundary
- **Implemented & Verified:** `models/`, `interfaces/`, `ingestion/` (including SHA-256 incremental updates & rename detection), `parsing/`, `graph/`, `persistence/` (SQLite + JSON), `intelligence/` (`UDD-2`, BM25/trigram, soft-damped expansion, canonical fixed-seed PPR), `optimization/` (frozen ADCO v1.1 + optional HiGHS MILP oracle), `assembly/` (`FRESH_RENDER` + `UDD-1` Two-Zone append-only sessions + `PREFIX_RESET`), `api.py` (`GraphLoxWorkspace`), `cli.py` (`graphlox` CLI), `integrations/` (`AgentContextBridge` + optional stdlib `MCPToolHandler`), and `benchmarks/` (offline deterministic 10-arm suite & 12-metric collector).
- **External Experimental Work Remaining:** Live paid-LLM end-to-end SWE-bench / ContextBench runs measuring provider cache-read tokens and billed USD.

---

## 1. Architectural Vision

**GraphLox** is an independent, modular Python research framework with its own canonical data models, repository ingestion pipeline, knowledge graph engine, source-slicing layer, **ADCO v1.1** context optimizer, Two-Zone context assembler, and evaluation harness.

- **Zero external KG application dependency:** `src/graphlox/` operates completely without Graphify or any other external knowledge-graph tool installed.
- **Single-pass native design:** Repository ingestion extracts both structural relationships and exact source spans (`start_line`, `end_line`, byte offsets, Tier-2 skeletons) natively for ADCO v1.1.
- **No unnecessary infrastructure:** Begins as a clean, testable Python 3.11+ package with no microservices or mandatory external databases.

```text
Layer A: Repository Intelligence / Ingestion   (src/graphlox/ingestion/)
    │
    ▼
Layer B: Knowledge Graph Engine                (src/graphlox/graph/)
    │
    ▼
Layer C: Source Intelligence                   (src/graphlox/slicing/)
    │
    ▼
Layer D: Candidate Intelligence                (src/graphlox/candidates/)
    │
    ▼
Layer E: ADCO v1.1 Optimization Engine         (src/graphlox/adco/)
    │
    ▼
Layer F: Context Assembly Engine               (src/graphlox/assembly/)
    │
    ├──► Layer G: Agent Integration            (src/graphlox/integrations/)
    └──► Layer H: Evaluation & Research        (experiments/)
```

---

## 2. Layer-by-Layer Architecture

| Layer | Module Path | Core Responsibilities | Primary Inputs → Outputs |
| :--- | :--- | :--- | :--- |
| **A. Repository Intelligence / Ingestion** | `src/graphlox/ingestion/` | Repo scanning, ignore rules, language detection, AST parsing, symbol extraction, cross-file symbol resolution, file metadata, incremental SHA-256 updates | `repo_root: Path` → `IngestionResult(files, symbols, relations, spans)` |
| **B. Knowledge Graph Engine** | `src/graphlox/graph/` | Canonical `CodeGraph` schema, graph construction, schema validation, persistence, querying, graph versioning | `IngestionResult` → `CodeGraph` (persisted & validated) |
| **C. Source Intelligence** | `src/graphlox/slicing/` | Exact start/end lines & byte offsets, symbol signatures, Tier-1 summaries, Tier-2 skeletons, Tier-3 full code blocks, live file-hash verification, span-containment deduplication | `(CodeGraph, repo_root)` → `SpanIndex` |
| **D. Candidate Intelligence** | `src/graphlox/candidates/` | Deterministic requirement extraction ($\mathcal{R}$, normalization, weights $\omega_r$), BM25/trigram relevance ($s_{\text{rel}}$), fixed-seed PPR ($s_{\text{dep}}$), candidate pool generation, soft degree damping $1/\log_2(2+\deg)$, 1-hop expansion (`inherits`/`implements` always traversable) | `(CodeGraph, TaskQuery)` → `(RequirementSet, CandidatePool)` |
| **E. ADCO Optimization Engine** | `src/graphlox/adco/` | Frozen ADCO v1.1 objective $F(S)$, exact marginal gain $\Delta F(\mathcal{B} \mid S)$, 3-tier selection, strictly 1-hop `Tier 3 -> Tier 2` dependency bundles, best-of-two safeguard, 4 stopping conditions, optional offline linearized MILP oracle | `(CodeGraph, SpanIndex, RequirementSet, CandidatePool, BudgetConfig)` → `SelectionResult` |
| **F. Context Assembly Engine** | `src/graphlox/assembly/` | Two-Zone assembly (Zone 1 append-only prefix + Zone 2 dynamic delta), stale-hash invalidation, exact `Tok(Render) <= B` verification, deterministic 6-step fallback cascade, in-band `[UNRESOLVED_EXPLICIT_REQUIREMENT]` & `[DEPENDENCY_OMITTED]` notices | `(SelectionResult, SessionState, B)` → `AssembledContext` |
| **G. Agent Integration** | `src/graphlox/integrations/` | Agent-agnostic Python API, minimal research CLI, optional MCP adapter, future agent-specific adapters | `TaskQuery` → `AssembledContext` (via API / CLI / MCP) |
| **H. Evaluation & Research** | `experiments/` | Benchmark adapters (ContextBench, SWE-bench Lite/Verified), 7 experimental baseline arms (optional external baselines strictly isolated in `experiments/baselines/`), 12 normalized metrics, repo-disjoint calibration splits, reproducibility manifests | `ExperimentConfig` → `MetricsReport` & trajectories |

---

## 3. Conceptual GraphLox Data Models *(Pre-Implementation Contracts)*

1. **`Repository`**: `repo_id`, `root_path`, `revision` (Git commit SHA / snapshot ID), `languages: set[str]`, `index_status` (`fresh` | `stale` | `partial`), `schema_version`.
2. **`SourceFile`**: `file_id`, `relative_path`, `language`, `content_hash` (SHA-256), `last_indexed_revision`, `size_bytes`.
3. **`Symbol`**: `symbol_id` (stable path-qualified canonical ID), `name`, `symbol_type` (`file` | `class` | `function` | `method` | `interface` | `test` | `config`), `file_id`, `span_id`, `signature`, `parent_scope_id` (enclosing class/module).
4. **`Relationship`**: `source_symbol_id`, `target_symbol_id`, `relation_type` (`contains` | `imports` | `uses_type` | `calls` | `called_by` | `inherits` | `implements` | `tests`), `evidence` (source location / call site), `confidence` (`EXTRACTED` | `INFERRED` | `AMBIGUOUS`), `provenance` (`ast` | `resolver`).
5. **`SymbolSpan`**: `symbol_id`, `start_line`, `end_line`, `start_byte`, `end_byte`, `source_hash` (SHA-256), `tier1_summary`, `tier2_signature`, `tier3_source_ref` (file path + byte slice), `enclosing_span_id` (for hard span-containment deduplication).
6. **`Candidate`**: `symbol_id`, `relevance_score` ($s_{\text{rel}}$), `dependency_score` ($s_{\text{dep}}$ via fixed-seed PPR), `freshness_score` ($s_{\text{fresh}}$), `confidence_score` ($p_{\text{conf}}$), `tier_token_costs: dict[int, int]`, `available_tiers`, `selection_status` (`unselected` | `tier1` | `tier2` | `tier3` | `rejected`).
7. **`ContextSelection`**: `selected_blocks: list[SelectedBlock]`, `selected_tiers: dict[str, int]`, `dependency_bundles`, `matchable_coverage` ($\text{Cov}_{\text{match}}$), `total_coverage` ($\text{Cov}_{\text{total}}$), `unresolved_explicit_requirements`, `omitted_dependencies`, `exact_token_cost`, `stopping_trace` ($\Omega$), `explanation_log` ($\mathcal{X}$).

---

## 4. Initial Technology Selection Policy *(Evaluative — None Installed Yet)*

| Area | Primary Candidate & Alternatives | Why Needed | License | Maintenance & Compatibility | Performance Considerations | Initial Phase 1.1 Scope? |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: |
| **Parsing** | `tree-sitter` + `tree-sitter-python` *(alt: Python stdlib `ast`)* | Exact byte offsets, incremental error-tolerant parsing, multi-language path | MIT | Active; Python 3.11+ wheels; `ast` is stdlib fallback for Python-only | Fast C-backed parsing (~ms/file) | **Yes** (`tree-sitter` + `ast` evaluation in ADR-002) |
| **Graph representation** | `networkx` *(alt: `rustworkx`, custom adjacency dict)* | Directed multigraph, Personalized PageRank, 1-hop traversal | BSD-3-Clause (`networkx`) / Apache-2.0 (`rustworkx`) | Mature, pure Python (`networkx`), easy reproducibility | Adequate up to ~100k nodes; `rustworkx` optional if scaling needed | **Yes** (`networkx` candidate) |
| **Persistence** | JSON + SQLite (`sqlite3` stdlib) *(alt: Parquet, Neo4j)* | Portable human-readable snapshots (JSON) + indexed incremental store (SQLite) | Python stdlib / zero extra dep | Zero maintenance overhead | Fast local reads; no server daemon | **Yes** (JSON + stdlib SQLite) |
| **Hashing** | `hashlib.sha256` (stdlib) | File-content freshness & cache keys | Python stdlib | Zero dependency | Native C OpenSSL speed | **Yes** |
| **Caching** | Custom content-addressed cache *(alt: `diskcache`)* | Memoize parsed spans, AST facts, and per-block token counts | Original / Apache-2.0 | Simple, transparent invalidation | Eliminates repeat parse & tokenization | **Yes** (custom content-addressed) |
| **Tokenization** | `tiktoken` *(alt: `transformers` tokenizers, provider SDK counters)* | Exact `Tok(Render) <= B` enforcement | MIT (`tiktoken`) | Widely maintained, fast Rust BPE | Microsecond memoized block counting | **Yes** (`tiktoken` candidate) |
| **Optimization (Oracle)** | `scipy.optimize.milp` (HiGHS) *(alt: `PuLP`/CBC, `OR-Tools`)* | Offline linearized MILP oracle on $|C| \le 100$ | BSD-3-Clause (`scipy`) / MIT (HiGHS) | Industry-standard, no external binary install | Milliseconds for $|C| \le 100$ | **Optional extra** (`[experiments]`) |
| **Testing** | `pytest` | Unit, contract, budget-invariant, and regression tests | MIT | Standard Python test runner | Fast | **Yes** (dev extra) |
| **Code quality** | `ruff` + `mypy` | Linting, formatting, static type verification | MIT (`ruff`, `mypy`) | Fast, standard | Sub-second checks | **Yes** (dev extra) |

---

## 5. Licensing & Ownership Policy *(Proposed — Pending User Approval)*

1. **Original GraphLox Code:** Developed independently under a proposed **Apache License 2.0** outbound license *(explicitly pending user approval)*.
2. **Third-Party Libraries:** Evaluated individually for license compatibility, notice/attribution requirements, and source vs. binary redistribution obligations before adding to `pyproject.toml`.
3. **No Speculative Notices:** `THIRD_PARTY_NOTICES` will only be created when actual third-party dependencies or licensed materials are adopted.
4. **Optional External Baselines:** Any separately installed experimental baseline (such as Graphify in `experiments/baselines/`) remains strictly outside `src/graphlox/`, version-pinned in experiment manifests, and subject to its own upstream license/NOTICE terms.
