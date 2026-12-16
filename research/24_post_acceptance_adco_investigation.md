# 24 — Post-Acceptance Research Investigation: Diagnosing ADCO v1.1 vs. BM25 Live Task Performance

> **Date:** 2026-12-15  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Frozen Specification Preserved:** ADCO v1.1 ([15_adco_v1_1_specification.md](15_adco_v1_1_specification.md), [16_adco_v1_1_final_consistency_audit.md](16_adco_v1_1_final_consistency_audit.md)) — **Untouched**  
> **Canonical Engine Preserved:** `src/graphlox/optimization/` — **Untouched**  
> **Original Results Preserved:** `experiments/results/live_agent_acceptance.{json,csv}`, `experiments/results/research_eval_18task.*` — **Untouched**  
> **New Separate Artifacts:** [post_acceptance_forensic_5tasks.json](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/results/post_acceptance_forensic_5tasks.json), [post_acceptance_12task_benchmark.json](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/results/post_acceptance_12task_benchmark.json), [post_acceptance_12task_benchmark.csv](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/results/post_acceptance_12task_benchmark.csv), [post_acceptance_analysis.json](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/analysis/post_acceptance_analysis.json)

---

## 1. Executive Summary

Following the Phase 23 acceptance evaluation—where flat `bm25_flat` passed **5/5** live local-LLM (`ollama/qwen3:1.7b`) coding tasks while frozen `adco_v1_1` (`FRESH_RENDER`) passed **2/5** and `adco_v1_1` (`TWO_ZONE_APPEND_ONLY`) passed **1/5**—we conducted a two-stage scientific investigation without modifying frozen ADCO v1.1:

1. **Stage 1 — Forensic Failure Analysis of All 5 Original Live Tasks** ([investigate_live_failures.py](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/investigate_live_failures.py)): Measured exact candidate rankings, token costs, mandatory dependency overheads, marginal-utility densities, seed anchor choices, and rendered context contents across all five tasks.
2. **Stage 2 — Larger Controlled 12-Task × 5-Arm (60-Run) Multi-Category Benchmark** ([run_post_acceptance_benchmark.py](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/run_post_acceptance_benchmark.py)): Evaluated **5 repositories** (`graphlox_repo`, `taskflow_repo`, `billing_demo`, `sample_repo`, and new multi-module `inventory_repo`) across **4 task categories** (`bug_fix`, `feature`, `refactor`, `dependency_tracing`) comparing `bm25_flat`, frozen `adco_v1_1`, and three strictly isolated experimental hypotheses (`H1`, `H2`, `H3` in [adco_variants.py](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/adco_variants.py)).

### Headline Findings (Honest Assessment)
- **Why ADCO v1.1 failed on Bug-Fix / Refactor tasks:** Five interacting mechanisms—not a single bug—caused frozen ADCO v1.1 to select Tier-2 signatures instead of Tier-3 full target bodies on **3/5** original tasks and **6/7** existing-target code tasks in the 12-task benchmark:
  1. **Enclosing `MODULE` / `CLASS` mandatory dependency bloat** (`+593` tokens for `expansion` module on `graphlox_T1`, `+246` tokens for `ADCOObjectiveEvaluator` class on `graphlox_T2`, `+373` tokens on `taskflow_T2`).
  2. **PPR hub inflation stealing the #1 seed anchor on 5/5 tasks (100%):** Enclosing `MODULE`/`CLASS` hubs attained `ppr = 1.000` and beat the true target function/method (which had the highest lexical relevance on 4/5 tasks!).
  3. **`IMPORT` leaf nodes hijacking 100% of Tier-3 slots** on `graphlox_T1` (2/2), `graphlox_T2` (4/4), and `taskflow_T2` (3/3) due to tiny ~15-token denominators and zero outgoing dependencies.
  4. **Signature-over-body density bias (`eta(2, BUG_FIX)=0.55`, `eta(2, REFACTOR)=0.65`):** Even *before* mandatory dependencies, Tier-2 standalone density beat Tier-3 standalone density on 3/5 original tasks (`1.54x–2.37x` higher).
  5. **Post-ADCO Two-Zone header eviction (`billing_T1`) & UDD-2 local-variable noise:** Adding the `# Zone 2: Turn 1 Context Delta` header after ADCO packed `497/500` tokens pushed the render over `B=500`, causing `budget.py` to downgrade all 3 Tier-3 targets (`[PRIMARY_TARGET_DOWNGRADED]`).
