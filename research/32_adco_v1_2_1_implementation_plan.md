# 32 — ADCO v1.2.1 Phase 3 Implementation Plan

> **Phase:** 3.0 — Software Architecture & Implementation Plan  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Authoritative Specification:** [28_adco_v1_2_1_specification.md](28_adco_v1_2_1_specification.md)  
> **Audit Cross-Reference:** [29_adco_v1_2_1_audit_resolution_matrix.md](29_adco_v1_2_1_audit_resolution_matrix.md), [30_adco_v1_2_1_independent_consistency_audit.md](30_adco_v1_2_1_independent_consistency_audit.md)  
> **Date:** 2026-12-15  
> **Version Identifier:** `adco_v1_2_1` (opt-in; default remains frozen `adco_v1_1`)

---

## 1. Architectural Isolation & Preservation Guarantee

To guarantee **zero regression** and **bit-for-bit preservation** of frozen ADCO v1.1 (`algorithm_version="adco_v1_1"`):

1. **Dedicated Package Isolation:** All ADCO v1.2.1 domain logic lives in a dedicated package `src/graphlox/adco_v121/`.
2. **Zero Edits to Frozen v1.1 Modules:** None of the six files in `src/graphlox/optimization/` (`config.py`, `objective.py`, `bundles.py`, `tokenizer.py`, `engine.py`, `milp_oracle.py`) are modified. Their SHA-256 digests remain unchanged before and after Phase 3.
3. **Zero Graph Schema or Parser Tier Mutation:**
   - Canonical 5 `RelationshipType` values (`CALLS`, `IMPORTS`, `INHERITS`, `CONTAINS`, `TESTS`) and 9 `SymbolType` values (`MODULE`, `CLASS`, `FUNCTION`, `METHOD`, `IMPORT`, `VARIABLE`, `ATTRIBUTE`, `TEST`, `UNKNOWN`) remain unmodified.
   - Stored `Tier1Summary`, `Tier2Signature`, and `Tier3FullCode` objects are strictly read-only. Compact class Tier-2 contracts are derived purely on demand by `render_compact_class_tier2` with isolated cache keys (`profile="v1_2_compact"`).
4. **Opt-In Version Selection:** Default behavior across `GraphLoxConfig`, `GraphLoxWorkspace`, `incremental_update_graph`, and CLI commands remains `algorithm_version="adco_v1_1"` (`enable_oop_resolution=False`). Explicit selection of `algorithm_version="adco_v1_2_1"` activates the Phase 2.2 OOP resolver (`enable_oop_resolution=True`) and the full ADCO v1.2.1 pipeline.

---

## 2. Spec 28 Section-to-Module Mapping

