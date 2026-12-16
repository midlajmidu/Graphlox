# 37 — Phase 4 Preregistered Experiment Protocol (Stage 4.3 — FROZEN)

> **Stage:** 4.3 — Preregistered Experiment Protocol  
> **Status:** **`FROZEN PRIOR TO HELD-OUT EXECUTION`** (Zero held-out tasks executed prior to freeze)  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Authoritative Algorithm Spec:** [28_adco_v1_2_1_specification.md](28_adco_v1_2_1_specification.md)  
> **Frozen Dataset Manifest:** [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json) (`SHA-256: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`)  
> **Date Frozen:** 2026-12-15

---

## 1. Preregistration Commitment

This protocol is frozen **before** any held-out task in `research/datasets/phase_4_dataset_manifest.json` is executed by any retrieval arm or coding model. After this freeze:
- No algorithm parameters, tie-breaking rules, or ablation definitions may be altered in response to held-out results.
- No primary hypothesis, significance threshold, or multiple-testing correction may be added, removed, or re-ordered after unblinding.
- No failed run, timeout, empty diff, or budget violation may be dropped from primary denominator counts (all count as `task_success = 0` under intent-to-treat analysis, alongside transparent failure-mode breakdowns).

---

## 2. Research Questions & Preregistered Hypotheses

- **RQ1 (Recovery over Frozen ADCO v1.1):** Does ADCO v1.2.1 (`algorithm_version="adco_v1_2_1"`, `enable_oop_resolution=True`) significantly improve multi-file software-engineering task success rate over frozen ADCO v1.1 (`algorithm_version="adco_v1_1"`, `enable_oop_resolution=False`) under identical strict token budgets (`B ∈ {1000, 4000}`)?
- **RQ2 (Comparison vs. BM25 Flat Retrieval):** Under identical strict token budgets on multi-file tasks, does ADCO v1.2.1 achieve non-inferior (or superior) task success rate compared to `bm25_flat` while significantly improving 1-hop mandatory dependency completeness (`tier2_complete_ratio`) and ContextBench retrieval F1?
- **RQ3 (Causal Component Attribution):** Which individual mechanisms in ADCO v1.2.1 — conservative OOP resolution (`A0`), edit-body tier fidelity (`A1`), `MODULE` closure removal (`A2a`), compact class Tier-2 contracts (`A2b`), role-damped PPR (`A3`), `IMPORT`/`STUB` Tier-3 caps (`A4a`/`A4b`), bounded-regret anchoring (`A5`), and Two-Zone budget reservation (`A6`/`A7`) — drive task success, dependency completeness, token efficiency, and retrieval latency?

### Primary Pre-Registered Endpoint Family (2 Endpoints, 2-Way Holm–Bonferroni)
| Endpoint ID | Comparison | Metric | Test | Adjusted $\alpha$ | Exact Power at $N=80$ (Spec 28 §29) |
|---|---|---|---|---:|---|
| **P1** | `adco_v1_2_1` vs. `adco_v1_1` | Paired binary task resolve rate (`FAIL_TO_PASS` + `PASS_TO_PASS` green) | Two-sided exact McNemar test | `0.025` (stronger), `0.05` (second) | **`85.0%`** for `+20 pp` recovery (`p10=0.25, p01=0.05`); **`95.6%`** for `+25 pp` |
| **P2** | `adco_v1_2_1` vs. `bm25_flat` | Paired binary task resolve rate + paired continuous `tier2_complete_ratio` | Two-sided exact McNemar (binary) + Wilcoxon signed-rank (continuous) | `0.025` / `0.05` (Holm) | **Explicit Power Caveat:** Only `24.0%` power for small `+10 pp` resolve-rate superiority at $N=80$; resolve-rate comparison vs. BM25 is explicitly pre-classified as **non-inferiority / exploratory** unless $N \ge 250$, whereas dependency completeness is fully powered. |

---

## 3. Exact Registered Experiment Arms (18 Arms, Locked to `v121_harness.py`)

No arm definition may be changed post-freeze:

