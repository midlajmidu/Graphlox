# 04 — Research Hypothesis

> **Phase 0.2 Update (2026-12-14):** Updated with refined hypothesis and finalized primary research question (`RQ-B`) from `research/12_research_gap_validation.md`. The original Phase 0.0 hypothesis is preserved below for traceability.

---

## Phase 0.0 Working Hypothesis *(Superseded / Refined)*

> A **task-aware, token-budget-constrained context optimization method** operating over a **persistent software knowledge graph** may reduce redundant context consumption while maintaining coding-agent task performance.

*Refinement note:* `arXiv:2607.12161` ("Token Reduction Is Not Cost Reduction") shows that reducing retrieved tokens alone can *increase* end-to-end cost if it breaks prompt caching or triggers extra turns. Therefore, Phase 0.2 refines the hypothesis to target **dependency-preserving** selection and **success-adjusted end-to-end cost**.

---

## Phase 0.2 Working Hypothesis *(Active — Provisional)*

A **task-aware, dependency-preserving, utility-per-token context selection method** operating over a **persistent repository knowledge graph** reduces **end-to-end success-adjusted inference cost** (input + cache-read + output tokens and exploration turns) and improves **context precision/recall** while maintaining or improving **issue-resolution rates**, compared to native agent exploration, conventional RAG, and fixed-depth graph retrieval (Graphify).

## Finalized Primary Research Question (`RQ-B`)

> Does task-aware, dependency-preserving, token-budget-constrained context selection over a persistent repository knowledge graph reduce end-to-end success-adjusted inference cost (input + cache-read + output tokens and agent turns) while maintaining or improving issue-resolution rate on SWE-bench Lite/Verified and context precision/recall on ContextBench compared to native agent exploration, conventional RAG, and Graphify's fixed-depth retrieval?

## Null Hypothesis (For Experimental Testing)

Operating a task-aware, dependency-preserving, utility-per-token context optimizer over a persistent repository knowledge graph yields no statistically significant reduction in end-to-end success-adjusted cost or context usage-drop—or degrades issue-resolution rate—compared to native exploration, conventional RAG, and Graphify's fixed-depth retrieval under identical model, task, and budget conditions.
