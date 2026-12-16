# 17 — Graphify Foundation, Licensing & Architecture Assessment

> **Phase:** 1.0 — Graphify Foundation & Licensing Decision  
> **Date:** 2026-12-14  
> **Upstream Audited:** `https://github.com/Graphify-Labs/graphify` (local read-only clone `/Users/muhammedmidlaj/Desktop/graphify-upstream`, branch `v8`, commit `27692ddcecec0e183315329e8f418a7c1ff62244`, clean working tree)  
> **GraphLox Baseline:** `/Users/muhammedmidlaj/Desktop/graphlox` (branch `main`, initial commit `5bd9499`, ADCO v1.1 frozen in `research/15_adco_v1_1_specification.md`)  
> **Disclaimer:** Section 5 is a technical licensing compliance assessment, not professional legal advice.

---

## 1. Repository Verification & Source-Level Audit Summary

Both repositories were independently inspected (read-only) before making any architectural decisions:

1. **Parsing & Extraction (`graphify/detect.py`, `graphify/extract.py` [15,738 LOC], `graphify/extractors/*.py`):**
   - Uses `tree-sitter>=0.25,<0.26` with 25+ core grammars (`pyproject.toml:28-53`) and 12+ optional grammars (`sql`, `pascal`, `dm`, `terraform`, `ocaml`, `commonlisp`, `robot`, `vbnet`, `r`, `erlang`, `solidity`).
   - Reusable abstractions: `LanguageConfig` (`extractors/models.py:14-58`), `resolver_registry.py`, `extractors/resolution.py`, `symbol_resolution.py`. Language-specific logic lives in `extractors/*.py` and `*_dispatch.py` (`csharp_dispatch.py`, `go_dispatch.py`, `java_dispatch.py`, `kotlin_dispatch.py`, `swift_dispatch.py`).
   - **Tight coupling risk:** `extract.py` imports ~40 sibling modules and relies on ambient module-level scan-root state (`ARCHITECTURE.md:11`). Selectively copying `extract.py` without the rest of the package is high-friction.
2. **Knowledge Graph Construction (`graphify/build.py` [3,792 LOC], `graphify/validate.py` [111 LOC], `graphify/cluster.py` [924 LOC]):**
   - Builds `nx.Graph` / `nx.MultiGraph` serialized via `json_graph.node_link_data` to `graphify-out/graph.json`.
   - Schema (`validate.py:4-7`): `VALID_FILE_TYPES = {"code", "document", "paper", "image", "rationale", "concept"}`, `VALID_CONFIDENCES = {"EXTRACTED", "INFERRED", "AMBIGUOUS"}`, required node fields `{"id", "label", "file_type", "source_file"}`, required edge fields `{"source", "target", "relation", "confidence", "source_file"}`.
3. **Retrieval & Traversal (`graphify/serve.py` [4,450 LOC], `graphify/terse.py` [944 LOC]):**
   - Trigram prefilter (`_trigram_candidates`) + IDF lexical scoring (`_score_query`) + fixed-depth `_bfs`/`_dfs` (default `depth=3`) + hard hub blocking (`deg >= p99`, floor 50) + post-hoc character truncation (`char_budget = token_budget * 3`, with `4–6x` edge overruns documented in `serve.py:1866-1888`).
   - **Incompatible with ADCO v1.1** (must be replaced for ADCO, while kept unmodified as Baseline Arm 5).
4. **Caching & Incremental Updates (`graphify/cache.py` [2,650+ LOC], `graphify/watch.py` [4,929 LOC]):**
   - Salted SHA-256 `file_hash`, stat index, AST cache schema v67 (`cache.py:44`), and `watchdog`-based pending-change queues. Suitable for persistent repo indexing; note that live query-time freshness verification is still needed by ADCO when `watch` is inactive.
5. **External Interfaces (`graphify/serve.py`, `graphify/cli.py`, `graphify/exporters/*`):**
   - MCP stdio & HTTP/Starlette server (13 tools, 6 resources), CLI, and Neo4j/FalkorDB/HTML/Obsidian/Wiki exports. Optional for GraphLox v1 research.
