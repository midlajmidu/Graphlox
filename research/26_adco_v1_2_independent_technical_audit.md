# 26 — ADCO v1.2 Independent Mathematical, Architectural & Methodological Audit

> **Phase:** 2.1 — Independent Technical Review of `research/25_adco_v1_2_specification.md`  
> **Date:** 2026-12-15  
> **Audited Document:** [25_adco_v1_2_specification.md](25_adco_v1_2_specification.md)  
> **Scope:** Independent adversarial verification of mathematical consistency (Audits A–C), actual GraphLox codebase compatibility (Audits D–E), and experimental methodology (Audit F).  
> **Strict Preservation Verified:** Zero modifications made to ADCO v1.1 (`15`, `16`), `25_adco_v1_2_specification.md`, `src/graphlox/`, prior experimental results, `/Users/muhammedmidlaj/Desktop/graphify-upstream`, or Git history. No implementation performed.

---

## 1. Executive Verdict

### **VERDICT: `NO-GO` FOR IMPLEMENTATION (HOLD — REQUIRES SPECIFICATION REVISION `25.1` BEFORE CODING)**

ADCO v1.2's core research diagnosis (addressing module/class closure bloat, container PPR hub inversion, import/stub Tier-3 hijacking, edit-task fidelity calibration, and Two-Zone header pre-budgeting) is well motivated by the forensic evidence in Report 24. **However, `research/25_adco_v1_2_specification.md` is NOT currently mathematically coherent, NOT compatible with GraphLox's actual AST/graph schema, and contains data-leakage and statistical-power flaws in its evaluation protocol.**

This audit identified **4 CRITICAL**, **7 HIGH**, **5 MEDIUM**, and **2 LOW** findings across Audits A–F. None of these findings invalidate the underlying ADCO v1.2 direction, but all CRITICAL and HIGH findings MUST be formally resolved in a revised specification before any v1.2 code is written.

---

## 2. Findings Categorized by Severity

