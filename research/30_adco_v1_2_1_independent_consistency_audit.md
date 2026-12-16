# 30 — ADCO v1.2.1 Independent Consistency & Mathematical Audit

> **Phase:** 2.3 (Stages 12–13) — Independent Adversarial Audit of `research/28_adco_v1_2_1_specification.md`  
> **Date:** 2026-12-15  
> **Audited Specification:** [28_adco_v1_2_1_specification.md](28_adco_v1_2_1_specification.md)  
> **Resolution Matrix Cross-Checked:** [29_adco_v1_2_1_audit_resolution_matrix.md](29_adco_v1_2_1_audit_resolution_matrix.md)  
> **Codebase Inspected:** `src/graphlox/models/enums.py`, `graph/builder.py`, `graph/oop_resolver.py`, `parsing/python_parser.py`, `intelligence/ppr.py`, `optimization/milp_oracle.py`, `assembly/session.py`, `assembly/budget.py`

---

## 1. Executive Audit Verdict

### **Verdict: `CONDITIONAL_HOLD` (Mathematically Complete & Implementable; External Evaluation Prerequisites Pending)**

Independent re-derivation of every mathematical equation, MILP constraint, Two-Zone accounting step, and codebase contract caught **3 pseudocode/notation defects** in the initial draft of Spec 28 (all 3 were fixed in Spec 28 and re-verified prior to finalizing this report):
1. **`StrictGreedyFill` initial budget tracking bug (Fixed in `28` §19):** Initial pseudocode wrote `used <- DeltaCost(S \ init | init)`, which evaluated to `0` when `init = z_map oplus B_anc` instead of charging `B_anc`'s tokens. Fixed by separating `(z_map, seed_bundle, notice_reserve)` and initializing `used <- EdgeTokens(z_map) + DeltaCost(seed_bundle | z_map) + notice_reserve`.
2. **Zone-1-to-Zone-1 induced edge cost alignment (Fixed in `28` §18, §19):** Added `EdgeTokens(z_map)` into greedy initial `used` and strict-anchor feasibility check so greedy matches MILP Constraint 5 & 6 exactly when both endpoints of an edge are retained in Zone 1 (`budget.py:127-138` renders edges over combined Zone 1 $\cup$ Zone 2 inside Zone 2!).
3. **Anchor enum naming (`ANCHOR_CALLABLE` → `ANCHOR_TIER3`, Fixed in `28` §15, §18, §19, §23):** Renamed to accurately cover class-level refactor Tier-3 anchors as well as callable anchors.

After applying those 3 corrections, **0 CRITICAL** and **0 HIGH** internal specification contradictions remain. All **20 Stage-13 mathematical sanity scenarios** verified unambiguously (`20/20 PASS`), including **11 numerical HiGHS MILP checks** with exact `|ind_obj - milp_obj| < 1e-6`. Only **2 external evaluation prerequisites** (`N >= 75` unseen held-out dataset acquisition and stronger coding model provisioning) remain open, justifying **`CONDITIONAL_HOLD`** per Stage 14 criteria.

---

## 2. Fresh Audit Severity Classification (Post-Correction State of Spec 28)

| Fresh ID | Audit | Severity | Finding | Blocks Implementation? | Blocks Full Evaluation? |
|---|---|---|---|---|---|
| **R-01** | F | **MEDIUM (External)** | **Held-out unseen dataset ($N \ge 75$ multi-file tasks across $\ge 8$ unseen repos) not yet acquired.** Specification split rules are 100% leak-free, but pinned external commit manifests have not been downloaded. | **No** (Phase 3 code & dev/unit/MILP tests can proceed) | **Yes** (Required for primary held-out study) |
| **R-02** | F | **MEDIUM (External)** | **Stronger coding model (`7B–14B` local or commercial API) not yet provisioned.** Verified local Ollama inventory contains `qwen3:1.7b`, `qwen3:0.6b`, `phi3:mini`, `nomic-embed-text`. | **No** (Phase 3 code & offline deterministic matrix need zero LLM) | **Yes** (Required for live frontier multi-file evaluation) |
| **R-03** | G | **LOW (Accepted)** | **Initial hyperparameter priors (`tau_anchor=0.50`, `tau_feat_call=0.65`, `k_feat=4`, `rho_feat=0.50`, `gamma_mod=0.15`, `gamma_cls=0.35`) are uncalibrated priors.** Properly flagged as priors to be calibrated strictly on `DEVELOPMENT_AND_CALIBRATION` repos before held-out runs. | **No** (Implemented as explicit validated config fields) | **No** (Calibrated on dev split before test lock) |

**Totals:** `0 CRITICAL`, `0 HIGH`, `2 MEDIUM (External Prerequisites)`, `1 LOW (Accepted Prior Parameterization)`.

---

