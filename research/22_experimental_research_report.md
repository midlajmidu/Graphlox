# 22 — GraphLox Experimental Research Report (ADCO v1.1 Offline Empirical Evaluation)

> **Date:** 2026-12-14  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Evaluated Algorithm:** Frozen **ADCO v1.1** (`research/15_adco_v1_1_specification.md`, `research/16_adco_v1_1_final_consistency_audit.md`)  
> **Hypothesis Verdict:** **Partially Supported (Offline Structural & Optimization Sub-Hypotheses Verified; End-to-End Live-LLM Task-Success & Billed-USD Hypothesis Remains Untested Pending External API Access)**  
> **Reproducibility Script:** `uv run python experiments/run_full_research_evaluation.py && uv run python experiments/analysis/analyze_results.py`

---

## 1. Executive Summary & Scientific Verdict

This report presents controlled, reproducible empirical experiments evaluating **ADCO v1.1** against **9 baseline, ablation, and exact-oracle arms** across **4 distinct Python repositories** (strictly repository-disjoint calibration and held-out test splits), **18 coding tasks**, and **3 strict token budgets (`B ∈ {400, 1000, 2000}`)** — totaling **540 controlled single-turn experimental runs** plus a **24-turn multi-turn UDD-1 prefix-preservation study**.

### Summary of Evidence Status

| Research Claim / Sub-Hypothesis | Evidence Status | Measured Finding |
| :--- | :--- | :--- |
| **H1 (Dependency Completeness):** 1-hop `Tier 3 -> Tier 2` bundling improves mandatory contract preservation over flat retrieval/submodular selectors | **Supported offline** ($p < 10^{-6}$) | ADCO (`87.7%–91.4%`, 15–17 missing deps) vs. `pacms_flat_submodular` / no-bundling (`25.5%`, 643 missing; $p < 10^{-8}$) and `bm25_flat` (`31.6%`, 459 missing; $p < 10^{-8}$) |
| **H2 (Strict Token-Budget Compliance):** Authoritative `Tok(Render) <= B` eliminates post-hoc `char_budget` overruns | **Supported offline** ($p = 1.62 \times 10^{-6}$) | ADCO achieves `100.0%` compliance (`54/54`) vs. `graphify_bfs_style` `57.4%` (`31/54`, 23 budget violations) |
| **H3 (Fixed-Seed PPR Utility):** Fixed-seed PPR improves retrieval F1 over lexical-only ADCO | **Supported offline** ($p = 0.00017$) | `adco_v1_1_fresh` F1 `0.2517` vs. `adco_ablation_no_ppr` `0.2223` (`+0.0294`, 33W/15T/6L; held-out test $p = 0.00223$) |
| **H4 (Greedy Optimality vs. Exact Oracle):** Bundle-aware greedy + best-of-two closely approximates the offline MILP oracle | **Supported offline** | Mean `F(ADCO)/F(MILP) = 0.9604`, median `0.9928` across `N = 54` paired runs |
| **H5 (UDD-1 Structural Prefix Stability):** Two-zone append-only assembly increases shared byte-0 prefix tokens across consecutive turns | **Supported offline (structural only)** | `24.88%` (`169.9` tokens) shared prefix vs. `3.87%` (`27.2` tokens) for `FRESH_RENDER` (`6.25x` increase, 0 prefix resets, `100%` budget compliance) |
| **H6 (End-to-End Task Success & Billed USD Cost):** ADCO + UDD-1 improves SWE-bench resolve rate and lowers provider-billed USD | **Untested (External Blocker)** | No paid LLM provider credentials or live SWE-bench Docker execution harness available offline; **not claimed proven** |

---

## 2. Experimental Methodology & Reproducible Setup

### 2.1 Environment & Pinned Artifacts
- **Platform:** `macOS-15.5-arm64`, Python `3.12.11`, Git HEAD `5bd9499` (`experiments/results/research_eval_metadata.json`).
- **Pinned Packages:** `tiktoken==0.14.0` (`cl100k_base`), `networkx==3.7`, `tree-sitter==0.27.0`, `tree-sitter-python==0.25.0`, `scipy==1.18.1` (HiGHS MILP + Wilcoxon tests), `numpy==2.5.5`.
- **Random Seed:** `42` (deterministic greedy tie-breaking, deterministic PPR, deterministic bootstrap CI resampling `n_boot=2000`).

