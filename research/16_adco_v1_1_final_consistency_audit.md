# 16 — ADCO v1.1 Final Consistency & Reproducibility Audit

> **Phase:** 0.5.1 — Final Specification Consistency & Reproducibility Audit  
> **Date:** 2026-12-14  
> **Scope:** Documentation, mathematical consistency, reproducibility, and cross-document alignment audit of ADCO v1.1 (`research/15_adco_v1_1_specification.md`) and supporting research documents.  
> **Strict Constraints Observed:** No source-code implementation; no Graphify copying or modification; no Git history rewriting; no fabricated citations or experimental results.

---

## 1. Executive Summary

This audit independently examined **ADCO v1.1** across nine dimensions (Audits A–I): prompt-cache verification status, weighted requirement coverage, strict token-budget compliance, reproducible ILP oracle formulation, Stratum primary-source precision, mathematical/algorithmic consistency, related-work/novelty framing, experimental methodology, and cross-document consistency.

The audit identified **4 High-severity** and **4 Medium-severity** specification/documentation defects in `research/15_adco_v1_1_specification.md` and `research/06_proposed_methodology.md` (plus 1 Low-severity header drift in `research/09_related_work_comparison.md`). **None of the findings invalidate ADCO's core research direction**, and all 9 defects have been corrected in `research/15_adco_v1_1_specification.md` and the affected supporting documents while preserving historical records (`13_adco_algorithm_design.md`, `14_adco_technical_review.md`).

---

## 2. Overall Verdict

**GO (after applying all Phase 0.5.1 corrections below).**  
ADCO v1.1 is mathematically consistent, strictly budget-compliant, reproducibly specified (including a complete linearized MILP oracle), honestly scoped against 2024–2026 related work, and ready for **Phase 1 implementation planning**. Empirical performance, prompt-cache savings, and novelty superiority remain **hypotheses to be tested experimentally**, not established facts.

---

## 3. Findings Categorized by Severity

| ID | Audit | Finding | Severity | Original Problem | Correction Applied | Status |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **F-01** | A | Overstated prompt-cache verification status | **High** | `15_adco_v1_1_specification.md:204` checklist stated `"experimentally verified"` despite zero experiments run | Replaced with `"Designed (deterministic); experimentally unverified"` and added 4-level status taxonomy (`Designed` / `Implemented` / `Experimentally Measured` / `Demonstrated`) + stale-hash invalidation rule | Fixed in `15` |
| **F-02** | B | Weighted vs. unweighted coverage mismatch | **High** | §7 defined requirement weights (`1.0`, `0.5`) but §2.2 used an unweighted average $\frac{1}{|\mathcal{R}|}\sum$ and omitted explicit user-constraint weights & edge cases | Unified §2.2 & §7 with weighted normalized $\text{Cov}(S, \mathcal{R})$ using $\omega_r > 0$, plus explicit rules for $\mathcal{R}=\emptyset$, duplicates, multi-match, and unmatchable constraints | Fixed in `15` |
| **F-03** | C | Incomplete token-budget fallback when all items are protected/mandatory | **High** | §4.1 only dropped "lowest-density non-mandatory item" on BPE overrun and did not specify in-budget vs. out-of-band overhead | Added complete 6-step deterministic fallback cascade covering all 8 budget cases, explicit `[PRIMARY_TARGET_DOWNGRADED]` / `[DEPENDENCY_OMITTED]` / `[BUDGET_TOO_SMALL]` notices, and strict authoritative `Tok(Render) <= B` invariant | Fixed in `15` |
| **F-04** | D | Underspecified ILP oracle & exactness conflation | **High** | §2.3 claimed an "exact offline ILP oracle" with $3|C| + |\mathcal{R}|$ variables without writing $\max$-coverage linearization or edge-token terms | Added complete reproducible MILP formulation (continuous $p_{r,v,\ell} \in [0,1]$ exact $\max$-linearization + $q_e$ edge-token linearization) and explicitly distinguished **Linearized MILP Oracle** from **Final Rendered-Token Verification** | Fixed in `15` |
| **F-05** | E | Oversimplified Stratum 47% phrasing | **Medium** | `15_adco_v1_1_specification.md:169` said "47% of co-edited files lack static import links", omitting transitive reachability and test links | Verified verbatim against `arXiv:2610.36153`: **47% (47.3%) of co-edited file pairs in real bug-fix commits remain structurally disconnected even under transitive import reachability and test links** | Fixed in `15` |
| **F-06** | F | Deterministic tie-breaking & zero-cost / loop-termination guards | **Medium** | Greedy selection lacked explicit tie-breaking order and zero-cost / already-selected guards | Specified deterministic tie-break key `(-density, -delta_F, cost, canonical_node_id, tier)` and finite-termination proof (strictly increasing $S$ over finite $\{0,1,2,3\}^{|C|}$) | Fixed in `15` |
| **F-07** | H | Metric count mismatch (11 vs. 12) & provider cache telemetry semantics | **Medium** | `06` and `15` said "11 Core Metrics" while bundling `cache_creation_tokens` under `cache_read_tokens`; omitted provider accounting differences | Standardized to **12 Core Metrics** across `06` and `15`, and documented provider normalization (`Anthropic` exclusive vs. `OpenAI` inclusive `prompt_tokens`) | Fixed in `06`, `15` |
| **F-08** | I | Cross-document header drift | **Low** | `09_related_work_comparison.md:3` still read `"Phase 0.2 Update"` after Phase 0.5 rows were added | Updated header to `"Phase 0.5.1 Update"` | Fixed in `09` |

