# 14 — ADCO Technical Review and Novelty Stress Test

> **Phase:** 0.4 — Independent Technical Review & Novelty Stress Test  
> **Target Document Reviewed:** `research/13_adco_algorithm_design.md` (ADCO v1 Proposal)  
> **Date:** 2026-12-14  
> **Review Stance:** Adversarial / Independent Verification. Original `13_adco_algorithm_design.md` is **not** silently modified; all mathematical errors, design flaws, novelty overlaps, and required revisions are recorded here.

---

## 1. Executive Verdict: Conditional No-Go (Revise to ADCO v1.1 Before Implementation)

ADCO v1 (`13_adco_algorithm_design.md`) is **not ready for immediate implementation as written**. This review identified:
- **5 concrete mathematical / algorithmic inconsistencies** (objective-vs-greedy mismatch, tier-upgrade double-counting, transitive mandatory dependency cascade, knapsack tiny-item trap, and understated complexity).
- **Significant 2025–2026 novelty overlap** beyond our original 7 papers—specifically **Aider RepoMap** (Tree-sitter + Personalized PageRank + binary-search signature budgeting), **PACMS** (`arXiv:2606.20047`, budget-constrained submodular context selection), **LaMR** (`arXiv:2605.15315`, semantic + dependency-support pruning under tight budgets), **DyRetriever/DyCoder** (`arXiv:2608.01927`), **ContextSniper** (2026), and **Stratum** (2026).

However, the **core engineering-research thesis remains viable** if ADCO is revised to **ADCO v1.1** (fixing the math, tightening the dependency constraint to strictly 1-hop `Tier-3 -> Tier-2`, adding Aider RepoMap and PACMS-style submodular selection as baselines, and evaluating end-to-end prompt-cache/cost impact).

---

## 2. Mathematical Review & Required Corrections

### Correction 1: Objective-vs-Greedy Mismatch & Tier-Upgrade Double-Counting *(Critical)*
- **Flaw in `13_adco_algorithm_design.md`:**
  - Section 5.1 defines global objective $F(x) = \sum_{v,\ell} \tilde{u}(v,\ell) x_{v,\ell} + w_{\text{cov}} \text{Cov}(S(x), \mathcal{R}) - w_{\text{red}} \sum_{\{u,v\}} \text{sim}(u,v) y_u y_v$, where $\text{Cov}$ is unweighted by $\eta \cdot p_{\text{conf}} \cdot s_{\text{fresh}}$ and redundancy is a pairwise sum.
  - Section 3.2 & 8.2 (`SCORE_BUNDLE`) instead multiply $\Delta s_{\text{cov}}$ and $-w_{\text{red}} \max_{u \in V_S} \text{sim}(v, u)$ by $\eta \cdot p_{\text{conf}} \cdot s_{\text{fresh}}$. Thus, `SCORE_BUNDLE` does **not** optimize $F(x)$.
  - Worse, in Section 8.2, upgrading an already-selected node $u$ from tier $\ell_1$ to $\ell_2$ recomputes $\Delta U(u, \ell_2)$ from scratch instead of subtracting $\Delta U(u, \ell_1)$, **double-counting** existing utility.
- **Required Fix (v1.1):** Define the global objective $F(S)$ first, and define `SCORE_BUNDLE` strictly as the exact discrete marginal gain:
  $$\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$$
  where $S \oplus \mathcal{B}$ updates node tiers in place (`max(ell_old, ell_new)`).

### Correction 2: Transitive Cascade in Mandatory Dependency Constraints *(Critical)*
- **Flaw in `13_adco_algorithm_design.md`:**
  - Section 5.1 enforces $\sum_{\ell' \ge \ell_{\min}(u \mid v)} x_{u,\ell'} \ge x_{v,\ell}$ for **both** $\ell \in \{2, 3\}$.
  - If $(v, u) \in E_{\text{mand}}$ ($\ell_{\min}=2$) and $(u, w) \in E_{\text{mand}}$ ($\ell_{\min}=2$), selecting $v$ at Tier 3 forces $u \ge 2$, which **transitively forces** $w \ge 2$, potentially cascading across the entire call/import graph.
  - This directly contradicts Section 9, which assumes 1-hop bundle closure $O(|C_t|\cdot \bar{d}_{\text{mand}})$.
