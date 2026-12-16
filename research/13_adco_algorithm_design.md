# 13 — ADCO Formal Algorithm Design (v1.0 — Historical Record)

> **Algorithm Name:** **ADCO v1.0** (*Adaptive Dependency-aware Context Optimization*)  
> **Phase:** 0.3 — Formal Algorithm Specification (Superseded by **ADCO v1.1** in [15_adco_v1_1_specification.md](15_adco_v1_1_specification.md) following the Phase 0.4 Conditional No-Go review in [14_adco_technical_review.md](14_adco_technical_review.md))  
> **Date:** 2026-12-14  
> **Status:** Preserved Historical Specification — **Do not implement v1.0.** Implement only the frozen v1.1 specification in `15_adco_v1_1_specification.md` (which fixes the objective-vs-greedy mismatch, tier-upgrade double-counting, transitive mandatory dependency cascade, knapsack tiny-item trap, hard hub blocking, and resolves UDD-1 and UDD-2).

---

## 1. Algorithm Overview & Core Mechanisms

**ADCO** addresses how an agent-agnostic context optimizer selects a compact, dependency-preserving collection of software evidence from a persistent repository knowledge graph $G$ for a coding task $Q$ under a strict token budget $B$.

ADCO consists of **three core mechanisms**:

1. **Dependency-Aware Evidence Selection:** Groups and enforces structural software contracts (e.g., symbol definitions, class envelopes, imports, callers/callees, test linkages) using tiered representations (**full code**, **compact signature**, or **metadata summary**) so that context reduction does not strip edit anchors or break semantic coherence.
2. **Token-Budget-Constrained Optimization:** Formulates context selection *before rendering* as a constrained utility-per-token optimization problem using an exact tokenizer rather than post-hoc character truncation.
3. **Adaptive Graph Expansion and Stopping:** Starts from a compact high-precision seed set and expands selectively along high-utility dependency edges only when requirement coverage is incomplete and marginal utility per token justifies the budget expenditure.

> **Scope Boundary (v1):** Trajectory-level evidence usefulness feedback (e.g., re-weighting graph priors from live agent inspection/edit signals) is deferred as a **future extension** and is not mandatory in ADCO v1.

---

## 2. Formal Inputs and Outputs

### 2.1 Inputs

| Symbol | Definition |
| :--- | :--- |
| $G = (V, E, \tau_V, \tau_E, \phi_V, \phi_E)$ | Persistent repository knowledge graph where $V$ is the set of code/document entities (files, classes, functions, methods, tests, configs), $E \subseteq V \times V$ is the set of directed typed edges, $\tau_V: V \to \mathcal{T}_V$ maps node types, $\tau_E: E \to \mathcal{T}_E$ maps relation types (e.g., `calls`, `imports`, `inherits`, `defines`, `tests`), $\phi_V$ stores node attributes (file path, line span, AST hash, mtime), and $\phi_E$ stores edge attributes (confidence $\in \{\text{EXTRACTED}, \text{INFERRED}, \text{AMBIGUOUS}\}$, call-site location). |
| $Q = (q_{\text{text}}, \mathcal{R}, \kappa)$ | Coding task specification: raw prompt/issue text $q_{\text{text}}$, extracted requirement units $\mathcal{R} = \{r_1, \dots, r_m\}$ (e.g., mentioned symbols, error stack frames, file paths, behavioral clauses), and inferred or declared task class $\kappa \in \{\text{bug\_fix}, \text{feature}, \text{refactor}, \text{test}, \text{explain}\}$. |
| $B \in \mathbb{Z}_{>0}$ | Strict maximum output token budget measured by a designated tokenizer $\text{Tok}(\cdot)$ (e.g., `cl100k_base` or model-native tokenizer). |
| $C_0 \subseteq V$ | Initial candidate evidence pool retrieved via lexical/trigram/symbol matching (or external seed ranker). |
| $D = (E_{\text{mand}}, E_{\text{opt}})$ | Partition of dependency edges into **mandatory** dependencies $E_{\text{mand}} \subseteq E$ and **optional** supporting relationships $E_{\text{opt}} \subseteq E$ conditioned on task class $\kappa$. |
| $\Theta$ | Retrieval configuration: representation tier set $\mathcal{L} = \{0, 1, 2, 3\}$ (`0=excluded`, `1=summary`, `2=signature`, `3=full_code`), maximum expansion iterations $T_{\max}$, maximum hop depth $d_{\max}$, hub degree cap $\Delta_{\text{hub}}$, marginal utility floor $\epsilon_{\text{util}}$, coverage target $\gamma_{\text{cov}}$, and scoring weights $\mathbf{w}$. |

### 2.2 Outputs

| Symbol | Definition |
| :--- | :--- |
| $S = \{(v, \ell_v) \mid v \in V, \ell_v \in \{1, 2, 3\}\}$ | Selected evidence items paired with their assigned representation tier $\ell_v$. |
| $E_S \subseteq E \cap (V_S \times V_S)$ | Preserved dependency relationships induced over selected nodes $V_S = \{v \mid (v, \ell_v) \in S\}$, including explicit indicators of satisfied vs. degraded mandatory dependencies. |
| $T_{\text{used}} = \text{Tok}(\text{Render}(S, E_S)) \le B$ | Exact rendered token count verified against budget $B$. |
| $\mathcal{X}$ | Selection explanation record: per-item utility breakdown, dependency chains that triggered inclusion or tier downgrade, and rejected high-scoring candidates with rejection reason (`budget`, `redundancy`, `low_marginal_utility`). |
| $\Omega$ | Retrieval and stopping trace: number of expansion iterations $t$, frontier size per step, coverage trajectory $\text{Cov}(S_t)$, and the exact stopping trigger(s) fired. |