- **What the 60-Run Multi-Category Benchmark Demonstrated:**
  - **Edit-task fidelity calibration (`H1`: `eta(2)=0.30` + blocking `IMPORT` Tier-3 slots)** lifted executable code pass rate from frozen `adco_v1_1`'s **`4/9 (44.4%)`** to **`7/9 (77.8%)`** (recovering **`0/3 → 3/3`** on `bug_fix` and `1/3 → 2/3` on `refactor`, raising existing-target Tier-3 inclusion from `1/7` to `6/7`).
  - **Combined candidate (`H3`: `H1 + H2`)** matched `7/9 (77.8%)` code pass rate while achieving the **highest gold-symbol recall across all 5 arms (`0.769` vs BM25's `0.635`, Wilcoxon $p = 0.0625$)** and higher callable dependency completeness (`0.514`) than `bm25_flat` (`0.456`) or `H1` (`0.283`).
  - **Critical Regression Exposed (`feat_03_inventory_process_order`):** Frozen `adco_v1_1` **passed `3/3` on `feature` tasks** (including cross-file `feat_03` with `dep=1.00`), whereas `H1`/`H2`/`H3` all **failed `feat_03`** because their experimental Step-2 solo fallback dropped mandatory dependencies (`dep11` fell from `1.00` → `0.29–0.32`, Wilcoxon $p = 0.00049$).
  - **BM25 Still Leads Raw Live Pass Rate (`9/12` vs `7/12`):** At $n = 12$, `bm25_flat` achieved the highest overall pass rate (`9/12 = 75.0%`; `8/9 = 88.9%` code; `1/3` tracing) and `4.8x` faster retrieval (`171.9 ms` vs `824.5 ms` for ADCO v1.1). None of the binary pass-rate differences reached $\alpha = 0.05$ under exact McNemar's test ($p = 0.375$ for `H3 vs ADCO v1.1`; $p = 0.50$ for `H3 vs BM25`; $p = 0.0625$ for `BM25 vs ADCO v1.1`). **We explicitly do not claim superiority of any ADCO variant over BM25.**

---

## 2. Forensic Failure Analysis of All Five Original Live Tasks

Exact deterministic measurements from [post_acceptance_forensic_5tasks.json](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/results/post_acceptance_forensic_5tasks.json):

### 2.1 Token Cost, Mandatory Dependency Overhead, and Density Breakdown

| Task (`B`) | Live Pass (BM25 / ADCO-F / ADCO-TZ) | Target Tier (BM25 / ADCO) | Target Rank (Rel / PPR) | Costs: T2 / T3 Solo / T3 Bundle (+Mand Dep Overhead) | Densities: T2 / T3 Solo / T3 Bundle / T2→T3 Bundle | What ADCO Actually Selected at Tier 3 |
|---|---|---|---|---|---|---|
| `graphlox_T1` (`1000`) | T / T / T | T3 / **T2** | 2/86 (`0.781` / `0.443`) | `40` / `112` / **`742`** (**`+630`**, 1 dep: `expansion` module `593` tok) | **`0.01545`** / `0.01003` / `0.00215` / `0.00139` | **2 `import math` statements** (0 functions!) |
| `graphlox_T2` (`1000`) | T / **F** / **F** | T3 / **T2** | 2/100 (`0.749` / `0.308`) | `58` / `187` / **`470`** (**`+283`**, 1 dep: `ADCOObjectiveEvaluator` class `246` tok) | **`0.00852`** / `0.00481` / `0.00286` / `0.00206` | **4 `import` statements** (0 methods!) |
| `billing_T1` (`500`) | T / T / **F** | T3 / **T3** *(F)*, **T2** *(TZ)* | 3/27 (`0.842` / `0.330`) | `38` / `44` / `189` (`+145`, 2 deps: `PercentageDiscount` `52`, `round_cents` `28`) | `0.01852` / **`0.02909`** / `0.01167` / `0.00994` | `PercentageDiscount.apply`, `DiscountPolicy.apply`, `billing` *(TZ downgraded all 3!)* |
| `taskflow_T1` (`500`) | T / **F** / **F** | T3 / **T3** | 3/27 (`0.827` / `0.208`) | `46` / `62` / `179` (`+117`, 1 dep: `ExponentialBackoffPolicy` `83` tok) | `0.01550` / **`0.02091`** / `0.01008` / `0.00820` | `taskflow`, `compute_delay`, `ExponentialBackoffPolicy.__init__` |
| `taskflow_T2` (`600`) | T / **F** / **F** | T3 / **T2** | 3/47 (`0.831` / `0.604`) | `50` / `216` / **`589`** (**`+373`**, 3 deps: `WorkflowRunner` `131`, `RunRecord` `59`, `RetryExhaustedError` `32`) | **`0.01389`** / `0.00585` / `0.00352` / `0.00256` | **3 `import` statements** (0 methods!) |

### 2.2 Individual Task Diagnosis

1. **`graphlox_T1_expansion_damping` (`B = 1000`):** ADCO never delivered `soft_degree_damping`'s Tier-3 body (`T2` only); it passed live only because the prompt itself stated the exact one-line formula (`1.0 / math.log2(2.0 + degree)`). Why was `soft_degree_damping` stuck at Tier 2? Its `CONTAINS` parent `src.graphlox.intelligence.expansion` (`module`) cost `593` tokens at Tier 2, inflating the bundle from `112` to `742` tokens (`7.2x` density collapse vs Tier 2). Meanwhile, two `import math` statements stole both Tier-3 slots, and `expansion` (`module`, `ppr = 1.00`) stole the #1 seed slot (`u = 0.861` vs `0.612`).
2. **`graphlox_T2_objective_utility` (`B = 1000`):** Exact same failure triple: (a) `ADCOObjectiveEvaluator` (`class`, `ppr = 1.00`) beat `node_utility` (`rel = 0.749`) for the #1 seed anchor; (b) `node_utility`'s Tier-3 bundle cost `470` tokens (`+283` from enclosing class `246` tok), collapsing T2→T3 density to `0.00206`; (c) four `import` statements stole all 4 Tier-3 slots. Without seeing `node_utility`'s body, `qwen3:1.7b` hallucinated wrong attribute names and failed `pytest`.
3. **`billing_T1_discount_formula` (`B = 500`):** `PercentageDiscount.apply` was tiny (`44` tokens at T3), so ADCO `FRESH_RENDER` selected it at Tier 3 and **PASSED**. However, `TWO_ZONE_APPEND_ONLY` **FAILED** because `ADCOOptimizer` packed `497/500` tokens, and `ContextAssembler` then appended the `# Zone 2: Turn 1 Context Delta` header (`+10` tokens → `507 > 500`), triggering `budget.py` to emit three `[PRIMARY_TARGET_DOWNGRADED]` notices and strip all three Tier-3 bodies down to Tier 2!
4. **`taskflow_T1_backoff_ceiling` (`B = 500`):** ADCO **did** select `ExponentialBackoffPolicy.compute_delay` at Tier 3 (`has_bug=True`), yet `qwen3:1.7b` still failed `pytest` (whereas `bm25_flat` passed). Inspection of the rendered markdown showed ADCO prepended `[UNRESOLVED_EXPLICIT_REQUIREMENT: raw]`, `[UNRESOLVED_EXPLICIT_REQUIREMENT: self.max_delay]`, `taskflow/__init__.py` at T3, and two `[T2]` `RetryPolicy` signatures *before* `ExponentialBackoffPolicy.compute_delay`, confusing the small `1.7B` model.
5. **`taskflow_T2_retry_attempts` (`B = 600`, `working_B = 576`):** `WorkflowRunner.run_task_with_retry` cost `216` tokens standalone, but its 3 mandatory deps (`WorkflowRunner`, `RunRecord`, `RetryExhaustedError`) + induced edges pushed `T3_bundle` to **`589` tokens > `working_B = 576`**. Even with degradation, `T2→T3` density (`0.00256`) lost to Tier-2 signatures and 3 `import` lines, which took all 3 Tier-3 slots.

### 2.3 Root-Cause Attribution Across the Five Requested Axes

| Causal Axis | Severity | Quantified Evidence |
|---|---|---|
| **1. Objective Formulation** | **Primary** | (a) `CONTAINS` mandatory closure includes whole-file `MODULE` signatures (`+593` tok on `graphlox_T1`) and large `CLASS` signatures (`+246` tok on `graphlox_T2`), adding `117–630` tokens of overhead (`2.6x–6.6x` target size). (b) `IMPORT` leaf nodes (~15 tok, 0 outgoing deps) exploit $\Delta F / \Delta\text{Cost}$ to win 100% of Tier-3 slots on 3/5 tasks. |
| **2. Calibration** | **Primary** | Frozen `eta(2, BUG_FIX) = 0.55` (`FEATURE = 0.60`, `REFACTOR = 0.65`, `EXPLAIN = 0.70`) awards 55%–70% of full utility to a ~45-token signature; even *without* dependencies, standalone Tier-2 density beats Tier-3 density by `1.54x–2.37x` on 3/5 tasks. |
| **3. Candidate Generation & PPR** | **High** | On **5/5 tasks (100%)**, `CONTAINS` edges concentrate PPR mass (`ppr = 1.000` on 4/5) onto parent `MODULE`/`CLASS` hubs, causing containers to outrank the true edit target (`u_T3`) and hijack the best-of-two seed anchor. UDD-2 also classifies backticked local variables (`raw`, `self.percent`) as unresolved explicit requirements. |
| **4. Budget Constraints & Two-Zone Overhead** | **Moderate–High** | At `B = 500–600`, `T3_bundle` (`589` tok) can exceed `working_B = 576`. Additionally, Two-Zone assembly adds headers post-ADCO without reserving header tokens inside `ADCOOptimizer`, causing cascading `[PRIMARY_TARGET_DOWNGRADED]` evictions (`billing_T1`). |
| **5. Experimental Setup** | **Moderate** | All 5 original tasks were single-function fixes where prompts stated the exact fix formula, making cross-file contracts unnecessary to pass `pytest`, while `qwen3:1.7b` is unusually sensitive to non-target Tier-2 signatures appearing ahead of the target body (`taskflow_T1`). |

---

## 3. Experimental Hypotheses & Isolated Variants

Keeping frozen ADCO v1.1 untouched, we tested three independent hypotheses in [adco_variants.py](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/adco_variants.py) over the exact same `CodeGraph`, `CandidateIntelligenceResult`, and `TiktokenTokenizer` (all enforcing `Tok(Render) <= B`):

- **`H1` (`adco_h1_edit_fidelity`) — Calibration + Non-Import Tier-3 Scope:** Lowers edit-task Tier-2 fidelity to `eta(1)=0.15, eta(2)=0.30, eta(3)=1.00` for `BUG_FIX`/`FEATURE`/`REFACTOR` (keeping `EXPLAIN` at `0.30/0.70/1.00`), blocks `SymbolType.IMPORT` from Tier-3 upgrades, and retains frozen ADCO v1.1's `CONTAINS`/`CALLS`/`INHERITS` mandatory closure.
- **`H2` (`adco_h2_callable_anchor`) — Callable Anchor + Non-Module Mandatory Closure:** Keeps frozen ADCO v1.1 fidelities (`0.20/0.55/1.00`), excludes whole-file `MODULE` nodes from mandatory closure (keeping `CLASS`, `CALLS`, `INHERITS`), blocks `IMPORT` from Tier 3, and selects the best-of-two anchor among top **callable (`FUNCTION`/`METHOD`)** seeds ranked by lexical relevance.
- **`H3` (`adco_h3_v1_2_candidate`) — Combined `H1 + H2`:** Combines calibrated edit-task fidelity (`H1`) with callable-focused anchoring and non-module mandatory closure (`H2`).

---

## 4. Controlled 12-Task × 5-Arm (60-Run) Multi-Category Benchmark

### 4.1 Experimental Setup
- **5 Repositories:** `graphlox_repo` (`92` files), `taskflow_repo` (`7` files), `billing_demo` (`5` files), `sample_repo` (`6` files), and new multi-module `inventory_repo` (`8` files with cross-file `InsufficientStockError`, `StockPolicy`, `PricingEngine`, `WarehouseService`, `AuditLog`, `OrderProcessor`).
- **12 Tasks across 4 Categories (3 per category):**
  - `bug_fix`: `bug_01_graphlox_objective` (`B=1000`), `bug_02_taskflow_retry` (`B=600`), `bug_03_inventory_reserve` (`B=700`)
  - `feature`: `feat_01_billing_tax_total` (`B=600`), `feat_02_taskflow_failed_ids` (`B=600`), `feat_03_inventory_process_order` (`B=800`)
  - `refactor`: `ref_01_billing_discount_guard` (`B=550`), `ref_02_taskflow_backoff_guard` (`B=550`), `ref_03_sample_auth_verify` (`B=550`)
  - `dependency_tracing` (`EXPLAIN`): `trace_01_graphlox_bundles` (`B=1000`), `trace_02_taskflow_runner` (`B=700`), `trace_03_inventory_order` (`B=800`)
- **Identical Controls:** `ollama/qwen3:1.7b`, `temperature=0`, `seed=42`, `num_ctx=4096`, `think=False`, KV cache flushed before every run, all 9 code tasks verified failing `pytest` prior to agent execution.
- **Charts:** [post_acceptance_task_categories.svg](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/analysis/charts/post_acceptance_task_categories.svg), [post_acceptance_target_body_vs_deps.svg](file:///Users/muhammedmidlaj/Desktop/graphlox/experiments/analysis/charts/post_acceptance_target_body_vs_deps.svg).

### 4.2 Overall Arm Comparison (60 Controlled Live Runs)

| Arm | All 12 Pass | 9 Code Pass | Trace Pass (Mean Recall) | Existing Target T3 (n=7) | Budget Compliance | Mean Ctx Tokens (Reduction) | Mean Gold Recall / F1 | Dep Comp (v1.1 / Callable) | Mean Retrieval ms | Mean LLM ms | Mean In / Out Tokens | Measured API Cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`bm25_flat`** | **9/12 (75.0%)** | **8/9 (88.9%)** | **1/3** (`0.333`) | **7/7 (100%)** | `100%` | `697.8` (`-53.3%`) | `0.635` / **`0.468`** | `0.294` / `0.456` | **`171.9`** | `5,302` | `905.5` / `92.6` | `\$0.00` (local) |
| **`adco_v1_1` (Frozen)** | `4/12` (`33.3%`) | `4/9` (`44.4%`) | `0/3` (**`0.383`**) | `1/7` (`14.3%`) | `100%` | `691.8` (`-53.7%`) | `0.610` / `0.258` | **`1.000` / `0.831`** | `824.5` | **`3,848`** | `906.5` / `57.4` | `\$0.00` (local) |
| **`adco_h1_edit_fidelity`** | `7/12` (`58.3%`) | `7/9` (`77.8%`) | `0/3` (`0.333`) | `6/7` (`85.7%`) | `100%` | `669.5` (`-55.0%`) | `0.693` / `0.353` | `0.288` / `0.283` | `686.8` | `4,920` | `883.2` / `83.1` | `\$0.00` (local) |
| **`adco_h2_callable_anchor`** | `5/12` (`41.7%`) | `5/9` (`55.6%`) | `0/3` (`0.333`) | `4/7` (`57.1%`) | `100%` | `668.1` (`-55.2%`) | `0.742` / `0.344` | `0.316` / `0.492` | `843.2` | `4,490` | `877.0` / `73.9` | `\$0.00` (local) |
| **`adco_h3_v1_2_candidate`** | `7/12` (`58.3%`) | `7/9` (`77.8%`) | `0/3` (`0.333`) | `6/7` (`85.7%`) | `100%` | `667.0` (`-55.4%`) | **`0.769`** / `0.403` | `0.306` / `0.514` | `626.7` | `4,791` | `879.1` / `88.8` | `\$0.00` (local) |

### 4.3 Per-Category Pass Rates (3 Tasks per Category)

| Category | `bm25_flat` | `adco_v1_1` (Frozen) | `adco_h1_edit_fidelity` | `adco_h2_callable_anchor` | `adco_h3_v1_2_candidate` |
|---|---:|---:|---:|---:|---:|
| **Bug Fix (`n=3`)** | **3/3 (100%)** | 0/3 (0%) | **3/3 (100%)** | 1/3 (33%) | **3/3 (100%)** |
| **Feature (`n=3`)** | **3/3 (100%)** | **3/3 (100%)** | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) |
| **Refactor (`n=3`)** | **2/3 (67%)** | 1/3 (33%) | **2/3 (67%)** | **2/3 (67%)** | **2/3 (67%)** |
| **Dependency Tracing (`n=3`)** | **1/3 (33%)** | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) |