| Spec 28 Sections | Responsibility | Target Module | Status |
|---|---|---|---|
| §1–§4, §13.3, §24 | Versioned immutable models, enums (`AlgorithmVersion`, `StubStatus`, `SolverRegime`, `AnchorKind`), `ADCOv121Config`, `ADCOv121Result`, `PairedMILPOracleResult`, `AblationSpec` | `src/graphlox/adco_v121/models.py` | New (Isolated) |
| §5–§7, §9–§12, §13.1, §17.1 | 9-type symbol partition, 3-state AST stub detector, tier eligibility `L_1_2`, refined UDD-2 requirements, role-damped symmetric PPR, contract-scoped 1-hop `M_1_2(v)`, closed universe `C_ext` | `src/graphlox/adco_v121/intelligence.py` | New (Isolated) |
| §14, §21.2 | Non-mutating `render_compact_class_tier2`, v1.2.1 block rendering, isolated `profile="v1_2_compact"` token cache, Zone-2 block+supersession+separator costs, deduplicated edge lines `E~_C` | `src/graphlox/adco_v121/rendering.py` | New (Isolated) |
| §15, §16.2 | Unified anchor abstraction (`ANCHOR_TIER3`, `ANCHOR_FEATURE(B_feat)`, `ANCHOR_NONE`), single `phi_anchor(S)`, single bounded-regret decision rule `apply_bounded_regret` | `src/graphlox/adco_v121/anchors.py` | New (Isolated) |
| §16.1, §13.3 | Single authoritative `ADCOv121ObjectiveEvaluator` (`F_1_2(S)`, exact `Delta F_1_2(B|S)`, `Cov_match`, `Cov_total`, 3-part completeness metrics) shared by greedy & MILP | `src/graphlox/adco_v121/objective.py` | New (Isolated) |
| §13.2, §17–§19, §25 | Strict bundle builder, span containment, `StrictGreedyFill` (with `EdgeTokens(z_map)` & internal feasibility assertions), isolated Option A3 `degraded_recovery` ladder, `ADCOv121Optimizer` | `src/graphlox/adco_v121/engine.py` | New (Isolated) |
| §20–§22, §26 | Exact 13-step Two-Zone orchestration, pre-optimization stale eviction & `T_zone1` measurement, tentative unpersisted `PREFIX_RESET` (`theta_reset=0.75`), mode-aware `c_overhead`/`B_work^mode`, bounded advisory mention notices, authoritative 8-step BPE fallback (`Tok(Render) <= B` for all `B >= 1`) | `src/graphlox/adco_v121/assembly.py` | New (Isolated) |
| §23–§24 | Optional HiGHS/SciPy paired Two-Zone MILP (`free` + `anc`), linear `y_{v,ell}`, max-coverage `p_{r,v,ell}`, strict closure, span containment, deduplicated `q_e`, `c_sup`, optimality ratios | `src/graphlox/adco_v121/milp_oracle.py` | New (Isolated) |
| §12 | Optional `enable_oop_resolution: bool = False` pass-through in `incremental_update_graph` | `src/graphlox/ingestion/incremental.py` | Additive Opt-In |
| §2, §12 | Explicit `algorithm_version: str = "adco_v1_1"` in `GraphLoxConfig`, `GraphLoxWorkspace`, CLI `--algorithm`, and top-level exports | `src/graphlox/api.py`, `src/graphlox/cli.py`, `src/graphlox/__init__.py` | Additive Opt-In |
| §27–§32 | Offline deterministic evaluation harness: all baselines, `adco_v1_1`, `adco_v1_2_1`, all 9 single-factor ablations (`A0–A6` + `A7`), 5 budgets, snapshot SHA-256, dev vs. held-out split guard | `src/graphlox/benchmarks/v121_harness.py` | New (Isolated) |

---

## 3. Component Reuse vs. Isolation Matrix

| Existing Component | Reuse Strategy | Guarantee |
|---|---|---|
| `models/*` (`CodeGraph`, `Symbol`, `Relationship`, `ContextTier`, `SymbolSpan`, `Tier1/2/3`, `ContextSelection`) | **Direct Read-Only Reuse** | Zero schema mutation; canonical IDs and deterministic ordering preserved. |
| `graph/builder.py` & `graph/oop_resolver.py` | **Reuse via `enable_oop_resolution=True`** | v1.1 keeps default `enable_oop_resolution=False`; v1.2.1 opts in explicitly. |
| `intelligence/lexical.py` (`score_lexical_relevance`) | **Direct Reuse** | Spec 28 §10 specifies identical lexical scoring. |
| `intelligence/expansion.py` (`TaskKind`, `expand_dependencies`, `edge_weight_for_task`, `soft_degree_damping`) | **Direct Reuse** | Spec 28 §8 & §11.3 specify identical task enum, edge weights, and soft degree damping. |
| `optimization/tokenizer.py` (`TiktokenTokenizer`, `BLOCK_SEPARATOR`, `render_edge_line`, `induced_edges_for_state`) | **Direct Read-Only Reuse** | Shared tokenizer interface & edge-line formatting; v1.2.1 uses its own isolated `ADCOv121BlockTokenizer` cache! |
| `assembly/models.py`, `assembly/provenance.py`, `assembly/session.py` (`SessionAssemblyState`, `AssembledContext`, `ContextBlock`, `DeltaEvent`, `acknowledge_delivery`, `restore_or_reset_session_state`) | **Direct Reuse of Models & Provenance/Delivery Primitives** | v1.2.1's `assembly.py` orchestrates the exact 13-step pre-optimization reconcile + post-optimization 8-step BPE fallback without mutating v1.1 `ContextAssembler`. |
| `optimization/{config,objective,bundles,engine,milp_oracle}.py` | **Strict Non-Modification (Zero Coupling)** | Frozen v1.1 remains 100% isolated and bit-for-bit invariant. |

