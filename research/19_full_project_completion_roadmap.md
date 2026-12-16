# 19 — GraphLox Full Project Completion Roadmap

> **Generated:** 2026-12-14  
> **Repository:** `/Users/muhammedmidlaj/Desktop/graphlox` (Git HEAD: `5bd9499` on `main`, no commits permitted during autonomous run)  
> **Frozen Authoritative Specifications:** `research/15_adco_v1_1_specification.md`, `research/16_adco_v1_1_final_consistency_audit.md`  
> **Baseline Verified:** 64 passing tests (`91%` coverage), Ruff clean, Ruff format clean, strict mypy clean (48 source files).

---

## 1. Audited Starting State

| Phase | Subsystem | Path | Audited Status |
| :---: | :--- | :--- | :--- |
| 1.0–1.2 | Foundation, Stack, Canonical Models & Interfaces | `src/graphlox/models/`, `interfaces/` | Complete |
| 1.3 | Python Repository Scanning & Tree-sitter Parsing | `src/graphlox/ingestion/`, `parsing/` | Complete |
| 1.4 | Knowledge Graph Construction & SQLite/JSON Persistence | `src/graphlox/graph/`, `persistence/` | Complete (incremental updates deferred to 1.10) |
| 1.5 | Deterministic Candidate Intelligence (`UDD-2`, BM25, Trigram, Fixed-Seed PPR) | `src/graphlox/intelligence/` | Complete |
| 1.6 | ADCO v1.1 Optimization Engine + Optional HiGHS MILP Oracle | `src/graphlox/optimization/` | Complete & Audited |
| 1.7.1 | Assembly Data Models, Schema (`1.0`), `SourceHashProvider`, `ContextAssemblerInterface` | `src/graphlox/assembly/models.py`, `interfaces/assembly.py` | Complete |
| 1.7.2 | Provenance Builder, Safe Stale Exclusion (`VERIFICATION_FAILED`), `FRESH_RENDER` | `src/graphlox/assembly/provenance.py`, `renderer.py` | Complete & Safety-Audited |

---

## 2. Completion Roadmap (Phases 1.7.3 → 1.16 + Release Readiness)

### Phase 1.7.3 — UDD-1 Two-Zone Session State Machine (`src/graphlox/assembly/session.py`)
- Immutable, serializable session lifecycle: `create_session_state`, `acknowledge_delivery`, `reconcile_two_zone_turn`, `reset_session_epoch`, `restore_session_state`.
- **Zone 1 (`STABLE_PREFIX`):** Holds ONLY evidence explicitly acknowledged as delivered via `acknowledge_delivery(...)`. Ordered strictly by `(turn_first_added, symbol_id)`. Never mutated in place for tier upgrades (`UDD-1.7-A`).
- **Zone 2 (`DYNAMIC_DELTA`):** Holds `ADDED`, `TIER_UPGRADED` (with explicit `supersedes_block_id`/`supersedes_tier`), `UPDATED`, `STALE_INVALIDATED`, `REMOVED`, `PREFIX_RESET`, and `NOTICE_ADDED` events + turn notices + induced edges.
- Live freshness verification via injected `SourceHashProvider` (`STALE` / `MISSING_SOURCE` / `VERIFICATION_FAILED` trigger invalidation/exclusion cleanly).

### Phase 1.7.4 — Two-Zone Token Accounting & Budget Enforcement (`src/graphlox/assembly/budget.py`)
- Exact single complete-render token check: `Tok(Banner + Zone 1 + Notices + Zone 2 + Edges) <= B` with zero double-counting.
- **Dynamic Delta Overflow:** ADCO v1.1 §4.1 lowest-density fallback on Zone 2 while keeping Zone 1 byte-identical.
- **Prefix Overflow (`UDD-1.7-C`):** When Zone 1 + required headers/notices exceed `B`, emit `DeltaEventKind.PREFIX_RESET`, increment `context_epoch`, rebuild cleanly from current selection without partial Zone-1 compaction, and enforce `<= B`.

### Phase 1.7.5 — Unified `ContextAssembler` (`src/graphlox/assembly/assembler.py`)
- Implements `ContextAssemblerInterface` for BOTH `AssemblyMode.FRESH_RENDER` and `AssemblyMode.TWO_ZONE_APPEND_ONLY`.
- Exposes `assemble(...)` and `assemble_with_render(...)` returning `AssemblyTurnResult(context, rendered_text, next_session_state, provenance_issues, excluded_symbol_ids, ...)`.
- Preserves `FRESH_RENDER` as a first-class experimental control arm.