| Group | Arm ID | Algorithm Version | `enable_oop_resolution` | Single Changed Factor vs. `adco_v1_2_1` | Matrix Scope |
|---|---|---|---|---|---|
| Baselines | `naive_file_scan` | `baseline` | `False` | Sequential symbol scan up to `B` | Offline |
| Baselines | `bm25_flat` | `baseline` | `False` | Flat lexical BM25 Tier-3 packing | **Offline + Live Core** |
| Baselines | `aider_repomap_style` | `baseline` | `False` | Fixed-seed PPR Tier-2 binary-search map | **Offline + Live Core** |
| Baselines | `pacms_flat_submodular` | `baseline` | `False` | Submodular coverage without mandatory bundling | Offline |
| Baselines | `graphify_bfs_style` | `baseline` | `False` | Clean-room depth-2 BFS + `4*B` char heuristic | Offline |
| Frozen v1.1 | `adco_v1_1` | `adco_v1_1` | `False` | Frozen ADCO v1.1 reference | **Offline + Live Core** |
| Control | `adco_v1_1_oop` | `adco_v1_1` | `True` | Graph-held-constant control (v1.1 on OOP graph) | Offline (+ optional live) |
| **Candidate** | **`adco_v1_2_1`** | **`adco_v1_2_1`** | **`True`** | **Reference ADCO v1.2.1 (all defaults)** | **Offline + Live Core** |
| Ablation | `A0_no_oop_res` | `adco_v1_2_1` | `False` | Disables Phase 2.2 OOP resolver | Offline + Staged Live (`B=2000`) |
| Ablation | `A1_v11_fidelity` | `adco_v1_2_1` | `True` | Restores frozen v1.1 $\eta_{1.1}$ fidelities | Offline + Staged Live (`B=2000`) |
| Ablation | `A2a_restore_mod` | `adco_v1_2_1` | `True` | Restores `MODULE` in $M_{1.2}$ | Offline |
| Ablation | `A2b_full_cls_t2` | `adco_v1_2_1` | `True` | Uses full method-list class `Tier2Signature` | Offline + Staged Live (`B=2000`) |
| Ablation | `A3_no_ppr_damp` | `adco_v1_2_1` | `True` | Sets $\gamma_{\text{mod}}=\gamma_{\text{cls}}=1.0$ | Offline |
| Ablation | `A4a_allow_imp_t3` | `adco_v1_2_1` | `True` | Allows `IMPORT` at Tier 3 | Offline |
| Ablation | `A4b_allow_stub_t3` | `adco_v1_2_1` | `True` | Allows `CONFIRMED_STUB` at Tier 3 | Offline + Staged Live (`B=2000`) |
| Ablation | `A5_no_anchor_regret` | `adco_v1_2_1` | `True` | Sets $\lambda_{\text{anchor}} = 1.00$ | Offline + Staged Live (`B=2000`) |
| Ablation | `A6_no_tz_reserve` | `adco_v1_2_1` | `True` | Disables Two-Zone mode overhead reservation | Offline + Multi-Turn Study |
| Ablation | `A7_turn1_direct_zone1` | `adco_v1_2_1` | `True` | Direct Turn-1 Zone-1 emission | Offline + Multi-Turn Study |

*(Optional `milp_oracle_v1_2_1` runs offline on every `strict` instance with $|C_{\text{ext}}| \le 150$ to measure exact greedy optimality ratios.)*

---

## 4. Controlled Variables & Execution Matrix

### 4.1 Strictly Controlled Constants Across All Paired Runs
1. **Task & Snapshot:** Identical `task_id`, `base_commit`, and verified `repo_snapshot_sha256` per paired comparison.
2. **Tokenizer:** Identical `tiktoken` `cl100k_base` for every arm.
3. **Model & Decoding:** Identical provisioned model ID/digest, quantization, `temperature=0.0`, `top_p=1.0`, `seed=42`, `max_tokens=2048`, `num_ctx=8192`, `timeout_seconds=180`, frozen system prompt, and tool configuration (`research/36` §5).
4. **Execution Order Randomization:** Task-arm ordering permuted with fixed deterministic seed `42` to neutralize any provider-side drift or rate-limit ordering artifacts; cold KV cache between independent single-turn tasks.
5. **Validation Procedure:** Identical official SWE-bench Docker container running exact `FAIL_TO_PASS` and `PASS_TO_PASS` test suites.

