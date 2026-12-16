# 06 — Proposed Methodology

> **Phase 0.5.1 Update (2026-12-14):** Standardized metric count to **12 Core Metrics** (separating `cache_creation_tokens` from `cache_read_tokens`) and added provider telemetry normalization rules per `16_adco_v1_1_final_consistency_audit.md`. Original Phase 0.0 arms are preserved within the expanded 7-arm set.

## 1. Comparison Arms (7 Arms)

1. **Native Coding Agent:** Standard coding agent operating with native `grep`/`read`/`list` tools and no external knowledge graph.
2. **Conventional Retrieval:** Coding agent augmented with standard BM25 or dense chunk retrieval.
3. **Aider-Style RepoMap Baseline:** Tree-sitter AST signatures + Personalized PageRank + binary-search token budgeting (`aider/repomap.py`).
4. **PACMS-Style Flat Budgeted Selector:** Monotone submodular coverage selection under budget $B$ without mandatory dependency bundling (`arXiv:2606.20047`).
5. **Graphify Upstream Baseline:** Coding agent augmented with Graphify's `query_graph` (fixed-depth BFS + post-hoc `char_budget`).
6. **ADCO v1.1 (Proposed):** Coding agent augmented with GraphLox's ADCO v1.1 (including Two-Zone Append-Only Prefix vs. Fresh-Render cache comparison).
7. **ADCO Ablations:** (A) w/o mandatory `Tier 3 -> Tier 2` bundling, (B) w/o utility-per-token selection, (C) w/o adaptive expansion, (D) unweighted PPR baseline, (E) offline ILP exact oracle ($|C| \le 100$).

## 2. Evaluation Metrics (12 Core Metrics)

1. **Task success:** Issue-resolution rate on SWE-bench Lite / Verified.
2. **Test pass rate:** Percentage of repository evaluation tests passing after agent edits.
3. **Uncached input tokens:** Prompt tokens processed without prompt-cache hits.
4. **Cache-creation tokens:** Prompt tokens written into provider prompt cache.
5. **Cache-read tokens:** Prompt tokens served from provider prompt cache.
6. **Output tokens:** Total completion tokens generated.
7. **Total billed cost:** End-to-end provider-billed inference cost (USD) under uniform pricing (`arXiv:2607.12161`).
8. **Agent turns:** Total LLM round-trips per task.
9. **Retrieval latency:** Wall-clock time spent querying, scoring, and slicing context.
10. **Context precision and recall:** ContextBench (`arXiv:2602.05892`) Precision, Recall, F1, Efficiency, and Usage Drop.
11. **Dependency completeness:** Percentage of mandatory 1-hop `Tier 3 -> Tier 2` dependencies satisfied without omission.
12. **Token-budget compliance:** Percentage of retrieval calls strictly satisfying `Tok(Render) <= B`.

> **Provider Telemetry Normalization:** Cache-read tokens are **not** automatically additive to reported input tokens across providers (e.g., Anthropic reports `input_tokens` excluding cache creation/reads, whereas OpenAI reports `prompt_tokens` inclusive of `cached_tokens`). The evaluation harness must normalize all provider responses into canonical `{uncached_input, cache_creation, cache_read, output}` before computing billed USD.

## 3. Controlled Conditions & Anti-Leakage Rules

- **Repository-Disjoint Calibration:** Any weight calibration on ContextBench must use strictly disjoint repositories between validation and test splits.
- **Identical Controls:** Identical pinned Git commits, identical task prompts, identical LLM/temperature/turn limits, identical tokenizer, and repeated runs with statistical significance testing.
