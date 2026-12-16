# 15 — ADCO v1.1 Formal Specification and Design Freeze

> **Algorithm Name:** **ADCO v1.1** (*Adaptive Dependency-aware Context Optimization*)  
> **Phase:** 0.5 — Revision and Design Freeze (Supersedes ADCO v1.0 in `13_adco_algorithm_design.md`, incorporating all 6 mandatory fixes from `14_adco_technical_review.md`)  
> **Date:** 2026-12-14  
> **Status:** Design Frozen (Phase 0.5.1 Audited in `16_adco_v1_1_final_consistency_audit.md`) — **Not implemented**. All mathematical claims are stated with explicit assumptions; no unverified approximation guarantees or experimental results are claimed.

---

## 1. Summary of Changes: ADCO v1.0 → ADCO v1.1

| Dimension | ADCO v1.0 (`13_adco_algorithm_design.md`) | ADCO v1.1 (This Specification) |
| :--- | :--- | :--- |
| **Global Objective vs. Greedy** | `SCORE_BUNDLE` diverged from $F(x)$ and double-counted tier upgrades | Single authoritative $F(S)$; `SCORE_BUNDLE` computes exact $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$ |
| **Mandatory Dependencies** | Constrained $\ell \in \{2, 3\}$, causing transitive closure cascades | Strictly 1-hop **`Tier 3 (full_code) -> Tier 2 (signature)`**; Tier 2 never triggers transitive closure |
| **Redundancy & Dependency Drift** | Non-monotone quadratic $-w_{\text{red}} \sum y_u y_v$ + dynamic supermodular $s_{\text{dep}}(v \mid S)$ | Hard span-containment feasibility constraint + monotone coverage + fixed-seed PPR $s_{\text{dep}}(v \mid C_0)$ |
| **Knapsack & Token Accounting** | Pure density greedy (vulnerable to tiny-item starvation) + $O(K \cdot B)$ inner re-tokenization | Best-of-two / Tier-3 anchor safeguard + memoized newline-isolated block tokens + single final `Tok(Render)` check |
| **Hub Handling & Stopping** | Hard binary hub block ($\deg > \Delta_{\text{hub}}$); lexical-only coverage could stop on docs/tests | Soft degree damping $1/\log(2+\deg)$; `inherits`/`implements` always traversable; requires $\ge 1$ `code` Tier-3 node before `coverage_sufficient` |
| **UDD-1 (Prompt Cache)** | Unresolved | Deterministic two-zone (Stable Prefix + Dynamic Delta) assembly policy + experimental cache-read measurement |
| **UDD-2 (Requirements $\mathcal{R}$)** | Unresolved | Deterministic non-LLM extractor (identifiers, paths, stack frames, repo symbols); LLM variant isolated as separate ablation |
| **Baselines** | Native, RAG, Graphify | Added **Aider-style RepoMap** and **PACMS-style flat submodular selector** |

---

## 2. Authoritative Mathematical Formulation

### 2.1 State & Update Operator
Let $G = (V, E, \tau_V, \tau_E, \phi_V, \phi_E)$ be the persistent repository knowledge graph, $Q = (q_{\text{text}}, \mathcal{R}, \kappa)$ be the coding task, $C_0 \subseteq V$ be the initial seed set, and $B \in \mathbb{Z}_{>0}$ be the strict token budget.

Represent a context selection state as a tier assignment $S: V \to \{0, 1, 2, 3\}$, where:
- $0$ = excluded, $1$ = `summary` (1-line metadata), $2$ = `signature` (AST skeleton: header, signature, types, docstring), $3$ = `full_code` (exact source span with file path and line numbers).

Given a candidate bundle $\mathcal{B}: V \to \{0, 1, 2, 3\}$ with finite support $\text{dom}(\mathcal{B}) = \{v \mid \mathcal{B}(v) > S(v)\}$, define the monotone tier-upgrade operator:
$$(S \oplus \mathcal{B})(v) = \max\big(S(v),\, \mathcal{B}(v)\big) \qquad \forall v \in V$$

### 2.2 Authoritative Global Objective $F(S)$

$$F(S) = \sum_{v : S(v) > 0} u\big(v, S(v)\big) + w_{\text{cov}} \cdot \text{Cov}(S, \mathcal{R})$$

