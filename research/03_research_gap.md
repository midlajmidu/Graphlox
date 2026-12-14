# 03 — Research Gap & Candidate Directions

> **Note:** The directions below are **candidate research directions** for investigation. None are claimed as confirmed novel contributions prior to completing the full literature verification and baseline experiments.

---

## 1. Task-Aware Evidence Selection
Investigate how task intent (e.g., bug localization, refactoring, test generation) should shape which node types, edge types, and code granularities are prioritized during retrieval.

## 2. Token-Budget-Constrained Retrieval
Investigate explicit knapsack-style or utility-per-token selection strategies that maximize expected task relevance within a strict token ceiling.

## 3. Adaptive Graph Expansion
Investigate iterative, demand-driven neighborhood expansion (e.g., expanding 1-hop or 2-hop dependencies only when initial evidence is insufficient) rather than fixed-depth subgraph extraction.

## 4. Dependency-Preserving Context Selection
Investigate how to preserve minimal structural invariants (e.g., function signatures, type definitions, imports, or caller/callee contracts) when pruning or summarizing code blocks.

## 5. Evidence Usefulness Feedback
Investigate lightweight feedback signals from agent trajectories (e.g., whether retrieved symbols were actually referenced or edited) to refine subsequent retrieval turns.

## 6. Stale-Context Prevention
Investigate incremental graph synchronization and invalidation mechanisms so that agent edits during multi-turn sessions do not leave the knowledge graph out of date.