| ID | Audit | Severity | Summary | Concrete Reference |
|---|---|---|---|---|
| **C-01** | A / C | **CRITICAL** | **Mandatory dependency contradiction:** §2.3 & §2.8 MILP enforce hard Tier-2 closure ($\sum_{\ell'\ge 2} x_{u,\ell'} \ge x_{v,3}$), whereas §2.6.B (Levels 1–3) and §2.7.B (Steps 2, 3, 6) allow Tier-1 degradation and anchor omissions — causing greedy outputs to be **infeasible** in the MILP oracle. | `25` §2.3, §2.6.B, §2.7.B, §2.8 |
| **C-02** | B | **CRITICAL** | **Undefined `FEATURE` contract anchor in bounded-regret rule:** §2.6.A defines a multi-node `FEATURE` contract anchor $\mathcal{B}_{\text{feat}}$ with no non-stub $v^*$, yet §2.6.C's bounded-regret branch requires `"v* is non-stub and S_greedy(v*) < 3"` — making $\mathcal{B}_{\text{feat}}$ dead under $\lambda_{\text{anchor}}$ and leaving its bundle size/ordering undefined. | `25` §2.6.A, §2.6.C |
| **C-03** | D | **CRITICAL** | **Assumed graph/AST relationships do NOT exist in GraphLox:** `RelationshipType.USES_TYPE` does not exist (`enums.py:22-29`); `SymbolType` lacks `INTERFACE`/`DATACLASS`/`ENUM`/`TYPE_ALIAS` and §2.1 omits 4 existing types (`VARIABLE`, `ATTRIBUTE`, `TEST`, `UNKNOWN`), breaking the node partition; `builder.py:464-472` leaves `self._attr.method()`, `super().method()`, inherited `self.base()`, and `cls.method()` **100% UNRESOLVED**. | `enums.py:8-29`, `builder.py:464-472` |
| **C-04** | F | **CRITICAL** | **Post-hoc test-set data leakage:** §5.3 places `graphlox_repo` and `inventory_repo` in the "Held-Out Primary Evaluation Split", even though both repositories were directly inspected and used to diagnose failures and choose $\eta_{1.2}, \gamma_{\text{role}}, \text{is\_stub}$ in Report 24. | `25` §5.3 vs `24` §2–§5 |
| **H-01** | C | **HIGH** | **Greedy vs. MILP candidate-pool mismatch (`u not in C`):** Greedy `mandatory_dependencies_for(graph, sid)` pulls dependencies from all of $G$, whereas §2.8 MILP Constraint 3 forces $x_{v,3} = 0$ whenever $\exists u \in M_{1.2}(v) \setminus C$. | `25` §2.8 vs `bundles.py:58-68` |
| **H-02** | C | **HIGH** | **Two-Zone state omitted from MILP oracle:** §2.8 MILP subtracts $T_{\text{zone1}}$ in $B_{\text{work}}^{\text{mode}}$ but does not encode already-delivered Zone-1 blocks ($S_{\text{zone1}}$), supersession line tokens, or cross-zone induced edges $E(S_{\text{zone1}} \cup S_{\text{zone2}})$, causing double-counting of Zone-1 mandatory deps. | `25` §2.7.A, §2.8 |
| **H-03** | B / C | **HIGH** | **Bounded-regret $\lambda_{\text{anchor}}$ not aligned with MILP oracle:** Measuring $F_{1.2}(S_{\text{greedy}})/F_{1.2}(S_{\text{MILP}})$ conflates greedy heuristic loss with intentional anchor regret ($1-\lambda_{\text{anchor}}$) unless a paired dual-MILP rule (`free` vs `anchored`) is specified. | `25` §2.6.C, §2.8 |
| **H-04** | D | **HIGH** | **Compact Tier-2 class rendering vs. ADCO v1.1 preservation:** `python_parser.py:595-621` builds full method-list class skeletons without docstrings or unannotated attributes. Changing parser output in-place would silently mutate ADCO v1.1 inputs; v1.2 requires a separate renderer/slicer. | `python_parser.py:476-477, 595-621`, `tiers.py:99-113` |
| **H-05** | E | **HIGH** | **Under-counted Zone-1 prefix & omitted notice/supersession overhead:** `session.py:213` computes `stable_prefix.token_count` as sum of block costs (omitting `# Zone 1` header and `\n---\n` separators); §2.7.A also omits stale-invalidation notices, removal notices, and `[SUPERSEDES: ...]` lines from $c_{\text{overhead}}$, and runs `PREFIX_RESET` before stale eviction! | `25` §2.7.A vs `session.py:213, 346-399`, `budget.py:120-122` |
| **H-06** | F | **HIGH** | **Underpowered Holm–Bonferroni statistical calculation:** Under 4-arm Holm–Bonferroni ($\alpha_{\text{adj}} = 0.0125$), the claimed `12–2` discordant split at $N=52$ yields $p = 0.0129 > 0.0125$ (not significant!) and realistic power is `~53%` (not `80%`). | `25` §5.4 |
| **H-07** | F | **HIGH** | **Confounded multi-factor ablations (`A2`, `A4`) & infeasible 4,160-run live matrix:** `A2` bundles `MODULE` exclusion + compact class headers; `A4` bundles `IMPORT` cap + `STUB` cap; full `16 arms × 5 budgets × 52 tasks` live LLM execution is compute-infeasible without separating offline vs. live tiers. | `25` §5.1–§5.3 |
| **M-01** | B | **MEDIUM** | **Missing lexical-relevance threshold on Case-1 anchors (`EXPLAIN` / `TEST`):** Broad architecture queries with no named callable still force an arbitrary low-relevance callable in $C_0$ to Tier 3 at up to $15\%$ objective regret; `SymbolType.TEST` is also ambiguous in `TEST` anchoring. | `25` §2.6.A |
| **M-02** | D | **MEDIUM** | **`is_stub(v)` indeterminate when `include_tier3_content=False` & `@abstractmethod` edge case:** `Symbol` has no `is_stub` metadata; runtime AST parsing fails if `Tier3FullCode.content` is `None`. | `python_parser.py:490-494`, `tiers.py:59-83` |
| **M-03** | C | **MEDIUM** | **Edge-variable deduplication in MultiDiGraph MILP:** `budget.py:129-135` deduplicates rendered edge lines by `(src, type, tgt)`, whereas `CodeGraph` is a `MultiDiGraph` that can hold parallel edges; MILP $q_e$ must index deduplicated edge lines, not raw multiedges. | `25` §2.8 vs `budget.py:129-135` |
| **M-04** | E | **MEDIUM** | **Tentative vs. persisted Pre-Optimization `PREFIX_RESET` (UDD-1 violation risk):** Executing `PREFIX_RESET` before optimization must remain purely tentative in memory until explicit `acknowledge_delivery`, or it violates `Generation != Model Delivery`. | `25` §2.7.A vs `session.py:150-159` |
| **M-05** | F | **MEDIUM** | **Unverified local stronger-model availability:** Only `qwen3:1.7b`, `qwen3:0.6b`, `phi3:mini` are installed locally; `7B–14B` models and commercial API keys are unprovisioned and must be classified as external resource prerequisites. | `25` §5.3 |
| **L-01** | D | **LOW** | **Nested function enclosing parent (`CONTAINS`):** Nested functions (`_inner`) have a `METHOD`/`FUNCTION` parent, not `CLASS`; §2.3 should state explicitly that $M_{\text{encl}}$ applies only to direct `CLASS` parents (preventing nested-function span conflict). | `python_parser.py:508`, `25` §2.3 |
| **L-02** | A | **LOW** | **UDD-2 qualified unresolved mention budget rule is vague:** §2.5 says `"emitted in-band as [UNRESOLVED_SYMBOL_MENTION: r] only if budget permits"` without defining the exact deterministic budget threshold or priority relative to evidence blocks. | `25` §2.5 |

---

## 3. Audit A — Mandatory Dependency Consistency & Formal Alternatives

### 3.1 Exact Mathematical Contradiction
Specification 25 makes four mutually incompatible statements:
1. **§2.3 (Constraint):** $\sum_{\ell' \in \{2,3\}} x_{u,\ell'} \ge x_{v,3}\;\forall u \in M_{1.2}(v)$ — hard Tier-2 closure.
2. **§2.6.B (Greedy Bundle Ladder):** Levels 1–2 degrade $u \in M_{1.2}(v)$ to `Tier 1` (`x_{u,1} = 1, x_{u,2}=x_{u,3}=0`), and Level 3 allows $v^*$ at Tier 3 with a **partial** collaborator subset (`x_{u,0}=1`, omitted!).
3. **§2.7.B (Fallback Cascade):** Steps 2, 3, and 6 likewise produce states with $x_{v,3} = 1$ and $x_{u,1} = 1$ or $x_{u,0} = 1$.
4. **§2.8 (MILP Oracle):** Enforces hard $\sum_{\ell'\ge 2} x_{u,\ell'} \ge x_{v,3}$ with zero degradation or omission variables.

