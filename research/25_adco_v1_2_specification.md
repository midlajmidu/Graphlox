# 25 — ADCO v1.2 Formal Mathematical Specification, Design Rationale & Experimental Protocol

> **Algorithm Name:** **ADCO v1.2** (*Adaptive Dependency-aware Context Optimization, Version 1.2*)  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Date:** 2026-12-15  
> **Document Status:** **Formal Research Design Draft — Pending Independent Mathematical & Consistency Audit (NOT IMPLEMENTED)**  
> **Predecessor Preservation:** Frozen **ADCO v1.1** ([15_adco_v1_1_specification.md](15_adco_v1_1_specification.md), [16_adco_v1_1_final_consistency_audit.md](16_adco_v1_1_final_consistency_audit.md)), canonical `src/graphlox/optimization/`, and all prior experimental results (`research_eval_18task.*`, `live_agent_acceptance.*`, `post_acceptance_12task_benchmark.*`) remain **100% unmodified**.  
> **Epistemic Discipline:** No superiority over BM25 or ADCO v1.1 is claimed on the basis of the 12-task post-acceptance pilot ($n=12$, underpowered for binary pass significance). Every mechanism proposed below is a falsifiable research hypothesis subject to pre-registered statistical testing.

---

## 1. H1, H2, and H3 Interaction Analysis & Design Rationale

### 1.1 Empirical Decomposition of Experimental Variants (`n = 12` Live Tasks, `qwen3:1.7b`)

From [post_acceptance_analysis.json](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/analysis/post_acceptance_analysis.json) and [24_post_acceptance_adco_investigation.md](24_post_acceptance_adco_investigation.md), decomposing the main effects and interactions of **H1** (edit-task fidelity calibration `eta(2)=0.30` + `IMPORT` Tier-3 cap), **H2** (callable-focused anchor + non-module mandatory closure), and **H3** (`H1 + H2`) reveals four structural lessons:

| Factor / Interaction | Comparison | Code Pass ($\Delta$) | Bug Fix ($\Delta$) | Feature ($\Delta$) | Target T3 ($\Delta$, $n=7$) | Gold Recall ($\Delta$) | Callable Dep Comp ($\Delta$) | `v1.1` Dep Comp ($\Delta$) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Baseline Frozen ADCO v1.1** | — | `4/9` (`44.4%`) | `0/3` | `3/3` | `1/7` (`14.3%`) | `0.610` | `0.831` | `1.000` |
| **Main Effect of H1** (`eta(2)=0.30` + no `IMPORT` T3) | `H1 - v1.1` | `+3/9` (`+33.3 pp`) | **`+3/3`** | `-1/3` | **`+5/7`** | `+0.083` | `-0.548` | `-0.712` |
| **Main Effect of H2** (Callable Anchor + non-`MODULE` deps) | `H2 - v1.1` | `+1/9` (`+11.1 pp`) | `+1/3` | `-1/3` | `+3/7` | `+0.132` | `-0.339` | `-0.684` |
| **Combined Effect H3** (`H1 + H2`) | `H3 - v1.1` | `+3/9` (`+33.3 pp`) | **`+3/3`** | `-1/3` | **`+5/7`** | **`+0.159`** | `-0.317` | `-0.694` |
| **Incremental Value of H2 given H1** | `H3 - H1` | `0/9` | `0/3` | `0/3` | `0/7` | **`+0.076`** | **`+0.231`** | `+0.018` |
| **Incremental Value of H1 given H2** | `H3 - H2` | **`+2/9` (`+22.2 pp`)** | **`+2/3`** | `0/3` | **`+2/7`** | `+0.027` | `+0.022` | `-0.010` |

### 1.2 Four Causal Conclusions Driving ADCO v1.2

1. **Calibration (`H1`) and structural scoping (`H2`) are complementary, not redundant:**
   - **H1** was *necessary* to lift `bug_fix` from `0/3 → 3/3` (`H3 - H2 = +2/3` bug fixes) because under frozen `eta(2)=0.55`, unanchored Tier-2 signature packing outscored anchored Tier-3 states by $>15\%$, defeating H2's anchor guard on `bug_02` and `bug_03`.
   - **H2** was *necessary* for retrieval precision and collaborator retention (`H3 - H1 = +0.076` gold recall, reaching **`0.769`**—the highest of all 5 arms—and **`+0.231`** callable dependency completeness over H1 alone) because H1 still suffered from `MODULE` mandatory-closure bloat (`+593` tokens on `expansion`).
2. **Indiscriminate Solo-T3 Fallback Was a Design Defect Shared by H1, H2, and H3:**
   - All three prototypes allowed a seed symbol to drop **all** mandatory dependencies (`solo = {v: T3}`) when a full bundle exceeded remaining budget. That single relaxation drove `dep_v1_1` from `1.000 → 0.288–0.316` (Wilcoxon $p = 0.00049$) and directly caused `feat_03_inventory_process_order` to **fail** across H1, H2, and H3 while frozen ADCO v1.1 **passed** (`3/3` Feature).
   - On `feat_03`, `OrderProcessor.process_order` was an unimplemented 2-line `raise NotImplementedError` stub. Upgrading an empty stub to Tier 3 wasted tokens and displaced mandatory cross-file collaborator contracts (`AuditEvent`, `OrderReceipt`, `WarehouseService.reserve_stock`).
3. **Two Unresolved Failure Modes Remained Outside H1–H3:**
   - **`EXPLAIN` / Dependency Tracing (`0/3` across ADCO arms):** Retaining `eta(2, EXPLAIN) = 0.70` kept queried functions (`build_and_degrade_bundle`, `run_task_with_retry`, `fulfill_single`) at Tier 0/2 (signatures only, hiding internal call expressions), whereas `bm25_flat` passed `trace_01` (`trace_recall = 1.0`) by delivering the Tier-3 body.
   - **Two-Zone Post-ADCO Header Eviction (`billing_T1`) & UDD-2 Noise (`taskflow_T1`):** Because `ADCOOptimizer` did not reserve Two-Zone headers (`# Zone 2: Turn t Context Delta`, banner, pinned Zone-1 tokens) inside $B_{\text{work}}$, assembly overran $B$ and downgraded all 3 Tier-3 targets (`[PRIMARY_TARGET_DOWNGRADED]`). Meanwhile, UDD-2 emitted in-band `[UNRESOLVED_EXPLICIT_REQUIREMENT]` notices for backticked local variables (`raw`, `self.max_delay`), wasting tokens inside tight budgets.

---

## 2. ADCO v1.2 Unified Mathematical Formulation

