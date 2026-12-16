# ADR-001: Independent GraphLox Architecture with Reference-Guided Engineering

## 1. Title
ADR-001: Independent GraphLox Architecture with Reference-Guided Engineering

## 2. Status
**Proposed — Awaiting User Approval** *(Supersedes the earlier Phase 1.0 Strategy B proposal)*

## 3. Date
2026-12-14

## 4. Context
GraphLox is an independent research and software engineering framework titled *GraphLox: An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*. Its active research method, **ADCO v1.1** (*Adaptive Dependency-aware Context Optimization*, frozen in `research/15_adco_v1_1_specification.md` and audited in `research/16_adco_v1_1_final_consistency_audit.md`), investigates how to select compact, dependency-preserving repository evidence under strict token budgets.

During Phase 1.0 (`research/17_graphify_foundation_assessment.md`), we audited an existing open-source project (Graphify) and initially proposed using it as a pinned external runtime dependency (Strategy B). Upon architectural review, we determined that coupling GraphLox's core repository ingestion and knowledge-graph runtime to another project compromises architectural ownership, forces workarounds around missing source-span/skeleton primitives, and risks tying GraphLox's evolution to external design assumptions.

## 5. GraphLox Research Objectives
1. Independently engineer a clean, reproducible repository knowledge graph tailored to ADCO v1.1's exact requirements (exact line/byte spans, Tier 1/2/3 representations, span-containment tracking, provenance confidence, and file-hash freshness).
2. Rigorously evaluate ADCO v1.1 across 7 experimental arms and 12 normalized metrics on ContextBench and SWE-bench Lite/Verified.
3. Maintain full scientific and architectural independence so GraphLox is unmistakably an original research framework rather than a fork, wrapper, or derivative application of another repository.

## 6. Architectural Independence Requirements
GraphLox MUST:
- Own and independently develop all 14 core capabilities: repository discovery/ingestion, multi-language parsing, symbol extraction/resolution, knowledge graph construction, canonical graph schema, source-span extraction, Tier 1/2/3 representations, candidate generation/ranking, ADCO v1.1 optimization, dependency-aware selection, token-budget enforcement, Two-Zone context assembly, agent integration interfaces, and the evaluation harness.
- Operate completely without Graphify (or any other external KG application) installed or available.
- Define its own canonical data models, module boundaries, and public APIs.

## 7. Engineering Reference Policy
Existing open-source repositories (such as Graphify, Aider, RepoGraph, or LocAgent) may be studied privately as **engineering references** when solving difficult engineering problems (e.g., cross-file symbol resolution, incremental file hashing, cache invalidation, or AST edge cases). Mandatory rules:
1. **Do not copy source files or entire modules.**
2. **Do not reproduce another project's internal architecture merely by renaming its modules.**
3. **Do not import another project's private classes or functions in GraphLox core.**
4. **Do not introduce a mandatory runtime dependency on an engineering reference project.**
5. **Develop GraphLox-specific abstractions and interfaces driven by ADCO v1.1 requirements.**
6. **Preserve full attribution and license compliance** whenever any actual third-party library or licensed material is used, and never misrepresent provenance.

## 8. Independent Implementation Strategy (Strategy D)
Adopt **Strategy D — Independent GraphLox Architecture with Reference-Guided Engineering**:
- Build GraphLox's 8-layer modular Python architecture (`src/graphlox/` + `experiments/`, defined in `docs/architecture.md`) from first principles using independently selected, general-purpose third-party libraries.
- Start Phase 1.1 with **Python** as the primary target language (directly supporting SWE-bench Lite/Verified and Python subsets of ContextBench), designing clean language-extensible interfaces so additional languages (TypeScript, JavaScript, Go, Java, etc.) can be added incrementally without architectural churn.
- Retain Graphify strictly as an **optional, separately installed, version-pinned external comparison baseline** isolated under `experiments/baselines/` so GraphLox core functions with zero dependency on it.