**Consequence:** Greedy ADCO v1.2 searches a strictly **larger** feasible region $\mathcal{F}_{\text{greedy}} \supsetneq \mathcal{F}_{\text{MILP}}$. Thus:
- A greedy solution $S_{\text{greedy}} \in \mathcal{F}_{\text{greedy}} \setminus \mathcal{F}_{\text{MILP}}$ can violate §2.3 and achieve $F_{1.2}(S_{\text{greedy}}) > F_{1.2}(S_{\text{MILP}})$, making the MILP neither an upper bound nor an oracle for the same optimization problem.
- Worse, `dependency_complete` is conflated across three distinct states: (i) all mandatory deps at Tier $\ge 2$, (ii) some degraded to Tier 1, and (iii) some omitted (`Tier 0`).

### 3.2 Three Formally Defined Alternatives (Explicit Decision Required in Spec 25.1)

| Dimension | **Option A1: Hard Tier-2 Closure Everywhere** | **Option A2: Graded Slack-Penalized Formulation (Unified Greedy & MILP)** | **Option A3: Two-Regime Contract (Strict Core + Out-of-Oracle Recovery)** |
|---|---|---|---|
| **Feasibility Constraints** | $\sum_{\ell' \ge 2} x_{u,\ell'} \ge x_{v,3}\;\forall u \in M_{1.2}(v)$ in BOTH greedy and MILP. No Tier-1 degradation in selection. | Add binary slack variables $d_{v,u}^{(1)}, d_{v,u}^{(0)} \in \{0,1\}$ (with $d_{v,u}^{(0)} \equiv 0$ for $v \neq v^*$) enforcing: $x_{u,2}+x_{u,3}+d_{v,u}^{(1)}+d_{v,u}^{(0)} \ge x_{v,3}$ and $x_{u,1}+x_{u,2}+x_{u,3}+d_{v,u}^{(0)} \ge x_{v,3}$. | Core problem = Option A1 (hard Tier-2 closure in both greedy and MILP). Degradation Levels 1–3 only activate if **zero** Tier-3 anchor bundles are feasible in strict $\mathcal{F}_{\text{strict}}$. |
| **Objective / Penalties** | Unchanged monotone $F_{1.2}(S)$. Zero extra hyperparameters. | $F_{1.2}^{\text{pen}}(S, d) = F_{1.2}(S) - \lambda_{\text{deg}}\sum d_{v,u}^{(1)} - \lambda_{\text{omit}}\sum d_{v,u}^{(0)}$ ($0 < \lambda_{\text{deg}} < \lambda_{\text{omit}}$) + in-band notice token cost $c_{\text{not}} \cdot d_{v,u}$ in budget. *(Caution: penalty breaks pure monotonicity of marginal gain!)* | Unchanged monotone $F_{1.2}(S)$. Zero extra penalty weights. |
| **Greedy Bundle Evaluation** | Accept $(v, 3)$ ONLY if full Tier-2 bundle fits $B_{\text{rem}}$; otherwise downgrade $v$ to Tier 2 or reject (log out-of-band). | Greedy scores exact $\Delta F_{1.2}^{\text{pen}}(\mathcal{B}, d \mid S) / \Delta c(\mathcal{B}, d \mid S)$ including penalty and notice token deltas. | Normal pass enforces hard Tier-2 bundles. Only if $S_{\text{anchor}}$ is infeasible under strict closure does Recovery Pass run Levels 1–3 with explicit `solver_regime = "degraded_recovery"`. |
| **MILP Equivalence** | **Exact 1-to-1 match** (over additive token model on $C_{\text{ext}}$). | **Exact 1-to-1 match** (both greedy and MILP solve identical penalized MILP). | **Exact 1-to-1 match** on the strict-feasible regime; optimality ratio $F(\text{greedy})/F(\text{MILP})$ is reported strictly on `solver_regime == "strict"` while `degraded_recovery` counts are reported separately. |
| **Final BPE Fallback** | Steps 1, 4, 5, 6 only (never degrades a kept Tier-3 node's dep to Tier 1; downgrades Tier-3 node to Tier 2 instead). | Exact 6-step cascade (Steps 2–3 explicitly set $d_{v,u}^{(1)}=1$, Step 6 sets $d_{v,u}^{(0)}=1$). | Authoritative 6-step BPE fallback; any Step 2/3/6 trigger sets `solver_regime = "bpe_fallback_degraded"` and `dependency_tier2_complete = False`. |
| **Completeness Reporting** | Single boolean `dependency_complete == True` (always 100% unless BPE fallback drops a dep). | Three explicit fields: `tier2_complete_ratio`, `tier1_degraded_count`, `omitted_count` + in-band notices. | Same three explicit fields + `solver_regime in {"strict", "degraded_recovery", "bpe_fallback_degraded"}`. |
| **Trade-off Assessment** | Cleanest math; may fail to select large target bodies at $B=500$. | Exact unified MILP, but introduces 2 uncalibrated penalty weights $(\lambda_{\text{deg}}, \lambda_{\text{omit}})$ and breaks monotonicity. | **Most practical & mathematically honest:** zero penalty hyperparameters, preserves strict monotonicity & exact MILP alignment in normal regime, while handling $B=500$ cleanly and transparently. |

*(Audit rule: Spec 25.1 MUST explicitly adopt one of Options A1, A2, or A3 and align §2.3, §2.6, §2.7, and §2.8 accordingly.)*

---

## 4. Audit B — Anchor & Bounded-Regret Consistency Across All 5 Task Categories

### 4.1 Category-by-Category Audit Table

| Task Category $\kappa$ | §2.6.A Anchor Rule | Identified Flaw / Gap | Required Correction in Spec 25.1 |
|---|---|---|---|
| **`BUG_FIX`** | $v^* \in C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ ranked by $(-s_{\text{rel}}, -u_{1.2}(v,3), \text{id})$. | **Missing relevance gate:** if a bug report names only a class or file (no specific function), an arbitrary low-relevance callable in $C_0$ could be forced to Tier 3. | Require $s_{\text{rel}}(v^*, Q) \ge \tau_{\text{anc}}$ (e.g., `0.50`, or matched an explicit/code requirement in $\mathcal{R}_{1.2}$); otherwise set $v^* = \varnothing$ (no forced Tier-3 anchor). |
| **`REFACTOR`** | Same as `BUG_FIX`. | Same missing relevance gate; also if refactoring a **class** (`Refactor WarehouseService`), excluding $V_{\text{type}}$ when $C_0 \cap V_{\text{call}} \neq \emptyset$ forces a single method instead of the class. | Allow $v^* \in V_{\text{type}}$ when a class symbol has strictly higher lexical match than all callables (and fits budget), subject to $s_{\text{rel}}(v^*, Q) \ge \tau_{\text{anc}}$. |
| **`FEATURE`** | Case 1 if existing non-stub callable has $s_{\text{rel}} \ge 0.65$; else **Contract Anchor Bundle** $\mathcal{B}_{\text{feat}}$ (enclosing class T2 + referenced collaborators in $C_0$ at T2). | **CRITICAL (C-02):** (1) $\mathcal{B}_{\text{feat}}$ has no formal cardinality bound, ordering, or infeasibility rule; (2) §2.6.C bounded-regret condition `"v* is non-stub and S_greedy(v*) < 3"` is **undefined / False** for $\mathcal{B}_{\text{feat}}$, silently disabling $\lambda_{\text{anchor}}$! | Formally define $\mathcal{B}_{\text{feat}} = \{(u_{\text{cls}}, 2)\} \cup \{(w, 2) \mid w \in \text{top-}k_{\text{feat}}(C_0^{\text{collab}})\}$ greedily packed up to $\rho_{\text{feat}} B_{\text{work}}^{\text{mode}}$ (e.g., `0.50`), and define bounded regret uniformly via a predicate $\text{anchor\_satisfied}(S)$: for callable anchor $S(v^*) = 3$; for feature contract anchor $\forall (u, \ell) \in \mathcal{B}_{\text{feat}}, S(u) \ge \ell$! |
| **`TEST`** | Same as `BUG_FIX`. | **HIGH (C-03/M-01):** `python_parser.py:434` assigns `def test_*` to `SymbolType.TEST` (not `FUNCTION`/`METHOD`). If `TEST` is excluded from $V_{\text{call}}$, test functions are never partitioned; if included, an existing `test_*` function could steal $v^*$ from the production target under test! | Explicitly classify `SymbolType.TEST` in $V_{\text{test}}$ (distinct from production $V_{\text{call}}$). For `TaskKind.TEST`, anchor $v^*$ on the production callable in $C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ (unless the prompt explicitly targets a failing `test_*` symbol by name!). |
| **`EXPLAIN`** | Same as `BUG_FIX`. | **MEDIUM (M-01):** High-level architecture questions (`"Explain how ingestion works"`) have no single callable target; forcing an arbitrary callable to Tier 3 at $15\%$ regret hurts multi-module overview quality. | Trigger callable Tier-3 anchoring for `EXPLAIN` **only** when $Q$ explicitly names a non-stub callable matching a requirement in $\mathcal{R}_{1.2}$ with $s_{\text{rel}}(v^*, Q) \ge \tau_{\text{anc}}$; otherwise run pure objective best-of-two ($\lambda_{\text{anchor}} = 1.00$). |

### 4.2 Unified Bounded-Regret Rule & Exact MILP Interaction
Define the deterministic **anchor satisfaction predicate** $\Phi_{\text{anc}}(S) \in \{0, 1\}$:
- Callable anchor $v^*$: $\Phi_{\text{anc}}(S) = \mathbb{I}[S(v^*) = 3]$.
- Feature contract anchor $\mathcal{B}_{\text{feat}}$: $\Phi_{\text{anc}}(S) = \mathbb{I}[\forall (u, \ell) \in \mathcal{B}_{\text{feat}},\; S(u) \ge \ell]$.
- No anchor ($\varnothing$): $\Phi_{\text{anc}}(S) \equiv 1$.

Then BOTH greedy and MILP share the **exact same decision rule**:
1. **Greedy Pair:** Compute $S_{\text{greedy}}$ (free) and $S_{\text{anchor}}$ (initialized at $\mathcal{B}_{\text{anc}}$). Select $S_{\text{anchor}}$ iff $\Phi_{\text{anc}}(S_{\text{greedy}}) = 0$ and $F_{1.2}(S_{\text{anchor}}) \ge \lambda_{\text{anchor}} F_{1.2}(S_{\text{greedy}})$ (else $\arg\max F_{1.2}$).
2. **Paired MILP Oracle:** Solve $S_{\text{MILP}}^{\text{free}}$ (unconstrained anchor) AND $S_{\text{MILP}}^{\text{anc}}$ (adding linear constraint $x_{v^*,3} = 1$ or $\sum_{\ell' \ge \ell} x_{u,\ell'} \ge 1\;\forall (u,\ell) \in \mathcal{B}_{\text{feat}}$), and apply the **identical** $\lambda_{\text{anchor}}$ decision rule to obtain $S_{\text{MILP}}^*$. Report BOTH:
   - **Unconstrained optimality ratio:** $F_{1.2}(S_{\text{greedy}}) / F_{1.2}(S_{\text{MILP}}^{\text{free}})$, and
   - **Anchored optimality ratio:** $F_{1.2}(S_{\text{anchor}}) / F_{1.2}(S_{\text{MILP}}^{\text{anc}})$.

---

## 5. Audit C — Independent Complete MILP Derivation & Verification

### 5.1 Pre-Processing Closure (Fixing H-01, H-02, M-03)
Before constructing EITHER greedy selection or the MILP:
1. **1-Hop Dependency Closure of Candidate Pool (Fixes H-01):**
   $$C_{\text{ext}} = C \cup \bigcup_{v \in C \setminus (V_{\text{imp}} \cup V_{\text{stub}})} M_{1.2}(v)$$
   Nodes $u \in C_{\text{ext}} \setminus C$ have $u_{1.2}(u, \ell) = 0$ (unless promoted into $C$) and zero requirement matches, but ARE present as valid decision variables $x_{u,2}$ so greedy and MILP have **identical** mandatory-dependency reachability!
2. **Deduplicated Induced Edge Lines (Fixes M-03):**
   Let $\tilde{E}_C$ be the set of **unique canonical rendered edge lines** `(source_id, relation_type, target_id)` induced by $C_{\text{ext}} \cup V_{\text{zone1}}$, where $V_{\text{zone1}}$ is the set of post-invalidation retained Zone-1 symbols with fixed delivered tiers $z_u \in \{1, 2, 3\}$.
3. **Complete Node Partition (Fixes C-03):**
   Map ALL 9 real `SymbolType` values into disjoint roles:
   - $V_{\text{call}} = \{\texttt{FUNCTION}, \texttt{METHOD}\}$
   - $V_{\text{test}} = \{\texttt{TEST}\}$
   - $V_{\text{type}} = \{\texttt{CLASS}\}$
   - $V_{\text{mod}} = \{\texttt{MODULE}\}$
   - $V_{\text{imp}} = \{\texttt{IMPORT}\}$
   - $V_{\text{data}} = \{\texttt{VARIABLE}, \texttt{ATTRIBUTE}, \texttt{UNKNOWN}\}$ (eligible tiers $\{0, 1, 2, 3\}$ or $\{0, 1, 2\}$ — Spec 25.1 must state explicitly; recommend $\{0, 1, 2\}$ for `ATTRIBUTE` since already in compact class header, and $\{0, 1, 2, 3\}$ for top-level `VARIABLE` constants!).

### 5.2 Complete Corrected ADCO v1.2 MILP (Under Option A1/A3 Strict Core + Two-Zone Awareness)

**Decision Variables** (for Turn $\tau$ dynamic Zone-2 selection given fixed retained Zone-1 tiers $z_v \in \{0, 1, 2, 3\}$ where $z_v = 0$ under `FRESH_RENDER`):
- $x_{v,\ell} \in \{0, 1\}$ for $v \in C_{\text{ext}}$ and $\ell \in \mathcal{L}_{1.2}^+(v)$ such that $\ell > z_v$ (selecting $v$ in Zone 2 at strictly higher tier $\ell$; note $x_{v,3} \equiv 0$ if $v \in V_{\text{imp}} \cup V_{\text{stub}}$).
- Define effective active tier indicator $y_{v,\ell} \in \{0, 1\}$ for all $v \in C_{\text{ext}} \cup V_{\text{zone1}}$:
  - If $z_v = 0$: $y_{v,\ell} = x_{v,\ell}$.
  - If $z_v > 0$: $y_{v,\ell} = x_{v,\ell}$ for $\ell > z_v$; $y_{v,z_v} = 1 - \sum_{\ell' > z_v} x_{v,\ell'}$; $y_{v,\ell} = 0$ for $\ell < z_v$.
  *(Linear substitution — adds zero extra integer variables!)*
- $p_{r,v,\ell} \in [0, 1]$ for $r \in \mathcal{R}_{\text{match}},\, v \in C_{\text{ext}} \cup V_{\text{zone1}},\, \ell \in \mathcal{L}_{1.2}^+(v)$.
- $q_e \in [0, 1]$ for each deduplicated edge line $e = (u, w) \in \tilde{E}_C$.

**Objective:**
$$\max_{x, p, q} \quad \sum_{v \in C_{\text{ext}} \cup V_{\text{zone1}}} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} u_{1.2}(v, \ell)\, y_{v,\ell} + \frac{w_{\text{cov}}}{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r} \sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \sum_{v, \ell} \eta_{1.2}(\ell, \kappa)\,\text{match}(v, r)\, p_{r,v,\ell}$$