ADCO v1.2 preserves ADCO v1.1's core four-tier state space $S: V \to \{0, 1, 2, 3\}$, monotone tier-upgrade operator $(S \oplus \mathcal{B})(v) = \max(S(v), \mathcal{B}(v))$, fixed-seed static utility structure, exact discrete-derivative marginal gain, strict 1-hop non-cascading dependency closure, and authoritative final `Tok(Render) <= B` invariant — while formally correcting all five failure mechanisms identified above.

### 2.1 Typed Graph Roles & Candidate Eligibility Domain $\mathcal{L}(v)$

Let $G = (V, E, \tau_V, \tau_E, \phi_V, \phi_E)$ be the persistent repository knowledge graph. Partition $V$ into four disjoint structural classes:
- $V_{\text{call}}$: executable callables (`FUNCTION`, `METHOD`).
- $V_{\text{type}}$: type/contract definitions (`CLASS`, `INTERFACE`, `DATACLASS`, `ENUM`, `TYPE_ALIAS`).
- $V_{\text{mod}}$: file/module containers (`MODULE`).
- $V_{\text{imp}}$: import statements (`IMPORT`).

Additionally, define the deterministic AST predicate $\text{is\_stub}(v) \in \{0, 1\}$ for $v \in V_{\text{call}}$:
$$\text{is\_stub}(v) = 1 \iff \text{AST body of } v \text{ (after optional docstring) consists solely of } \{\texttt{pass},\, \texttt{...},\, \texttt{raise NotImplementedError(...)}\}$$
Let $V_{\text{stub}} = \{v \in V_{\text{call}} \mid \text{is\_stub}(v) = 1\}$.

Define the **eligible tier domain** $\mathcal{L}_{1.2}(v)$ for every node $v \in V$:
$$\mathcal{L}_{1.2}(v) = \begin{cases} \{0, 1, 2\} & \text{if } v \in V_{\text{imp}} \cup V_{\text{stub}} \\ \{0, 1, 2, 3\} & \text{otherwise} \end{cases}$$

**Rationale:**
1. Eliminates `IMPORT` Tier-3 slot hijacking identically in both greedy selection and the MILP oracle ($x_{v,3} \equiv 0\;\forall v \in V_{\text{imp}}$).
2. Prevents unimplemented stubs (`raise NotImplementedError`) from wasting Tier-3 full-code tokens when Tier-2 already conveys 100% of the stub's signature and docstring (`feat_03` failure mode).

---

### 2.2 Container-Damped Fixed-Seed PPR (Solving PPR Hub Inversion)

In ADCO v1.1, `CONTAINS` edges directed PPR probability mass onto enclosing `MODULE` and `CLASS` hubs (`ppr = 1.000` on 4/5 original tasks). In ADCO v1.2, define the **role-aware transition weight** for directed edge $e = (u \to w) \in E$:
$$w_{\text{PPR}}^{1.2}(e; \kappa) = \alpha_\kappa(\tau_E(e)) \cdot p_{\text{conf}}(e) \cdot \gamma_{\text{role}}(\tau_E(e), \tau_V(w))$$
where:
$$\gamma_{\text{role}}(\tau_E, \tau_V(w)) = \begin{cases} \gamma_{\text{mod}} & \text{if } \tau_E = \text{CONTAINS} \text{ and } w \in V_{\text{mod}} \quad (\text{default } \gamma_{\text{mod}} = 0.15) \\ \gamma_{\text{cls}} & \text{if } \tau_E = \text{CONTAINS} \text{ and } w \in V_{\text{type}} \quad (\text{default } \gamma_{\text{cls}} = 0.35) \\ 1.0 & \text{otherwise (CALLS, INHERITS, IMPORTS, TESTS, downward CONTAINS)} \end{cases}$$

Compute Personalized PageRank $\pi(v \mid C_0, G, \kappa)$ with restart probability $\beta = 0.15$ strictly over the **fixed initial seed set $C_0$** (preserving static utility and zero supermodular drift), using row-normalized transition probabilities $P_{u \to w} = w_{\text{PPR}}^{1.2}(u \to w) / \sum_{w'} w_{\text{PPR}}^{1.2}(u \to w')$ (dangling nodes restart uniformly to $C_0$). Normalize:
$$s_{\text{dep}}^{1.2}(v \mid C_0, G, \kappa) = \frac{\pi(v \mid C_0, G, \kappa)}{\max_{u \in V} \pi(u \mid C_0, G, \kappa)} \in [0, 1]$$

*(Ablation constraint: $\gamma_{\text{mod}} = \gamma_{\text{cls}} = 1.0$ recovers exact ADCO v1.1 PPR.)*

---

### 2.3 Compact Class-Contract Representation & Contract-Scoped Mandatory Closure $E_{\text{mand}}^{1.2}$

To preserve **100% of real collaborator contracts** while eliminating container bloat (`+593`-token module dumps and `+246`-token class dumps):

1. **Compact Tier-2 Contract Definition for Class Nodes ($u \in V_{\text{type}}$):**
   Every method of class $u$ is already an independent node in $G$. Therefore, ADCO v1.2 defines `RenderTier2(u)` for $u \in V_{\text{type}}$ strictly as its **structural class header contract**:
   - Class declaration + base classes (`class Foo(Bar):`)
   - Class docstring (first summary paragraph)
   - Class/dataclass fields & type annotations
   - `__init__` signature (if present)
   Sibling method signatures are **not duplicated** inside `RenderTier2(u)`; they are selected individually when relevant. This preserves the exact 4-tier state space $\{0, 1, 2, 3\}$ while cutting enclosing-class mandatory cost by ~`3x–5x`.
2. **Contract-Scoped 1-Hop Mandatory Dependencies $M_{1.2}(v)$:**
   For any Tier-3 eligible node $v \in V \setminus (V_{\text{imp}} \cup V_{\text{stub}})$:
   $$M_{1.2}(v) = M_{\text{collab}}(v) \cup M_{\text{encl}}(v)$$
   where:
   - **Collaborator contracts $M_{\text{collab}}(v)$:** all `RESOLVED`, project-local, 1-hop targets $u \in V \setminus V_{\text{mod}}$ ($u \neq v$) reached via outgoing `CALLS`, `INHERITS`, or `USES_TYPE` (and local referenced symbol imports pointing to project-local symbols in $V_{\text{call}} \cup V_{\text{type}}$).
   - **Enclosing class contract $M_{\text{encl}}(v)$:** the immediate enclosing `CLASS` parent $u \in V_{\text{type}}$ (`(u, v) \in \text{CONTAINS}`), **explicitly excluding `MODULE` containers ($V_{\text{mod}}$)** because file path and qualified module name are already rendered in every block's canonical header.
