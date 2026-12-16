# 11 — Graphify Upstream Source Architecture Audit

> **Audit Mode:** Read-only source-code inspection of `Graphify-Labs/graphify`  
> **Audit Date:** 2026-12-14  
> **Important:** All findings below are strictly separated into **Observed Behavior** (directly verified in source files) and **Research Interpretation** (implications for GraphLox). No Graphify source files were copied into GraphLox.

---

## 1. Executive Summary

Graphify (`graphifyy` v0.9.130, commit `27692ddc`) is a mature, deterministic-first software knowledge-graph builder and MCP query server backed by `tree-sitter` AST extraction, NetworkX graph assembly, Leiden/Louvain community detection, incremental file caching, and a 13-tool MCP server.

For **GraphLox**, Graphify is a strong candidate foundation for **graph construction, multi-language AST extraction, incremental caching, and MCP tool delivery**. However, Graphify's **retrieval and context-optimization layer** relies on trigram/IDF keyword scoring, fixed-depth BFS/DFS traversal, and post-hoc character-budget truncation (`char_budget = token_budget * 3`) without task-aware selection, budget-constrained subgraph optimization, adaptive expansion, or feedback-driven ranking. This leaves a clear, verifiable research space for GraphLox.

---

## 2. Upstream Repository Details

| Field | Value (Observed) |
| :--- | :--- |
| **Repository URL** | `https://github.com/Graphify-Labs/graphify` |
| **Local Audit Clone** | `/Users/muhammedmidlaj/Desktop/graphify-upstream` |
| **Inspected Commit** | `27692ddcecec0e183315329e8f418a7c1ff62244` (`HEAD -> v8`) |
| **Latest Tags** | `v1.0.0`, `v0.9.130` (`8eb5e25e`) |
| **Package Name & Version** | `graphifyy` `0.9.130` (`pyproject.toml:6-7`) |
| **Python Requirement** | `>=3.11.5,<3.15` (`pyproject.toml:13`) |
| **CLI Entry Points** | `graphify = "graphify.__main__:main"`, `graphify-mcp = "graphify.serve:_main"` (`pyproject.toml:148-149`) |

---

## 3. License Analysis

Graphify does **not** have a single uniform historical license across all contributions; it documents a relicensing history across three root files:

1. **`LICENSE`** — **Apache License, Version 2.0** (primary outbound license declared in `pyproject.toml:10`).
2. **`LICENSE-MIT`** — **MIT License** (`Copyright (c) 2026 Safi Shamsi`).
3. **`NOTICE`** — Explicitly states:
   > *"This product is licensed under the Apache License, Version 2.0 (see LICENSE). Portions of this software were contributed under the MIT License prior to the relicensing and remain available under those terms. The original MIT license text is retained in LICENSE-MIT."*
4. **`pyproject.toml:11`** — Declares `license-files = ["LICENSE", "LICENSE-MIT", "NOTICE"]`.

**Third-Party Dependencies (`pyproject.toml:14-145`):**
- Core: `networkx>=3.4`, `numpy>=1.21`, `rapidfuzz>=3.0`, `pyyaml>=6.0`, `tree-sitter>=0.25,<0.26`, and 25+ `tree-sitter-*` language grammar packages.
- Optional extras: `mcp>=1,<3`, `starlette>=1.3.1,<2`, `anyio>=4.14.2`, `neo4j`, `falkordb`, `watchdog`, `graspologic` / `graspologic-native`, `faster-whisper`, `openai`, `anthropic`, `tiktoken`, `jieba` / `jieba-py`.

**GraphLox Implication:** If GraphLox reuses or depends on Graphify code, GraphLox must preserve `LICENSE`, `LICENSE-MIT`, and `NOTICE` (Apache-2.0 Section 4 compliance) and select a compatible outbound license.

---

## 4. Architecture Overview