6. **Operational Characteristics (`pyproject.toml`):**
   - Python `>=3.11.5,<3.15`; core deps (`networkx`, `numpy`, `rapidfuzz`, `pyyaml`, `tree-sitter` + 25 grammars) install cleanly without external databases or LLM API keys. Heavy extras (`mcp`, `neo4j`, `falkordb`, `graspologic`, `faster-whisper`) are optional.

---

## 2. Component Compatibility Matrix (Mapped to ADCO v1.1)

| Component | Graphify Source Path | Existing Behavior | ADCO v1.1 Requirement | Classification | Required Changes | Reason | Risk |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :---: |
| **File & language discovery** | `graphify/detect.py` | Scans repo, classifies code/docs, respects ignore files | Repo ingestion & file listing | **REUSE** | None (via external pkg) | Mature, zero-LLM, multi-language | Low |
| **AST & relation extraction** | `graphify/extract.py`, `graphify/extractors/*`, `*_dispatch.py` | Extracts symbols & `calls`/`imports`/`inherits`/`contains` edges via `tree-sitter` | Persistent AST KG construction | **REUSE** | None (via external pkg) | 40+ languages; tightly coupled internally, best consumed as pinned dep | Medium |
| **Graph schema & assembly** | `graphify/validate.py`, `graphify/build.py` | Validates JSON & builds `nx.Graph`/`nx.MultiGraph` | Persistent KG persistence & validation | **REUSE** | Wrap behind `GraphLox` adapter | Clean NetworkX / `graph.json` boundary | Low |
| **Incremental AST cache & watcher** | `graphify/cache.py`, `graphify/watch.py` | SHA-256 hashing, AST cache v67, file watcher | Persistent graph updates | **REUSE** | Add query-time file hash check in GraphLox | Avoids rebuilding unchanged files | Low |
| **Community clustering** | `graphify/cluster.py`, `_louvain.py` | Leiden/Louvain community partitioning | Not required by ADCO v1.1 core | **OPTIONAL** | None | Useful for visualization/analysis, not ADCO scoring | Low |
| **Document file slicer** | `graphify/file_slice.py` | Splits oversized `.md`/`.txt`/`.pdf` only (`file_slice.py:16` excludes code) | Tier-2 code skeletons & Tier-3 code spans | **EXCLUDE** | Do not use for code | Explicitly excludes source code files | Low |
| **Query scoring & BFS/DFS retrieval** | `graphify/serve.py` (`_score_query`, `_bfs`, `_dfs`, `_subgraph_to_text`) | Fixed-depth BFS + hard hub block + post-hoc `token_budget * 3` truncation | ADCO v1.1 weighted coverage, PPR, soft damping, 1-hop `T3->T2` bundling, exact `Tok <= B` | **REPLACE** | Replace entirely in `graphlox`; keep upstream intact for Baseline Arm 5 | Fundamentally incompatible with ADCO v1.1 optimization | High |
| **Work-memory reflection** | `graphify/reflect.py` | Display-only `.graphify_learning.json` sidecar | Trajectory feedback deferred post-v1.1 | **EXCLUDE** | None | Out of scope for ADCO v1.1 | Low |
| **Terse CLI & PR tools** | `graphify/terse.py`, `graphify/prs.py` | `file:line` CLI + GitHub PR impact | Not part of ADCO v1.1 | **OPTIONAL** | None | `terse.py:13-18` provides useful diagnostic note on call-edge recall | Low |
| **MCP server transport** | `graphify/serve.py` (`serve`, `serve_http`) | Stdio/HTTP MCP exposing Graphify tools | Agent-agnostic MCP adapter for GraphLox | **ADAPT / OPTIONAL** | Build thin GraphLox MCP adapter calling ADCO | Keeps GraphLox tool schema independent of Graphify | Low |
| **Token benchmark** | `graphify/benchmark.py` | 5 hardcoded questions; naive corpus vs `query_graph` char estimate | 7-arm, 12-metric ContextBench + SWE-bench harness | **REPLACE** | Build independent `graphlox` eval harness | Does not measure task success, precision/recall, or billed cost | High |
| **Source-Span & Tier-2 Skeleton Extractor** | *Not present in Graphify* | Missing (`graph.json` only has start line `L<n>`) | Exact `end_line`, byte offsets, Tier-2 AST skeletons, Tier-3 spans, file SHA-256 | **NEW** | Develop independently in `graphlox.slicing` | Mandatory for Tier-2/Tier-3 rendering & span-containment dedup | High |
| **Deterministic Requirement Extractor ($\mathcal{R}$)** | *Not present in Graphify* | Missing | Weighted $\omega_r$, $\mathcal{R}_{\text{match}}$, `[UNRESOLVED_EXPLICIT_REQUIREMENT]` | **NEW** | Develop independently in `graphlox.requirements` | Core ADCO v1.1 component | Medium |
| **ADCO v1.1 Optimizer & MILP Oracle** | *Not present in Graphify* | Missing | $F(S)$, $\Delta F$, 1-hop `T3->T2` bundles, best-of-two, 6-step budget fallback, HiGHS MILP | **NEW** | Develop independently in `graphlox.adco` | Primary GraphLox research contribution | High |
| **Two-Zone Cache-Aware Assembler** | *Not present in Graphify* | Missing | Zone 1 stable prefix + Zone 2 delta + stale-hash invalidation + `Tok(Render) <= B` | **NEW** | Develop independently in `graphlox.assembly` | Core ADCO v1.1 UDD-1 component | Medium |