3. **Non-Cascading 1-Hop Mandatory Constraint:**
   $$\sum_{\ell' \in \{2, 3\} \cap \mathcal{L}_{1.2}(u)} x_{u, \ell'} \ge x_{v, 3} \qquad \forall v \in V \setminus (V_{\text{imp}} \cup V_{\text{stub}}),\; \forall u \in M_{1.2}(v)$$
   - Selecting $v$ at Tier 3 forces every $u \in M_{1.2}(v)$ to Tier $\ge 2$ (`signature` / compact class header).
   - Tier 2 **never** triggers recursive mandatory closure ($O(\bar{d}_{\text{mand}})$, strictly 1-hop).
   - **Hard Span-Containment Deduplication:** $x_{u,3} + x_{v,3} \le 1\;\forall (v, u) \in E_{\text{contained}}$ (unchanged from v1.1).

---

### 2.4 Authoritative Global Objective $F_{1.2}(S)$ & Calibrated Tier Fidelities

$$F_{1.2}(S) = \sum_{v : S(v) > 0} u_{1.2}\big(v, S(v)\big) + w_{\text{cov}} \cdot \text{Cov}_{\text{match}}(S, \mathcal{R}_{1.2})$$

where for $\ell \in \mathcal{L}_{1.2}(v)$ (with $u_{1.2}(v, 0) = 0$):
$$u_{1.2}(v, \ell) = \eta_{1.2}(\ell, \kappa) \cdot p_{\text{conf}}(v) \cdot s_{\text{fresh}}(v) \cdot \Big(w_{\text{rel}}\, s_{\text{rel}}(v, Q) + w_{\text{dep}}\, s_{\text{dep}}^{1.2}(v \mid C_0, G, \kappa)\Big)$$

#### Task-Conditioned Fidelity Schedule $\eta_{1.2}(\ell, \kappa)$ (Pre-Registered Initial Priors; Subject to Repo-Disjoint Calibration)

| Task Class $\kappa$ | ADCO v1.1 $(\eta_1, \eta_2, \eta_3)$ | ADCO v1.2 $(\eta_1, \eta_2, \eta_3)$ | Design Rationale |
|---|---:|---:|---|
| `BUG_FIX` | `(0.20, 0.55, 1.00)` | **`(0.15, 0.30, 1.00)`** | Edit target body yields $+0.70$ incremental fidelity over signature (vs. $+0.45$ in v1.1). |
| `REFACTOR` | `(0.20, 0.65, 1.00)` | **`(0.15, 0.30, 1.00)`** | Refactoring requires inspecting exact target control flow and invariants at Tier 3. |
| `TEST` | `(0.20, 0.55, 1.00)` | **`(0.15, 0.35, 1.00)`** | Test synthesis benefits from seeing target implementation branches + collaborator signatures. |
| `FEATURE` | `(0.20, 0.60, 1.00)` | **`(0.15, 0.40, 1.00)`** | Slightly higher Tier-2 weight preserves collaborator contract coverage for new code while enabling sibling exemplars at Tier 3. |
| `EXPLAIN` | `(0.30, 0.70, 1.00)` | **`(0.20, 0.45, 1.00)`** | Lowered from `0.70` so the primary queried function can reach Tier 3 to expose internal call dependencies (`trace_01..03`). |

*(Note: Strictly increasing $0 = \eta_{1.2}(0) < \eta_{1.2}(1) < \eta_{1.2}(2) < \eta_{1.2}(3) = 1.0$ holds for every $\kappa$. All weight tuples $(w_{\text{rel}}, w_{\text{dep}}, w_{\text{cov}}, \eta_{1.2}, \gamma_{\text{mod}}, \gamma_{\text{cls}})$ must be validated via repository-disjoint calibration splits; never tuned on test repositories.)*

#### Exact Marginal Gain (Zero Double-Counting)
Every bundle evaluation computes the exact discrete derivative:
$$\Delta F_{1.2}(\mathcal{B} \mid S) = F_{1.2}(S \oplus \mathcal{B}) - F_{1.2}(S) = \sum_{v \in \text{dom}(\mathcal{B})} \Big(u_{1.2}\big(v, (S\oplus\mathcal{B})(v)\big) - u_{1.2}\big(v, S(v)\big)\Big) + w_{\text{cov}}\Big(\text{Cov}_{\text{match}}(S\oplus\mathcal{B}, \mathcal{R}_{1.2}) - \text{Cov}_{\text{match}}(S, \mathcal{R}_{1.2})\Big)$$

**Exact Mathematical Properties:**
1. **Monotonicity:** Because $\eta_{1.2}$ is strictly increasing and all factors are non-negative, $\Delta F_{1.2}(\mathcal{B} \mid S) \ge 0$ for every tier-raising bundle.
2. **Unconstrained Submodularity & Honest Approximation Caveat:** Unconstrained $F_{1.2}(S)$ is monotone submodular over $\prod_{v \in V} \mathcal{L}_{1.2}(v)$ (non-negative modular node sum + weighted max-coverage). Because 1-hop mandatory dependency constraints break downward-closedness, ADCO v1.2 **does not claim a $(1 - 1/e)$ worst-case approximation guarantee**; empirical optimality is audited directly against the exact Linearized MILP Oracle (§2.8).
3. **Finite Deterministic Termination:** Every accepted bundle strictly increases $\sum_{v \in C} S(v) \le 3|C|$, terminating in at most $3|C|$ steps with deterministic tie-breaking `(-density, -delta_F, cost, canonical_node_id, tier)`.

---

### 2.5 Refined UDD-2 Requirement Classification ($\mathcal{R}_{1.2}$)

Preserving UDD-2's deterministic, zero-LLM design while eliminating local-variable notice noise (`[UNRESOLVED_EXPLICIT_REQUIREMENT: raw]`):

1. **Tier A — Explicit User Constraints ($\mathcal{R}_{\text{explicit}}^{\text{user}}$, $\omega_r = 1.0$):**
   User-supplied `--constraint` / `explicit_constraints`, explicit repository-relative file paths (`[\w/.-]+\.py`), and stack-trace frames. Any unmatched $r \in \mathcal{R}_{\text{explicit}}^{\text{user}} \setminus \mathcal{R}_{\text{match}}$ MUST still be emitted **in-band** (`[UNRESOLVED_EXPLICIT_REQUIREMENT: r (not found in graph)]`) with `all_explicit_requirements_resolved = False`.