---

## 3. Evidence Scoring Model

For each candidate node $v \in V$ considered at representation tier $\ell \in \{1, 2, 3\}$ given currently selected set $S$, ADCO defines a modular, interpretable utility function $U(v, \ell \mid Q, S, G)$ and an explicit token cost $c(v, \ell)$.

### 3.1 Scoring Components

All base signals are normalized to $[0, 1]$ so weights remain scale-invariant:

1. **Task Relevance $s_{\text{rel}}(v, Q) \in [0, 1]$:**
   Measures lexical, symbol-identifier, and path alignment between node $v$ and task $Q$ (e.g., IDF-weighted BM25/trigram score over symbol name, qualified path, and docstring, boosted by exact stack-trace or file-path mentions in $q_{\text{text}}$).
2. **Requirement Coverage Gain $\Delta s_{\text{cov}}(v \mid \mathcal{R}, S) \in [0, 1]$:**
   Each requirement unit $r \in \mathcal{R}$ has a soft coverage level $\text{cov}(r, S) \in [0, 1]$ (e.g., $\max_{u \in V_S} \text{match}(u, r)$). Adding $v$ yields diminishing marginal coverage:
   $$\Delta s_{\text{cov}}(v \mid \mathcal{R}, S) = \frac{1}{|\mathcal{R}|} \sum_{r \in \mathcal{R}} \max\big(0,\, \text{match}(v, r) - \text{cov}(r, S)\big)$$
   By construction, $\sum_{r \in \mathcal{R}} \text{cov}(r, S)$ is monotone submodular in $V_S$.
3. **Dependency Importance $s_{\text{dep}}(v \mid S, G, \kappa) \in [0, 1]$:**
   Captures structural coupling to already-selected or seed nodes using task-conditioned edge weights $\alpha_\kappa(\tau_E(e)) \in [0, 1]$ and hop decay $\lambda^h$ ($\lambda \in (0, 1)$):
   $$s_{\text{dep}}(v \mid S, G, \kappa) = \min\!\left(1,\, \sum_{u \in V_S \cup C_{\text{seed}}} \sum_{e=(u,v)\text{ or }(v,u)} \alpha_\kappa(\tau_E(e)) \cdot p_{\text{conf}}(e) \cdot \lambda^{\text{dist}(u,v)}\right)$$