where:
1. **Per-node utility** $u(v, \ell)$ (with $u(v, 0) = 0$):
   $$u(v, \ell) = \eta(\ell, \kappa) \cdot p_{\text{conf}}(v) \cdot s_{\text{fresh}}(v) \cdot \Big(w_{\text{rel}}\, s_{\text{rel}}(v, Q) + w_{\text{dep}}\, s_{\text{dep}}(v \mid C_0, G, \kappa)\Big)$$
   - $\eta(\ell, \kappa) \in [0, 1]$: strictly increasing tier fidelity ($0 = \eta(0) < \eta(1) < \eta(2) < \eta(3) = 1.0$).
   - $p_{\text{conf}}(v) \in (0, 1]$: provenance confidence (`EXTRACTED` $= 1.0$, `INFERRED` $= \rho_{\text{inf}}$, `AMBIGUOUS` $= \rho_{\text{amb}}$).
   - $s_{\text{fresh}}(v) \in (0, 1]$: $1.0$ if live workspace file hash matches graph hash, else $\rho_{\text{stale}} < 1$.
   - $s_{\text{rel}}(v, Q) \in [0, 1]$: normalized BM25/trigram + symbol-match score against $Q$.
   - $s_{\text{dep}}(v \mid C_0, G, \kappa) \in [0, 1]$: normalized **Personalized PageRank** (or hop-decayed reachability) seeded strictly on the **fixed initial seed set $C_0$** over task-weighted edges $\alpha_\kappa(\tau_E(e))$. Because $C_0$ is fixed, $u(v, \ell)$ is static across greedy steps (eliminating supermodular drift).
2. **Weighted Monotone Requirement Coverage** ($\text{Cov}_{\text{match}}$ vs. $\text{Cov}_{\text{total}}$):
   Every deduplicated requirement unit $r \in \mathcal{R}$ carries a positive weight $\omega_r > 0$ (§7: `1.0` for explicit user constraints, repo-matched symbols/paths, and stack-trace frames; `0.5` for high-IDF keywords). Let $\mathcal{R}_{\text{match}} = \{r \in \mathcal{R} \mid \max_{v \in V} \text{match}(v, r) > 0\}$.
   - **Optimization / Matchable Coverage** (used in $F(S)$ and stopping so unmatchable items cannot create an unreachable threshold):
     $$\text{Cov}_{\text{match}}(S, \mathcal{R}) = \begin{cases} 1.0 & \text{if } \mathcal{R}_{\text{match}} = \emptyset \\ \dfrac{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \cdot \max_{v : S(v) > 0} \big(\eta(S(v), \kappa) \cdot \text{match}(v, r)\big)}{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r} & \text{if } \mathcal{R}_{\text{match}} \neq \emptyset \end{cases}$$
   - **Total Reported Coverage** (always reported alongside $\text{Cov}_{\text{match}}$ so ADCO **never** reports 100% total coverage when any requirement is unmatchable):
     $$\text{Cov}_{\text{total}}(S, \mathcal{R}) = \begin{cases} 1.0 & \text{if } \mathcal{R} = \emptyset \\ \dfrac{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \cdot \max_{v : S(v) > 0} \big(\eta(S(v), \kappa) \cdot \text{match}(v, r)\big)}{\sum_{r \in \mathcal{R}} \omega_r} & \text{if } \mathcal{R} \neq \emptyset \end{cases}$$
   - **Unmatchable Explicit User Constraints (In-Band Output Invariant):** Any unmatchable explicit user constraint $r \in \mathcal{R}_{\text{explicit}} \setminus \mathcal{R}_{\text{match}}$ MUST be emitted **in-band in the prompt-facing output** (counted inside `Tok(Render) <= B`) as `[UNRESOLVED_EXPLICIT_REQUIREMENT: r (not found in graph)]` and sets `all_explicit_requirements_resolved = False`. Unmatchable non-explicit keywords are logged out-of-band in $\mathcal{X}$ as `[UNMATCHED_REQUIREMENT: r]`. Duplicate units are deduplicated retaining $\max(\omega_r)$; multiple nodes matching one $r$ take $\max_v$.

### 2.3 Exact Marginal Gain (Zero Double-Counting)