2. **Tier B — Prompt-Extracted Code Mentions ($\mathcal{R}_{\text{mention}}$, $\omega_r = 1.0$ if matched in $G$):**
   Backticked tokens, `CamelCase`, `snake_case`, and qualified names extracted from prose.
   - If matched against a symbol in $G$: enters $\mathcal{R}_{\text{match}}$ with $\omega_r = 1.0$.
   - If unmatched AND syntactically a local identifier or attribute access (e.g., `self.<attr>`, single lowercase identifier without `.` or `(`): classified as a **non-explicit unmatched mention**, logged **out-of-band** in $\mathcal{X}$ (does NOT burn in-band prompt budget!).
   - If unmatched AND explicitly qualified (`ClassName.method_name` or `pkg.mod.func`): emitted in-band as `[UNRESOLVED_SYMBOL_MENTION: r]` only if budget permits, and always reported in `unresolved_mentions` metadata.
3. **Tier C — High-IDF Repository Keywords ($\omega_r = 0.5$):** Unchanged from ADCO v1.1.

$\text{Cov}_{\text{match}}(S, \mathcal{R}_{1.2})$ and $\text{Cov}_{\text{total}}(S, \mathcal{R}_{1.2})$ retain their exact ADCO v1.1 definitions so ADCO never reports 100% total coverage when an explicit requirement is unresolved.

---

### 2.6 Edit-Target Body Preservation & Contract-Preserving Bundle Construction

#### A. Primary Anchor Selection $A(Q, C_0)$
Define the primary anchor candidate set $A(Q, C_0) \subseteq C_0$:
- **Case 1 ($\kappa \in \{\text{BUG\_FIX}, \text{REFACTOR}, \text{TEST}, \text{EXPLAIN}\}$):**
  $$A(Q, C_0) = C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$$
  (falls back to $C_0 \cap V_{\text{type}}$ if empty). Rank $A(Q, C_0)$ by **lexical-primary key**:
  $$\text{anchor\_key}(v) = \big(-s_{\text{rel}}(v, Q),\; -u_{1.2}(v, 3),\; \text{canonical\_id}(v)\big)$$
  Let $v^* = \arg\min_{v \in A} \text{anchor\_key}(v)$. Because lexical relevance $s_{\text{rel}}(v, Q)$ is primary and $V_{\text{mod}}, V_{\text{imp}}, V_{\text{stub}}$ are excluded, parent module/class hubs cannot hijack $v^*$.
- **Case 2 ($\kappa = \text{FEATURE}$):**
  - If the task targets an existing non-stub callable in $C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ with high lexical match ($s_{\text{rel}}(v, Q) \ge 0.65$), use Case 1.
  - If the task adds a new method or fills a stub $v_{\text{stub}} \in V_{\text{stub}}$, do **not** anchor Tier 3 on $v_{\text{stub}}$; instead set the **Contract Anchor Bundle** $\mathcal{B}_{\text{feat}}$ to the enclosing class (`Tier 2` compact header) + referenced collaborator symbols in $C_0$ at `Tier 2` (preserving cross-file contracts like `AuditEvent`, `OrderReceipt`, `WarehouseService.reserve_stock` on `feat_03`!).

#### B. Contract-Preserving Bundle Construction & Degradation Ladder (NO Indiscriminate Solo Fallback!)
For any candidate $(v, 3)$ with $v \in V \setminus (V_{\text{imp}} \cup V_{\text{stub}})$ and remaining working budget $B_{\text{rem}}$:
1. **Level 0 (Full Contract Bundle — Preferred):**
   $$\mathcal{B}_0(v, 3) = \{(v, 3)\} \cup \big\{(u, 2) \mid u \in M_{1.2}(v),\; S(u) < 2\big\}$$
   Accept if $\Delta c(\mathcal{B}_0 \mid S) \le B_{\text{rem}}$ and no span conflict.
2. **Level 1 (Enclosing-Class Pointer Downgrade Only):**
   If $\mathcal{B}_0$ exceeds $B_{\text{rem}}$ and $M_{\text{encl}}(v) \neq \emptyset$, downgrade $u_{\text{encl}} \in M_{\text{encl}}(v)$ from `Tier 2 -> Tier 1` while keeping **100% of collaborator contracts $M_{\text{collab}}(v)$ at Tier 2**. Log `[DEPENDENCY_DEGRADED: v -> u_encl (T2->T1)]`.
3. **Level 2 (Collaborator Pointer Downgrade, Reverse $s_{\text{dep}}$):**
   If still over $B_{\text{rem}}$, downgrade non-seed $u \in M_{\text{collab}}(v)$ from `Tier 2 -> Tier 1` (compact 1-line contract pointer — **still present in context**, never dropped!) in ascending order of $s_{\text{dep}}^{1.2}(u \mid C_0)$. Log `[DEPENDENCY_DEGRADED: v -> u (T2->T1)]`.
4. **Level 3 (Budget Rejection — Strict Contract Preservation):**
   - For **any non-anchor candidate $v \neq v^*$**: if even Level 2 (`Tier 1` pointers) does not fit, downgrade $v$ to `Tier 2` (if $v \notin C_0$) or **reject** the Tier-3 bundle and log `[DEPENDENCY_OMITTED: v -> u (budget)]` out-of-band. **Never emit an unanchored Tier-3 body with zero collaborator contracts.**
   - For **the sole primary anchor $v^*$**: if Level 2 exceeds $B_{\text{rem}}$, admit $(v^*, 3)$ together with the **maximal feasible subset** of $M_{\text{collab}}(v^*)$ at Tier 1/2 (in descending $s_{\text{dep}}^{1.2}$), emit explicit in-band `[DEPENDENCY_OMITTED: v* -> u (budget)]` for each omitted collaborator, and set `dependency_complete = False`.

#### C. Bounded-Regret Anchor-Preserving Best-of-Two Selection
1. Compute $S_{\text{greedy}}$ via bundle-aware density greedy from $\emptyset$ using $B_{\text{work}}^{\text{mode}}$.
2. If an anchor bundle $\mathcal{B}_{\text{anchor}}$ (either $\mathcal{B}(v^*, 3)$ or $\mathcal{B}_{\text{feat}}$) is feasible in $B_{\text{work}}^{\text{mode}}$, initialize $S_0 = \mathcal{B}_{\text{anchor}}$ and run bundle-aware density greedy over the remaining budget to obtain $S_{\text{anchor}}$.
3. **Decision Rule:**
   $$S^* = \begin{cases} S_{\text{anchor}} & \text{if } v^* \text{ is non-stub},\; S_{\text{greedy}}(v^*) < 3,\; \text{and } F_{1.2}(S_{\text{anchor}}) \ge \lambda_{\text{anchor}} \cdot F_{1.2}(S_{\text{greedy}}) \\ \arg\max_{S \in \{S_{\text{greedy}}, S_{\text{anchor}}\}} F_{1.2}(S) & \text{otherwise} \end{cases}$$
   with default $\lambda_{\text{anchor}} = 0.85$ (pre-registered ablation over $\lambda_{\text{anchor}} \in \{0.75, 0.85, 0.95, 1.00\}$).