### 2.2 Strictly Repository-Disjoint Corpus (`4` Repositories, `18` Tasks)
Manifest persisted with SHA-256 repository snapshots in `experiments/datasets/manifest_18task_4repo.json` (`repo_disjoint_verified = True`):

| Split | Repository | Files | Tasks | Task Kinds |
| :--- | :--- | :---: | :---: | :--- |
| **Calibration** | `sample_repo` (`tests/fixtures/python_repositories/sample_repo`) | 5 | 3 | `bug_fix`, `refactor`, `test` |
| **Calibration** | `billing_demo` (`examples/billing_demo`) | 5 | 3 | `bug_fix`, `feature`, `test` |
| **Held-Out Test** | `taskflow_repo` (`experiments/datasets/repos/taskflow_repo`) | 7 | 5 | `bug_fix`, `feature`, `refactor`, `explain` |
| **Held-Out Test** | `graphlox_src` (`src/` — real-world codebase) | 61 | 7 | `bug_fix`, `feature`, `explain` |
| **Total** | **4 disjoint Python repositories** | **78** | **18** | **54 `(task, budget)` points × 10 arms = 540 runs** |

### 2.3 Controlled Comparison & Ablation Arms (`10` Arms)
All arms operate over the exact same extracted `CodeGraph` snapshot, task prompt, and `tiktoken:0.14.0:cl100k_base` tokenizer:
1. `naive_file_scan` — sequential full-code scan until budget.
2. `bm25_flat` — BM25 lexical ranking packing Tier-3 blocks greedily under budget.
3. `aider_repomap_style` — fixed-seed PPR + binary-search signature-only (Tier 2) packing.
4. `pacms_flat_submodular` — budgeted monotone submodular coverage + utility without mandatory 1-hop bundling.
5. `graphify_bfs_style` — clean-room fixed-depth (`depth=2`) BFS + post-hoc `char_budget = 4 * B` simulation (zero Graphify source code copied or imported).
6. `adco_v1_1_fresh` — frozen ADCO v1.1 + `FRESH_RENDER`.
7. `adco_v1_1_two_zone` — frozen ADCO v1.1 + `TWO_ZONE_APPEND_ONLY`.
8. `adco_ablation_no_ppr` — ADCO v1.1 with `w_dep = 0.0, w_rel = 1.0`.
9. `adco_ablation_no_bundling` — ADCO v1.1 without mandatory 1-hop `Tier 3 -> Tier 2` closure.
10. `milp_oracle` — exact offline HiGHS linearized MILP oracle over $|C| \le 100$.

---

## 3. Experiment 1 — Main Benchmark & Ablation Results (`N = 540` Runs)

Raw data: `experiments/results/research_eval_18task.json` and `experiments/results/research_eval_18task.csv`.

### 3.1 Overall Results Across All 18 Tasks × 3 Budgets (`N = 54` Runs per Arm)