Every scoring operation in ADCO v1.1 computes the **exact discrete derivative** of $F$:

$$\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S) = \sum_{v \in \text{dom}(\mathcal{B})} \Big(u\big(v, (S \oplus \mathcal{B})(v)\big) - u\big(v, S(v)\big)\Big) + w_{\text{cov}} \Big(\text{Cov}(S \oplus \mathcal{B}, \mathcal{R}) - \text{Cov}(S, \mathcal{R})\Big)$$

**Mathematical Properties (Explicitly Scoped):**
- **Monotonicity:** Since $\eta$ is strictly increasing and $u(v, \ell) \ge 0$, $\Delta F(\mathcal{B} \mid S) \ge 0$ for every tier-raising bundle $\mathcal{B}$.
- **Submodularity Caveat & Linearized MILP Oracle:** The unconstrained objective $F(S)$ is monotone submodular over $\{0,1,2,3\}^{|V|}$ (linear sum + weighted max-coverage). **However**, mandatory dependency constraints (§3) break downward-closedness, so ADCO v1.1 **does not claim a worst-case $(1-1/e)$ approximation guarantee**. Instead, $F(S)$ is purely linearizable via continuous assignment variables $p_{r,v,\ell} \in [0,1]$ ($\sum_{v,\ell} p_{r,v,\ell} \le 1$, $p_{r,v,\ell} \le x_{v,\ell}$) and edge indicators $q_e \in [0,1]$ ($q_e \ge \sum_\ell x_{u,\ell} + \sum_\ell x_{v,\ell} - 1$) for an offline **Linearized MILP Oracle** on $|C| \le 100$ (see `16_adco_v1_1_final_consistency_audit.md` §6 for the complete MILP). Note: the MILP is exact for the additive block+edge token model, **not** exact BPE rendering; its output still undergoes final `Tok(Render) <= B` verification.

---

## 3. Corrected Mandatory Dependency Constraints (Strictly 1-Hop)

### 3.1 Mandatory vs. Optional Partition
- **Mandatory Dependencies $E_{\text{mand}}$ (1-hop contract anchors for Tier-3 code):**
  1. Enclosing class/module header (`contains` / `method_of`) for a selected method.
  2. Local `imports` / `uses_type` definitions referenced in the selected full-code span.
  3. Direct 1-hop project-local `calls` targets and overridden base signatures (`inherits` / `implements`).
- **Optional Dependencies $E_{\text{opt}}$:** Callers (`called_by`, promoted to high priority for `refactor`), tests (`tests`, high priority for `bug_fix`/`test`), and $\ge 2$-hop neighbors.

### 3.2 Non-Cascading Constraint Formulation
Let $x_{v,\ell} \in \{0,1\}$ indicate $S(v) = \ell$. Mandatory dependencies apply **only when $v$ is selected at Tier 3 (`full_code`)**:

$$\sum_{\ell' \ge 2} x_{u, \ell'} \ge x_{v, 3} \qquad \forall (v, u) \in E_{\text{mand}}$$

- **No Transitive Cascade:** Selecting $v$ at Tier 3 forces its 1-hop mandatory dependency $u$ to Tier $\ge 2$ (`signature`), which does **not** force $u$'s own dependencies. Closure is strictly $O(\bar{d}_{\text{mand}})$ (1-hop).
- **Hard Span-Containment Deduplication:** If node $v$'s source span is strictly contained inside node $u$'s source span (e.g., method inside class), enforce $x_{u, 3} + x_{v, 3} \le 1$ (eliminates duplicate code tokens without a non-monotone penalty).

### 3.3 Dependency Bundles & Graceful Budget Failure
For any candidate $(v, 3)$, its atomic bundle is $\mathcal{B}(v, 3) = \{(v, 3)\} \cup \{(u, 2) \mid (v, u) \in E_{\text{mand}},\, S(u) < 2\}$. If $\mathcal{B}(v, 3)$ exceeds remaining budget $B - T_{\text{used}}$:
1. **Tier Downgrade of Dependencies:** Downgrade non-seed $u \in M(v)$ from Tier $2 \to$ Tier $1$ (metadata pointer) in reverse order of $s_{\text{dep}}(u \mid C_0)$.
2. **Tier Downgrade of $v$:** If $v \notin C_0$, downgrade $v$ from Tier $3 \to$ Tier $2$ (which drops $E_{\text{mand}}$ requirements).
3. **Explicit Incompleteness Notice:** If even Tier-1 pointers cannot fit, reject the bundle and emit `[DEPENDENCY_OMITTED: v -> u (budget)]` in the explanation log $\mathcal{X}$. ADCO **never** silently omits a mandatory dependency while claiming completeness.