---

### 2.7 Mode-Aware Two-Zone Header Budget Reservation & Deterministic Fallback Cascade

#### A. Assembly Budget Envelope (Passed from Assembler into Optimizer)
Define the deterministic **mode-aware header & prefix reservation**:
$$c_{\text{overhead}}(\text{mode}, \tau) = c_{\text{banner}}(\text{mode}) + c_{\text{zone\_headers}}(\text{mode}, \tau) + c_{\text{notices}}(\mathcal{R}_{\text{explicit,unres}}^{\text{user}}) + T_{\text{zone1}}(\text{mode}, \tau)$$
where:
- Under `FRESH_RENDER`: $c_{\text{zone\_headers}} = 0$ and $T_{\text{zone1}} = 0$.
- Under `TWO_ZONE_APPEND_ONLY`:
  - Check **Pre-Optimization Prefix Reset (`UDD-1.7-C`)**: if $T_{\text{zone1}} + c_{\text{banner}} + c_{\text{zone\_headers}} > \theta_{\text{reset}} \cdot B$ (default $\theta_{\text{reset}} = 0.75$, ensuring at least $25\%$ of $B$ remains for Turn $\tau$'s dynamic delta), trigger an explicit `PREFIX_RESET` + new `context_epoch` **before** calling ADCO so ADCO optimizes with $T_{\text{zone1}} = 0$.
  - Otherwise reserve exact $T_{\text{zone1}}$ + Zone-1/Zone-2 headers up front so the optimizer's working budget is:
    $$B_{\text{work}}^{\text{mode}} = \max\!\Big(0,\; B - c_{\text{overhead}}(\text{mode}, \tau) - \delta_{\text{BPE}}\Big), \qquad \delta_{\text{BPE}} = \lceil 0.02\, B \rceil$$

**Eliminates `billing_T1` Cascade:** Because exact Two-Zone headers and Zone-1 blocks are reserved *prior* to ADCO optimization, post-ADCO assembly no longer overruns $B$ by `7–15` tokens or triggers cascading `[PRIMARY_TARGET_DOWNGRADED]` evictions.

*(Controlled UDD-1.2 Ablation — Turn-1 Direct Zone-1 Emission: Section 5 specifies an isolated ablation comparing v1.1's Turn-2 promotion boundary vs. emitting Turn 1's immutable core directly under `# Zone 1: Stable Context Prefix` to activate KV prefix caching on Turn 2 instead of Turn 3.)*

#### B. Authoritative Final `Tok(Render) <= B` Deterministic 6-Step Fallback Cascade
If BPE cross-block boundary effects still cause `Tok(Render(S*, E_{S*})) > B`, execute strictly in order until `Tok(Render) <= B`:
1. Drop lowest-density **optional** (non-anchor, non-mandatory-dep) node (Zone 2 first in Two-Zone mode).
2. Downgrade lowest-density non-seed **enclosing-class** mandatory dep `Tier 2 -> Tier 1` (log `[DEPENDENCY_DEGRADED]`).
3. Downgrade lowest-density non-seed **collaborator** mandatory dep `Tier 2 -> Tier 1` (log `[DEPENDENCY_DEGRADED]`).
4. Downgrade lowest-density non-anchor `Tier 3 -> Tier 2` (dropping its newly unnecessary mandatory deps).
5. Downgrade anchor $v^*$ `Tier 3 -> Tier 2` and explicitly log `[PRIMARY_TARGET_DOWNGRADED: v*]`.
6. Drop lowest-density Tier-1 pointer (logging `[DEPENDENCY_OMITTED]`, `dependency_complete = False`), or if $B$ cannot fit even one Tier-1 block + header, emit `[BUDGET_TOO_SMALL]` ($\le B$).

Every tie breaks deterministically by `(density, node_utility, canonical_node_id, tier)`.

---

### 2.8 Exact Linearized MILP Oracle for ADCO v1.2

Over fixed candidate pool $C \subseteq V$ ($|C| \le 100$) with induced edge set $E_C = E \cap (C \times C)$:

- **Variables:**
  - $x_{v,\ell} \in \{0, 1\}$ for $v \in C,\; \ell \in \mathcal{L}_{1.2}(v) \setminus \{0\}$ (with $x_{v,3} \equiv 0$ for $v \in V_{\text{imp}} \cup V_{\text{stub}}$).
  - $p_{r,v,\ell} \in [0, 1]$ for $r \in \mathcal{R}_{\text{match}},\, v \in C,\, \ell \in \mathcal{L}_{1.2}(v) \setminus \{0\}$.
  - $q_e \in [0, 1]$ for $e = (u, w) \in E_C$.
- **Objective:**
  $$\max_{x, p, q} \quad \sum_{v \in C} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} u_{1.2}(v, \ell)\, x_{v,\ell} + \frac{w_{\text{cov}}}{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r} \sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \sum_{v \in C} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} \eta_{1.2}(\ell, \kappa)\,\text{match}(v, r)\, p_{r,v,\ell}$$
