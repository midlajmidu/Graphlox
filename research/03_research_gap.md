# 03 — Research Gap & Candidate Directions

> **Phase 0.2 Update (2026-12-14):** Candidate directions below have been validated against the 7 core papers, 2025–2026 literature (`arXiv:2507.19942`, `arXiv:2508.21433`, `arXiv:2607.12161`), and the Graphify source audit (`research/11_graphify_architecture_audit.md`, `research/12_research_gap_validation.md`). Original Phase 0.0 descriptions are preserved below with updated status tags.

---

## 1. Task-Aware Evidence Selection *(Refined — Supporting/Co-Component)*
- **Original idea:** Investigate how task intent (e.g., bug localization, refactoring, test generation) should shape which node types, edge types, and code granularities are prioritized during retrieval.
- **Phase 0.2 status:** Retained as part of the combined optimization objective; Graphify only provides `demote_docs` and `context_filter`.

## 2. Token-Budget-Constrained Retrieval *(Validated — Primary Contribution)*
- **Original idea:** Investigate explicit knapsack-style or utility-per-token selection strategies that maximize expected task relevance within a strict token ceiling.
- **Phase 0.2 status:** **Strong Primary Contribution.** Neither Graphify (post-hoc `char_budget` with 4–6x edge overruns) nor the 7 reviewed papers perform utility-per-token subgraph optimization over repository code KGs.

## 3. Adaptive Graph Expansion *(Refined — Supporting Feature)*
- **Original idea:** Investigate iterative, demand-driven neighborhood expansion (e.g., expanding 1-hop or 2-hop dependencies only when initial evidence is insufficient) rather than fixed-depth subgraph extraction.
- **Phase 0.2 status:** Retained as a co-component of utility-per-token selection (stopping on marginal utility / budget exhaustion rather than fixed `depth=3`).

## 4. Dependency-Preserving Context Selection *(Validated — Primary Contribution)*
- **Original idea:** Investigate how to preserve minimal structural invariants (e.g., function signatures, type definitions, imports, or caller/callee contracts) when pruning or summarizing code blocks.
- **Phase 0.2 status:** **Strong Primary Contribution.** Extends GraphCoder's single-turn CFG/CDG/DDG slicing to multi-turn agentic issue resolution; directly addresses `arXiv:2607.12161` by preventing missing edit anchors/dependencies that cause extra agent turns.

## 5. Evidence Usefulness Feedback *(Refined — Secondary/Supporting)*
- **Original idea:** Investigate lightweight feedback signals from agent trajectories (e.g., whether retrieved symbols were actually referenced or edited) to refine subsequent retrieval turns.
- **Phase 0.2 status:** **Secondary / Supporting.** Trajectory-history pruning is already addressed by AgentDiet (`arXiv:2509.23586`) and Observation Masking (`arXiv:2508.21433`). Graphify's `reflect.py` implements a display-only sidecar. Using trajectory signals as active graph-ranking priors remains a secondary extension.

## 6. Stale-Context Prevention *(Superseded as Primary Novelty — Engineering Hygiene)*
- **Original idea:** Investigate incremental graph synchronization and invalidation mechanisms so that agent edits during multi-turn sessions do not leave the knowledge graph out of date.
- **Phase 0.2 status:** **Supporting Engineering Feature.** Graphify (`cache.py`, `watch.py`) already solves most incremental AST invalidation; query-time hash checking is engineering hygiene rather than academic novelty.