---

## 4. Corrected Budgeted Selection & Token Accounting

### 4.1 Tokenization & Block Isolation
- **Memoized Block Tokenization:** Each rendered node block `RenderBlock(v, ell)` is wrapped in canonical newline-isolated delimiters (`\n---\n`) and its exact token count `tok_cache[(node_hash, ell)]` is computed once using $\text{Tok}(\cdot)$ (e.g., `tiktoken`).
- **Additive Budget Tracking + Safety Margin:** During greedy selection, incremental bundle cost is tracked in $O(|\text{dom}(\mathcal{B})|)$ as:
  $$\Delta c(\mathcal{B} \mid S) = \sum_{v \in \text{dom}(\mathcal{B})} \Big(\text{tok\_cache}(v, (S\oplus\mathcal{B})(v)) - \text{tok\_cache}(v, S(v))\Big) + \Delta c_{\text{edges}}(\mathcal{B} \mid S)$$
  using an internal working ceiling $B_{\text{work}} = B - c_{\text{header}} - \delta_{\text{BPE}}$ ($\delta_{\text{BPE}} = \lceil 0.02 B \rceil$ to absorb cross-block BPE merges).
- **Final Complete-Render Verification (Authoritative Invariant):** All prompt-facing output (headers, `\n---\n` delimiters, Zone 1 + Zone 2 blocks, induced `EDGE` lines, `[UNRESOLVED_EXPLICIT_REQUIREMENT]` notices, and `[DEPENDENCY_OMITTED]` / `[DEPENDENCY_DEGRADED]` / `[PRIMARY_TARGET_DOWNGRADED]` notices) is counted in `Tok(Render(S, E_S)) <= B` (traces $\Omega$ and rejection logs $\mathcal{X}$ are out-of-band). $\delta_{\text{BPE}}$ is strictly a working heuristic; final `Tok(Render(S, E_S)) <= B` is authoritative. If final rendering exceeds $B$, ADCO executes a deterministic 6-step fallback cascade until `Tok(Render) <= B`: (1) drop lowest-density optional node; (2) downgrade lowest-density non-seed mandatory dep `Tier 2 -> Tier 1` (log `[DEPENDENCY_DEGRADED]`); (3) downgrade lowest-density non-seed `Tier 3 -> Tier 2`; (4) downgrade lowest-priority seed `Tier 3 -> Tier 2` and explicitly log `[PRIMARY_TARGET_DOWNGRADED: v]`; (5) drop lowest-density Tier-1 dep pointer and log `[DEPENDENCY_OMITTED: v -> u]`, setting `dependency_complete = False`; (6) if $B$ cannot fit even one Tier-1 node + header, return an empty context with `[BUDGET_TOO_SMALL]` ($\le B$).
- **Deterministic Tie-Breaking & Termination:** Greedy ties break deterministically by `(-density, -delta_F, cost, canonical_node_id, tier)`; because each accepted bundle strictly increases $\sum_v S(v) \le 3|C|$, selection always terminates in $\le 3|C|$ steps.

### 4.2 Best-of-Two / Tier-3 Anchor Safeguard
To prevent tiny Tier-1 metadata nodes from starving a high-value Tier-3 target function:
1. Compute `S_greedy` via bundle-aware marginal density greedy ($\arg\max \Delta F(\mathcal{B} \mid S) / \Delta c(\mathcal{B} \mid S)$).
2. Compute `S_single`: the single highest-utility feasible Tier-3 seed bundle $\arg\max_{v \in C_0} F(\mathcal{B}(v, 3))$ (plus greedy fill of remaining budget).
3. Return $\arg\max_{S \in \{S_{\text{greedy}},\, S_{\text{single}}\}} F(S)$.

---