- **Constraints:**
  1. *Tier exclusivity:* $\sum_{\ell \in \mathcal{L}_{1.2}^+(v)} x_{v,\ell} \le 1 \quad \forall v \in C$.
  2. *Exact $\max$-coverage linearization:* $\sum_{v,\ell} p_{r,v,\ell} \le 1 \;\forall r \in \mathcal{R}_{\text{match}}$ and $p_{r,v,\ell} \le x_{v,\ell} \;\forall r, v, \ell$. *(Exactness proof identical to [16_adco_v1_1_final_consistency_audit.md](16_adco_v1_1_final_consistency_audit.md) §6.)*
  3. *Contract-scoped 1-hop mandatory closure:* $x_{u,2} + x_{u,3} \ge x_{v,3} \quad \forall v \in C \setminus (V_{\text{imp}} \cup V_{\text{stub}}),\; \forall u \in M_{1.2}(v) \cap C$; and $x_{v,3} = 0$ if $\exists u \in M_{1.2}(v) \setminus C$.
  4. *Span-containment deduplication:* $x_{u,3} + x_{v,3} \le 1 \quad \forall (v, u) \in E_{\text{contained}}$.
  5. *Induced edge indicators:* $q_e \ge \sum_{\ell} x_{u,\ell} + \sum_{\ell} x_{w,\ell} - 1 \quad \forall e = (u, w) \in E_C$.
  6. *Mode-aware linearized token budget:*
     $$\sum_{v \in C} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} \text{tok\_cache}_{1.2}(v, \ell)\, x_{v,\ell} + \sum_{e \in E_C} c_{\text{edge}}(e)\, q_e \le B_{\text{work}}^{\text{mode}}$$
     *(Note: $c_{\text{overhead}}(\text{mode}, \tau)$ is already subtracted inside $B_{\text{work}}^{\text{mode}}$, resolving the Phase 1.6 Audit D double-header notation ambiguity permanently!)*
  7. *Optional anchor-constrained oracle variant:* Add $x_{v^*, 3} = 1$ to evaluate exact empirical optimality of the anchored greedy pass $S_{\text{anchor}}$.

---

## 3. Inherited Elements vs. Proposed Research Contribution (Novelty Boundaries)

We explicitly separate established techniques from GraphLox's proposed research contribution to prevent inflated novelty claims:

| Component | Origin / Inherited Foundation | GraphLox ADCO v1.2 Proposed Contribution |
|---|---|---|
| **Tree-sitter AST Parsing & Persistent Code Graph** | Inherited from Aider RepoMap, RepoGraph, CodexGraph, Graphify, Stratum | Not claimed as novel; clean-room independent Python engineering foundation. |
| **BM25 / Trigram Lexical Scoring & PPR** | Inherited from standard IR (Robertson & Zaragoza) and Aider RepoMap (`get_ranked_tags`) | **Role-aware container-damped fixed-seed PPR** ($\gamma_{\text{mod}}, \gamma_{\text{cls}}$ on `CONTAINS`) specifically addressing container hub inversion in hierarchical AST graphs. |
| **Monotone Weighted Max-Coverage under Token Budget** | Inherited from PACMS (`arXiv:2606.20047`) and budgeted submodular maximization | Not claimed as novel in isolation. |
| **Prompt-Cache Prefix Stability (Two-Zone)** | Motivated by Weinberger & Hozez (`arXiv:2607.12161`) | **Pre-budgeted mode-aware assembly envelope** ($B_{\text{work}}^{\text{mode}}$) coupling Two-Zone prefix accounting directly into the optimizer's working budget (plus controlled Turn-1 direct Zone-1 ablation). |
| **Core Algorithmic Contribution** | Extends ADCO v1.1 (`15_adco_v1_1_specification.md`) | **Training-free, contract-scoped 1-hop `Tier 3 -> Tier 2` dependency-bundled budgeted optimization** uniting: (1) compact class-header + non-module mandatory collaborator closure (preserving collaborator contracts without container bloat), (2) type/stub-scoped Tier-3 eligibility ($\mathcal{L}_{1.2}$), (3) task-calibrated edit/body-tracing fidelities ($\eta_{1.2}$) with bounded-regret callable anchoring ($\lambda_{\text{anchor}}$), and (4) exact MILP-auditable mode-aware token budgeting. |

---

## 4. Mathematical Comparison: ADCO v1.2 vs. v1.1, BM25, and H1–H3

| Property | `bm25_flat` | `ADCO v1.1` (Frozen) | `H1` (Prototype) | `H2` (Prototype) | `H3` (Prototype) | **`ADCO v1.2` (Proposed)** |
|---|---|---|---|---|---|---|
| **Objective** | Greedy lexical rank | $F_{1.1}(S)$ (modular + max-cov) | $F_{1.1}$ with $\eta_2=0.30$ | $F_{1.1}$ | $F_{1.1}$ with $\eta_2=0.30$ | **$F_{1.2}(S)$ (role-damped PPR + calibrated $\eta_{1.2}$)** |
| **Tier Eligibility $\mathcal{L}(v)$** | Always Tier 3 | All nodes $\{0..3\}$ | `IMPORT` $\le 2$ | `IMPORT` $\le 2$ | `IMPORT` $\le 2$ | **`IMPORT` $\cup$ `STUB` $\le 2$; others $\{0..3\}$** |
| **PPR Container Damping** | None | None (`CONTAINS` hub=1.0) | None | None | None | **Role-damped ($\gamma_{\text{mod}}=0.15, \gamma_{\text{cls}}=0.35$)** |
| **Mandatory Closure** | None (`dep ≈ 0.29`) | 1-hop incl. `MODULE` & full `CLASS` | Same as v1.1 | Excludes `MODULE` | Excludes `MODULE` | **1-hop `CALLS`/`INHERITS`/`USES_TYPE` + compact `CLASS` header; excludes `MODULE`** |
| **Degradation Policy** | None | Strict T2→T1→T2 target→reject | **Solo-T3 drop** (broke `feat_03`) | **Solo-T3 drop** (broke `feat_03`) | **Solo-T3 drop** (broke `feat_03`) | **Contract-preserving ladder (NO solo drop for non-anchors; stub cap for `FEATURE`)** |
| **Anchor Safeguard** | None | `#1` seed by $u(v,3)$ (hubs won 5/5) | Non-import `#1` by $u(v,3)$ | Callable seed ($\lambda=0.85$) | Callable seed ($\lambda=0.85$) | **Lexical-primary non-stub callable anchor + feature contract anchor ($\lambda_{\text{anchor}}$)** |
| **`EXPLAIN` Body Support** | Full T3 dump | $\eta_2 = 0.70$ (sig-only) | $\eta_2 = 0.70$ | $\eta_2 = 0.70$ | $\eta_2 = 0.70$ | **$\eta_2 = 0.45$ + callable anchor** |
| **Two-Zone Header Budget** | N/A | Post-hoc only (cascaded on `billing_T1`) | N/A | N/A | N/A | **Pre-reserved $B_{\text{work}}^{\text{mode}}$ + pre-opt `PREFIX_RESET`** |
| **UDD-2 Local Vars** | In-band notice | In-band notice (token waste) | In-band | In-band | In-band | **Out-of-band mention log for prose locals; user constraints stay in-band** |
| **Exact MILP Oracle** | N/A | Linearized MILP ($c_{\text{header}}$ double-noted) | None | None | None | **Exact Linearized MILP with clean $B_{\text{work}}^{\text{mode}}$** |

---