**Constraints:**
1. *Zone-2 tier exclusivity:* $\sum_{\ell \in \mathcal{L}_{1.2}^+(v),\, \ell > z_v} x_{v,\ell} \le 1 \quad \forall v \in C_{\text{ext}}$.
2. *Exact $\max$-coverage linearization:* $\sum_{v,\ell} p_{r,v,\ell} \le 1 \;\forall r \in \mathcal{R}_{\text{match}}$, and $p_{r,v,\ell} \le y_{v,\ell} \;\forall r, v, \ell$. *(Mathematically verified exact for $\max$, not sum.)*
3. *Strict 1-hop mandatory closure over combined Zone 1 $\cup$ Zone 2:*
   $$y_{u,2} + y_{u,3} \ge y_{v,3} \qquad \forall v \in C_{\text{ext}} \setminus (V_{\text{imp}} \cup V_{\text{stub}}),\; \forall u \in M_{1.2}(v)$$
   *(If $u$ is already in Zone 1 at $z_u \ge 2$, then $y_{u,2} + y_{u,3} \equiv 1$, automatically satisfied at **zero** extra Zone-2 token cost!)*
4. *Hard span-containment deduplication:*
   $$y_{u,3} + y_{v,3} \le 1 \qquad \forall (v, u) \in E_{\text{contained}}$$