### 4.4 Paired Statistical Tests (`post_acceptance_analysis.json`)

| Comparison (`A vs B`) | All-12 Pass (McNemar Exact $p$, A-only / B-only) | Code-9 Pass (McNemar Exact $p$, A-only / B-only) | Dep Comp v1.1 (Wilcoxon $p$) | Gold Recall (Wilcoxon $p$) | Statistical Verdict ($\alpha = 0.05$) |
|---|---|---|---|---|---|
| `H3 vs ADCO v1.1` | $p = 0.375$ (`+4 / -1`) | $p = 0.375$ (`+4 / -1`) | **$p = 0.00049$** (ADCO v1.1 higher) | $p = 0.0625$ (H3 higher) | Directional code gain (`+33.3 pp`), **underpowered** at $n=12$; H3 significantly lowered `dep_v1_1`. |
| `H1 vs ADCO v1.1` | $p = 0.375$ (`+4 / -1`) | $p = 0.375$ (`+4 / -1`) | **$p = 0.00049$** (ADCO v1.1 higher) | $p = 0.3125$ | Same code gain as H3 (`+33.3 pp`), lower gold recall (`0.693` vs `0.769`). |
| `H2 vs ADCO v1.1` | $p = 1.000$ (`+2 / -1`) | $p = 1.000$ (`+2 / -1`) | **$p = 0.00049$** (ADCO v1.1 higher) | $p = 0.1250$ | Anchoring alone without fidelity recalibration failed to recover `bug_02` and `bug_03`. |
| `H3 vs BM25` | $p = 0.500$ (`+0 / -2`) | $p = 1.000$ (`+0 / -1`) | $p = 0.6816$ | $p = 0.0625$ (H3 higher) | **No statistically significant difference** on pass rate; BM25 leads `9/12 vs 7/12`. |
| `BM25 vs ADCO v1.1` | $p = 0.0625$ (`+5 / -0`) | $p = 0.125$ (`+4 / -0`) | **$p = 0.00049$** (ADCO v1.1 higher) | $p = 0.7500$ | Borderline BM25 pass-rate advantage; strong ADCO v1.1 dependency-completeness advantage. |