## 5. Experimental Protocol: Ablations, Budget Sweep & $\ge 50$-Task Evaluation

### 5.1 Pre-Registered Ablation Study (7 Controlled Arms + Baselines)

All arms run under identical snapshots, prompts, tokenizer, model, temperature (`0`), seed, and budgets:

1. **Baselines:** (B1) `bm25_flat`, (B2) `aider_repomap_style`, (B3) `pacms_flat_submodular`, (B4) `graphify_bfs_style`, (B5) **Frozen `adco_v1_1`** (unmodified reference).
2. **Full Candidate:** **`adco_v1_2`** (full specification in §2).
3. **7 Single-Component Ablations of `adco_v1_2`** (each disables *one* mechanism to measure causal contribution):
   - `A1_no_fidelity_recal`: revert $\eta_{1.2} \to \eta_{1.1}$ (`0.55/0.60/0.65/0.70`).
   - `A2_no_compact_class_and_mod_excl`: revert $M_{1.2} \to M_{1.1}$ (restore `MODULE` and full `CLASS` closure).
   - `A3_no_container_ppr_damping`: set $\gamma_{\text{mod}} = \gamma_{\text{cls}} = 1.0$.
   - `A4_no_import_stub_cap`: restore $\mathcal{L}(v) = \{0..3\}$ for `IMPORT` and `STUB` nodes.
   - `A5_anchor_lambda_sweep`: sweep $\lambda_{\text{anchor}} \in \{0.75, 0.85, 0.95, 1.00\}$ (where `1.00` = pure objective best-of-two).
   - `A6_no_two_zone_budget_reservation`: revert $B_{\text{work}}^{\text{mode}} \to B_{\text{work}}^{\text{fresh}}$ under `TWO_ZONE_APPEND_ONLY`.
   - `A7_turn1_direct_zone1`: compare v1.1 Turn-2 promotion boundary vs. direct Turn-1 Zone-1 emission on multi-turn KV cache hit rate (`Turn 2` and `Turn 3`).
4. **Offline Exactness Oracle:** `milp_oracle_v1_2` on $|C| \le 100$ measuring empirical optimality ratio $F_{1.2}(\text{greedy}) / F_{1.2}(\text{MILP})$.

### 5.2 Budget-Sensitivity Sweep

Evaluate across **five orders of tightness**:
$$B \in \{500,\; 1000,\; 2000,\; 4000,\; 8000\}\text{ tokens}$$
- **Hypothesis Tested:** At ultra-tight budgets ($B = 500$), flat BM25 vs. ADCO faces an acute body-vs-dependency tradeoff; at realistic agent budgets ($B \in \{2000, 4000, 8000\}$), ADCO v1.2 should fit *both* full Tier-3 edit targets *and* 100% of mandatory collaborator contracts simultaneously, maximizing the regime where dependency-aware selection outperforms flat lexical retrieval.

### 5.3 $\ge 50$-Task Multi-Repository & Stronger-Model Evaluation Plan

#### Dataset Composition (Target: $N = 60$ Multi-File Tasks, Strictly Repo-Disjoint Splits)
- **Calibration Split ($N_{\text{cal}} = 12$ tasks, disjoint repositories):** Used solely to validate $(\eta_{1.2}, \gamma_{\text{mod}}, \gamma_{\text{cls}}, \lambda_{\text{anchor}})$ on `billing_demo`, `sample_repo`, and `taskflow_repo`. Zero test repositories ever appear here.
- **Held-Out Primary Evaluation Split ($N_{\text{test}} = 52$ multi-file tasks across $\ge 8$ distinct repositories):**
  1. **Real Open-Source Multi-File Benchmark ($n = 36$ tasks):** Curated multi-file subset of **SWE-bench Lite / Verified** (selecting issues touching $\ge 2$ files or requiring cross-file contract awareness across $\ge 6$ real Python repositories such as `scikit-learn`, `pytest`, `requests`, `sympy`, `django`, `flask` — pinned by exact commit SHA).
  2. **Controlled Multi-Category Cross-File Suite ($n = 16$ tasks across `graphlox_repo`, `inventory_repo`, plus 2 additional multi-package Python repositories):** 4 `bug_fix`, 4 `feature`, 4 `refactor`, 4 `dependency_tracing` tasks where cross-file contracts are verified necessary to pass tests.
- **Total Evaluation Coverage:** $N_{\text{test}} = 52 \ge 50$ held-out multi-file tasks!

#### Model Execution Tiers (Honest Resource Escalation)
- **Tier 1 (Zero-Cost Stronger Local Coding Models via Ollama, if disk/RAM permits):** Upgrade beyond `qwen3:1.7b` (which showed a 1.7B capability ceiling on `ref_03` and JSON tracing) to a stronger local coding model (`qwen2.5-coder:7b` or `qwen2.5-coder:14b` / `qwen3:8b`, `temperature=0`, `seed=42`, `num_ctx=16384`), recording real Ollama `prompt_eval_count`, `prompt_eval_cached_count`, `eval_count`, and prefill latency.
- **Tier 2 (Frontier Commercial Coding Models — Conditioned on User-Provided API Keys):** Run identical 52-task protocol on a frontier coding model (e.g., Claude Sonnet or GPT-4o / Gemini Pro) with canonical normalized provider telemetry (`uncached_input`, `cache_creation`, `cache_read`, `output`, exact billed USD). **Never substitute estimated API prices for real provider bills.**

### 5.4 Statistical Tests, Power Analysis, Reproducibility & Pre-Registered Failure Criteria

#### Power Justification for $N \ge 50$
At $N = 12$, a $+25$ pp pass-rate jump (`+4/-1` discordant pairs) yields McNemar $p = 0.375$ (severely underpowered). At $N = 52$ paired tasks, detecting a $+20$ pp resolve-rate improvement (e.g., `55% → 75%`, ~14 discordant pairs with 12–2 split) achieves $\approx 80\%$ statistical power at two-sided $\alpha = 0.05$ under exact McNemar's test.