### 4.2 Matrices
- **Offline Deterministic Matrix (Zero LLM Cost):** `18 arms × 5 budgets {500, 1000, 2000, 4000, 8000} × 80 tasks = 7,200` deterministic runs (+ paired HiGHS MILP on strict instances with $|C_{\text{ext}}| \le 150$).
- **Live LLM Core Matrix:** `4 core arms {bm25_flat, aider_repomap_style, adco_v1_1, adco_v1_2_1} × 2 budgets {1000, 4000} × 80 tasks = 640` paired runs (`1` deterministic pass per cell at `temperature=0, seed=42`).
- **Staged Live Ablation Matrix (Optional post-core):** `5 key ablations {A0, A1, A2b, A4b, A5} × 1 anchor budget {2000} × 80 tasks = 400` paired runs.

---

## 5. Required Metrics & Statistical Analysis Plan

### 5.1 Primary & Secondary Metrics
1. **Primary Outcome:** Binary task resolve rate (`1` iff `git apply` succeeds AND 100% of `FAIL_TO_PASS` and `PASS_TO_PASS` tests pass; timeouts, invalid diffs, and apply errors count as `0`).
2. **Context Efficiency & Telemetry:** `input_tokens`, `cache_read_tokens`, `cache_creation_tokens`, `output_tokens`, `total_billed_usd` (strictly `$0.00` labeled `local_zero_billing` for local models; exact provider-billed USD only for commercial APIs — never estimated!), `retrieval_latency_ms`, `inference_latency_ms`, `agent_turns`, `model_visible_context_tokens`, `agent_filesystem_read_tokens`.
3. **Retrieval Quality:** ContextBench `precision`, `recall`, `F1` (computed against evaluation-only `expected_files`/`expected_symbols`), `usage_drop` (fraction of retrieved symbols/files never referenced or touched by the model's generated diff/trajectory), 3-part dependency completeness (`tier2_complete_ratio`, `tier1_degraded_count`, `omitted_count`), `solver_regime` distribution, and strict `Tok(Render) <= B` compliance rate.

### 5.2 Statistical Tests & Missing-Data Policy
- **Omnibus Multi-Arm Test:** Cochran's Q across paired binary outcomes of the 4 core arms.
- **Paired Binary Comparisons:** Exact two-sided McNemar test with Holm–Bonferroni adjustment (primary family: 2-way; secondary/ablation family: separate Holm family).
- **Paired Continuous Comparisons:** Two-sided Wilcoxon signed-rank test + Cliff's $\delta$ effect size.
- **Confidence Intervals:** 10,000-sample paired bootstrap 95% CIs (fixed RNG seed `42`).
- **Missing-Data / Failure Policy:** Every run emits `run_status ∈ {"completed", "patch_apply_failed", "test_failed", "timeout", "api_error", "container_error", "budget_violation"}`. Primary intent-to-treat analysis retains all `80` tasks (`non-completed -> success=0`); sensitivity analysis separately reports infrastructure-error rates (`api_error`, `container_error`) without hiding failures.

---

## 6. Pre-Registered Falsification Criteria (Spec 28 §33)

ADCO v1.2.1 is **falsified** on the held-out evaluation if ANY of the following hold:
1. `adco_v1_2_1` strict `Tok(Render) <= B` compliance `< 100%`, OR
2. Any `solver_regime == "strict"` instance reports `tier2_complete_ratio < 1.00`, OR
3. Primary Endpoint P1 (`adco_v1_2_1` vs. `adco_v1_1` resolve rate) fails Holm-adjusted $p < 0.05$, OR
4. `adco_v1_2_1` regresses on `FEATURE` resolve rate relative to `adco_v1_1`, OR
5. At `B = 4000` with a provisioned stronger coding model (`7B–14B` or commercial), `adco_v1_2_1` fails to achieve non-inferior resolve rate vs. `bm25_flat` (within `-3 pp`) while improving `tier2_complete_ratio`.