| Arm | Mean Tokens | Budget Compliance | Mean P | Mean R | Mean F1 | Mean Tier-3 Nodes | Dep. Completeness (Tier-3 Runs) | Missing Mand. Deps | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_file_scan` | 1120.1 | 100.0% | 0.028 | 0.176 | 0.048 | 13.43 | 16.52% | 700 | 2.32 |
| `bm25_flat` | 1118.4 | 100.0% | 0.276 | 0.728 | **0.351** | 9.67 | 31.56% | 459 | 7.83 |
| `aider_repomap_style` | 1049.3 | 100.0% | 0.217 | 0.741 | 0.314 | 0.00* | N/A* | 0* | 3.79 |
| `pacms_flat_submodular` | 1117.6 | 100.0% | 0.129 | 0.803 | 0.216 | 14.81 | 25.54% | 643 | 94.58 |
| `graphify_bfs_style` | 770.2 | **57.41%** | 0.299 | **0.880** | **0.413** | 0.00* | N/A* | 0* | 2.14 |
| **`adco_v1_1_fresh`** | 985.1 | **100.0%** | 0.157 | 0.806 | 0.252 | 4.78 | **86.99%** | **17** | 842.16 |
| **`adco_v1_1_two_zone`** | 989.3 | **100.0%** | 0.163 | 0.806 | 0.258 | 4.72 | **90.35%** | **15** | 827.28 |
| `adco_ablation_no_ppr` | 1030.7 | 100.0% | 0.133 | 0.830 | 0.222 | 4.96 | 87.79% | 19 | 1028.69 |
| `adco_ablation_no_bundling` | 1117.6 | 100.0% | 0.129 | 0.803 | 0.216 | 14.81 | 25.54% | 643 | 91.59 |
| **`milp_oracle`** | 1098.2 | **100.0%** | 0.156 | 0.846 | 0.255 | 5.74 | **100.00%** | **0** | 189.78 |

*\*`aider_repomap_style` (Tier 2 only) and `graphify_bfs_style` (Tier 1 only) select zero Tier-3 full-code nodes, so they incur zero Tier-3 mandatory dependencies by definition while providing no editable implementation code.*

### 3.2 Strictly Held-Out Test Split (`taskflow_repo` + `graphlox_src`, `N = 36` Runs per Arm)

| Arm | Mean Tokens | Budget Compliance | Mean P | Mean R | Mean F1 | Dep. Completeness (Tier-3 Runs) | Missing Mand. Deps | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_file_scan` | 1123.9 | 100.0% | 0.002 | 0.009 | 0.004 | 4.87% | 546 | 2.86 |
| `bm25_flat` | 1122.3 | 100.0% | 0.290 | 0.653 | 0.342 | 20.01% | 350 | 11.13 |
| `aider_repomap_style` | 1055.9 | 100.0% | 0.210 | 0.713 | 0.306 | N/A* | 0* | 4.83 |
| `pacms_flat_submodular` | 1119.1 | 100.0% | 0.117 | 0.782 | 0.197 | 17.24% | 485 | 130.91 |
| `graphify_bfs_style` | 896.0 | **50.0%** | 0.295 | 0.931 | 0.423 | N/A* | 0* | 2.73 |
| **`adco_v1_1_fresh`** | 1048.0 | **100.0%** | 0.138 | 0.806 | 0.226 | **80.49%** | **17** | 1240.70 |
| **`adco_v1_1_two_zone`** | 1050.0 | **100.0%** | 0.146 | 0.806 | 0.235 | **85.05%** | **15** | 1218.86 |
| `adco_ablation_no_ppr` | 1074.7 | 100.0% | 0.119 | 0.833 | 0.200 | 80.63% | 19 | 1518.73 |
| **`milp_oracle`** | 1103.5 | **100.0%** | 0.151 | 0.843 | 0.246 | **100.00%** | **0** | 191.26 |

---

## 4. Statistical Analysis (`scipy.stats.wilcoxon` + 95% Bootstrap CIs)

Full table saved in `experiments/analysis/statistical_analysis.json`. All tests are two-sided paired Wilcoxon signed-rank tests (`alpha = 0.05`, `n_boot = 2000`, `seed = 42`):