#### Statistical Protocol
1. **Binary Task Resolve Rate (`PASS` / `FAIL`):** Omnibus **Cochran's Q test** across arms, followed by pairwise **two-sided exact McNemar's test** (`scipy.stats.binomtest` on discordant pairs) with **Holm–Bonferroni** family-wise error correction across pre-registered primary comparisons (`v1.2 vs v1.1`, `v1.2 vs bm25_flat`, `v1.2 vs aider_repomap`, `v1.2 vs pacms`).
2. **Continuous Metrics** (`dependency_completeness`, `gold_recall`, `gold_f1`, `retrieval_latency_ms`, `cached_tokens`, `billed_cost_usd`): Paired **two-sided Wilcoxon signed-rank test** with Holm–Bonferroni correction + **10,000-sample stratified bootstrap 95% confidence intervals** (fixed seed `42`), plus Vargha–Delaney $\hat{A}_{12}$ or Cliff's $\delta$ effect sizes.
3. **Determinism & Reproducibility Checklist:**
   - Pin exact repository commit SHAs + SHA-256 file manifests in JSON.
   - Pin exact Python, `uv.lock`, `tiktoken`, `scipy`, and model digest/version IDs.
   - Store all raw per-run logs, patches, `pytest` outputs, token counts, and random seeds in separate versioned directories (`experiments/results/adco_v1_2_*`) — never overwriting v1.1 artifacts.

#### Pre-Registered Success & Failure (Falsification) Criteria
ADCO v1.2 is considered **empirically validated** ONLY if ALL four gates hold on the $N \ge 50$ held-out test set:
- **Gate 1 (Strict Budget & Contract Integrity):** `100.0%` strict `Tok(Render) <= B` compliance AND callable mandatory dependency completeness $\ge 0.85$ (significantly above `bm25_flat`, Holm-adjusted $p < 0.01$).
- **Gate 2 (Recovery Over Frozen ADCO v1.1):** Statistically significant resolve-rate improvement over frozen `adco_v1_1` (exact McNemar Holm-adjusted $p < 0.05$) with zero regression on `FEATURE` tasks.
- **Gate 3 (Competitive or Superior End-to-End Task Success vs. BM25):** Non-inferior resolve rate vs. `bm25_flat` at tight budgets ($B \le 1000$) AND statistically significant improvement in either resolve rate or success-adjusted cost on multi-file tasks at realistic budgets ($B \in \{2000, 4000\}$).
- **Gate 4 (Multi-Turn Cache Efficiency):** Statistically significant higher cached-token ratio under `TWO_ZONE_APPEND_ONLY` vs. `FRESH_RENDER` on multi-turn trajectories with zero cascading `[PRIMARY_TARGET_DOWNGRADED]` regressions from header overrun.

**Explicit Falsification Condition:** If ADCO v1.2 fails Gate 2 or fails to match `bm25_flat` on multi-file coding tasks even at $B \in \{2000, 4000\}$ with a stronger model, the static AST dependency-bundling hypothesis is **falsified** for single-turn coding context and GraphLox must pivot toward historical co-edit signals (cf. Stratum, `arXiv:2610.36153`) or hybrid retrieval rather than further objective tuning.

---

## 6. Risk & Limitation Analysis

| Risk / Limitation | Severity | Concrete Mitigation |
|---|---|---|
| **1. Overfitting $\eta_{1.2}, \gamma_{\text{role}}, \lambda_{\text{anchor}}$ to Small Pilot Repos** | High | Strictly enforce repo-disjoint calibration ($N_{\text{cal}}=12$) vs. held-out test ($N_{\text{test}}=52$); report sensitivity across $\lambda_{\text{anchor}} \in \{0.75, 0.85, 0.95, 1.00\}$. |
| **2. Compact Class Header Omitting Helper Methods Needed by Target** | Medium | `CALLS` edges from `self.helper()` inside a method still resolve to project-local sibling methods in $M_{\text{collab}}(v)$ at Tier 2! Only *uncalled* sibling methods are omitted from `RenderTier2(class)`. |
| **3. Static Call Resolution Ceiling on Dynamic Python Dispatch** | High | Static AST resolution cannot resolve duck-typed or runtime-dispatched calls (`self._policy.apply` when `self._policy` is dynamically bound) and misses 47.3% of historically co-edited pairs (Stratum). Document as explicit static-graph recall ceiling. |
| **4. Greedy Latency Overhead vs. BM25 (`627–825 ms` vs. `172 ms`)** | Medium | Profile greedy inner loop and evaluate optional direct HiGHS MILP solving when $|C| \le 100$ (already observed `4.4x` faster at `189.8 ms` in Report 22). |
| **5. Hardware / API Access Bottleneck for $\ge 50$-Task Frontier Eval** | High | Maintain tiered execution plan: pull a stronger local model (e.g., `qwen2.5-coder:7b` if available locally) for zero-cost multi-file validation, and keep frontier commercial USD billing explicitly marked `BLOCKED` until API credentials are provided. |
| **6. Stub Heuristic False Positives on Legitimate One-Liners** | Low | Restrict `is_stub(v)` strictly to AST bodies containing *only* `pass`, `Ellipsis` (`...`), or `raise NotImplementedError(...)` (never matching `return ...` one-liners). |

---

## 7. Explicit Implementation Readiness Decision

### Decision: **HOLD IMPLEMENTATION — READY FOR INDEPENDENT PHASE 2.1 SPECIFICATION AUDIT (`NO-GO` FOR IMMEDIATE CODING)**

Following GraphLox's established research governance (mirroring the Phase 0.5 → Phase 0.5.1 audit gate that caught 8 high/medium defects before Phase 1 coding):

1. **Why NOT implement immediately:**
   - The prompt explicitly gates implementation behind completing and independently auditing the mathematical specification and experimental methodology.
   - Before writing a single line of `ADCO v1.2` production code (which must live cleanly alongside—never overwriting—frozen ADCO v1.1!), an independent **Phase 2.1 ADCO v1.2 Technical Review & Consistency Audit** should stress-test:
     1. Exact MILP linearization of `is_stub(v)`, `RenderTier2(class)` compact headers, and the bounded-regret anchor rule ($\lambda_{\text{anchor}}$).
     2. Whether `self.method()` intra-class call resolution in `src/graphlox/graph/builder.py` reliably resolves sibling `CALLS` edges so compact class headers never lose called sibling signatures.
     3. Exact edge cases of Pre-Optimization `PREFIX_RESET` when $\theta_{\text{reset}} B$ is tight under multi-turn sessions.
     4. Availability of stronger local Ollama coding models or commercial API keys for the $\ge 50$-task evaluation.
2. **Conditions to Transition to `GO FOR IMPLEMENTATION`:**
   - Complete the Phase 2.1 independent mathematical & consistency audit of this document (`research/25_adco_v1_2_specification.md`).
   - Resolve any audit findings cleanly in a frozen ADCO v1.2 revision.
   - Implement ADCO v1.2 as a **versioned, opt-in optimizer mode** (`algorithm_version="adco_v1_2"`) while preserving `adco_v1_1` bit-for-bit reproducible and unmodified.