---

## 5. Deep Synthesis: What Worked, What Regressed, and Why

1. **Calibration (`H1`) Solved the Bug-Fix & Refactor Collapse (`0/3 → 3/3` Bug Fix, `1/3 → 2/3` Refactor):**
   Lowering `eta(2)` from `0.55/0.65` to `0.30` and blocking `IMPORT` nodes from Tier 3 immediately restored Tier-3 target-body selection (`1/7 → 6/7`) and raised executable code pass rate from `44.4%` to `77.8%`. Crucially, `H2` (keeping `eta(2)=0.55`) only reached `55.6%`, proving **fidelity calibration is the primary lever**, while `H2`'s callable anchor + non-module closure added **context quality (`gold_recall`: `0.693 → 0.769`, `dep_callable`: `0.283 → 0.514`)** when combined in `H3`.
2. **Solo-Fallback Relaxation Hurt Cross-File Feature Implementation (`feat_03`):**
   On `feat_03_inventory_process_order`, frozen `adco_v1_1` **PASSED** (`dep_callable = 1.00`) while `H1`, `H2`, and `H3` all **FAILED** (`dep_callable = 0.125–0.50`). Why? `adco_variants.py` allowed a seed symbol to fall back to standalone Tier 3 (`solo = {symbol_id: T3}`) by dropping its mandatory dependencies when tight on budget. On `feat_03`, the existing target `OrderProcessor.process_order` was only a 2-line `raise NotImplementedError` stub—spending budget on its Tier-3 stub while dropping `AuditEvent` / `OrderReceipt` / `WarehouseService` broke cross-file contract compliance! This proves **we must NOT abandon mandatory dependency preservation** to fix Tier-3 selection; instead, mandatory closure must be *scoped accurately* (excluding whole-file `MODULE` bloat, keeping cross-file `CALLS` / `INHERITS` / type contracts intact).