---

## 3. Task 4 — Tier-2 & Source-Span Feasibility Audit

Direct inspection of `worked/httpx/graph.json` (lines 1–80) and `graphify/extract.py` (lines 1010, 1098, 1181, 1378, 1438, 1503, 1920, 2112) confirms:

| Required Attribute | In Graphify `graph.json`? | Evidence |
| :--- | :---: | :--- |
| Start line | **Yes** | `"source_location": "L16"` (`extract.py:1010`, `worked/httpx/graph.json:18`) |
| End line | **No** | Not emitted on nodes |
| Start / End byte offset | **No** | Used transiently inside `extract.py:2222`, discarded before JSON export |
| Function signature / Class header | **No** | Only short `label` (e.g., `"._build_request()"`) is stored |
| Import declarations (exact lines) | **No** | Represented as `imports` edges, not verbatim import lines |
| Enclosing class info | **Partial** | Encoded via `method` / `contains` graph edges, not as a node field |
| Source-file SHA-256 hash | **No** (in `graph.json`) | Stored in `.graphify_cache/`, not stamped on `graph.json` nodes |
| Stable symbol IDs | **Yes** | Path-qualified `id` (e.g., `"client_baseclient_build_request"`) |

### Minimum Independent GraphLox Source-Span & Skeleton Layer (`graphlox.slicing`)
- **Data Model (`SymbolSpan`):** `node_id: str`, `source_file: str`, `language: str`, `start_line: int`, `end_line: int`, `start_byte: int`, `end_byte: int`, `file_sha256: str`, `enclosing_node_id: str | None`, `tier1_summary: str`, `tier2_signature: str`, `tier3_full_code: str`, `import_lines: tuple[str, ...]`.
- **Operations:** Given `(repo_root, node.source_file, start_line, node.label)`, parse file once (cached per `(source_file, file_sha256)`) using `tree-sitter`, locate AST node at `start_line`, extract exact `[start_byte, end_byte]` for Tier 3, elide body node (`...`) while keeping decorators/header/type annotations/docstring for Tier 2, and compute span-containment intervals for hard deduplication.
- **Language Compatibility & Effort:** Phase 1 targets **Python** first (matching SWE-bench Lite/Verified), then extends to TypeScript/JavaScript/Go/Java (matching ContextBench's 8 languages) via small per-language AST body-field configs (~200–300 LOC total for core + Python).
- **Failure Cases & Testing:** Decorated functions (start line may point to decorator vs. `def`), syntax-error files, multi-line signatures, overloaded stubs (`@overload`), and stale line shifts after edits. Requires unit tests covering exact byte round-trip, span-containment accuracy, and fallback to line-window slicing on parse errors.

---

## 4. Task 5 — Licensing & Legal Compliance Audit

Inspected root `LICENSE`, `LICENSE-MIT`, `NOTICE`, `pyproject.toml`, `graphify/pi/package.json`, `graphify/_louvain.py`, `graphify/_minhash.py`, and scanned `graphify/` for copyright/SPDX/vendored notices.

### Component-Level Licensing Table

| Component | Source Path | Licence | Copyright Holder | Required Notices | Reuse Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Graphify core Python library** | `graphify/*.py`, `graphify/extractors/*`, `graphify/exporters/*` | **Apache-2.0** (with pre-relicensing portions under **MIT**) | Safi Shamsi and the Graphify contributors (2026) | Preserve `LICENSE`, `LICENSE-MIT`, `NOTICE`; if modified & redistributed, add prominent change notices per Apache-2.0 §4(b) | **Compliant (External Dependency Recommended)** |
| **Louvain & MinHash helpers** | `graphify/_louvain.py`, `graphify/_minhash.py` | **Apache-2.0** (clean-room ports, no third-party header) | Graphify contributors | Covered by repo `LICENSE` & `NOTICE` | **Compliant (via external dep)** |
| **Pi plugin manifest** | `graphify/pi/package.json` | **Apache-2.0** (`package.json:5`) | Graphify contributors | Preserve `LICENSE` & `NOTICE` | **Excluded** (not needed) |
| **Core runtime dependencies** | `pyproject.toml:14-54` (`networkx` BSD-3, `numpy` BSD-3, `rapidfuzz` MIT, `pyyaml` MIT, `tree-sitter` & grammars MIT/Apache-2.0) | Permissive (BSD-3 / MIT / Apache-2.0) | Respective upstream authors | Standard dependency attribution on binary/bundle distribution | **Compliant** *(individual grammar licenses to be verified before binary redistribution)* |
| **Optional `graspologic` / `neo4j` / `faster-whisper`** | `pyproject.toml:75-145` | Mixed (MIT / Apache-2.0 / etc.) | Respective upstream authors | Not needed for GraphLox core | **Excluded from v1** |

### Key Compliance Obligations
- **Apache-2.0 (§4):** Preserve copyright, license, and `NOTICE` files; mark any modified files prominently if source is adapted; includes explicit patent grant and patent-litigation termination (§3).
- **MIT (`LICENSE-MIT`):** Preserve copyright and permission notice in copies/substantial portions.
- **No endorsement:** GraphLox must not imply endorsement by Graphify or Graphify Labs.
- **`THIRD_PARTY_NOTICES` decision:** No Graphify code is copied or installed in Phase 1.0, so `THIRD_PARTY_NOTICES` is **not** created with speculative entries yet; it will be added in Phase 1.1 immediately upon adding `graphifyy` as a pinned dependency.

---

## 5. Task 7 — Foundation Strategy Comparison & Weighted Decision Matrix

### Strategies Evaluated
- **Strategy A — Direct Graphify Fork:** Fork Graphify and modify internally.
- **Strategy B — Graphify as a Pinned External Dependency (Behind Internal Adapter):** Depend on `graphifyy` (pinned to commit/version) via a thin `GraphLox` adapter (`graphlox.graph.graphify_adapter`), keeping ADCO, slicing, assembly, and evaluation 100% independent.
- **Strategy C — Selective Infrastructure Adaptation:** Copy/vendor `extract.py`, `build.py`, `cache.py` into `src/graphlox/` and maintain them internally.

### Weighted Decision Matrix (Scale 1–5; Higher = Better)

Weights are justified by GraphLox's primary research goals: **research independence & reproducibility** (highest), **ability to replace retrieval cleanly**, and **low maintenance/licensing friction**.

| Criterion | Weight | Strategy A (Fork) | Strategy B (Pinned Dep + Adapter) | Strategy C (Selective Copy) |
| :--- | :---: | :---: | :---: | :---: |
| Research independence | 20% | 1 (0.20) | **5 (1.00)** | 3 (0.60) |
| Ability to replace retrieval algorithms | 15% | 2 (0.30) | **5 (0.75)** | 4 (0.60) |
| Experiment reproducibility (incl. unmodified Baseline Arm 5) | 15% | 2 (0.30) | **5 (0.75)** | 3 (0.45) |
| Licensing & attribution simplicity | 10% | 3 (0.30) | **5 (0.50)** | 3 (0.30) |
| Maintenance burden | 10% | 1 (0.10) | **4 (0.40)** | 2 (0.20) |
| Upstream update compatibility | 5% | 1 (0.05) | **4 (0.20)** | 2 (0.10) |
| Implementation effort (time to Phase 1 experiments) | 10% | 3 (0.30) | **5 (0.50)** | 2 (0.20) |
| Low risk of inheriting incompatible assumptions | 10% | 1 (0.10) | **5 (0.50)** | 3 (0.30) |
| Long-term extensibility | 5% | 2 (0.10) | **5 (0.25)** | 4 (0.20) |
| **Weighted Total** | **100%** | **1.75 / 5.00** | **4.85 / 5.00** | **2.95 / 5.00** |

### Selected Recommendation: **Strategy B — Graphify as a Pinned External Dependency Behind an Internal Adapter**
1. **Apples-to-apples Baseline Arm 5:** Depending on unmodified `graphifyy` guarantees Graphify's `query_graph` runs verbatim alongside ADCO v1.1 on the exact same `graph.json`.
2. **Clean Separation:** Graphify's `extract.py` (15.7k LOC) is tightly coupled to 40+ internal modules; consuming it as a pinned dependency behind `KnowledgeGraphAdapter` avoids vendoring bloat and Apache-2.0 §4(b) per-file modification tracking.
3. **Swap-out Seam:** Because ADCO v1.1 only reads GraphLox's internal `CodeGraph` data model, Graphify can be replaced in the future with zero changes to ADCO.

---

## 6. Foundation Reset Addendum (2026-12-14) — Strategy B Superseded by Strategy D

> **Decision Update:** Following architectural review of Phase 1.0, the **Strategy B** recommendation in Section 5 above has been **superseded** by **Strategy D — Independent GraphLox Architecture with Reference-Guided Engineering** in [docs/decisions/ADR-001-graphify-foundation.md](../docs/decisions/ADR-001-graphify-foundation.md) and [docs/architecture.md](../docs/architecture.md).

### Why Strategy B Was Superseded
1. **Architectural & Research Ownership:** GraphLox must be an independent research framework with its own canonical data models, ingestion pipeline, and knowledge graph—not a Graphify wrapper or runtime-dependent application.
2. **Native Fit for ADCO v1.1:** As Section 3 proved, Graphify's `graph.json` lacks `end_line`, byte offsets, Tier-2 skeletons, and per-node file hashes. Building GraphLox's own ingestion/slicing pipeline extracts both structural edges and exact `SymbolSpan` / Tier 1–3 representations natively in a single pass.
3. **Clean Baseline Isolation:** GraphLox core (`src/graphlox/`) must run with zero dependency on Graphify.

### Which Findings from This Audit Remain Useful
- **Source-Span & Tier-2 Requirements (§3):** Directly informed GraphLox's canonical `SymbolSpan` data model (`docs/architecture.md` §3).
- **Static Call-Edge Pitfalls (`terse.py:13-18`):** Highlights known static-analysis blind spots to test explicitly in GraphLox's own Python resolver.
- **Licensing Audit (§4):** Documents upstream Apache-2.0 / MIT / `NOTICE` obligations for running Graphify strictly as an **optional, separately installed, version-pinned external comparison baseline** isolated under `experiments/baselines/` (Baseline Arm 5).