5. *Deduplicated induced edge indicators (including Zone 1 $\leftrightarrow$ Zone 2 edges!):*
   $$q_e \ge \sum_{\ell} y_{u,\ell} + \sum_{\ell} y_{w,\ell} - 1 \qquad \forall e = (u, w) \in \tilde{E}_C$$
6. *Mode-aware additive linearized token budget (including supersession overhead $c_{\text{sup}}(v, z_v, \ell)$ when $z_v > 0$ and $\ell > z_v$!):*
   $$\sum_{v \in C_{\text{ext}}} \sum_{\ell > z_v} \Big(\text{tok\_cache}_{1.2}(v, \ell) + \mathbb{I}[z_v > 0]\, c_{\text{sup}}(v, z_v, \ell)\Big) x_{v,\ell} + \sum_{e \in \tilde{E}_C} c_{\text{edge}}(e)\, q_e \le B_{\text{work}}^{\text{mode}}$$
7. *Optional anchor constraint (for $S_{\text{MILP}}^{\text{anc}}$):* $y_{v^*,3} = 1$ (callable anchor) OR $y_{u,2} + y_{u,3} \ge 1\;\forall (u, 2) \in \mathcal{B}_{\text{feat}}$ (feature contract anchor).

**Additive Token Model vs. Exact BPE Rendering:**
- This MILP is **provably exact** ONLY for the additive linearized token model (block tokens + supersession line tokens + deduplicated edge line tokens $\le B_{\text{work}}^{\text{mode}}$).
- Because BPE tokenizers (`cl100k_base` / `o200k_base`) can merge or split tokens across `\n---\n` boundaries, exact rendered token count $\text{Tok}(\text{Render}(S, \tilde{E}_S))$ can differ slightly from the additive sum; therefore, **both greedy and MILP outputs MUST pass through the authoritative final `Tok(Render) <= B` check**.