## 5. Corrected Adaptive Expansion & Stopping Criteria

### 5.1 Soft Degree Damping (Replacing Hard Hub Blocking)
Instead of hard-blocking nodes with $\deg(u) > \Delta_{\text{hub}}$:
- Apply soft degree damping $\psi(u) = \frac{1}{\log_2(2 + \deg(u))}$ to neighbor expansion priority:
  $$\text{prio}(u \to w) = \psi(u) \cdot \alpha_\kappa(\tau_E(e)) \cdot p_{\text{conf}}(e)$$
- Always permit 1-hop `inherits` and `implements` traversal regardless of $\deg(u)$ so core base classes/interfaces remain bridgeable.
- Cap neighbors admitted per frontier node at $k_{\text{nbr}}$ (e.g., top-15 by $\text{prio}$) to bound frontier size on high-degree hubs.

### 5.2 Explicit Stopping Conditions
Expansion terminates at iteration $t$ when **any** condition holds:
1. **Coverage Sufficiency & Structural Closure:** $\text{Cov}(S_t, \mathcal{R}) \ge \gamma_{\text{cov}}$, **AND** zero unresolved mandatory dependencies, **AND** at least one non-test, non-doc `code` node is selected at Tier 3 (`has_code_tier3(S_t) == True`). *(Prevents doc/test files from triggering premature stopping.)*
2. **Marginal Utility Floor:** $\max_{\mathcal{B} \in \text{Feasible}(C_t)} \frac{\Delta F(\mathcal{B} \mid S_t)}{\Delta c(\mathcal{B} \mid S_t)} < \epsilon_{\text{util}}$.
3. **Budget Exhaustion:** $B_{\text{work}} - T_{\text{used}}(S_t) < \min_{\mathcal{B}} \Delta c(\mathcal{B} \mid S_t)$.
4. **Iteration / Depth Cap:** $t \ge T_{\max}$ or $\text{hop}(F_t) \ge d_{\max}$.

### 5.3 Corrected Complexity
With memoized tokenization and strictly 1-hop mandatory closure:
- **Per selection round:** $O\big(K \cdot |C_t| \cdot |\mathcal{L}| \cdot \bar{d}_{\text{mand}}\big)$ (with $|\mathcal{L}| = 3$), plus a single $O(B)$ final verification pass.
- **Expansion:** $O(T \cdot |F_t| \cdot k_{\text{nbr}})$.
- **Space:** $O(|V| + |E| + |C_T| \cdot |\mathcal{L}|)$.

---

## 6. Resolution of UDD-1: Prompt-Cache Prefix Stability

Motivated by Weinberger & Hozez (`arXiv:2607.12161`), where prompt-cache creation/reads account for 80%–87% of input cost, ADCO v1.1 adopts a **Two-Zone Cache-Aware Context Assembly Policy**:

1. **Zone 1 — Stable Prefix (Append-Only Within Session):**
   - Contains system/tool instructions and **previously delivered evidence blocks** from turns $1 \dots \tau-1$, ordered strictly by `(turn_first_added, canonical_node_id)`.
   - Existing blocks in Zone 1 are **never reordered or mutated** unless their underlying file hash changes (stale invalidation).
2. **Zone 2 — Dynamic Turn Delta:**
   - Contains only *newly selected* evidence items or *tier upgrades* (e.g., `Tier 2 -> Tier 3`) for the current turn $\tau$, sorted deterministically by `(file_path, start_line, node_id)`.
3. **Stale-Hash Invalidation & Verification Status (`Designed`, NOT Experimentally Verified):**
   - If a previously delivered Zone-1 block's live workspace file hash changes between turns, that block is invalidated from Zone 1 and re-emitted in Zone 2 with a logged `cache_prefix_invalidated` event so prefix-break overhead is measured transparently.
   - **Verification Status:** Two-Zone assembly is **Designed (deterministic)**, **Not Implemented**, **Not Experimentally Measured**, and **Not Demonstrated**. Future experiments will compare **Zone-1 Append-Only vs. Fresh Re-Sorted Rendering** under identical tasks, snapshots, models, budgets, and repeated trials, normalizing provider telemetry into canonical `{uncached_input, cache_creation, cache_read, output}` tokens and provider-billed USD.