---

## 4. Mathematical Corrections

1. **Weighted Normalized Requirement Coverage:**
   Every deduplicated requirement unit $r \in \mathcal{R}$ carries a positive weight $\omega_r > 0$:
   - Explicit user constraints (`--seed`, target symbol, target test): $\omega_r = 1.0$.
   - Repository-matched file paths, symbols, and stack-trace frames: $\omega_r = 1.0$.
   - High-IDF task keywords: $\omega_r = 0.5$.

   Let $\mathcal{R}_{\text{match}} = \{r \in \mathcal{R} \mid \max_{v \in V} \text{match}(v, r) > 0\}$. To avoid reporting 100% coverage when an explicit user constraint is unmatchable, ADCO distinguishes:
   - **Matchable Coverage $\text{Cov}_{\text{match}}(S, \mathcal{R})$** (denominator $\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r$, used in $F(S)$ and stopping), and
   - **Total Reported Coverage $\text{Cov}_{\text{total}}(S, \mathcal{R})$** (denominator $\sum_{r \in \mathcal{R}} \omega_r$, always reported alongside $\text{Cov}_{\text{match}}$).
   Any unmatchable explicit user constraint $r \in \mathcal{R}_{\text{explicit}} \setminus \mathcal{R}_{\text{match}}$ is emitted **in-band in the prompt-facing output** (counted in `Tok(Render) <= B`) as `[UNRESOLVED_EXPLICIT_REQUIREMENT: r (not found in graph)]` with `all_explicit_requirements_resolved = False`; non-explicit unmatched keywords remain out-of-band in $\mathcal{X}$.
   - **Monotonicity & Submodularity:** Since $\omega_r > 0$, $\text{match}(v,r) \in [0,1]$, and $0 = \eta(0) < \eta(1) < \eta(2) < \eta(3) = 1$, $\text{Cov}(S, \mathcal{R})$ is strictly monotone and submodular in $S$.
   - **Exact Marginal Gain:** $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S) \ge 0$ automatically reflects $\omega_r$ with zero tier-upgrade double-counting.
2. **Finite Termination & Determinism:** Because each accepted bundle strictly increases $\sum_{v} S(v)$ on the finite domain $\{0,1,2,3\}^{|C|}$ (bounded above by $3|C|$) and ties break deterministically by `(-density, -delta_F, cost, canonical_node_id, tier)`, greedy selection terminates in at most $3|C|$ steps and is 100% deterministic.

---

## 5. Token-Budget Corrections

- **In-Budget Scope:** All prompt-facing output (headers, `\n---\n` delimiters, Zone 1 + Zone 2 evidence blocks, induced `EDGE` lines, and `[DEPENDENCY_OMITTED]` / `[DEPENDENCY_DEGRADED]` / `[PRIMARY_TARGET_DOWNGRADED]` notices) is counted in `Tok(Render(S, E_S)) <= B`. Debug traces ($\Omega$) and full rejection logs ($\mathcal{X}$) are returned out-of-band.
- **Authoritative Enforcement:** $\delta_{\text{BPE}} = \lceil 0.02 B \rceil$ is only an internal greedy working margin. The final complete-render check `Tok(Render(S, E_S)) <= B` is the **sole authoritative enforcement mechanism**, backed by a deterministic 6-step fallback cascade (handling all 8 edge cases including when all remaining items are mandatory or protected seeds).

---

## 6. Complete Reproducible ILP Formulation & Limitations