Graphify is organized as a modular Python pipeline (`ARCHITECTURE.md:5-11`, verified against each module's entry points):

```text
detect() -> extract() -> build() -> cluster() -> analyze helpers -> report.generate() -> export.to_*()
                                                                                           └─> serve.py (MCP)
```

- **Communication model:** Stages pass plain Python dicts (`{nodes, edges}`) and `nx.Graph` / `nx.MultiGraph` instances (`build.py`), serialized to `graphify-out/graph.json`.
- **Execution modes:** CLI (`graphify.__main__:main`), incremental watcher (`watch.py`), terse `file:line` CLI (`terse.py`), and MCP stdio/HTTP server (`serve.py`).

### Source-Code Module Map

| Module | Primary Responsibility | Status |
| :--- | :--- | :--- |
| `graphify/detect.py` | Directory scanning, corpus classification, word counting | Implemented |
| `graphify/extract.py` & `graphify/extractors/*` | Deterministic `tree-sitter` & config/doc extraction across 40+ formats | Implemented |
| `graphify/validate.py` | Schema validation for nodes and edges | Implemented |
| `graphify/build.py` | `nx.Graph` / `nx.MultiGraph` assembly and deduplication | Implemented |
| `graphify/cluster.py` | Leiden (`graspologic`) / Louvain (`networkx`) community detection + partition cache | Implemented |
| `graphify/analyze.py` | `god_nodes`, `surprising_connections`, `find_import_cycles`, `graph_diff` | Implemented |
| `graphify/cache.py` | Salted SHA-256 file hashing, stat index, AST & semantic caches | Implemented |
| `graphify/watch.py` | File-watcher (`watchdog`) + pending change queues for incremental rebuilds | Implemented |
| `graphify/serve.py` | Query scoring, BFS/DFS traversal, `_subgraph_to_text`, MCP stdio & HTTP server | Implemented |
| `graphify/terse.py` | Token-cheap `file:line` CLI lookups (`def`, `callers`, `callees`, etc.) | Implemented |
| `graphify/reflect.py` | Work-memory aggregation (`useful`/`dead_end`/`corrected`) & `.graphify_learning.json` sidecar | Implemented |
| `graphify/querylog.py` | Opt-in JSONL query logging (`GRAPHIFY_QUERY_LOG_ENABLE`) | Implemented |
| `graphify/export.py` & `graphify/exporters/*` | JSON, HTML, Obsidian, SVG, GraphML, Cypher, Neo4j, FalkorDB exports | Implemented |
| `graphify/benchmark.py` | Naive corpus vs `query_graph` token-count comparison | Implemented |

---

## 5. Graph Schema

Verified in `graphify/validate.py:4-7`:

- **Valid `file_type` values:** `{"code", "document", "paper", "image", "rationale", "concept"}`
- **Valid `confidence` values:** `{"EXTRACTED", "INFERRED", "AMBIGUOUS"}`
- **Required node fields:** `{"id", "label", "file_type", "source_file"}` (plus optional `source_location`, `community`, `community_name`, `attributes`, `_origin`).
- **Required edge fields:** `{"source", "target", "relation", "confidence", "source_file"}` (plus optional `source_location`, `context`, `weight`, `_src`, `_tgt`).

---

## 6. Graph Construction Pipeline

| Capability | Source Evidence | Status |
| :--- | :--- | :--- |
| **Parsing & AST Extraction** | `graphify/extract.py` (`extract_python`, `extract_js`, `extract_java`, `extract_c`, `extract_cpp`, `extract_go`, `extract_rust`, etc.) & `graphify/extractors/*.py` using `tree-sitter` (`LanguageConfig` in `graphify/extractors/models.py:14-58`) | Implemented |
| **Supported Languages** | 25+ core `tree-sitter-*` grammars in `pyproject.toml:28-53` + optional grammars (`sql`, `pascal`, `dm`, `terraform`, `ocaml`, `commonlisp`, `robot`, `vbnet`, `r`, `erlang`, `solidity`) + config/doc extractors (`markdown`, `yaml_config`, `json_config`, `css`, `bash`, `powershell`) | Implemented |
| **Cross-file Resolution** | `graphify/extractors/resolution.py`, `symbol_resolution.py`, `*_dispatch.py`, `resolver_registry.py` | Implemented |
| **Graph Assembly & Persistence** | `graphify/build.py` (`build`, `build_from_json`) constructs `nx.Graph` / `nx.MultiGraph`; `serve.py:_read_graph` (`serve.py:46-101`) loads `graphify-out/graph.json` via `json_graph.node_link_graph`; `exporters/graphdb.py` pushes to Neo4j/FalkorDB | Implemented |
| **Incremental Updates** | `graphify/cache.py` (`file_hash`, `load_cached`, `save_cached`, `check_semantic_cache`, `save_semantic_cache`) + `graphify/watch.py` (`watch`, `_queue_pending`, `_queue_pending_incremental`) | Implemented |

---

## 7. Retrieval Pipeline

| Capability | Source Evidence | Status |
| :--- | :--- | :--- |
| **Keyword Search & Scoring** | `serve.py:_score_query` (`serve.py:939-1163`) uses `_trigram_candidates` (`serve.py:805`) + `_compute_idf` (`serve.py:667`) + multi-tier exact/prefix/token matching over labels, `nid`, `source_file`, `rationale`, `attributes` | Implemented |
| **Semantic / Vector Search** | No embedding index or dense vector similarity found in `serve.py` query path (`_query_graph_text` accepts explicit `seeds` from an external ranker at `serve.py:2029-2059`) | Not found (in `serve.py`) |
| **Entity Retrieval** | `serve.py:_find_node`, `_resolve_single_node`, `_resolve_qualified_member` (`serve.py:2150-2680`) | Implemented |
| **Graph Traversal** | `serve.py:_bfs` (`serve.py:1566-1594`) and `_dfs` (`serve.py:1597-1617`) with fixed `depth` (default 3, range 1–6) and hub-degree transit blocking (`hub_threshold` at p99 degree, min 50) | Implemented |
| **Multi-hop Expansion** | Fixed-depth BFS/DFS up to `depth`; `_complete_induced_edges_indexed` (`serve.py:1533`) adds induced edges among visited nodes | Implemented |
| **Context Formatting** | `serve.py:_subgraph_to_text` (`serve.py:1620-1905`) orders nodes file-first by best node score, then hop distance from seeds, then degree, rendering `NODE ...` and `EDGE ...` lines | Implemented |
| **Terse CLI Lookup** | `graphify/terse.py` (`def`, `callers`, `callees`, `chain`, `importers`, `tests`, `outline`) prints `file:line` lines; `callers` cross-checks with `rg` because graph edges under-report call sites (`terse.py:13-18`) | Implemented |

---

## 8. Context Optimization Analysis

| Capability | Source Evidence & Actual Behavior | Status |
| :--- | :--- | :--- |
| **Token Counting** | Approximate only: `char_budget = token_budget * 3` (`serve.py:1629`, `1913`); `_CHARS_PER_TOKEN = 4` (`benchmark.py:10`). No tokenizer (`tiktoken`) is called during retrieval. | Partially implemented (heuristic) |
| **Token Budgets** | Post-hoc line-boundary truncation in `_subgraph_to_text` (`serve.py:1808-1905`). Always preserves `seed_hits`. Once all `NODE` lines fit, **edges are never dropped**, which `serve.py:1866-1888` notes can cause outputs to exceed `token_budget` by `4-6x`. | Partially implemented (post-hoc truncation) |
| **Task-Aware Retrieval** | Only `demote_docs: bool` (`serve.py:2027`, `3440`), `context_filter: list[str]` (`serve.py:3435`), and `_RELATIONAL_INTENT_TERMS` filtering (`serve.py:2087-2092`). No task-intent classification or task-specific subgraph objective. | Not found |
| **Adaptive Expansion** | Traversal depth is fixed upfront (`depth=3` default). Expansion does not stop early based on token budget or marginal utility. | Not found |
| **Compression / Redundancy Removal** | `_node_line_cache` caches rendered node strings (`serve.py:1694-1760`); no semantic summarization or dependency-preserving code-span compression in `query_graph`. | Not found |
| **Retrieval Stopping Conditions** | Fixed `depth` loop in `_bfs`/`_dfs` + hub-degree transit skip (`deg_list[n] >= hub_threshold`). No marginal-utility or budget-exhaustion stopping during traversal. | Partially implemented (depth + hub cap) |
| **Feedback-Based Optimization** | `reflect.py` aggregates `useful`/`dead_end`/`corrected` outcomes into `.graphify_learning.json` (`build_learning_overlay`, `reflect.py:759`), **but** `serve.py:93-95, 1720-1725` only renders `learning=status[:stale]` as a **display-only** annotation on `NODE` lines; `_score_query` does not re-rank using it. | Partially implemented (display-only) |

---

## 9. Agent Integration

- **MCP Server (`graphify/serve.py`):** Supports both stdio (`serve()`, `serve.py:4161`) and HTTP/Starlette (`serve_http()`, `serve.py:4321`).
- **13 MCP Tools (`serve.py:3424-3625`):** `query_graph`, `affected`, `get_node`, `get_section`, `get_neighbors`, `get_community`, `god_nodes`, `graph_stats`, `shortest_path`, `import_cycles`, `list_prs`, `get_pr_impact`, `triage_prs`.
- **6 MCP Resources (`serve.py:4031-4036`):** `graphify://report`, `graphify://stats`, `graphify://god-nodes`, `graphify://surprises`, `graphify://audit`, `graphify://questions`.
- **Multi-Agent Compatibility:** `graphify/always_on/` contains instruction templates for `agents-md.md`, `claude-md.md`, `gemini-md.md`, `antigravity-rules.md`, `kiro-steering.md`, and `vscode-instructions.md`.

---

## 10. Benchmark Analysis

- **In-Repo Script (`graphify/benchmark.py`):** `run_benchmark()` (`benchmark.py:55-102`) runs `_query_graph_text` on 5 hardcoded `_SAMPLE_QUESTIONS` and compares estimated naive corpus tokens against estimated `query_graph` output tokens. It does **not** measure coding-agent task success, test pass rates, or context precision/recall.
- **Published Benchmarks (`BENCHMARKS.md`):** Reports results on LOCOMO (`n=300`), LongMemEval-S (`n=50`), and ERPNext cross-tool (`n=6`, Claude Opus 4.8) using an external harness (`memory/` and `crosstool/`) with Kimi K2.6 as reader/judge and BGE-m3 as local embedder. Those external benchmark suites are separate from `graphify/benchmark.py`.

---

## 11. GraphLox Feature Comparison

Comparing Graphify against GraphLox's six candidate research directions (`research/03_research_gap.md`):

| GraphLox Candidate Direction | Graphify Status | Observed Evidence & Remaining Uncertainty |
| :--- | :--- | :--- |
| **1. Task-aware evidence selection** | **Not found** | `serve.py` has only `demote_docs`, `context_filter`, and `_RELATIONAL_INTENT_TERMS`. No task-type modeling (bug fix vs refactor vs test). |
| **2. Token-budget-constrained retrieval** | **Partially implemented** | `serve.py:_subgraph_to_text` truncates output *after* full BFS/DFS using `char_budget = token_budget * 3`, and never drops edges once all nodes fit (`4-6x` overshoot documented in `#2784`). Not a knapsack/utility-per-token optimizer. |
| **3. Adaptive graph expansion** | **Not found** | `_bfs`/`_dfs` use a fixed `depth` parameter; no iterative demand-driven expansion or marginal-utility stopping. |
| **4. Dependency-preserving context selection** | **Not found** | `serve.py` returns graph node/edge metadata lines (not dependency-preserving code slices); `terse.py` returns `file:line` pointers. |
| **5. Evidence usefulness feedback** | **Partially implemented** | `reflect.py` computes time-decayed scores in `.graphify_learning.json`, but `serve.py` uses it **display-only** (`learning=...`). It does not alter retrieval ranking or pruning. |
| **6. Stale-context prevention** | **Partially implemented** | `watch.py` and `cache.py` support incremental rebuilds; `reflect.py:_is_stale` checks file hashes for learning entries. `query_graph` itself does not verify live file hashes if `watch` is not active. |

---

## 12. Potential Research Opportunities & Recommended GraphLox Extension Points

### Recommended GraphLox Extension Points (if Graphify is adopted as upstream foundation)
1. **Use Graphify as the Graph Construction & Persistence Layer:** Leverage `detect.py`, `extract.py`/`extractors/*`, `build.py`, `cache.py`, and `watch.py` (preserving Apache-2.0 / MIT / `NOTICE` attribution) rather than reimplementing 40+ `tree-sitter` extractors.
2. **Replace/Augment `serve.py`'s Retrieval & Budgeting Layer:**
   - Replace fixed-depth BFS + post-hoc `char_budget` truncation with **budget-aware, utility-per-token subgraph selection** using real tokenizer counts.
   - Integrate **task-aware scoring** (e.g., bug localization vs refactoring vs impact analysis).
   - Implement **closed-loop evidence feedback** using trajectory signals (turning `reflect.py`'s display-only overlay or similar signals into active ranking priors).
   - Add **dependency-preserving code-slice assembly** (`file_slice.py` / `tree-sitter` spans) so coding agents receive minimal, compilable/coherent code context rather than only node/edge metadata.
3. **Evaluate on Software Engineering Benchmarks:** Benchmark on SWE-bench / ContextBench / RepoBench with end-to-end coding-agent task success, test pass rate, and real input/cache/output token telemetry—closing the gap left by `graphify/benchmark.py`.