### Phase 1.7.6 — Context Assembly Hardening & Audit
- Exhaustive unit + multi-turn integration tests: determinism, serialization recovery, corrupt JSON rejection, stale hashes, deleted/renamed symbols, edited files, tier upgrades, requirement changes, budget shrink/grow, `PREFIX_RESET`, Unicode, CRLF/LF, POSIX paths, extreme budgets.

### Phase 1.8 — Public Python API (`src/graphlox/api.py`, `src/graphlox/__init__.py`)
- High-level, ergonomic `GraphLoxWorkspace` / `GraphLoxConfig` / `FileSystemSourceHashProvider` (keeping disk I/O strictly outside `assembly/`).
- Full workflow: `init`, `index`, `update`, `inspect`, `select_context`, `assemble_context`, `acknowledge_delivery`, `export_context` (Markdown & JSON), structured logging.

### Phase 1.9 — Command-Line Interface (`src/graphlox/cli.py`, `[project.scripts]`)
- Zero-extra-dependency stdlib `argparse` CLI registered as `graphlox = "graphlox.cli:main"`.
- Subcommands: `init`, `index`, `inspect`, `context`, `export`, `session` (`inspect`/`reset`), `validate`, `benchmark`.
- Deterministic `--format json|markdown`, helpful `--help`, explicit exit codes, zero network calls.

### Phase 1.10 — Incremental Repository Intelligence (`src/graphlox/ingestion/incremental.py`, `src/graphlox/graph/updater.py`)
- Detect added, modified (SHA-256), deleted, and safely identified renamed files (content-hash match across deleted/added singletons).
- Reparse only affected files, update affected symbols/spans/tiers/relationships conservatively, remove stale records, preserve unaffected records, and persist atomically via SQLite transaction with full-rebuild fallback.
- Verified by comparing incremental graph state against clean full rebuild on multi-change fixtures.

### Phase 1.11 — Agent-Agnostic Delivery & Acknowledgment Interface (`src/graphlox/integrations/`)
- `ContextDeliveryEnvelope`, `DeliveryAcknowledgment`, `DeliveryReceipt`, `DeliveryStatus`, `AgentContextBridge`.
- Export/deliver via Python API, JSON, Markdown, file, or stdio without mandatory LLM provider SDKs.
- Explicit delivery acknowledgment updates session state (`delivered_to_model=True`); generating or writing context never implicitly assumes model delivery.
- Optional, stdlib-only JSON-RPC / MCP-compatible tool schema & handler module (`src/graphlox/integrations/mcp_adapter.py`) isolated from core runtime.

### Phase 1.12–1.16 — Reproducible Research Benchmark Infrastructure, Baselines, Metrics & Offline Evaluation (`src/graphlox/benchmarks/`, `experiments/`)
- **1.12 Harness:** Task definitions, repo snapshots, manifests, seeds, run IDs, budget sweeps, failure recording, JSON/CSV persistence.
- **1.13 Baselines (Offline Deterministic Arms):**
  1. `naive_file_scan` (native-style keyword/file dump baseline)
  2. `bm25_flat` (BM25 lexical flat retrieval baseline)
  3. `aider_repomap_style` (PPR + binary-search signature-only packing)
  4. `pacms_flat_submodular` (budgeted submodular coverage without mandatory 1-hop dependency bundling)
  5. `graphify_bfs_style` (clean-room BFS + post-hoc char-budget simulation — strictly zero Graphify source code copied; external upstream remains isolated in `experiments/baselines/`)
  6. `adco_v1_1_fresh` and `adco_v1_1_two_zone`
  7. `adco_ablation_no_bundling`, `adco_ablation_no_ppr`, `adco_ablation_no_budget_density`
  8. `milp_oracle` (optional HiGHS oracle when `scipy` is installed)
- **1.14 Metrics:** Complete 12-metric collector (retrieval precision/recall/F1, dependency completeness, explicit requirement resolution, exact token-budget compliance, latency, token counts, plus explicit `None` / `unavailable_offline` markers for live-LLM metrics like SWE-bench resolve rate and billed USD).
- **1.15–1.16 Offline Evaluation & Research Report:** Repo-disjoint 10-task offline benchmark across multi-package Python fixtures + GraphLox dogfood tasks, reproducible result files under `experiments/results/`, statistical summary, ablation analysis, threats to validity, and honest reporting of external live-LLM blockers.

### Quality, Security, Performance & Release Readiness
- Security audit tests (path traversal, symlink escape, non-execution of indexed code, parameterized SQL, corrupt session/JSON rejection).
- Performance micro-benchmarks across all pipeline stages.
- Complete documentation suite (`README.md` + all 12 `docs/*.md` files), verified quickstart commands, full verification gates (`pytest --cov`, `ruff check`, `ruff format --check`, `mypy --strict`), and final `research/21_graphlox_final_completion_report.md`.