## 3. Detailed Domain Audits (Audits A–G)

### Audit A — Strict / Degraded Dependency Semantics (Option A3)
- **Strict Greedy vs. Strict MILP Feasible Region:** **Verified Identical.** Both operate over closed $C_{\text{ext}} = C \cup \bigcup_{v \in C \cap V_{\text{T3-elig}}} M_{1.2}(v)$, identical eligible tier sets $\mathcal{L}_{1.2}(v)$, identical hard `y[u,2] + y[u,3] >= y[v,3]` closure, identical span containment `y[u,3] + y[v,3] <= 1`, identical deduplicated edge lines $\tilde{E}_C$, and identical additive budget $B_{\text{work}}^{\text{mode}}$ (including `EdgeTokens(z_map)`).
- **Recovery Isolation:** `degraded_recovery` activates strictly for `ANCHOR_TIER3(v*, 3)` when strict anchor bundle exceeds budget and standalone `(v*, 3)` fits; non-anchors never degrade; `solver_regime` unambiguously distinguishes `"strict"`, `"degraded_recovery"`, and `"bpe_fallback_degraded"`.
- **Verdict:** **PASS** (zero contradictions).

### Audit B — Unified Anchor & Bounded-Regret Rules
- **All 5 `TaskKind` categories:** `BUG_FIX`, `REFACTOR`, `TEST` (production $V_{\text{call}}$ separated from $V_{\text{test}}$), `EXPLAIN` (strict exact-match + `tau_anchor` gate, else `ANCHOR_NONE`), and `FEATURE` (formal bounded $\mathcal{B}_{\text{feat}}$ with deterministic order, `k_feat=4`, `rho_feat=0.50`) all map unambiguously onto $\Phi_{\text{anc}}(S)$.
- **Paired MILP Alignment:** Both greedy and paired MILP (`free` + `anc`) evaluate the identical §16.2 bounded-regret decision rule and report unconstrained vs. anchored optimality ratios separately.
- **Verdict:** **PASS**.

### Audit C — Independent MILP Re-Derivation & Verification
- **Effective Tier Indicators $y_{v,\ell}$:** Verified algebraically: for $z_v > 0$, $\sum_{\ell \ge z_v} y_{v,\ell} = (1 - \sum_{\ell' > z_v} x_{v,\ell'}) + \sum_{\ell' > z_v} x_{v,\ell'} = 1$ identically, and Zone-2 exclusivity ($\sum_{\ell' > z_v} x_{v,\ell'} \le 1$) forces $y_{v,\ell} \in \{0, 1\}$ with **zero extra integer variables** and **zero double-counting** of Zone-1 utility or coverage upon tier upgrade!
- **Max-Coverage Linearization:** Verified exact ($\sum p_{r,v,\ell} \le 1$, $p_{r,v,\ell} \le y_{v,\ell}$).
- **Additive Token Budget:** Verified zero double-counting of Zone-1 blocks (only $\ell > z_v$ enters $x_{v,\ell}$), accurate charging of supersession line cost $c_{\text{sup}}$ on Zone-1 upgrades, accurate charging of deduplicated cross-zone & intra-Zone-1 induced edge lines $q_e \in \tilde{E}_C$, and clean distinction from exact final BPE rendering.
- **Verdict:** **PASS** (verified numerically via HiGHS across 11 scenarios to `< 1e-6` tolerance).

### Audit D — Actual Graph & AST Codebase Compatibility
- Verified against `enums.py:8-45`, `python_parser.py:425-785`, `builder.py:60-565`, `oop_resolver.py`, `ppr.py:68-85`:
  - Exact 5 `RelationshipType` values (`CALLS`, `IMPORTS`, `INHERITS`, `CONTAINS`, `TESTS`); zero nonexistent `USES_TYPE` or `OVERRIDES` edges.
  - Exact 9 `SymbolType` values exhaustively partitioned without overlap.
  - PPR role-damping equations explicitly match `ppr.py:83-84` symmetric adjacency construction (`w_fwd`, `w_rev`).
  - Phase 2.2 `enable_oop_resolution=True` integration and opt-in control (`A0_no_oop_res`) match `builder.py` verbatim.
  - Non-mutating `render_compact_class_tier2` with isolated cache key `profile="v1_2_compact"` leaves frozen v1.1 `Tier2Signature` bit-for-bit intact.
- **Verdict:** **PASS**.