---

## 7. Resolution of UDD-2: Deterministic Requirement Extraction

ADCO v1.1 uses a **strictly deterministic, non-LLM extractor** to build $\mathcal{R} = \{r_1, \dots, r_m\}$ from $Q$:

1. **File paths & line numbers:** Regex extraction of repo-relative paths (`[\w/.-]+\.(py|ts|js|go|java|...)`) and stack-trace frames (`File "...", line N, in func`).
2. **Code identifiers:** Extraction of backticked spans, `CamelCase`, `snake_case`, and qualified names (`Class.method`, `module::fn`) matched against the repository symbol table in $G$.
3. **High-IDF task keywords:** Top-$k$ non-stopword tokens ranked by repository IDF (filtered to tokens appearing in $\ge 1$ node label or docstring).
4. **Explicit user constraints:** Any user-supplied `--seed`, target symbol, or test name.

- **Weighting ($\omega_r$):** Explicit user constraints (`--seed`, target symbol/test), matched repo symbols/paths, and stack-trace frames receive $\omega_r = 1.0$; high-IDF keywords receive $\omega_r = 0.5$. Duplicate units are deduplicated retaining $\max(\omega_r)$.
- **LLM-Assisted Variant (Isolated Experimental Condition):** An LLM-extracted requirement set $\mathcal{R}_{\text{LLM}}$ may be tested as a separate ablation arm, never as a hidden dependency of ADCO v1.1 core.

---

## 8. Verified Novelty Reassessment (Primary Sources)

All 7 newly identified 2024–2026 overlapping works were verified against primary arXiv/GitHub records:

| System | Verified Citation & Date | Exact Core Algorithm | Overlap with ADCO v1.1 | Remaining Distinction |
| :--- | :--- | :--- | :--- | :--- |
| **Aider RepoMap** | `paul-gauthier/aider` (`aider/repomap.py`), open-source | Tree-sitter def/ref graph + NetworkX Personalized PageRank (`get_ranked_tags`) + binary search (`get_ranked_tags_map`) under `max_map_tokens` | High: signature packing under exact token budget | Aider packs *signatures only*; no joint `Tier 3 full_code -> Tier 2 signature` mandatory bundling or coverage stopping |
| **PACMS** | Ghulyani et al., `arXiv:2606.20047` (v1 June 18, 2026; v2 Sept 3, 2026) | Budget-constrained submodular selection over pooled agent memory/tool candidates maximizing coverage minus redundancy | High: budgeted submodular coverage selection | Operates over flat agent memory/tool outputs, not typed code KGs with 1-hop `Tier 3 -> Tier 2` AST dependency constraints |
| **LaMR** | Wang et al., `arXiv:2605.15315` (May 14, 2026) | Trained CRF + MoE line-level context pruner separating semantic evidence and dependency-support lines | Moderate–High: dependency-preserving pruning under tight budget | Requires trained neural CRF/MoE over pre-retrieved files; ADCO is training-free and graph-native |
| **DyRetriever / DyCoder** | Liu et al., `arXiv:2608.01927` (Aug 3, 2026) | On-demand partial dependency graph via LLM multi-hop reasoning fused with similarity retrieval | Moderate: adaptive dependency expansion | Relies on per-query LLM traversal; ADCO is deterministic over a persistent KG |
| **ContextSniper** | Luk et al., `arXiv:2607.01916` (July 2026) | L0/L1/L2 memory hierarchy (AGFS) + RRF hybrid retrieval + intention-aware terminal/log context gate | High: multi-tier code memory for SWE-bench (`-38% to -51%` tokens, `-27% to -36%` cost) | ContextSniper focuses on runtime L0/L1/L2 memory + log gating via RRF; ADCO formulates explicit `Tier 3 -> Tier 2` dependency-bundled optimization |
| **Stratum** | Sehgal, Panahandeh, Ezzati-Jivan, `arXiv:2610.36153` (Oct 26, 2026) | Persistent SQLite+HNSW tiered repo memory with historical co-edit mining (47.3% of co-edited file pairs in real bug-fix commits remain structurally disconnected even under transitive import reachability and test links) | Moderate–High: persistent tiered repo memory + paged token budgets | Stratum emphasizes cross-session historical co-edit mining; ADCO optimizes single/multi-turn static KG dependency bundling *(historical co-edit edges are explicitly deferred beyond v1.1)* |
| **Token Reduction $\neq$ Cost Reduction** | Weinberger & Hozez, `arXiv:2607.12161` (July 2026) | Empirical cost decomposition of coding agents showing prompt caching drives 80%–87% of input cost | Directly shapes ADCO's UDD-1 cache-aware assembly & cost metrics | Validates why naive token cutting fails and why end-to-end billed cost is mandatory |