4. **Evidence Provenance & Confidence $p_{\text{conf}}(v) \in (0, 1]$:**
   Weights deterministic AST facts higher than heuristic/inferred edges (aligned with Graphify's `VALID_CONFIDENCES`): e.g., `EXTRACTED` $= 1.0$, `INFERRED` $= \rho_{\text{inf}}$, `AMBIGUOUS` $= \rho_{\text{amb}}$ with $1.0 > \rho_{\text{inf}} > \rho_{\text{amb}} > 0$.
5. **Evidence Freshness $s_{\text{fresh}}(v) \in (0, 1]$:**
   Checks whether node $v$'s recorded content hash matches the current workspace file hash. If matching, $s_{\text{fresh}}(v) = 1.0$; if modified since graph build (stale), $s_{\text{fresh}}(v) = \rho_{\text{stale}} < 1$ (or triggers on-demand re-slice/invalidation).
6. **Tier Fidelity Factor $\eta(\ell, \kappa) \in (0, 1]$:**
   Reflects how much actionable detail tier $\ell$ delivers: $0 < \eta(1, \kappa) < \eta(2, \kappa) < \eta(3, \kappa) = 1.0$. For example, a target function to be edited requires full code ($\ell=3$), whereas an upstream interface or callee may retain high utility at signature tier ($\ell=2$).
7. **Evidence Redundancy Penalty $P_{\text{red}}(v \mid S) \in [0, 1]$:**
   Penalizes near-duplicate or overlapping context (e.g., overlapping file line spans, identical boilerplate helpers, or high MinHash/token Jaccard similarity with already-selected code):
   $$P_{\text{red}}(v \mid S) = \max_{u \in V_S} \text{sim}(v, u)$$
   where $\text{sim}(v, u) = 1$ if $v$'s span is strictly contained within an already-selected full-code span $u$.
8. **Token Cost $c(v, \ell) \in \mathbb{Z}_{>0}$:**
   Exact token count $\text{Tok}(\text{Render}(v, \ell))$ plus marginal edge-formatting tokens when $v$ is added to $S$.

### 3.2 Composite Marginal Utility

The marginal utility of adding node $v$ at tier $\ell$ to $S$ is:

$$\Delta U(v, \ell \mid Q, S, G) = \eta(\ell, \kappa) \cdot p_{\text{conf}}(v) \cdot s_{\text{fresh}}(v) \cdot \Big( w_{\text{rel}}\, s_{\text{rel}}(v, Q) + w_{\text{cov}}\, \Delta s_{\text{cov}}(v \mid \mathcal{R}, S) + w_{\text{dep}}\, s_{\text{dep}}(v \mid S, G, \kappa) - w_{\text{red}}\, P_{\text{red}}(v \mid S) \Big)$$

and the marginal utility-per-token density is:

$$\rho(v, \ell \mid Q, S, G) = \frac{\Delta U(v, \ell \mid Q, S, G)}{c(v, \ell)}$$

### 3.3 Weight Calibration Protocol (Avoiding Arbitrary Constants)

Weights $\mathbf{w} = (w_{\text{rel}}, w_{\text{cov}}, w_{\text{dep}}, w_{\text{red}})$ with $w_{\text{rel}} + w_{\text{cov}} + w_{\text{dep}} = 1$ and $w_{\text{red}} \ge 0$, as well as tier fidelities $\eta(\ell, \kappa)$ and edge weights $\alpha_\kappa$, must **not** be hand-picked arbitrarily:

1. **Development Split Calibration:** Split ContextBench into a held-out **validation/calibration split** (e.g., 15–20% of repositories, disjoint by repository from the test split) and a **test split**.
2. **Grid / Bayesian Optimization:** Optimize $\mathbf{w}$ on the calibration split to maximize ContextBench F1 / recall under fixed token budgets $B \in \{1\text{k}, 2\text{k}, 4\text{k}, 8\text{k}\}$.
3. **Sensitivity Analysis:** Report performance across $\pm 25\%$ perturbations of each weight to verify robustness and detect over-tuning.
4. **Uniform-Weight Baseline:** Always include an unweighted baseline ($w_{\text{rel}} = w_{\text{cov}} = w_{\text{dep}} = 1/3$, $w_{\text{red}} = 0$) in ablations.

---

## 4. Dependency-Aware Selection

### 4.1 Dependency Taxonomy & Mandatory vs. Optional Partition

| Relationship Type | Graph Edge(s) | Mandatory vs. Optional (Task-Conditioned) | Minimum Required Tier ($\ell_{\min}$) |
| :--- | :--- | :--- | :--- |
| **Class / Enclosing Scope** | `contains` / `method_of` | **Mandatory** whenever a method is selected (preserves class name, attributes, and indentation/edit anchor) | Tier 2 (class header + field signatures) |
| **Imports & Referenced Symbols** | `imports`, `uses_type` | **Mandatory** for unresolved local types/symbols referenced inside a selected full-code node | Tier 2 (import line / type signature) |
| **Function Definitions & Callees** | `calls` | **Mandatory** (1-hop) for directly called project-local helpers in `bug_fix`/`refactor`; **Optional** beyond 1-hop | Tier 2 (signature + docstring); Tier 3 if implicated in stack trace |
| **Callers (Reverse Impact)** | `called_by` | **Mandatory** for `refactor` (signature changes); **Optional** for `bug_fix`/`explain` | Tier 2 (call-site snippet / signature) |
| **Interfaces & Implementations** | `implements`, `inherits` | **Mandatory** when editing a concrete override or base contract | Tier 2 (interface/base method signature) |
| **Tests & Exercised Code** | `tests` | **Mandatory** for `test` tasks; **Optional** (high priority) for `bug_fix` | Tier 2 or Tier 3 (failing test body) |
| **Data & Control Dependencies** | `data_dep`, `ctrl_dep` (when available) | **Mandatory** within the same function/module slice if CFG/DDG edges exist; **Optional** cross-module | Tier 3 (minimal slice) or Tier 2 |

### 4.2 Representation Tiers

Every selected node $v$ is rendered at one of three non-zero tiers:

- **Tier 3 (`full_code`):** Exact source code span with file path and line numbers (preserves exact edit anchors for coding agents).
- **Tier 2 (`signature`):** Compact AST skeleton—imports, class header, function/method signature, type annotations, and docstring (body elided as `...`).
- **Tier 1 (`summary`):** One-line graph metadata (`NODE label [src=... loc=...]`) + incident edge list (matches Graphify's `NODE` line cost).

### 4.3 Dependency Closure & Budget-Conflict Resolution

When a node $v$ is selected at tier $\ell_v$, its mandatory dependency set is $M(v) = \{u \mid (v, u) \in E_{\text{mand}}\}$ with minimum required tier $\ell_{\min}(u \mid v) \in \{1, 2, 3\}$.

- **Bundle Cost:** Selecting $v$ requires an atomic **dependency bundle** $\mathcal{B}(v, \ell_v) = \{(v, \ell_v)\} \cup \{(u, \ell_{\min}(u \mid v)) \mid u \in M(v),\, \ell_u^{\text{curr}} < \ell_{\min}(u \mid v)\}$, whose incremental token cost is:
  $$c_{\text{bundle}}(v, \ell_v \mid S) = c(v, \ell_v) - c(v, \ell_v^{\text{curr}}) + \sum_{u \in M(v) \setminus \text{satisfied}} \Big(c(u, \ell_{\min}(u \mid v)) - c(u, \ell_u^{\text{curr}})\Big)$$
- **When All Dependencies Cannot Fit in $B$:** ADCO applies a deterministic **3-step graceful degradation** rather than silently dropping edges or exceeding $B$:
  1. **Tier Downgrade of Dependencies:** Downgrade non-seed mandatory dependencies $u \in M(v)$ from Tier 3 $\to$ Tier 2 (signature) $\to$ Tier 1 (metadata pointer), preserving the contract link at minimal token cost.
  2. **Tier Downgrade of Non-Target Nodes:** If $v$ itself is a supporting node (not a primary edit target), downgrade $v$ from Tier 3 $\to$ Tier 2.
  3. **Explicit Incompleteness Annotation:** If even Tier 1 pointers cannot fit within $B$, reject the bundle and record an explicit `[DEPENDENCY_OMITTED: u -> v]` notice in $\mathcal{X}$ so the agent knows a dependency was excluded rather than non-existent.

---

## 5. Token-Budget Optimization Formulation

### 5.1 Mathematical Formulation

Let $x_{v, \ell} \in \{0, 1\}$ denote selecting node $v \in V$ at representation tier $\ell \in \{1, 2, 3\}$. Define the selected set $S(x) = \{(v, \ell) \mid x_{v,\ell} = 1\}$.

$$\max_{x \in \{0,1\}^{|V| \times 3}} \quad F(x) = \sum_{v \in V} \sum_{\ell=1}^{3} \tilde{u}(v, \ell)\, x_{v,\ell} + w_{\text{cov}}\, \text{Cov}(S(x), \mathcal{R}) - w_{\text{red}} \sum_{\{u,v\} \subseteq V} \text{sim}(u, v)\, y_u y_v$$

subject to:

1. **Single-Tier Exclusivity:**
   $$\sum_{\ell=1}^{3} x_{v,\ell} \le 1 \qquad \forall v \in V \qquad \text{(with } y_v = \sum_{\ell=1}^{3} x_{v,\ell} \in \{0, 1\}\text{)}$$
2. **Strict Token Budget Constraint:**
   $$\sum_{v \in V} \sum_{\ell=1}^{3} c(v, \ell)\, x_{v,\ell} + c_{\text{edges}}(S(x)) + c_{\text{overhead}} \le B$$
3. **Mandatory Dependency Implication Constraints:**
   $$\sum_{\ell' \ge \ell_{\min}(u \mid v)} x_{u,\ell'} \ge x_{v,\ell} \qquad \forall (v, u) \in E_{\text{mand}},\; \forall \ell \in \{2, 3\}$$

where $\tilde{u}(v, \ell) = \eta(\ell, \kappa)\, p_{\text{conf}}(v)\, s_{\text{fresh}}(v)\, (w_{\text{rel}} s_{\text{rel}}(v, Q) + w_{\text{dep}} s_{\text{dep}}(v))$, and $c_{\text{edges}}(S(x))$ is the exact token cost of rendering induced edges $E_S$.

### 5.2 Comparison of Optimization Approaches

| Approach | How It Applies to ADCO | Time Complexity | Practical Feasibility & Mathematical Caveats |
| :--- | :--- | :--- | :--- |
| **Bundle-Aware Marginal Greedy** *(Recommended v1)* | At each step, evaluates feasible bundles $\mathcal{B}(v, \ell)$ and selects $\arg\max \Delta U(\mathcal{B}) / c_{\text{bundle}}(\mathcal{B})$ (plus single-best-bundle check). | $O(K \cdot |C| \cdot \bar{d}_{\text{mand}})$ where $K$ is selected count | **Highest practical feasibility** (millisecond latency). **No worst-case approximation guarantee** claimed because mandatory dependency implications and redundancy penalties break pure monotone submodularity. |
| **Multiple-Choice Knapsack (MCKP) / Precedence-Constrained Knapsack (PCKP)** | Models tiered choices $\ell \in \{1,2,3\}$ with precedence edges $E_{\text{mand}}$. | NP-hard in general; pseudo-polynomial $O(|C| \cdot B)$ only for tree-structured precedence graphs | Code dependency graphs contain cycles (mutual recursion, import cycles), violating tree-PCKP assumptions. |
| **Submodular Maximization under Knapsack Constraint** | Applies *only* if $E_{\text{mand}} = \emptyset$ and redundancy is formulated as a coverage/facility-location function (then modified greedy achieves $(1 - 1/\sqrt{e})$ or $(1 - 1/e)$ via Sviridenko's algorithm). | $O(|C|^5)$ for $(1-1/e)$ or $O(K |C|)$ for greedy | **Assumptions do NOT hold** once mandatory dependency constraints $E_{\text{mand}}$ are enforced (feasible set is no longer a downward-closed independence system). Therefore, ADCO does **not** claim submodular approximation guarantees. |
| **Integer Linear Programming (ILP)** | Exact solver (e.g., HiGHS / CBC) over linearized formulation on a pruned candidate pool ($|C| \le 100$). | Exponential worst-case; fast ($<100$ ms) for $|C| \le 50$ | **Feasible as an offline oracle / upper-bound benchmark** in experiments to measure how close Bundle-Aware Greedy gets to exact optimality on small candidate pools. |

---

## 6. Adaptive Graph Expansion

Instead of running fixed-depth BFS (`depth=3`) upfront as in Graphify, ADCO starts from a compact seed set and expands **iteratively on demand**:

1. **Initial Candidate Selection:**
   Retrieve top-$k_0$ seed nodes $C_0$ using lexical/trigram/symbol matching (plus exact stack-trace/file-path matches from $Q$). Run initial budgeted selection on $C_0$ to produce $S_0$.
2. **Frontier & Expansion Operations:**
   At iteration $t$, construct the active frontier $F_t \subseteq V_{S_t}$ consisting of selected nodes that have unsatisfied references, low local coverage, or high relevance. Generate 1-hop neighbors $N(F_t)$ via:
   - **Forward expansion:** callees, imported definitions, base classes/interfaces.
   - **Backward expansion:** callers (prioritized for `refactor`), tests (prioritized for `bug_fix`/`test`).
3. **Hub & Noise Filtering (Avoiding Irrelevant Neighbors):**
   - **Degree Cap:** Do not expand transitively through high-degree utility hubs ($\deg(v) > \Delta_{\text{hub}}$, e.g., p99 degree or logging/util modules) unless $v$ is an explicit seed.
   - **Edge-Type Filtering:** Restrict expansion edges to task-relevant relation types ($\alpha_\kappa(\tau_E(e)) > 0$).
   - **Confidence Filtering:** Down-weight or skip `AMBIGUOUS` edges unless no `EXTRACTED` path exists.
4. **Expansion Priority:**
   Rank candidate neighbors $u \in N(F_t) \setminus V_{S_t}$ by bundle-adjusted marginal utility-per-token $\rho_{\text{bundle}}(u, \ell \mid Q, S_t, G)$ and admit the highest-priority feasible bundle(s).

---

## 7. Explicit Stopping Criteria

ADCO terminates expansion at iteration $t$ as soon as **any** of the following four measurable conditions holds:

| Trigger | Formal Condition | How It Is Measured |
| :--- | :--- | :--- |
| **1. Sufficient Coverage** | $\text{Cov}(S_t, \mathcal{R}) \ge \gamma_{\text{cov}}$ **and** $\text{UnresolvedMand}(S_t) = 0$ | Soft requirement coverage reaches threshold $\gamma_{\text{cov}} \in (0, 1]$ (e.g., $0.90$) and all mandatory dependencies of selected nodes are satisfied at $\ge \ell_{\min}$. |
| **2. Marginal Utility Floor** | $\max_{(u, \ell) \in \text{Feasible}(C_t)} \rho_{\text{bundle}}(u, \ell \mid Q, S_t, G) < \epsilon_{\text{util}}$ | No candidate bundle yields enough marginal utility per token to justify spending additional budget. |
| **3. Budget Exhaustion** | $B - T_{\text{used}}(S_t) < \min_{(u, \ell) \in C_t} c_{\text{bundle}}(u, \ell \mid S_t)$ | Remaining token budget cannot accommodate even the smallest feasible Tier-1/Tier-2 candidate bundle. |
| **4. Depth / Iteration Cap** | $t \ge T_{\max}$ **or** $\text{hop}(F_t) \ge d_{\max}$ | Hard safety bound on latency and runaway multi-hop drift (e.g., $T_{\max} = 4$, $d_{\max} = 3$). |

---

## 8. Algorithm Pseudocode

### 8.1 Main ADCO Procedure

```text
ALGORITHM ADCO(G, Q, B, C_0, D, Theta):
  Input:  Knowledge graph G, Task Q=(q_text, R, kappa), Budget B,
          Initial seeds C_0, Dependencies D=(E_mand, E_opt), Config Theta
  Output: (S, E_S, T_used, X, Omega)

  S <- empty set; C <- C_0; t <- 0; Omega <- empty trace; X <- empty log
  // Phase 1: Initial compact selection over seeds
  (S, T_used, X) <- DEPENDENCY_AWARE_SELECT(G, Q, C, S, B, D, Theta, X)

  // Phase 2: Adaptive expansion loop
  while not SHOULD_STOP(G, Q, S, C, T_used, B, t, Theta, Omega):
      t <- t + 1
      C_new <- ADAPTIVE_EXPAND(G, Q, S, C, D, Theta)
      if C_new is empty:
          record("empty_frontier", Omega)
          break
      C <- C union C_new
      (S_next, T_next, X) <- DEPENDENCY_AWARE_SELECT(G, Q, C, S, B, D, Theta, X)
      if S_next == S:
          record("no_feasible_gain", Omega)
          break
      S <- S_next; T_used <- T_next
      record_step(t, |S|, T_used, Cov(S, R), Omega)

  E_S <- INDUCED_EDGES(G, V(S))
  return (S, E_S, T_used, X, Omega)
```

### 8.2 Evidence Scoring Procedure

```text
PROCEDURE SCORE_BUNDLE(v, ell, G, Q, S, D, Theta):
  bundle <- BUILD_MANDATORY_BUNDLE(v, ell, G, S, D)
  cost <- EXACT_TOKEN_COST(bundle, S, G)   // via Tok(Render(...))
  if cost <= 0:
      return (-infinity, cost, bundle)

  delta_U <- 0
  for (u, ell_u) in bundle:
      rel   <- TASK_RELEVANCE(u, Q)
      cov   <- MARGINAL_COVERAGE(u, Q.R, S)
      dep   <- DEPENDENCY_IMPORTANCE(u, S, G, Q.kappa)
      red   <- REDUNDANCY_PENALTY(u, S)
      conf  <- PROVENANCE_CONFIDENCE(u, G)
      fresh <- FRESHNESS_FACTOR(u, G)
      fid   <- TIER_FIDELITY(ell_u, Q.kappa)
      delta_U <- delta_U + fid * conf * fresh * (w_rel*rel + w_cov*cov + w_dep*dep - w_red*red)

  density <- delta_U / cost
  return (density, cost, bundle)
```

### 8.3 Dependency-Aware Selection Procedure

```text
PROCEDURE DEPENDENCY_AWARE_SELECT(G, Q, C, S, B, D, Theta, X):
  T_used <- EXACT_RENDER_TOKENS(S, G)
  loop:
      best <- None; best_density <- -infinity
      for v in C:
          for ell in {3, 2, 1}:
              if CURRENT_TIER(S, v) >= ell:
                  continue
              (density, cost, bundle) <- SCORE_BUNDLE(v, ell, G, Q, S, D, Theta)
              if T_used + cost > B:
                  // Try graceful degradation of non-seed mandatory deps
                  bundle <- DEGRADE_BUNDLE_TIERS(bundle, B - T_used, Q, G)
                  (density, cost, bundle) <- RESCORE_IF_FEASIBLE(bundle, B - T_used, ...)
              if bundle is feasible and density > best_density:
                  best <- (bundle, cost, density)
                  best_density <- density
      if best is None or best_density < Theta.epsilon_util:
          log_rejections(C, S, X)
          break
      S <- APPLY_BUNDLE(S, best.bundle)
      T_used <- EXACT_RENDER_TOKENS(S, G)
      log_selection(best, X)
  return (S, T_used, X)
```

### 8.4 Adaptive Expansion Procedure

```text
PROCEDURE ADAPTIVE_EXPAND(G, Q, S, C, D, Theta):
  C_new <- empty set
  frontier <- SELECT_ACTIVE_FRONTIER(S, Q, G)
  for u in frontier:
      if DEGREE(G, u) > Theta.Delta_hub and u not in C_0:
          continue   // Hub transit guard
      for e = (u, w) or (w, u) in INCIDENT_EDGES(G, u):
          if w in C:
              continue
          if EDGE_WEIGHT(Q.kappa, e.relation) == 0:
              continue
          if e.confidence == AMBIGUOUS and HAS_EXTRACTED_PATH(G, u):
              continue
          C_new <- C_new union {w}
  return C_new
```

### 8.5 Stopping Procedure

```text
PROCEDURE SHOULD_STOP(G, Q, S, C, T_used, B, t, Theta, Omega):
  if t >= Theta.T_max:
      record("max_iterations", Omega); return True
  if COV(S, Q.R) >= Theta.gamma_cov and UNRESOLVED_MANDATORY(S, D) == 0:
      record("coverage_sufficient", Omega); return True
  if B - T_used < MIN_POSSIBLE_BUNDLE_TOKENS(C, S, G):
      record("budget_exhausted", Omega); return True
  if MAX_MARGINAL_DENSITY(C, S, G, Q, D, Theta) < Theta.epsilon_util:
      record("marginal_utility_floor", Omega); return True
  return False
```

---

## 9. Complexity Analysis

Let $|V|$ be total graph nodes, $|E|$ total edges, $|C_t|$ candidate pool size at iteration $t$ ($|C_t| \ll |V|$), $\bar{d}$ average node degree, $\bar{d}_{\text{mand}}$ average mandatory dependency count per node, $K = |V_S|$ final selected nodes, and $T \le T_{\max}$ expansion iterations.

| Stage | Time Complexity | Space Complexity | Primary Bottleneck |
| :--- | :--- | :--- | :--- |
| **Initial Candidate Retrieval** | $O(|C_0| \log |C_0|)$ with trigram/inverted index (worst-case $O(|V|)$ fallback) | $O(|V| + |E|)$ for graph + index | Index lookup on large (>100k node) monorepos |
| **Evidence Scoring & Tokenization** | $O(|C_t| \cdot |\mathcal{L}| \cdot \bar{d}_{\text{mand}} \cdot L_{\text{tok}})$ where $L_{\text{tok}}$ is avg tokenization time per slice | $O(|C_t| \cdot |\mathcal{L}|)$ cached token counts | Repeated tokenization if `Tok(Render(v, ell))` is not memoized per `(node_hash, tier)` |
| **Dependency Closure** | $O(|C_t| \cdot \bar{d}_{\text{mand}})$ (1-hop mandatory closure; bounded by $\Delta_{\text{hub}}$) | $O(|C_t| \cdot \bar{d}_{\text{mand}})$ | High-degree utility classes if $\Delta_{\text{hub}}$ is too large |
| **Budgeted Greedy Selection** | $O(K \cdot |C_t| \cdot |\mathcal{L}| \cdot \bar{d}_{\text{mand}})$ (with priority queue / lazy evaluation: $O((|C_t| + K \log |C_t|)\cdot \bar{d}_{\text{mand}})$) | $O(|C_t|)$ | Re-evaluating marginal coverage/redundancy for all candidates without lazy heap updates |
| **Adaptive Expansion** | $O(T \cdot |F_t| \cdot \min(\bar{d}, \Delta_{\text{hub}}))$ | $O(|C_T|)$ | Expanding noisy neighborhoods if task edge-filtering is too loose |
| **Total ADCO (v1)** | $O\big(T \cdot K \cdot |C_T| \cdot \bar{d}_{\text{mand}}\big)$ (with memoized token counts) | $O(|V| + |E| + |C_T|)$ | Candidate pool growth $|C_T|$ and tokenization overhead (mitigated by memoization + hub cap) |

---

## 10. Worked Example *(Hypothetical Illustration)*

> **Disclaimer:** All repository entities, token counts, and scores below are **hypothetical** and strictly for illustrating ADCO's mechanics.

### Scenario
- **Task $Q$ (`bug_fix`):** *"Fix `ExpiredTokenError` not being raised when `verify_jwt()` receives a token whose `exp` claim equals `now`."*
- **Requirements $\mathcal{R}$:** $\{r_1=\text{`verify\_jwt`},\; r_2=\text{`ExpiredTokenError`},\; r_3=\text{`exp == now` test}\}$.
- **Strict Token Budget:** $B = 500$ tokens. Stopping thresholds: $\gamma_{\text{cov}} = 0.90$, $\epsilon_{\text{util}} = 0.0008$ util/token, $T_{\max} = 3$.

### Hypothetical Candidate Nodes & Dependencies

| Node | Role | Dependencies ($E_{\text{mand}}$) | Tier 3 (Full) Tokens | Tier 2 (Sig) Tokens | Tier 1 (Meta) Tokens |
| :--- | :--- | :--- | :---: | :---: | :---: |
| `v1`: `auth.py::verify_jwt` | Target function | `v2` (uses `ExpiredTokenError`), `v3` (calls `_now_utc`) | 220 | 45 | 20 |
| `v2`: `errors.py::ExpiredTokenError` | Exception class | — | 60 | 25 | 15 |
| `v3`: `time_util.py::_now_utc` | Helper function | — | 70 | 25 | 15 |
| `v4`: `auth.py::AuthService` | Enclosing class of `v1` | — | 400 | 55 | 20 |
| `v5`: `test_auth.py::test_jwt_expiry` | Relevant unit test (1-hop `tests -> v1`) | `v1` | 150 | 40 | 20 |
| `v6`: `logger.py::log_event` | High-degree utility hub ($\deg = 120 > \Delta_{\text{hub}}=50$) | — | 90 | 30 | 15 |

### Step-by-Step Execution

1. **Initial Seed Selection ($t=0$, $C_0 = \{v_1, v_2\}$):**
   - `v1` at Tier 3 requires mandatory bundle $\mathcal{B}(v_1, 3) = \{(v_1, 3), (v_4, 2), (v_2, 2), (v_3, 2)\}$ (enclosing class header + exception signature + callee signature).
   - Bundle cost $= 220 + 55 + 25 + 25 + 20_{\text{edges}} = 345 \le 500$. Marginal utility $= 0.82 \implies \rho = 0.00238 \ge \epsilon_{\text{util}}$. **Selected!**
   - Remaining budget: $500 - 345 = 155$ tokens. Coverage $\text{Cov}(S_0, \mathcal{R}) = 2/3 = 0.67 < 0.90$ ($r_3$ uncovered).
2. **Adaptive Expansion ($t=1$):**
   - Frontier $F_1 = \{v_1\}$ expands 1-hop along `tests` and `calls` edges: discovers `v5` (`test_jwt_expiry`) and sees `v6` (`log_event`).
   - `v6` is **rejected by hub guard** ($\deg = 120 > 50$) and low task relevance.
   - `v5` (`test_jwt_expiry`) at Tier 3 costs $150 + 5_{\text{edge}} = 155$ tokens $\implies$ fits remaining budget ($345 + 155 = 500 \le 500$)! Marginal utility $= 0.31$ (covers $r_3$) $\implies \rho = 0.00200 \ge \epsilon_{\text{util}}$. **Selected!**
3. **Stopping Check ($t=1$):**
   - $\text{Cov}(S_1, \mathcal{R}) = 3/3 = 1.00 \ge 0.90$ **and** $\text{UnresolvedMand}(S_1) = 0$ **and** $B - T_{\text{used}} = 0$.
   - **STOP triggered** (`coverage_sufficient` & `budget_exhausted`).
4. **Result:**
   - **Selected:** `v1` (Full), `v5` (Full), `v4` (Signature), `v2` (Signature), `v3` (Signature) = **500 tokens exact**.
   - **Rejected:** `v4` full body (400 tokens—would blow budget), `v6` (hub noise). Notice how Tier-2 signatures preserved all structural contracts while fitting both the buggy function and its test inside 500 tokens.

---

## 11. Baseline and Ablation Design

All variants run under identical repository snapshots, model/temperature settings, token budgets $B$, and evaluation harnesses (ContextBench + SWE-bench Lite/Verified):

| Arm / Ablation | What It Removes / Changes | Primary Evaluation Metrics |
| :--- | :--- | :--- |
| **Baseline 1: Native Agent** | No KG; standard `grep`/`read`/`list` exploration | Resolve rate, total billed cost (input + cache-read + output), turns |
| **Baseline 2: Conventional RAG** | BM25 / dense chunk retrieval (no KG) | ContextBench Precision/Recall/F1, resolve rate, cost |
| **Baseline 3: Graphify Upstream** | Fixed-depth BFS (`depth=3`) + post-hoc `char_budget` truncation | Budget adherence (overrun rate), ContextBench F1, resolve rate, cost |
| **Ablation A: ADCO w/o Dependency-Aware Selection** | Sets $E_{\text{mand}} = \emptyset$ and disables Tier-2 dependency bundling (independent node selection only) | Edit-anchor errors, extra retrieval turns, resolve rate, cost |
| **Ablation B: ADCO w/o Token-Budget Optimization** | Replaces utility-per-token bundle selection with rank-by-relevance + post-hoc truncation | Token efficiency, ContextBench Precision/Usage Drop, budget overruns |
| **Ablation C: ADCO w/o Adaptive Expansion** | Replaces iterative expansion + stopping with fixed 2-hop / 3-hop candidate pool upfront | Retrieval latency, irrelevant-node ratio, ContextBench Precision |
| **D: Full ADCO** | All three mechanisms combined (plus unweighted $\mathbf{w}$ sensitivity check) | All metrics: Resolve rate, success-adjusted end-to-end cost, cache-read tokens, turns, ContextBench F1 & Usage Drop |

---

## 12. Related-Work Distinction & Unresolved Novelty Questions

| System | Key Similarity to ADCO | Key Technical Distinction of ADCO | Unresolved Novelty / Overlap Questions |
| :--- | :--- | :--- | :--- |
| **Graphify** (`v0.9.130`) | Persistent AST KG, trigram/IDF scoring, hub-degree cap | ADCO replaces fixed-depth BFS + post-hoc `char_budget` (4–6x edge overrun) with pre-render utility-per-token bundle selection and tiered code slicing | Need to verify how much of the gain comes from Tier-2/Tier-3 code slicing vs. Graphify's metadata-only output |
| **RepoGraph** (`arXiv:2410.14684`) | Tree-sitter code graph, def/ref structure | ADCO adds explicit token-budget optimization, tiered representation, and adaptive stopping | Does ADCO outperform RepoGraph's ego-graph when both are given identical token ceilings? |
| **CodexGraph** (`arXiv:2408.03910`) | Graph DB over code repositories | ADCO optimizes subgraph selection deterministically under budget $B$ rather than relying on LLM-written graph queries | Latency vs. flexibility trade-off compared to LLM-generated Cypher queries |
| **LocAgent** (`arXiv:2503.09089`) | Heterogeneous code graph + multi-hop navigation | LocAgent targets localization; ADCO targets budgeted, dependency-preserving context packing for full issue resolution | Could LocAgent be used as an upstream seed generator for ADCO? |
| **GraphCoder** (`arXiv:2406.07003`) | Dependency-preserving slicing (CFG/CDG/DDG) | GraphCoder targets single-turn code completion; ADCO generalizes dependency-preserving tiered packing to multi-turn agentic SWE tasks under budget $B$ | Whether lightweight AST/call/import edges suffice or full CFG/DDG analysis is required |
| **Repoformer** (`arXiv:2403.10059`) | Avoids unnecessary retrieval | Repoformer is a trained binary skip/retrieve gate for completion; ADCO is training-free, agent-agnostic, and budget-constrained | Whether combining a selective trigger with ADCO further reduces turns |
| **AgentDiet** (`arXiv:2509.23586`) & **Obs. Masking** (`arXiv:2508.21433`) | Reduces coding-agent token consumption | Orthogonal: they compress *past trajectory observations*; ADCO optimizes *what is retrieved from the KG* before entering context | Whether combining ADCO + Observation Masking yields additive end-to-end cost savings |
| **Weinberger & Hozez** (`arXiv:2607.12161`) | End-to-end billed cost & prompt-cache analysis | Directly motivates ADCO's dependency-preserving tiers (to avoid trajectory distortion) and cache-aware cost evaluation | Must verify empirically whether ADCO preserves prompt-cache prefix stability across turns |

---

## 13. Assumptions, Limitations & Unresolved Design Decisions

### Explicit Assumptions
1. Repository knowledge graphs (e.g., via Graphify's `tree-sitter` extractors) are reasonably accurate, though static analysis can miss dynamic dispatch or reflection (`terse.py:13-18` in Graphify documents call-site under-reporting).
2. Exact token counts can be computed locally with a fast tokenizer (`tiktoken` or model-equivalent) and memoized per `(node_hash, tier)`.

### Limitations
1. **No worst-case approximation guarantee:** Because mandatory dependency constraints break downward-closedness, Bundle-Aware Greedy is a heuristic whose empirical gap to exact ILP must be measured experimentally.
2. **Dynamic/runtime dependencies:** Static AST graphs cannot capture runtime-only bindings (e.g., dependency injection, monkey-patching) without dynamic traces or fallback search.

### Unresolved Design Decisions (Flagged for Phase 1 Scoping)
- **UDD-1 (Prompt-Cache Stability):** How should ADCO order rendered evidence across turns so that incremental additions append to—rather than invalidate—the LLM's prompt-cache prefix (`arXiv:2607.12161`)?
- **UDD-2 (Requirement Extraction $\mathcal{R}$):** Should $\mathcal{R}$ be extracted purely deterministically (regex/AST symbol/stack-trace parser) or via a lightweight LLM call?
- **UDD-3 (CFG/DDG Availability):** Should ADCO v1 rely solely on Graphify's AST/call/import/class edges, or add intra-procedural data-dependence slicing for Python?
- **UDD-4 (Exact ILP Oracle Scope):** On what candidate-pool size ($|C| \le 50$) should we run the offline ILP upper-bound comparison?

---

## 14. References

- Ouyang et al. (2025). *RepoGraph: Enhancing AI Software Engineering with Repository-level Code Graph*. ICLR 2025 (`arXiv:2410.14684`).
- Wu et al. (2024). *Repoformer: Selective Retrieval for Repository-Level Code Completion*. ICML 2024 (`arXiv:2403.10059`).
- Liu et al. (2024). *CodexGraph: Bridging Large Language Models and Code Repositories via Code Graph Databases* (`arXiv:2408.03910`).
- Li et al. (2024). *Simple is Effective: The Roles of Graphs and Large Language Models in Knowledge-Graph-Based Retrieval-Augmented Generation (SubgraphRAG)* (`arXiv:2410.20724`).
- Liu et al. (2024). *GraphCoder: Enhancing Repository-Level Code Completion via Code Context Graph-based Retrieval and Language Model* (`arXiv:2406.07003`).
- Chen et al. (2025). *LocAgent: Graph-Guided LLM Agents for Code Localization* (`arXiv:2503.09089`).
- Xiao et al. (2025). *Improving the Efficiency of LLM Agent Systems through Trajectory Reduction (AgentDiet)* (`arXiv:2509.23586`).
- Lindenbauer et al. (2025). *The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for Agent Context Management* (`arXiv:2508.21433`).
- Chen et al. (2025/2026). *Prometheus: Unified Knowledge Graphs for Issue Resolution in Multilingual Codebases* (`arXiv:2507.19942`).
- ContextBench Authors (2026). *ContextBench: A Benchmark for Context Retrieval in Coding Agents* (`arXiv:2602.05892`).
- Weinberger & Hozez (2026). *Token Reduction Is Not Cost Reduction: An Empirical Study of End-to-End Efficiency in API-Based Coding Agents* (`arXiv:2607.12161`).
- Graphify Upstream Source Audit: `research/11_graphify_architecture_audit.md` (`Graphify-Labs/graphify`, commit `27692ddc`).