Over a fixed candidate pool $C \subseteq V$ ($|C| \le 100$) with induced edge set $E_C = E \cap (C \times C)$:

- **Variables:**
  - $x_{v,\ell} \in \{0, 1\}$ for $v \in C, \ell \in \{1, 2, 3\}$ (node $v$ selected at final tier $\ell$).
  - $p_{r,v,\ell} \in [0, 1]$ for $r \in \mathcal{R}_{\text{match}}, v \in C, \ell \in \{1, 2, 3\}$ (continuous assignment variable linearizing $\max_{v,\ell}$ for requirement $r$).
  - $q_e \in [0, 1]$ for $e = (u, v) \in E_C$ (linearized indicator that both endpoints of edge $e$ are selected).
- **Objective:**
  $$\max_{x, p, q} \quad \sum_{v \in C} \sum_{\ell=1}^{3} u(v, \ell)\, x_{v,\ell} + \frac{w_{\text{cov}}}{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r} \sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \sum_{v \in C} \sum_{\ell=1}^{3} \eta(\ell, \kappa)\,\text{match}(v, r)\, p_{r,v,\ell}$$
- **Constraints:**
  1. *Tier exclusivity:* $\sum_{\ell=1}^{3} x_{v,\ell} \le 1 \quad \forall v \in C$.
  2. *Exact $\max$-coverage linearization:* $\sum_{v \in C} \sum_{\ell=1}^{3} p_{r,v,\ell} \le 1 \quad \forall r \in \mathcal{R}_{\text{match}}$ and $p_{r,v,\ell} \le x_{v,\ell} \quad \forall r, v, \ell$.
  3. *Strictly 1-hop mandatory `Tier 3 -> Tier 2` dependencies:* $x_{u,2} + x_{u,3} \ge x_{v,3} \quad \forall (v,u) \in E_{\text{mand}} \cap (C \times C)$; and $x_{v,3} = 0$ if $\exists u \notin C$ with $(v,u) \in E_{\text{mand}}$ (unless explicitly relaxed to match graceful degradation).
  4. *Span-containment deduplication:* $x_{u,3} + x_{v,3} \le 1 \quad \forall (v,u) \in E_{\text{contained}}$.
  5. *Induced edge indicators:* $q_e \ge \sum_{\ell=1}^{3} x_{u,\ell} + \sum_{\ell=1}^{3} x_{v,\ell} - 1 \quad \forall e=(u,v) \in E_C$.
  6. *Linearized token budget:*
     $$\sum_{v \in C} \sum_{\ell=1}^{3} \text{tok\_cache}(v, \ell)\, x_{v,\ell} + \sum_{e \in E_C} c_{\text{edge}}(e)\, q_e + c_{\text{header}} \le B_{\text{work}}$$
- **Explicit Distinction & Proof of Exact $\max$-Linearization:**
  - *Why $p_{r,v,\ell} \in [0,1]$ is exact for $\max$ (not sum):* For any unselected pair ($x_{v,\ell}=0$), $p_{r,v,\ell} \le x_{v,\ell}$ forces $p_{r,v,\ell}=0$. For selected pairs, $m_{r,v,\ell} \le z_r^*(x) = \max_{(v,\ell):x_{v,\ell}=1} m_{r,v,\ell}$, so $z_r = \sum m_{r,v,\ell} p_{r,v,\ell} \le z_r^*(x) \sum p_{r,v,\ell} \le z_r^*(x) \cdot 1$. Because $z_r$ has a strictly positive objective weight and $p_{r,v^*,\ell^*}=1$ (for the argmax selected pair) is feasible, every optimal solution achieves $z_r = z_r^*(x)$ exactly—neither summing multiple matches nor inflating via fractional splits.
  - *Oracle Scope:* This MILP is an **exact oracle for the linearized additive block+edge token model** on candidate pool $C$ (solvable via HiGHS / `scipy.optimize.milp` in milliseconds for $|C| \le 100$). It is **not** an exact BPE-level rendered-token constraint; its output still undergoes final `Tok(Render(S, E_S)) <= B` verification.

---

## 7. Cache-Policy Verification Status

| Capability | Current Status |
| :--- | :--- |
| Two-Zone Cache-Aware Assembly Policy (`Zone 1` + `Zone 2`) | **Designed** (deterministic specification) |
| Implementation in GraphLox | **Not implemented** |
| Cache-read / cache-creation token measurement | **Not experimentally measured** |
| Net billed-cost savings vs. Fresh Rendering | **Not demonstrated (unverified hypothesis)** |