- **Required Fix (v1.1):** Restrict mandatory dependency constraints to **Tier 3 only**:
  $$\sum_{\ell' \ge 2} x_{u,\ell'} \ge x_{v, 3} \qquad \forall (v, u) \in E_{\text{mand}}$$
  Intuition: Full code (`Tier 3`) requires 1-hop dependencies at signature level (`Tier 2`), but a signature (`Tier 2`) does **not** transitively require its own callees' signatures. This guarantees strictly 1-hop closure and eliminates transitive blowup.

### Correction 3: Non-Monotonicity & Submodularity Clarification *(Moderate)*
- **Flaw:** Subtracting a quadratic penalty $-w_{\text{red}} \sum \text{sim}(u,v) y_u y_v$ makes $F(x)$ **non-monotone**, and `s_dep(v | S)` in Section 3.1 increases as $S$ grows (**supermodular**). Combining submodular coverage, supermodular dependency gain, and non-monotone pairwise penalties makes greedy marginal gains unstable across steps.
- **Required Fix (v1.1):**
  - Replace the negative pairwise penalty with a **monotone submodular facility-location / max-coverage diversity term** (matching standard submodular formulations such as PACMS), or restrict redundancy filtering to **hard span-containment deduplication** (never include a method if its enclosing class is already at Tier 3).
  - Compute $s_{\text{dep}}(v)$ relative to the **fixed seed set $C_0$** (via Personalized PageRank or hop decay from $C_0$) rather than mutating it dynamically with $S$, removing supermodular drift.

### Correction 4: Greedy-by-Density Knapsack Trap & Token Accounting *(Critical)*
- **Flaws:**
  1. Pure greedy-by-density ($\Delta F / c$) is notoriously vulnerable to **tiny-item starvation**: many 15-token Tier-1 metadata lines can crowd out a 250-token Tier-3 target function that has higher total utility.
  2. Summing per-node token deltas $c(u, \ell_{\text{new}}) - c(u, \ell_{\text{old}})$ ignores shared file-header tokens, induced edge-line tokens, and BPE boundary merges, so `T_used + cost <= B` can disagree with `EXACT_RENDER_TOKENS(S U bundle)`.
- **Required Fix (v1.1):**
  - Adopt the standard **best-of-two** knapsack safeguard: compare the density-greedy solution against the best single feasible Tier-3 seed bundle (or reserve a minimum Tier-3 anchor allocation for top-1 seed target before filling remaining budget).
  - Maintain an **incremental exact token budget** with a safety margin ($\delta_{\text{BPE}} \approx 2\%$ or per-block newline delimiters so BPE merges cannot cross item boundaries), and verify final `Tok(Render(S, E_S)) <= B`.

### Correction 5: Understated Time Complexity *(Moderate)*
- **Flaw:** Section 9 states $O(T \cdot K \cdot |C_T| \cdot \bar{d}_{\text{mand}})$ but omits:
  1. Factor $|\mathcal{L}| = 3$ and `DEGRADE_BUNDLE_TIERS` retries inside the inner loop.
  2. Calling `EXACT_RENDER_TOKENS(S, G)` inside every greedy selection step re-tokenizes the entire accumulated context of length $O(B)$, adding $O(K \cdot B)$ time.
- **Required Fix (v1.1):** Memoize per-item token counts `tok_cache[(node_hash, tier)]` and render with newline-isolated blocks so total token count is additive $O(1)$ per update, with a single final `Tok(Render(...))` verification pass ($O(B)$ once).

---

## 3. Dependency Review

1. **Mandatory vs. Optional Classification:** With Correction 2 (`Tier 3 -> Tier 2` strictly 1-hop), mandatory dependencies should be limited to **syntactic/semantic contract anchors**: enclosing class header (`contains`), directly referenced local types/imports (`imports`/`uses_type`), and 1-hop local callees (`calls`) or overridden base signatures (`inherits`/`implements`). Callers (`called_by`) and tests (`tests`) should be **high-priority optional** (task-weighted by $\kappa$), except `called_by` for explicit signature-changing `refactor` tasks.
2. **Tier Representations:**
   - **Tier 3 (`full_code`)** is essential for edit targets (prevents missing edit anchors per `arXiv:2607.12161`).
   - **Tier 2 (`signature`)** is the highest-ROI representation for dependencies (captures contracts at ~10–20% of Tier-3 token cost, validated in practice by Aider RepoMap).
   - **Tier 1 (`summary`)** is useful only as a fallback pointer (`[DEPENDENCY_OMITTED]` / `file:line`) when budget is tight.