---

## 6. Audit D — Actual Codebase AST & Graph Compatibility Findings

Verified directly against `src/graphlox/models/enums.py`, `src/graphlox/parsing/python_parser.py`, `src/graphlox/parsing/tiers.py`, and `src/graphlox/graph/builder.py`:

| Feature Assumed by Spec 25 | Actual Status in GraphLox Codebase | Exact Source Evidence | Required Action Before/During v1.2 |
|---|---|---|---|
| `RelationshipType.USES_TYPE` | **NOT FOUND** | `enums.py:22-29` has only `CALLS`, `IMPORTS`, `INHERITS`, `CONTAINS`, `TESTS`. | Either **remove `USES_TYPE` from ADCO v1.2** (keeping v1.2 compatible with existing `CodeGraph` schema!) OR add a dedicated Phase 2.2 parser/resolver extension before v1.2. |
| `SymbolType` partition (`INTERFACE`, `DATACLASS`, `ENUM`, `TYPE_ALIAS`) | **MISMATCH** | `enums.py:8-19` has `MODULE`, `CLASS`, `FUNCTION`, `METHOD`, `IMPORT`, `VARIABLE`, `ATTRIBUTE`, `TEST`, `UNKNOWN`. Type aliases map to `VARIABLE` (`python_parser.py:637`); dataclasses/enums map to `CLASS`. | Redefine §2.1 partition strictly over the 9 actual `SymbolType` values! |
| `self.method()` intra-class `CALLS` | **PARTIAL** | `builder.py:464-472` resolves ONLY direct `self.<m>()` on `caller.parent_scope_id` (`count(".") == 1`). **Fails** for `self._dep.method()` (injected collaborators!), `self.base_method()` (inherited!), `super().method()`, and `cls.method()`. | Document this exact limitation in Spec 25.1! Consider adding conservative `self.<attr>.method()` resolution via `__init__` type annotations (`self._warehouse: WarehouseService`) and inherited `self.base_method()` lookup along `INHERITS` edges in a dedicated graph-resolver task — otherwise `M_collab` misses most OOP collaborator calls! |
| Overridden method relationships (`Base.m <- Sub.m`) | **NOT FOUND** | `builder.py:165-184` resolves `INHERITS` ONLY at `CLASS -> CLASS` level, never between methods. | Do not claim method-level override edges unless explicitly added; note that `CLASS -> CLASS` `INHERITS` exists and requires traversing `method -> enclosing_class -> base_class` (2 hops) to see base class contracts! |
| Compact Tier-2 class headers (bases + docstring + fields + `__init__`) | **NOT IMPLEMENTED** | `python_parser.py:476-477, 595-621` puts **ALL methods** into `member_decls`, omits class **docstrings**, and only extracts **type-annotated** class attributes (`python_parser.py:694-703`), skipping unannotated constants. | Build a **non-mutating v1.2 renderer helper** (`render_compact_class_tier2`) that derives compact headers from `Tier2Signature.class_header`, filtered `structural_declarations` (attributes + `__init__`), and docstring slice from `Tier3FullCode` — NEVER mutating stored `Tier2Signature.signature_text` used by frozen ADCO v1.1! |
| `is_stub(v)` AST predicate | **NOT FOUND** | No `is_stub` field on `Symbol` or `Tier3FullCode`. When `include_tier3_content=False`, `Tier3FullCode.content` is `None`. | Specify deterministic runtime check over `Tier3FullCode.content` (default `False` when `content is None`), and explicitly document behavior on `@overload` and `@abstractmethod` stubs. |
| Nested classes & nested functions | **IMPLEMENTED (with nuance)** | `python_parser.py:508, 596-603`: nested classes parent to outer `CLASS`; nested functions parent to outer `FUNCTION`/`METHOD`. | Explicitly restrict $M_{\text{encl}}(v)$ to direct `CLASS` parents (`parent.symbol_type == SymbolType.CLASS`). |