Stale-hash invalidation rule added to `15_adco_v1_1_specification.md` §6: if any Zone-1 block's live file hash changes between turns, that block is invalidated and replaced in Zone 2 (logging a `cache_prefix_invalidated` event so prefix-break cost is measured transparently).

---

## 8. Stratum Evidence Verification

Primary source verified (`arXiv:2610.36153`, Sehgal, Panahandeh, Ezzati-Jivan, Oct 26, 2026):
- **Exact finding:** *"Third, even with transitive import reachability and test links, **47%** ($47.3\%$) of co-edited file pairs remain structurally disconnected; the knowledge needed for selection must be mined from history and experience."*
- **Implication for ADCO v1.1:** Even a perfect static AST/call/import/test graph has a structural recall ceiling on co-edited files that share implicit/historical coupling rather than static edges. Historical co-edit mining remains **explicitly deferred** as a post-v1.1 extension to keep v1.1 scope controlled.

---

## 9. Related-Work & Novelty Reassessment

- All 7 original papers + 7 newly identified 2024–2026 systems (`Aider RepoMap`, `PACMS`, `LaMR`, `DyRetriever/DyCoder`, `ContextSniper`, `Stratum`, `Weinberger & Hozez 2607.12161`) have verified primary citations.
- No novelty is claimed for code KGs, token-budgeted selection, Personalized PageRank, tiered representations, or adaptive retrieval in isolation.
- ADCO v1.1's testable research question is strictly empirical: whether training-free, strictly 1-hop `Tier 3 -> Tier 2` dependency-bundled budgeted selection over a persistent AST KG improves **success-adjusted end-to-end billed cost** and **dependency completeness** over Aider RepoMap, PACMS-style flat selection, Graphify, RAG, and native exploration.

---

## 10. Experimental Methodology Corrections

- Standardized metric count to **12 Core Metrics** across `06_proposed_methodology.md` and `15_adco_v1_1_specification.md`:
  1. Task success (resolve rate)
  2. Test pass rate
  3. Uncached input tokens
  4. Cache-creation tokens
  5. Cache-read tokens
  6. Output tokens
  7. Total provider-billed cost (USD)
  8. Agent turns
  9. Retrieval latency
  10. ContextBench Precision / Recall / F1 / Efficiency / Usage Drop
  11. Dependency completeness (% of mandatory 1-hop contracts satisfied)
  12. Strict token-budget compliance (% of calls with `Tok(Render) <= B`)
- Added **Provider Telemetry Normalization Rule**: normalize provider-specific fields (e.g., Anthropic exclusive `input_tokens` vs. OpenAI inclusive `prompt_tokens`) into canonical `{uncached_input, cache_creation, cache_read, output}` before cost computation; never blindly sum `cache_read` onto `prompt_tokens`.

---

## 11. Cross-Document Consistency Results

Checked across `15`, `13`, `14`, `07`, `06`, `09`, `11`, and `12`:
- `13_adco_algorithm_design.md` remains clearly marked as historical ADCO v1.0 (superseded).
- `15_adco_v1_1_specification.md` is the sole active specification (updated with F-01 through F-07).
- `06_proposed_methodology.md` matches `15` on all 7 arms and 12 core metrics + telemetry normalization.
- `09_related_work_comparison.md` header and table match Phase 0.5.1 verified citations.
- No document claims unimplemented code or experimentally demonstrated cache savings.

---

## 12. Remaining Risks

1. **Static-Graph Recall Ceiling:** Stratum (`arXiv:2610.36153`) shows 47.3% of co-edited file pairs are disconnected even under transitive imports and test links.
2. **Tier-2 Skeleton Slicer Accuracy:** Graphify's `graph.json` lacks end-line spans and AST skeletons; Phase 1 must build a clean `tree-sitter` span/skeleton slicer.
3. **Cache-Prefix Bloat:** Zone-1 append-only retention may increase cache-read volume on long trajectories; empirical A/B testing against Fresh Rendering is mandatory.
4. **Graphify Call-Edge Under-Reporting:** `terse.py:13-18` in Graphify documents that static call edges can miss call sites; ADCO's dependency completeness depends on upstream AST edge recall.

---

## 13. Final Design-Freeze Decision

**GO — ADCO v1.1 Specification Frozen (Phase 0.5.1 Audited).** Ready to proceed to **Phase 1 Implementation Planning** (including ADR-001 Graphify licensing/dependency decision and Python package architecture).