3. **Why Dependency Tracing (`EXPLAIN`) Failed Across ADCO Variants (`0/3`):**
   In `EXPLAIN` mode, frozen ADCO v1.1 AND H1–H3 all kept `eta(2, EXPLAIN) = 0.70`, which left the primary queried function (`build_and_degrade_bundle`, `run_task_with_retry`, `fulfill_single`) at Tier 0 or Tier 2 (signature only!). Because a Python function's **internal call graph** (`mandatory_dependencies_for`, `record_event`, `RetryExhaustedError`) is only visible in its **Tier-3 body** (or explicit rendered call-edge lines!), omitting the Tier-3 body blinded the LLM on `trace_01`, whereas `bm25_flat` included `build_and_degrade_bundle` at Tier 3 and scored `1.0` trace recall.
4. **Why `ref_03_sample_auth_verify` Failed Across ALL 5 Arms (Including BM25):**
   Even with `tgt=T3` and `gold_r=1.00`, `qwen3:1.7b` failed `ref_03` across every single arm (`0/5`) due to `pkg/service.py` having `@overload` decorators + Python 3.12 `type TokenStr = str` + `bytes` decoding edge cases—demonstrating a genuine **model-capability ceiling** of a 1.7B model independent of retrieval quality.

---

## 6. Proposed Improvements for Future ADCO v1.2 (Not Applied to Frozen v1.1)