| Comparison (`adco_v1_1_fresh` vs. Arm) | Scope | Metric | Mean Diff | 95% Bootstrap CI | W / T / L | Wilcoxon $p$-value | Significant? |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| vs. `pacms_flat_submodular` / `no_bundling` | All (`N=54`) | Dep. Completeness | **+0.6218** | `[+0.533, +0.700]` | 49 / 5 / 0 | `< 1e-8` | **Yes (ADCO wins)** |
| vs. `pacms_flat_submodular` | Held-Out (`N=36`) | Dep. Completeness | **+0.6433** | `[+0.541, +0.746]` | 32 / 4 / 0 | `7.7e-7` | **Yes (ADCO wins)** |
| vs. `pacms_flat_submodular` | Held-Out (`N=36`) | Retrieval F1 | **+0.0295** | `[+0.006, +0.057]` | 18 / 8 / 10 | `0.0221` | **Yes (ADCO wins)** |
| vs. `bm25_flat` | All (`N=54`) | Dep. Completeness | **+0.5616** | `[+0.474, +0.646]` | 49 / 4 / 1 | `< 1e-8` | **Yes (ADCO wins)** |
| vs. `bm25_flat` | All (`N=54`) | Retrieval Recall | **+0.0772** | `[-0.006, +0.167]` | 13 / 33 / 8 | `0.0468` | **Yes (ADCO wins)** |
| vs. `bm25_flat` | All (`N=54`) | Retrieval F1 | **-0.0991** | `[-0.152, -0.048]` | 11 / 3 / 40 | `0.00068` | **Yes (BM25 higher P/F1)** |
| vs. `adco_ablation_no_ppr` | All (`N=54`) | Retrieval F1 | **+0.0294** | `[+0.015, +0.045]` | 33 / 15 / 6 | `0.00017` | **Yes (ADCO wins)** |
| vs. `adco_ablation_no_ppr` | Held-Out (`N=36`) | Retrieval F1 | **+0.0258** | `[+0.009, +0.045]` | 24 / 8 / 4 | `0.00223` | **Yes (ADCO wins)** |
| vs. `graphify_bfs_style` | All (`N=54`) | Budget Compliance | **+0.4259** | `[+0.296, +0.574]` | 23 / 31 / 0 | `1.62e-6` | **Yes (ADCO wins)** |
| vs. `aider_repomap_style` | All (`N=54`) | Retrieval F1 | **-0.0619** | `[-0.117, -0.001]` | 16 / 5 / 33 | `0.0136` | **Yes (Aider higher P/F1)** |
| vs. `aider_repomap_style` | All (`N=54`) | Retrieval Recall | `+0.0648` | `[-0.031, +0.170]` | 11 / 35 / 8 | `0.1613` | No (n.s.) |

### Empirical Optimality vs. Exact HiGHS MILP Oracle (`N = 54`)
- **Mean `F(ADCO) / F(MILP)`:** **`0.9604`** (`96.04%` of exact linearized MILP optimum)
- **Median `F(ADCO) / F(MILP)`:** **`0.9928`** (`99.28%` of exact optimum)
- **Range:** `[0.7287, 1.0258]` *(values slightly above `1.0` arise strictly when greedy ADCO exercises §3.3 Step 1 graceful degradation `Tier 2 -> Tier 1` on a non-seed mandatory dependency, which the strict MILP disallows).*
- **Notable Runtime Finding:** Compiled C++ HiGHS (`189.8 ms` mean) solved `|C| <= 100` **4.4x faster** than pure-Python bundle greedy (`842.2 ms`), demonstrating that the HiGHS MILP solver is viable not only as an offline research oracle but also as a fast exact solver on bounded candidate pools.

---

## 5. Experiment 2 — Multi-Turn UDD-1 Prefix Preservation Study

Raw data: `experiments/results/two_zone_multiturn_study.json` & `.csv` (4 repositories × 3-turn trajectories × 2 modes = 24 turns; evaluation on consecutive Turns 2 & 3 = 8 paired follow-up turns per mode):

| Mode | Follow-Up Turns | Mean Total Tokens | Budget Compliance | Mean Shared Byte-0 Prefix Tokens | Mean Prefix Preservation (%) | Prefix Resets | Live Cache USD |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `fresh_render` | 8 | 712.8 | 100.0% | `27.2` | `3.87%` | 0 | `not_measured_offline` |
| **`two_zone_append_only`** | 8 | 688.2 | 100.0% | **`169.9`** | **`24.88%`** | 0 | `not_measured_offline` |

**Interpretation (Qualified):** Two-zone append-only assembly preserves **`6.25x`** more byte-0 shared prefix tokens than fresh re-sorted rendering while staying `100%` within budget and using slightly fewer mean total tokens (`688.2` vs. `712.8`). However, **provider KV-cache hit rates and net billed USD savings remain unverified** until tested against live LLM provider APIs (Anthropic/OpenAI/Gemini minimum cache-prefix thresholds such as 1,024–2,048 tokens must be evaluated empirically).

---

## 6. Key Findings, Honest Trade-Offs & Failure Analysis