> **Qualified Novelty Statement:** ADCO v1.1 does **not** claim novelty for budgeted context selection (PACMS), signature-only repo maps (Aider), or tiered agent memory (ContextSniper/Stratum) in isolation. Its targeted research contribution is **explicitly scoped** to: *evaluating whether training-free, 1-hop `Tier 3 -> Tier 2` dependency-bundled budgeted optimization over a persistent AST KG improves end-to-end success-adjusted cost and dependency completeness over Aider RepoMap, PACMS-style flat selection, and Graphify.*

---

## 9. Updated Experimental Methodology & Leakage Controls

### Required Baselines (7 Arms)
1. **Native Coding Agent** (`grep`/`read`/`list`).
2. **Conventional BM25 / Dense Retrieval.**
3. **Aider-style RepoMap** (PPR + binary-search signature packing).
4. **PACMS-style Flat Budgeted Selector** (monotone submodular coverage without dependency bundling).
5. **Graphify Upstream** (`query_graph` fixed-depth BFS + post-hoc `char_budget`).
6. **ADCO v1.1** (full specification, including both Append-Only Zone-1 and Fresh-Render variants).
7. **ADCO Ablations:** (A) w/o mandatory `Tier 3 -> Tier 2` bundling, (B) w/o budgeted utility-per-token selection, (C) w/o adaptive expansion, (D) unweighted PPR baseline, (E) offline ILP exact oracle on $|C| \le 100$.

### Required Metrics (All 12)
1. Task success (resolve rate), 2. Test pass rate, 3. Uncached input tokens, 4. Cache-creation tokens, 5. Cache-read tokens, 6. Output tokens, 7. Total provider-billed cost (USD), 8. Agent turns, 9. Retrieval latency, 10. ContextBench precision/recall/F1/efficiency & usage-drop, 11. Dependency completeness (% of mandatory 1-hop contracts satisfied), and 12. Strict token-budget compliance (% of calls with `Tok(Render) <= B`). *(Provider telemetry must be normalized so cache-read tokens are never double-counted with inclusive `prompt_tokens`.)*

### Leakage & Control Rules
- **Repository-Disjoint Splits:** Any calibration of $\mathbf{w}$ on ContextBench must use strictly disjoint repositories between calibration and test sets.
- **Identical Controls:** Same pinned repo commits, same LLM/temperature/turn cap, same exact tokenizer, repeated runs with statistical significance tests.

---

## 10. Design Freeze Verification Checklist

- [x] **Objective & marginal scoring agree:** Exact $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$.
- [x] **Dependency constraints do not cascade:** Strictly 1-hop `Tier 3 -> Tier 2`.
- [x] **Tier upgrades do not double-count:** Uses `u(v, ell_new) - u(v, ell_old)`.
- [x] **Budget accounting is consistent:** Memoized newline-isolated blocks + $\delta_{\text{BPE}}$ margin + final `Tok(Render) <= B` check.
- [x] **Stopping criteria are measurable:** Explicit thresholds + `has_code_tier3` guard.
- [x] **Complexity claims match the algorithm:** $O(K |C_t| |\mathcal{L}| \bar{d}_{\text{mand}})$ per round + $O(B)$ final pass.
- [x] **Cache-aware rendering is deterministic (Designed; experimentally unverified):** Two-Zone Append-Only Prefix + Dynamic Delta policy specified with stale-hash invalidation; net cache savings remain a hypothesis to be tested experimentally.
- [x] **Baselines are sufficient:** Includes Aider RepoMap, PACMS-style flat selector, Graphify, RAG, and Native Agent.
- [x] **Novelty claims are appropriately qualified:** All 7 overlapping 2024–2026 works verified and cited honestly.