---

## 7. Audit E — Two-Zone Budget, Session & Invariant Audit

Audited against `src/graphlox/assembly/budget.py`, `src/graphlox/assembly/session.py`, and `src/graphlox/assembly/assembler.py`:

1. **Exact `Tok(Render) <= B` Safety Audit (Can Assembly Violate $B$?):**
   - In the *existing* `budget.py` (`enforce_two_zone_budget`), Phase A (`_trim_dynamic_zone`), Phase B (`PREFIX_RESET` on Zone-1 overflow), and Phase C (`BUDGET_TOO_SMALL_MARKER` or `""` when `B < 6`, lines `458-466`) guarantee **`Tok(Render) <= B` for EVERY $B \ge 1$** — zero violation path exists in `budget.py` itself!
   - **HOWEVER**, Specification 25 §2.7.A introduces **four new accounting gaps** that would cause unnecessary post-ADCO eviction cascades or UDD-1 violations if implemented literally:
     1. **`T_zone1` under-counting (`session.py:213`):** `session.stable_prefix.token_count` sums individual block token counts and omits `# Zone 1: Stable Context Prefix` and `\n---\n` separators. **Required fix:** Compute `T_zone1 = Tok(RenderZone1(retained_blocks))` on the **post-invalidation** retained block list!
     2. **Wrong ordering of Stale Invalidation vs. Pre-Optimization `PREFIX_RESET`:** Stale-source invalidation (`_check_zone1_block_validity`) MUST run **before** testing `T_zone1 > theta_reset * B`, so evicting stale blocks happens first instead of triggering a spurious `PREFIX_RESET`!
     3. **Omitted overhead terms in $c_{\text{overhead}}(\text{mode}, \tau)$:** Spec 25 §2.7.A omitted:
        - Session notices emitted by reconciliation (`[STALE_EVIDENCE_INVALIDATED: ...]`, `[EVIDENCE_REMOVED: ...]`, `[PREFIX_RESET: ...]`),
        - `[SUPERSEDES: blk_id (tier X -> tier Y)]\n` lines on Zone-2 tier upgrades (`budget.py:121`),
        - `# Preserved Dependencies\n` section header when `include_edges=True` (`budget.py:137`),
        - `BLOCK_SEPARATOR` (`\n---\n`) tokens joining banner, Zone 1, notices, and Zone 2!
     4. **Tentative Pre-Optimization `PREFIX_RESET` (UDD-1 Integrity):** Pre-optimization `PREFIX_RESET` MUST NOT persist or mutate `SessionAssemblyState` on disk; it passes a tentative empty `retained_blocks = ()` + incremented `epoch` into ADCO and `ContextAssembler`, persisting only upon explicit `acknowledge_delivery`!
2. **Session Recovery & Empty/Tiny Budgets:**
   - Corrupt JSON recovery (`restore_or_reset_session_state`, `session.py:95-113`) cleanly creates epoch 1 with a `PREFIX_RESET` event.
   - Empty / tiny budgets ($B < c_{\text{overhead}}$): Spec 25 §2.7.A sets $B_{\text{work}}^{\text{mode}} = 0$ cleanly, after which `budget.py` Phase B (`PREFIX_RESET`) and Phase C (`[BUDGET_TOO_SMALL]` or `""`) enforce `Tok(Render) <= B` even for $B = 1$.

---

## 8. Audit F — Experimental Methodology & Leakage Assessment

1. **CRITICAL — Repo-Disjoint Leakage (`C-04`):**
   - `graphlox_repo` and `inventory_repo` were directly inspected in Report 24 to discover `eta(2)=0.30`, `is_stub`, compact class headers, and `MODULE` exclusion. Placing 16 tasks from `graphlox_repo` and `inventory_repo` into the "Held-Out Primary Evaluation Split" violates strict out-of-sample hygiene.
   - **Mandatory Fix:** Reclassify ALL 5 previously seen repos (`sample_repo`, `billing_demo`, `taskflow_repo`, `graphlox_repo`, `inventory_repo`) as the **Development & Calibration Split**, and construct the **Primary Held-Out Test Set ($N \ge 50$)** strictly from **unseen repositories** (e.g., $\ge 50$ multi-file tasks across $\ge 8$ unseen SWE-bench Lite/Verified repositories + newly authored unseen multi-module repos never touched during design!).
2. **HIGH — Statistical Power & Holm–Bonferroni Mismatch (`H-06`):**
   - At $N = 52$ with 4 primary comparisons (Holm strictest $\alpha_{\text{adj}} = 0.0125$), a `12–2` discordant split ($p = 0.0129$) fails significance, and true power for a `+20 pp` lift (`55% → 75%`) is ~`53%`, not `80%`.
   - **Mandatory Fix:** Either (a) pre-register **2 primary endpoints** (`adco_v1_2 vs adco_v1_1` and `adco_v1_2 vs bm25_flat`, $\alpha_{\text{adj}} = 0.025$) and raise held-out $N \ge 65$ for `80%` power on `+20 pp`, while explicitly stating that smaller effects (`+5–10 pp` vs BM25) require $N \ge 200$ and are treated as exploratory/non-inferiority unless powered; OR (b) raise held-out $N \ge 85$ for 4-way Holm at `80%` power.