### Audit E — Two-Zone Session & Token Accounting
- Verified against `assembly/session.py:150-472`, `assembly/budget.py:120-472`, `assembly/renderer.py:83-125`:
  - Stale freshness verification and eviction (Steps 2–4) strictly precede exact `T_zone1 = Tok(RenderZone1(retained_blocks))` (Step 5) and `PREFIX_RESET` evaluation (Step 6).
  - Exact frame rendering `c_frame` + `c_z2_struct` eliminates double subtraction of `c_header` and accounts for banner, Zone-1/Zone-2 headers, session notices, unresolved explicit notices, `# Preserved Dependencies`, `\n---\n` separators, and per-upgrade `[SUPERSEDES]` lines.
  - Tentative `PREFIX_RESET` preserves `Generation != Model Delivery` until explicit `acknowledge_delivery`.
  - Step 8 tiny-budget fallback guarantees `Tok(Render) <= B` for every $B \ge 1$ (`""` for $B < 6$, `[BUDGET_TOO_SMALL]` for $B = 6$).
- **Verdict:** **PASS**.

### Audit F — Experimental Methodology
- Verified zero overlap between `DEVELOPMENT_AND_CALIBRATION` (all 5 previously seen repos) and `HELD_OUT_PRIMARY_TEST` (unseen repos only).
- Verified exact trinomial McNemar power table via `scipy.stats.binom`/`binomtest` (`N >= 75` for `>= 80%` power on `+20 pp` recovery under 2-way Holm $\alpha_{\text{adj}}=0.025$; `+10 pp` BM25 superiority honestly labeled underpowered/exploratory).
- Verified 9 unconfounded single-factor ablations (`A0–A6`) + separated offline vs. tractable live core matrix (`600` runs).
- Verified honest local Ollama inventory and strict local vs. commercial telemetry separation.
- **Verdict:** **PASS (with 2 external evaluation prerequisites `R-01`, `R-02`)**.

### Audit G — Implementation Readiness Contract Check
- Checked every interface contract a coding agent needs: symbol partition, 3-state `stub_status`, `render_compact_class_tier2` rules across all 6 Python class forms, exact tie-breaking keys, Option A3 `solver_regime` + 3-part completeness fields, 13-step Two-Zone orchestration, 8-step BPE fallback, paired MILP constraints, and unresolved mention cap `min(40, floor(0.05 B))`.
- **Zero missing contracts requiring coding-agent invention.**
- **Verdict:** **PASS**.

---

## 4. Stage 13 — All 20 Formal Mathematical Sanity-Check Scenarios

Every scenario was independently verified (11 numerically solved via HiGHS `scipy.optimize.milp` with exact objective identity check `|ind_obj - milp_obj| < 1e-6`; 9 verified deterministically via `tiktoken`, Phase 2.2 OOP tests, and hand-derived trace):