---

## 4. Module Dependency Flow

```text
CodeGraph (enable_oop_resolution=True for v1.2.1)
    │
    ▼
adco_v121/models.py          (Immutable configs, enums, typed results)
    │
    ├──► adco_v121/intelligence.py  (9-type partition, stub_status, refined UDD-2,
    │                                role-damped PPR, M_1_2(v), closed C_ext)
    ├──► adco_v121/rendering.py     (render_compact_class_tier2, isolated tok_cache,
    │                                c_block^z2, deduplicated E~_C)
    ├──► adco_v121/objective.py     (Authoritative F_1_2, Delta F_1_2, completeness)
    ├──► adco_v121/anchors.py       (Unified Phi_anc across 5 TaskKinds, B_feat,
    │                                bounded regret lambda_anchor)
    │
    ├──► adco_v121/engine.py        (StrictGreedyFill + Option A3 degraded_recovery)
    ├──► adco_v121/milp_oracle.py   (Optional HiGHS/SciPy paired Two-Zone MILP)
    └──► adco_v121/assembly.py      (13-step Two-Zone session + 8-step BPE fallback)
              │
              ▼
         api.py / cli.py            (Explicit algorithm_version="adco_v1_2_1",
                                     default remains "adco_v1_1")
              │
              ▼
         benchmarks/v121_harness.py (Offline matrix, 9 ablations A0-A6+A7, split guard)
```

---

## 5. Comprehensive Test Mapping

| Test Suite | Coverage Target |
|---|---|
| `tests/unit/adco_v121/test_models_and_intelligence.py` | Models validation & JSON determinism, 9-type partition exhaustiveness, 3-state `stub_status` (concrete/stub/@overload/@abstractmethod/missing T3), refined UDD-2 Tier A/B/C & prose locals, role-damped PPR (`gamma=1.0` recovers v1.1 exactly, `gamma=(0.15,0.35)` suppresses hub pooling), `M_1_2(v)` exclusion of `MODULE` & nested-function parents, `C_ext` closure. |
| `tests/unit/adco_v121/test_rendering_and_anchors.py` | Non-mutating `render_compact_class_tier2` across all 6 Python class kinds (ordinary, dataclass, Enum >12 members, ABC `<=5` vs `>5`, nested class, `VARIABLE` alias), isolated cache keys vs v1.1, all 5 `TaskKind` anchor paths (`BUG_FIX`, `REFACTOR`, `TEST`, `EXPLAIN`, `FEATURE` subcases 4a/4b), `Phi_anc`, bounded regret `lambda_anchor`. |
| `tests/unit/adco_v121/test_engine_and_milp.py` | **All 20 Stage-13 mathematical sanity scenarios** (Spec 30 §4), exhaustive brute-force enumeration vs. HiGHS MILP on small synthetic graphs, greedy feasibility & optimality ratios on strict instances, exact `|ind_obj - milp_obj| < 1e-6`, Option A3 recovery Levels 1–3, non-anchor strictness, optional SciPy missing-import guard. |
| `tests/unit/adco_v121/test_two_zone_assembly.py` | Exact 13-step Two-Zone execution, stale eviction BEFORE `T_zone1` & `PREFIX_RESET` (no spurious reset!), tentative unpersisted `PREFIX_RESET` (`Generation != Model Delivery`), crash/retry preservation, zero double-subtraction of `c_header`, advisory mention notice cap `min(40, floor(0.05*B))`, 8-step BPE fallback across `B in {1, 5, 6, 10, 50, 150, 500, 1000, 4000}`. |
| `tests/unit/adco_v121/test_integration_and_regression.py` | Versioned API & CLI (`adco_v1_1` default vs `adco_v1_2_1` opt-in), OOP enabled vs disabled (`A0`), offline evaluation harness across all 9 ablations (`A0–A6` + `A7`), strict `DEVELOPMENT_AND_CALIBRATION` vs unseen held-out guard, and **bit-for-bit v1.1 regression test**. |