3. **HIGH — Ablation Confounding & Compute Budget (`H-07`):**
   - Split confounded `A2` into `A2a` (restore `MODULE` closure) and `A2b` (restore full class Tier-2) and `A4` into `A4a` (allow `IMPORT` T3) and `A4b` (allow `STUB` T3) = **9 single-factor ablations**.
   - Partition the experimental matrix cleanly into:
     - **Offline Deterministic Matrix** (all baselines + all 9 ablations × 5 budgets × all tasks: zero LLM cost, measures dependency completeness, gold recall/F1, target T3 inclusion, budget compliance, MILP optimality ratio, retrieval latency).
     - **Live LLM Core Matrix** (4 core arms `{bm25_flat, aider_repomap, adco_v1_1, adco_v1_2}` × 2 budgets `{1000, 4000}` × unseen held-out test set), plus **Live Ablation Matrix** at 1 anchor budget (`B = 2000`) to keep compute/cost tractable and reproducible.
4. **MEDIUM — Model & Telemetry Realism (`M-05`):**
   - Document explicitly that current local Ollama only has `qwen3:1.7b` / `phi3:mini`; upgrading to `qwen2.5-coder:7b/14b` or commercial frontier APIs (Claude / GPT / Gemini) is an external resource prerequisite. Continue strictly separating local Ollama `prompt_eval_cached_count` (`$0.00` local inference) from commercial provider-billed USD (`BLOCKED` until credentials are supplied).

---

## 9. Mandatory Changes Required in Specification 25 Before Implementation (`Spec 25.1`)

Before any ADCO v1.2 code is written, `research/25_adco_v1_2_specification.md` (or a new revision `25.1`) MUST be updated with the following **11 mandatory fixes**:

1. **[C-01 / Audit A]:** Explicitly adopt **Option A3** (or A1/A2) to eliminate the hard-MILP vs. soft-greedy contradiction, and record `solver_regime` + three-part dependency completeness metrics (`tier2_complete_ratio`, `tier1_degraded_count`, `omitted_count`).
2. **[C-02 / Audit B]:** Formally define $\mathcal{B}_{\text{feat}}$ (cardinality cap, ordering, budget ceiling $\rho_{\text{feat}}$) and replace `"v* is non-stub and S_greedy(v*) < 3"` with the unified anchor predicate $\Phi_{\text{anc}}(S)$ across all 5 task categories.
3. **[M-01 / Audit B]:** Add lexical relevance gate $s_{\text{rel}}(v^*, Q) \ge \tau_{\text{anc}}$ for `BUG_FIX`/`REFACTOR`/`EXPLAIN` anchors and separate `SymbolType.TEST` into $V_{\text{test}}$ for `TEST` anchoring.
4. **[H-03 / Audit B–C]:** Specify the paired dual-MILP oracle (`free` vs `anchored` with identical $\lambda_{\text{anchor}}$ rule) and report both unconstrained and anchored optimality ratios.
5. **[C-03 / Audit D]:** Partition $V$ strictly over GraphLox's actual 9 `SymbolType` values; **remove `USES_TYPE`** from v1.2 (or explicitly gate v1.2 on a separate Graph Schema v2 PR); explicitly document `builder.py`'s `self._attr.method()` / `super()` / inherited-method resolution gap and specify whether a separate conservative resolver upgrade is prerequisite.
6. **[H-04 / M-02 / Audit D]:** Specify non-mutating `render_compact_class_tier2` (preserving v1.1 `Tier2Signature.signature_text` bit-for-bit!) and specify `is_stub(v)` fallback when `Tier3FullCode.content is None` plus `@overload`/`@abstractmethod` handling.
7. **[H-01 / H-02 / M-03 / Audit C]:** Close candidate pool to $C_{\text{ext}} = C \cup \bigcup_{v \in C} M_{1.2}(v)$ for BOTH greedy and MILP, incorporate retained Zone-1 state $z_v$ + supersession token costs + deduplicated edge lines $\tilde{E}_C$ into the MILP.
8. **[H-05 / M-04 / Audit E]:** Run stale-source invalidation **before** checking `T_zone1 > theta_reset * B`; measure `T_zone1 = Tok(RenderZone1(retained_blocks))` (not `sum(token_cost)`); include session notices, `# Preserved Dependencies`, `\n---\n` separators, and supersession lines in $c_{\text{overhead}}$; enforce tentative (unpersisted) Pre-Optimization `PREFIX_RESET` until `acknowledge_delivery`.
9. **[C-04 / Audit F]:** Move `graphlox_repo` and `inventory_repo` out of the held-out test set into the development/calibration split; source all $N \ge 50$ held-out test tasks exclusively from unseen repositories.
10. **[H-06 / Audit F]:** Correct the Holm–Bonferroni power analysis (either 2 pre-registered primary comparisons with $N \ge 65$, or 4 comparisons with $N \ge 85$, distinguishing `+20 pp` recovery power from exploratory BM25 superiority power).
11. **[H-07 / Audit F]:** Split `A2` into `A2a`/`A2b` and `A4` into `A4a`/`A4b` (9 single-factor ablations) and separate the full offline deterministic matrix from the tractable live LLM matrix.

---

## 10. Explicit Implementation Readiness Decision

### **DECISION: `NO-GO` (HOLD IMPLEMENTATION)**

- **Status:** ADCO v1.2 is **NOT** ready for implementation in its current draft form (`research/25_adco_v1_2_specification.md`).
- **Next Gate:** Produce a corrected **ADCO v1.2.1 Frozen Specification** incorporating all 11 mandatory fixes in Section 9 (including an explicit user/researcher decision on **Audit A Option A1 vs. A2 vs. A3** and **Audit D OOP `self._attr.method()` resolution scope**), then verify internal consistency before writing any opt-in `adco_v1_2` source code.