| # | Scenario | Expected Behavior under Spec 28 | Verification Result | Unambiguous? |
|---|---|---|---|---|
| 1 | 1 Tier-3 parent + 2 mandatory deps (fresh, `B=160`) | Select `{0:3, 1:2, 2:2}`, exact cost `100+25+25+5+5=160`, `F=2.18`, `solver_regime="strict"`. | HiGHS verified: `({0:3, 1:2, 2:2}, F=2.18, cost=160)` | **YES** |
| 2 | 1 mandatory dep already at Tier 2 in Zone 1 (`B=135`) | Dep 1 costs `0` Zone-2 tokens; mandatory constraint satisfied via `z_1=2`; total Z2 cost `135`. | HiGHS verified: `({0:3, 1:2, 2:2}, F=2.18, cost=135)` | **YES** |
| 3 | 1 mandatory dep already at Tier 3 in Zone 1 (`B=135`) | Dep 2 remains T3 (`y[2,3]=1`), `0` Z2 cost, zero utility double-counting; `F=2.35`. | HiGHS verified: `({0:3, 1:2, 2:3}, F=2.35, cost=135)` | **YES** |
| 4 | Mandatory dep outside $C$ before closure (`node 5`) | Included via $C_{\text{ext}}$ with `u=0, match=0`; enables `{0:3, 5:2}` at cost `125`, `F=2.00`. | HiGHS verified: `({0:3, 5:2}, F=2.00, cost=125)` | **YES** |
| 5 | 2 candidate parents sharing mandatory dep (`0` & `4` → `1`) | Shared dep `1` charged once (`25` tok), both edges charged separately (`5+5`). | HiGHS verified: `({0:3, 1:2, 3:3, 4:2}, F=3.04, cost=225)` | **YES** |
| 6 | 2 nested symbols with span containment (`0` vs `3`) | Constraint `y[0,3] + y[3,3] <= 1` keeps `0` at T3 and `3` at T2 (never both T3). | HiGHS verified: `({0:3, 1:3, 3:2, 4:3}, F=3.30, cost=290)` | **YES** |
| 7 | Strict bundle fits budget exactly (`B=160`) | Accepted under `solver_regime="strict"`, `dependency_tier2_complete=True`. | HiGHS verified: `({0:3, 1:2, 2:2}, F=2.18, cost=160)` | **YES** |
| 8 | Strict anchor bundle exceeds budget by 1 tok (`B=159`) | Strict anchor MILP infeasible (`None`); greedy activates Option A3 `degraded_recovery`. | HiGHS verified: strict anchor returns `None` | **YES** |
| 9 | Degraded recovery bundle (`B_work=148`) | Levels 1–3 select `v*(T3)` + maximal collaborators + exact in-band notice tokens (`142 <= 148`); `solver_regime="degraded_recovery"`. | Deterministically verified: `tier2_complete_ratio=0.5, omitted_count=1` | **YES** |
| 10 | BPE fallback forces mandatory dep downgrade (`render=162>160`) | Step 2 degrades enclosing class `T2->T1`, sets `solver_regime="bpe_fallback_degraded"`, `dependency_tier2_complete=False`, `Tok(Render)<=160`. | Deterministically verified via §22 | **YES** |
| 11 | Callable anchor + bounded regret ($\lambda=0.85$) | `F_free=2.50, F_anc=2.20 >= 2.125` selects `S_anc`; `F_anc=2.00 < 2.125` selects `S_free`. | Deterministically verified via §16.2 | **YES** |
| 12 | `FEATURE` contract anchor `[(1,2),(2,2)]` (`B=60`) | Linear constraint `y[u,2]+y[u,3] >= 1` enforces both contracts at T2 + greedy fills remaining budget. | HiGHS verified: `({1:2, 2:2, 3:1}, F=0.43, cost=60)` | **YES** |
| 13 | No-anchor broad `EXPLAIN` task | No exact req match → `ANCHOR_NONE`, $\Phi_{\text{anc}}(S)\equiv 1$, pure $F_{1.2}$ maximization. | Deterministically verified via §15.2 | **YES** |
| 14 | Unresolved explicit user requirement | Emitted in-band (`18` tokens via `cl100k_base`), pre-reserved in `c_frame`, `all_explicit_requirements_resolved=False`, excluded from `Cov_match`. | `tiktoken` verified: `18` tokens | **YES** |
| 15 | `PREFIX_RESET` on retained Zone 1 (`800` fresh + `40` fixed `> 750`) | Tentative `PREFIX_RESET` (`epoch+1`, `retained=()`), unpersisted until `acknowledge_delivery`. | Deterministically verified via §20 Steps 6–7, 13 | **YES** |
| 16 | Stale eviction BEFORE `PREFIX_RESET` (`800` total = `300` fresh + `500` stale) | Step 3 evicts `500` stale first → `300 + 60 = 360 <= 750` → **no spurious reset**, preserves `300` fresh Zone-1 tokens! | Deterministically verified via §20 Steps 3–6 | **YES** |
| 17 | Zone-1 tier upgrade (`node 0` `T1->T3`, `c_sup=18`, `B=120`) | Replaces old T1 utility (`0.15` → `1.00`, zero double-counting) and charges `100 + 18 = 118 <= 120`. | HiGHS verified: `({0:3}, F=2.00, cost=118)` | **YES** |
| 18 | Cross-zone induced edge (`Z1={1:2} <-> Z2={0:3}`, `B=105`) | Charges `100` (node 0) + `5` (cross-zone edge) = `105 <= 105`; `y[1,2]=1` satisfies mandatory dep at `0` Z2 block cost. | HiGHS verified: `({0:3, 1:2}, F=2.10, cost=105)` | **YES** |
| 19 | Tiny positive budgets (`B=1, 5, 6`) | `Tok("[BUDGET_TOO_SMALL]") = 6`: `B=1,5` emits `""` (`0 <= B`), `B=6` emits `"[BUDGET_TOO_SMALL]"` (`6 <= 6`). | `tiktoken` verified: exact `6` tokens | **YES** |
| 20 | Ambiguous multiple inheritance (`MixinA.execute` vs `MixinB.execute`) | Phase 2.2 OOP resolver returns `[]` (`UNRESOLVED`); zero false-positive `CALLS` edge enters $M_{1.2}(v)$. | Verified by Phase 2.2 `test_oop_resolution.py` | **YES** |

---

## 5. Final Stage-14 Freeze Decision

### **`CONDITIONAL_HOLD`**

- **Specification Status:** Mathematically complete, internally consistent (`0 CRITICAL`, `0 HIGH` findings remaining), codebase-compatible, and **ready for opt-in Phase 3 software implementation** alongside untouched frozen ADCO v1.1.
- **External Prerequisites Driving `CONDITIONAL_HOLD` (Block Full Evaluation ONLY, NOT Implementation):**
  1. Acquisition and SHA-256 pinning of the unseen **$N \ge 75$ multi-file held-out dataset** across $\ge 8$ repositories (`R-01` / `C-04`).
  2. Provisioning of a **stronger coding model** (local `7B–14B` Ollama model or commercial frontier API credentials, `R-02` / `M-05`) for the live core matrix.
