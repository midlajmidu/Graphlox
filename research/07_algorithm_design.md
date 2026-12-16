# 07 — Algorithm Design

> **Phase 0.5 Update (2026-12-14):** Following the Phase 0.4 technical review ([14_adco_technical_review.md](14_adco_technical_review.md)), ADCO v1.0 ([13_adco_algorithm_design.md](13_adco_algorithm_design.md)) has been revised and frozen as **ADCO v1.1** in [15_adco_v1_1_specification.md](15_adco_v1_1_specification.md). All earlier Phase 0.0 and Phase 0.3 proposals are preserved below for traceability.  
> **Status:** ADCO v1.1 Design Frozen — **Not implemented yet**.

---

## Phase 0.5 Frozen Specification: ADCO v1.1 (Active)

See [15_adco_v1_1_specification.md](15_adco_v1_1_specification.md) for the authoritative frozen specification. Key fixes over v1.0:
- Single authoritative monotone objective $F(S)$ with exact marginal gain $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$ (zero tier-upgrade double-counting).
- Strictly 1-hop mandatory dependency constraints (`Tier 3 full_code -> Tier 2 signature`; no transitive cascade).
- Hard span-containment deduplication + fixed-seed PPR $s_{\text{dep}}(v \mid C_0)$ (no quadratic non-monotone penalty or supermodular drift).
- Best-of-two / Tier-3 anchor safeguard + memoized newline-isolated block tokenization + final `Tok(Render) <= B` check.
- Soft degree damping $1/\log_2(2+\deg)$ + `has_code_tier3` stopping guard.
- Resolved **UDD-1** (Two-Zone Cache-Aware Context Assembly) and **UDD-2** (Deterministic non-LLM requirement extractor $\mathcal{R}$).

---

## Phase 0.3 Formal Specification: ADCO v1.0 *(Superseded — Preserved)*

See [13_adco_algorithm_design.md](13_adco_algorithm_design.md) for the complete formal specification, including:

1. **Three Core Mechanisms (ADCO v1):**
   - **Dependency-Aware Evidence Selection:** Task-conditioned mandatory vs. optional dependency partitioning ($E_{\text{mand}}, E_{\text{opt}}$) with three representation tiers (`full_code`, `signature`, `summary`) and deterministic 3-step graceful degradation under budget conflict.
   - **Token-Budget-Constrained Optimization:** Pre-render multiple-choice / dependency-constrained optimization using exact tokenizer counts $\text{Tok}(\cdot)$ and Bundle-Aware Marginal Greedy selection (with exact ILP reserved as an offline upper-bound oracle).
   - **Adaptive Graph Expansion & Stopping:** Compact seed selection followed by hub-guarded, edge-filtered 1-hop expansion terminated by four explicit measurable criteria (coverage sufficiency, marginal utility floor, budget exhaustion, and depth/iteration cap).
2. **Deferred Future Extension:** Trajectory-level evidence usefulness feedback (originally Item 7 below) is explicitly deferred to a post-v1 extension so v1 isolates the core budgeted dependency-preserving graph optimizer.
3. **Key Changes from Phase 0.0 Concept:**
   - Replaced informal "knapsack-style" language with an exact binary/tiered formulation and explicit analysis showing why mandatory dependencies break pure monotone submodularity (no invented approximation guarantees).
   - Added weight calibration protocol (held-out ContextBench validation split + sensitivity analysis) to avoid arbitrary constants.
   - Added explicit prompt-cache stability (`UDD-1`) and end-to-end cost metrics informed by `arXiv:2607.12161`.

---

## Phase 0.0 Conceptual Outline *(Preserved Historical Proposal)*

This section preserves the original Phase 0.0 conceptual stages prior to formalization:

### 1. Task Analysis
- Parse the incoming task description or agent query to identify intent (e.g., bug localization, feature addition, refactoring) and seed entities (files, symbols, error traces).

### 2. Evidence Extraction
- Query the persistent software knowledge graph for candidate nodes (files, classes, functions, tests) and structural edges (calls, imports, inheritance, references).

### 3. Evidence Ranking
- Score candidate evidence units using a combination of structural proximity, task relevance, and estimated utility.

### 4. Token-Budget Selection
- Select a subset of ranked evidence units subject to a strict token budget \(B\), balancing relevance against token cost.

### 5. Adaptive Graph Expansion
- When initial evidence is insufficient or ambiguous, selectively expand high-utility neighbors rather than loading entire subgraphs upfront.

### 6. Stopping Criteria
- Define clear termination conditions based on token budget exhaustion, marginal utility thresholds, or coverage of required dependencies.

### 7. Evidence Feedback *(Deferred to Post-v1 Extension in Phase 0.3)*
- Incorporate lightweight trajectory feedback (e.g., which retrieved symbols were actually inspected or edited) to refine subsequent retrieval turns.