3. **AST/Call/Import vs. CFG/DDG:** For ADCO v1, **AST + call + import + inheritance + test edges (Graphify's existing schema) are sufficient**. Adding full intra-procedural CFG/DDG (as in GraphCoder / ARISE) introduces heavy language-specific complexity and should remain a Phase 2 ablation, not a v1 blocker.

---

## 4. Adaptive Expansion & Scoring Review

### Adaptive Expansion Weaknesses & Fixes
1. **Hard Hub Blocking Excludes Critical Core Abstractions:** Blocking any node with $\deg > \Delta_{\text{hub}}$ (e.g., `Model`, `BaseView`, `Session` in Django/SQLAlchemy) prevents bridging between a failing test and a subclass implementation.
   - **Fix:** Replace hard binary blocking with **soft degree damping** ($1 / \log(2 + \deg(u))$) during priority ranking, and always allow 1-hop `inherits`/`implements` traversal regardless of degree.
2. **Coverage Gaming / Premature Stopping:** Because $\mathcal{R}$ extraction is unspecified (`UDD-2`), lexical-only coverage ($\text{Cov}(S, \mathcal{R}) \ge 0.90$) can fire prematurely when a single doc or test file mentions all query keywords, stopping *before* expanding into the actual implementation.
   - **Fix:** Require at least one `code`-type (non-test, non-doc) Tier-3 candidate in $S$ before `coverage_sufficient` can trigger, and separate **lexical coverage** from **structural closure**.

### Evidence Scoring & Calibration Review
- **Measurable vs. Subjective Signals:**
  - *Directly measurable:* BM25/trigram relevance ($s_{\text{rel}}$), exact token cost ($c(v,\ell)$), Graphify confidence (`EXTRACTED`/`INFERRED`/`AMBIGUOUS`), file-hash freshness ($s_{\text{fresh}}$), graph hop distance / Personalized PageRank.
  - *Subjective / fragile:* Task class $\kappa$ classification, requirement decomposition $\mathcal{R}$, and hand-tuned $\eta(\ell, \kappa)$.
- **Data-Leakage-Free Calibration:** Calibrate $\mathbf{w}$ strictly on a **repository-disjoint** validation split (never splitting tasks within the same repo), and report a **zero-tuning, non-LLM baseline** (BM25 + Personalized PageRank + exact Tier-2/Tier-3 budgeting) to verify whether learned/tuned weights even outperform simple PPR.

---

## 5. Novelty Stress Test (Beyond the Original 7 Papers)

A broader search of 2024–2026 literature revealed **high-overlap systems** that ADCO must explicitly differentiate from and benchmark against:

| Recent System (2024–2026) | Core Mechanism | Overlap with ADCO | What Remains Distinct (If Anything) |
| :--- | :--- | :--- | :--- |
| **Aider RepoMap** (open-source, widely deployed) | Tree-sitter AST signatures + file-reference graph + **Personalized PageRank** + **binary-search token budgeting** (`--map-tokens`) | **High overlap** on signature-tier packing under a strict token budget! | Aider RepoMap packs *signatures only* (no joint Tier-3 full-code + Tier-2 mandatory-dependency bundling) and does not perform adaptive stopping. **Must be added as a baseline.** |
| **PACMS** (`arXiv:2606.20047`, Sept 2026) | **Budget-constrained submodular context selection** maximizing query-relevant coverage while penalizing redundancy | **High overlap** on budgeted coverage-vs-redundancy optimization! | PACMS operates over flat agent memory/tool outputs, **not** typed repository AST/dependency graphs with mandatory Tier-3→Tier-2 contract constraints. |
| **LaMR** (`arXiv:2605.15315`, May 2026) | **Latent Multi-Rubric Context Pruning** splitting semantic evidence + dependency support lines under tight token budgets | **Moderate–High overlap** on dependency-preserving pruning under budget | LaMR is a trained CRF/MoE line pruner over retrieved files; ADCO is a training-free, graph-native, multi-tier selector over a persistent KG. |
| **DyRetriever / DyCoder** (`arXiv:2608.01927`, Aug 2026) | On-demand partial dependency graph construction + LLM multi-hop expansion | **Moderate overlap** on adaptive dependency expansion | Relies on LLM-driven traversal per query rather than deterministic budgeted optimization over a persistent KG. |
| **ContextSniper** & **Stratum** (2026) | Token-efficient code memory layer / SQLite graph paging a scored working set under an explicit token budget | **High conceptual overlap** on persistent graph + budgeted working set | Needs primary-source verification of exact scoring/bundling algorithms once full preprints are audited. |
| **ARISE** (2026) | Statement-level def-use data-flow slicing as an agent query primitive | **Low–Moderate overlap** (orthogonal finer granularity) | Confirms AST-level vs. def-use slicing is an active trade-off. |

### Honest Novelty Assessment
- Claiming *"budgeted context selection"* or *"tree-sitter signatures under a token budget"* alone is **NOT novel** (already solved by PACMS and Aider RepoMap).
- ADCO's **only defensible, potentially novel angle** is the **unified, training-free formulation combining**:
  1. **Multi-tier (Full-Code + Signature) dependency-coupled bundling** (`Tier 3 -> Tier 2` 1-hop contract closure with graceful tier degradation),
  2. **Deterministic budgeted optimization** over a persistent multi-language KG (avoiding both Aider's signature-only limit and Graphify's 4–6x post-hoc edge overrun), and
  3. **End-to-end cache-aware cost evaluation** demonstrating that dependency-preserving bundles reduce *actual billed cost and agent turns* (directly addressing `arXiv:2607.12161`).

---

## 6. Experimental Feasibility Check

1. **Implementability on Graphify:** **Feasible with one missing primitive.** Graphify (`11_graphify_architecture_audit.md`) provides `graph.json` with `source_file` and start line (`L<line>`), but does **not** store Tier-2 AST skeletons or end-line spans for every symbol. GraphLox will need a thin `tree-sitter` span/skeleton slicer (~150–250 LOC) reading source files referenced by `graph.json`.
2. **Candidate Pool Practicality:** Keeping $|C_t| \le 100$ via Graphify's trigram prefilter + 1-hop expansion is practical (sub-100ms in Python with memoized token counts).
3. **ILP Oracle Feasibility:** Linearizing $y_u y_v$ adds $O(|C|^2)$ variables; for $|C| \le 50$, HiGHS (`scipy.optimize.milp`) solves in $<1$s. If redundancy is simplified to hard span-containment (Correction 3), the ILP becomes **purely linear** with only $3|C|$ binary variables—solvable in milliseconds even for $|C| = 200$!
4. **Benchmarks:**
   - **ContextBench** (`arXiv:2602.05892`, Apache-2.0) directly measures precision, recall, F1, efficiency, and usage-drop.
   - **SWE-bench Lite / Verified** directly measures resolve rate, test pass rate, turn count, and real input/cache-read/output tokens.
5. **Required Baselines (Expanded from Phase 0.3):**
   - Native coding agent (`grep`/`read`/`list`).
   - Conventional BM25 / dense RAG.
   - **Aider-style RepoMap baseline** (Personalized PageRank + binary-search signature packing) — *newly required by novelty stress test*.
   - **PACMS-style flat submodular selector** (budgeted coverage without dependency bundling) — *newly required by novelty stress test*.
   - Graphify upstream (`query_graph` fixed-depth BFS + post-hoc `char_budget`).
   - ADCO v1.1 (plus ablations A, B, C and unweighted PPR-based scoring).

---

## 7. Summary of Recommended Changes (ADCO v1.0 → v1.1) & Go/No-Go Decision

### Mandatory Changes Before Implementation
1. **Unify Objective & Greedy:** Define `SCORE_BUNDLE` as exact $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$ to eliminate objective mismatch and tier-upgrade double-counting.
2. **Fix Dependency Constraint Scope:** Restrict mandatory dependency constraints to `Tier 3 -> Tier 2` (1-hop only) so closure never cascades transitively.
3. **Eliminate Non-Monotone & Supermodular Drift:** Replace quadratic $-w_{\text{red}} \sum y_u y_v$ with hard span-containment deduplication + monotone coverage; anchor $s_{\text{dep}}$ to $C_0$ via Personalized PageRank.
4. **Fix Knapsack Tiny-Item Trap & Tokenization:** Add best-of-two / Tier-3 anchor safeguard and memoized additive block tokenization.
5. **Replace Hard Hub Blocking:** Use soft degree damping ($1 / \log(2 + \deg)$) and allow `inherits`/`implements` traversal through hubs.
6. **Add Missing Baselines:** Include **Aider RepoMap** and **PACMS-style flat budgeted selection** alongside Graphify and native agent exploration.

### Go / No-Go Recommendation
- **Status:** **Conditional NO-GO on ADCO v1.0; GO for Implementation ONLY after revising to ADCO v1.1** incorporating the 6 mandatory fixes above and resolving `UDD-1` (prompt-cache prefix ordering) and `UDD-2` (deterministic requirement extraction $\mathcal{R}$).