## 9. Technology Selection Principles
GraphLox selects individual general-purpose libraries (never inheriting another project's stack automatically) based on six criteria:
1. **Technical suitability** for ADCO v1.1 requirements.
2. **Maintenance status** and community health.
3. **License compatibility** (verified individually; permissive ≠ automatically compatible).
4. **Cross-platform & Python 3.11+ compatibility.**
5. **Performance** (parse latency, memoized tokenization, MILP solve speed).
6. **Reproducibility** (deterministic outputs, lockable versions).

*(See `docs/architecture.md` §4 for the full technology evaluation table.)*

## 10. Alternatives Considered
- **Strategy A — Direct Fork:** Fork an existing repository and modify it internally.
- **Strategy B — Pinned External Runtime Dependency:** Depend on an existing repository package (`graphifyy`) at runtime behind an internal adapter *(earlier Phase 1.0 proposal, now superseded)*.
- **Strategy C — Selective Source Copying / Adaptation:** Copy and adapt modules from an existing repository into `src/graphlox/`.
- **Strategy D — Independent Architecture with Reference-Guided Engineering:** Independently build GraphLox's own architecture, data models, and implementation using independently selected libraries *(Selected)*.

## 11. Weighted Decision Matrix
*(Scale 1–5, higher is better. Weights reflect GraphLox's primary goals: architectural ownership, native fit for ADCO v1.1's span/tier model, and long-term research flexibility.)*

| Criterion | Weight | Strategy A (Fork) | Strategy B (Runtime Dep) | Strategy C (Copy/Adapt) | Strategy D (Independent) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Architectural & research ownership | 25% | 1 (0.25) | 3 (0.75) | 2 (0.50) | **5 (1.25)** |
| Native fit for ADCO v1.1 (spans, tiers, freshness) | 20% | 2 (0.40) | 3 (0.60) | 3 (0.60) | **5 (1.00)** |
| Long-term extensibility & zero external coupling | 15% | 1 (0.15) | 3 (0.45) | 2 (0.30) | **5 (0.75)** |
| Licensing & IP clarity | 15% | 2 (0.30) | 4 (0.60) | 2 (0.30) | **5 (0.75)** |
| Experiment reproducibility & baseline isolation | 10% | 1 (0.10) | 4 (0.40) | 3 (0.30) | **5 (0.50)** |
| Initial implementation speed (Phase 1.1) | 10% | 4 (0.40) | **5 (0.50)** | 3 (0.30) | 3 (0.30) |
| Maintenance simplicity (long-term) | 5% | 1 (0.05) | 3 (0.15) | 2 (0.10) | **4 (0.20)** |
| **Weighted Total** | **100%** | **1.65 / 5.00** | **3.45 / 5.00** | **2.40 / 5.00** | **4.75 / 5.00** |

**Why Strategy D wins:** Although Strategy B offers slightly faster initial setup for 40+ languages, Strategy D decisively leads on architectural ownership, native support for ADCO v1.1's exact `SymbolSpan` / Tier 1–3 data model (eliminating dual-parsing workarounds), IP/licensing clarity, and clean isolation between GraphLox core and external experimental baselines.

## 12. Independent GraphLox Architecture
8-layer modular Python package documented in [docs/architecture.md](../architecture.md):
- **Layer A (`src/graphlox/ingestion/`):** Repository scanning, language detection, AST parsing, symbol extraction & cross-file resolution, incremental updates.
- **Layer B (`src/graphlox/graph/`):** Canonical `CodeGraph` schema, construction, validation, persistence, querying, versioning.
- **Layer C (`src/graphlox/slicing/`):** Exact source spans, byte offsets, Tier 1/2/3 representations, SHA-256 verification, span-containment deduplication.
- **Layer D (`src/graphlox/candidates/`):** Deterministic requirement extraction ($\mathcal{R}, \omega_r$), BM25/trigram relevance, fixed-seed PPR, soft-damped expansion.
- **Layer E (`src/graphlox/adco/`):** Frozen ADCO v1.1 optimizer + optional offline MILP oracle.
- **Layer F (`src/graphlox/assembly/`):** Two-Zone cache-aware renderer, stale-hash invalidation, authoritative `Tok(Render) <= B` 6-step fallback.
- **Layer G (`src/graphlox/integrations/`):** Agent-agnostic Python API, CLI, optional MCP adapter.
- **Layer H (`experiments/`):** 7-arm benchmark runners (with optional, isolated external baselines), 12 normalized metrics, repo-disjoint splits.

## 13. Source-Code Ownership Boundaries
- `src/graphlox/`: 100% original GraphLox code; zero imports of Graphify or any other external KG application.
- `experiments/baselines/`: Optional comparison adapters (e.g., Aider-style RepoMap, PACMS-style flat selector, optional separately installed Graphify baseline). Failure or absence of an optional external baseline must never break `src/graphlox/`.

## 14. Third-Party Dependency Policy
- Every library added to `pyproject.toml` must pass the 6-point evaluation in Section 9 before installation.
- Heavy or experiment-only tools (e.g., MILP solver, MCP SDK, benchmark harnesses, optional external baselines) must live in `[project.optional-dependencies]`, never bloating core runtime requirements.
- Exact versions are locked in experiment manifests for reproducibility.

## 15. Licensing and Attribution Policy
1. **GraphLox Outbound License:** **Apache License 2.0** is proposed *(explicitly pending user approval; `LICENSE` remains a decision placeholder until approved)*.
2. **Third-Party Libraries:** Each dependency's license is verified individually before adoption; permissive licenses are still checked for notice, patent, and binary-redistribution clauses.
3. **No Speculative Notices:** `THIRD_PARTY_NOTICES` will **not** be created until actual third-party libraries or redistributed materials are added in Phase 1.1+.
4. **External Baselines:** Any separately installed experimental baseline (such as Graphify) retains its own upstream license/NOTICE obligations outside GraphLox's core distribution.
5. **Contributions:** Future external contributions will require clear provenance and license compatibility with the approved outbound license.

## 16. Consequences
- **Positive:** Complete architectural ownership; native single-pass AST extraction of both graph edges and exact `SymbolSpan`/Tier-2 skeletons (avoiding Graphify's missing-span limitation); cleanest possible IP/licensing posture; true baseline isolation.
- **Negative:** GraphLox must implement and maintain its own symbol/reference resolver (mitigated by scoping Phase 1.1 cleanly to Python first, then expanding language-by-language as needed for ContextBench).

## 17. Risks and Mitigations
- **Risk:** Cross-file symbol resolution edge cases in Python (dynamic imports, re-exports, decorators, overloads). *Mitigation:* Build a targeted, well-tested Python AST resolver first using `tree-sitter-python` + comprehensive unit tests, measuring edge recall explicitly on ContextBench.
- **Risk:** Multi-language scope creep delaying ADCO v1.1 experiments. *Mitigation:* Gate Phase 1.1 strictly on Python (SWE-bench Lite/Verified + ContextBench Python subset); add TypeScript/Go/Java only after core ADCO v1.1 validation passes.
- **Risk:** Comparing against external baselines reproducibly. *Mitigation:* Pin exact versions/commits of optional external baselines in `experiments/baselines/` manifests.

## 18. Deferred Decisions
- **ADR-002 (Pending):** Final library selections & pinned versions for Phase 1.1 (`tree-sitter`, `networkx` vs. alternatives, SQLite vs. JSON persistence, `tiktoken`, `scipy`/HiGHS).
- **ADR-003 (Pending):** Benchmark operational setup (SWE-bench Lite/Verified Docker harness + ContextBench repository-disjoint split manifest).
- **Post-v1.1:** Additional language extractors beyond Python; optional MCP server; historical co-edit edges (`Stratum` limitation); trajectory feedback priors.

## 19. Conditions Required Before Phase 1.1 Implementation
1. Explicit user approval of this revised **ADR-001 (Strategy D)**.
2. User confirmation of GraphLox's outbound license (`Apache-2.0` proposed) to replace the `LICENSE` placeholder.
3. Confirmation of Phase 1.1 initial language scope (**Python-first** recommended) and approval to draft `ADR-002` (concrete library selections).