Based strictly on the forensic and 60-run empirical evidence, a principled **ADCO v1.2** specification should investigate six targeted refinements:

1. **Task-Calibrated Tier-2 Fidelity (`eta(2)`):** Lower `eta(2)` for `BUG_FIX`, `REFACTOR`, and `EXPLAIN` (specifically for the primary queried symbol) from `0.55–0.70` to `0.25–0.35` calibrated on a held-out repository split.
2. **Exclude `MODULE` Containers from Mandatory Closure & `IMPORT` Leaves from Tier-3 Slots:** Keep `CALLS`, `INHERITS`, and compact `CLASS` headers (not full 250–600 token module/class dumps) mandatory for Tier-3 callables, while preserving strict mandatory dependency closure (remove the aggressive solo-fallback that regressed `feat_03`!).
3. **Decouple Container PPR Hubs from Edit-Target Anchoring:** Compute seed anchor priority for edit tasks over `FUNCTION`/`METHOD` nodes (or apply inverse-containment damping to `CONTAINS` edges in PPR) so `MODULE`/`CLASS` hubs cannot monopolize `ppr = 1.0`.
4. **Reserve Two-Zone Header Budget Inside the Optimizer:** Pass assembly-mode header overhead (`# Zone 2: Turn t Context Delta`, banner, notices) into `ADCOOptimizer`'s working budget so `ContextAssembler` never triggers cascading `[PRIMARY_TARGET_DOWNGRADED]` evictions post-optimization.
5. **Filter Local Variables / Attributes from UDD-2 Unresolved Explicit Requirements:** Avoid emitting in-band `[UNRESOLVED_EXPLICIT_REQUIREMENT]` notices for obvious local identifiers (`raw`, `self.max_delay`, `self.percent`) that are not top-level/class/file symbols.
6. **Optimize Greedy Selection Latency:** Profiled retrieval latency (`627–843 ms` vs BM25's `172 ms`) can be cut substantially by pre-caching incremental edge costs or invoking HiGHS MILP directly when $|C| \le 100$.

---

## 7. Limitations & Threats to Validity

1. **Small Live Model (`ollama/qwen3:1.7b`):** Local `1.7B` inference cannot represent frontier coding models (`Claude`, `GPT-4o`, `Gemini Pro`), as evidenced by `0/5` pass rate on `ref_03` and `1/15` overall pass rate on structured JSON dependency tracing.
2. **Sample Size ($n = 12$ tasks, $n = 3$ per category):** Underpowered for binary McNemar significance testing (observed `+4/-1` shift yields $p = 0.375$); larger benchmarks ($n \ge 50$ tasks, e.g., SWE-bench Lite / Verified) are required to establish statistically significant end-to-end task-success gains.
3. **Tight Artificial Budgets (`B = 550–1000`):** Tight budgets strongly test trade-offs between target bodies and dependencies, whereas larger realistic agent budgets (`B = 4000–16000`) may allow ADCO to include *both* Tier-3 target bodies *and* full mandatory dependency closures simultaneously—a critical untested regime.
4. **Commercial Cloud Cost & Prompt-Cache Billing Untested:** All 60 runs used local Ollama (`\$0.00` API cost); commercial provider billing remains externally blocked.
5. **Single-Turn Patch Grading in the 12-Task Suite:** Single-turn grading isolates first-turn context quality cleanly, but does not measure multi-turn iterative debugging recovery where Two-Zone KV caching (`35%–39%` Turn-3 cache hit) compounds across turns.

---

## 8. Recommendation for the Next Research Phase

**Do NOT rush to declare ADCO v1.2 superior or overwrite frozen ADCO v1.1.** Execute the next phase in three gated steps:

1. **Formalize ADCO v1.2 Specification (Design Phase):** Incorporate the six targeted refinements in Section 6—specifically fixing `H3`'s solo-fallback regression on `feat_03` by keeping mandatory `CALLS`/`INHERITS` closure strict while removing `MODULE` signature bloat and reserving Two-Zone header tokens.
2. **Run a Budget-Sweep Study (`B ∈ {1000, 2000, 4000, 8000}`):** Test whether ADCO v1.1 and ADCO v1.2 outperform `bm25_flat` at realistic multi-file coding budgets (`2000–8000` tokens) on cross-file feature/refactor benchmarks where single-function BM25 dumps miss required external contracts.
3. **Run Frontier-Model / SWE-bench Lite Evaluation (When API Credentials Are Provisioned):** Evaluate `bm25_flat`, frozen `adco_v1_1`, and `adco_v1_2` on at least 50 real multi-file issues (SWE-bench Lite subset) with a frontier coding model and provider-billed prompt-cache telemetry before making any publication claim of end-to-end coding superiority.