1. **Precision vs. Dependency Completeness Trade-Off (Honest Analysis):**
   - `bm25_flat` (`F1 = 0.351`) and `aider_repomap_style` (`F1 = 0.314`) scored significantly higher on symbol-set F1 than `adco_v1_1_fresh` (`F1 = 0.252`, $p < 0.015$).
   - **Root cause:** Symbol-set precision penalizes ADCO for including 1-hop mandatory Tier-2 dependencies (enclosing module/class headers, imported helpers, direct callees) that are NOT in the minimal 1–3 symbol `gold_symbol_names` target set. Meanwhile, ADCO achieves **higher gold-symbol recall** (`0.806` vs. `0.728` BM25, $p = 0.047$; vs. `0.741` Aider) AND **3x–4x higher mandatory dependency completeness** (`87%–90%` vs. `25.5%` PACMS / `31.6%` BM25). Whether higher dependency completeness translates into higher coding-task patch success is the exact question that requires live-LLM SWE-bench evaluation.
2. **Why ADCO Had 15–17 Missing Mandatory Dependencies Across 54 Runs:**
   - Under tight `B = 400` on the large `graphlox_src` repository, §3.3 Step 1 graceful degradation legitimately downgraded non-seed mandatory dependencies `Tier 2 -> Tier 1` (metadata pointers) so the primary Tier-3 target function could still fit; strict MILP refused to degrade and selected smaller Tier-3 sets with `0` missing dependencies.
3. **Why `graphify_bfs_style` Violated Budget on 42.6% of Runs:**
   - Code tokens average ~`2.8–3.5` characters/token rather than `4.0` chars/token, so heuristic `char_budget = 4 * B` systematically overruns exact BPE token limits (confirming our Phase 0.1 audit of Graphify's `char_budget`).

---

## 7. Reproducible Charts Generated

All 4 charts are generated deterministically by `experiments/analysis/analyze_results.py`:
- [dependency_completeness_by_arm.svg](../experiments/analysis/charts/dependency_completeness_by_arm.svg)
- [retrieval_f1_and_budget_compliance.svg](../experiments/analysis/charts/retrieval_f1_and_budget_compliance.svg)
- [adco_vs_milp_objective_and_latency.svg](../experiments/analysis/charts/adco_vs_milp_objective_and_latency.svg)
- [two_zone_prefix_preservation.svg](../experiments/analysis/charts/two_zone_prefix_preservation.svg)

---

## 8. Threats to Validity, Limitations & Future Work

### Threats to Validity
1. **Construct validity (offline proxy vs. live agent execution):** Retrieval recall and mandatory dependency completeness are structural proxies, not end-to-end patch-resolution rates.
2. **External validity (corpus size & language):** Although `graphlox_src` is a real 61-file, 1,422-symbol codebase and splits are strictly repo-disjoint, 3 of the 4 repositories are compact fixtures (5–7 files) and all 4 are Python-only. Large multi-hundred-file SWE-bench / ContextBench repositories and non-Python languages remain to be evaluated.
3. **Internal validity (baseline parity):** `graphify_bfs_style` and `aider_repomap_style` are clean-room deterministic implementations over GraphLox's AST graph rather than invoking external third-party binaries; direct head-to-head runs against pinned external binaries in `experiments/baselines/` are recommended for camera-ready publication.

### External Blocker & Next Steps
- **External blocker:** No live LLM API keys (Anthropic/OpenAI/Gemini) or SWE-bench Docker containers were authorized/available in this session.
- **Immediate next research steps once API credentials are configured:**
  1. Run the 7-arm / 12-metric live coding-agent benchmark on **ContextBench** and **SWE-bench Lite/Verified** using GraphLox's `AgentContextBridge` and normalized provider telemetry (`uncached_input`, `cache_creation`, `cache_read`, `output`, billed USD).
  2. Conduct controlled live A/B trials of `TWO_ZONE_APPEND_ONLY` vs. `FRESH_RENDER` above provider prompt-cache minimum prefix thresholds (`>= 1024` / `>= 2048` tokens).
  3. Investigate hybrid C++ HiGHS MILP solving (`~190 ms`) as an optional fast production solver alongside greedy ADCO.
