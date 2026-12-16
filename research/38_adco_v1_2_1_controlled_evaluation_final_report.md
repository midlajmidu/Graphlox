# 38 — ADCO v1.2.1 Controlled Evaluation & Research Validation Final Report

> **Phase:** 4 — Controlled Evaluation & Research Validation  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Date:** 2026-12-15  
> **Overall Phase 4 Acceptance Verdict:** **`BLOCKED (Partial Preparation Complete — Held-Out Execution Halted at External Model & Docker Runtime Gates)`**  
> **Preservation Verification:** ADCO v1.1, ADCO v1.2.1, frozen specifications (`15`, `16`, `28`–`33`), historical results, Git `HEAD` (`5bd9499`), and `/Users/muhammedmidlaj/Desktop/graphify-upstream` (`27692ddc`) are **100% unmodified**.

---

## 1. Executive Summary

Phase 4 audited GraphLox's evaluation readiness, acquired and validated a leak-free 80-task unseen multi-file benchmark manifest across 12 open-source Python repositories, evaluated host model-provisioning feasibility, and froze the complete preregistered experiment protocol **prior** to any held-out execution.

In strict adherence to Phase 4 gating rules (*"Run the held-out evaluation only after dataset and model gates pass"* and *"do not bypass external prerequisites or fabricate experimental data"*), **Stage 4.4–4.6 held-out experiment execution was halted** because two hard external prerequisites are unavailable in this local environment:

1. **Stage 4.2 Model Provisioning Gate (`BLOCKED`):** No commercial API credentials (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`) are set, and the host (`Apple M2`, **`8.0 GiB`** total unified RAM) cannot stably run a `7B–14B` coding model at `num_ctx = 8192` (`14B` exceeds physical RAM; `7B` Q4_K_M + KV cache `~6.2–6.7 GB` exceeds the `~5.33 GB` Metal working-set ceiling). Existing local models (`qwen3:1.7b`, `phi3:mini`) are strictly below the required `7B–14B` capability floor.
2. **Stage 4.1 Executable Test-Container Gate (`PARTIAL / BLOCKED`):** While `80` human-verified unseen multi-file tasks across `12` unseen repositories were acquired and frozen in [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json), the local Docker daemon is offline (`DOCKER_NOT_RUNNING`), preventing reproducible SWE-bench container validation across legacy Python/C-extension repositories (`django`, `sympy`, `scikit-learn`, `matplotlib`, `astropy`, `sphinx`, `xarray`, `pylint`, `pytest`, `requests`, `seaborn`, `flask`).

### Stage-by-Stage Phase 4 Status Summary

| Stage | Deliverable | Gate Status | Summary |
|---|---|---|---|
| **4.0** | [34_phase_4_evaluation_readiness_audit.md](34_phase_4_evaluation_readiness_audit.md) | **`PASS (With Documented Live-Runner Gaps)`** | Audited all 18 arms, token accounting, split guard, and traced the `graphify_bfs_style` `627 > 500` overflow to its `4*B` char heuristic (`3.045` chars/token). Documented 4 hardening items (`R4-01`–`R4-04`) for live execution. |
| **4.1** | [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json), [35_phase_4_dataset_validation_report.md](35_phase_4_dataset_validation_report.md) | **`PARTIAL (Manifest PASS / Docker Runtime BLOCKED)`** | Acquired `80` real unseen tasks from `princeton-nlp/SWE-bench_Verified` across `12` unseen repos (`70` strictly `>=2`-.py-file gold patches + `10` cross-file contract/test tasks, `0` dev overlap, manifest `SHA-256: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`). Local Docker execution blocked (`DOCKER_NOT_RUNNING`). |
| **4.2** | [36_phase_4_model_provisioning_report.md](36_phase_4_model_provisioning_report.md) | **`BLOCKED`** | `8 GB` M2 host cannot stably host `7B–14B` coding models at `num_ctx=8192`; all commercial API keys unset. Frozen inference spec documented and ready. |
| **4.3** | [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md) | **`PASS (FROZEN)`** | Protocol frozen prior to any held-out execution: 18 locked arms, 2-way Holm primary family, exact McNemar/Wilcoxon/Cochran's Q/bootstrap CIs, missing-data policy, and falsification criteria. |
| **4.4** | Raw held-out results in `experiments/results/` | **`BLOCKED`** | Not executed; gated by Stages 4.1 (Docker), 4.2 (Model), and `R4-03`/`R4-04` live execution driver. Zero fabricated results. |
| **4.5** | Held-out metrics & statistical analysis | **`BLOCKED`** | Pending Stage 4.4 raw data. |
| **4.6** | Held-out ablation analysis (`A0–A7`) | **`BLOCKED`** | Pending Stage 4.4 raw data. |
| **4.7** | [38_adco_v1_2_1_controlled_evaluation_final_report.md](38_adco_v1_2_1_controlled_evaluation_final_report.md) | **`PASS (Honest BLOCKED Report)`** | Complete audit, evidence synthesis, explicit epistemic separation, and reproducible ungating instructions. |

---

## 2. Research Questions and Hypotheses (Preregistered — Unchanged)

As frozen in [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md):
- **RQ1 / Primary Endpoint P1:** Whether ADCO v1.2.1 (`enable_oop_resolution=True`) achieves a statistically significant recovery in paired multi-file task resolve rate over frozen ADCO v1.1 (`enable_oop_resolution=False`) under 2-way Holm–Bonferroni correction ($\alpha_{\text{adj}} \in \{0.025, 0.05\}$; `85.0%` exact McNemar power at $N=80$ for `+20 pp`).
- **RQ2 / Primary Endpoint P2:** Whether ADCO v1.2.1 maintains non-inferior resolve rate vs. `bm25_flat` (explicitly pre-classified as exploratory for small `+10 pp` resolve-rate gains at $N=80$) while significantly improving 1-hop mandatory dependency completeness (`tier2_complete_ratio`).
- **RQ3 (Ablations `A0–A7`):** Individual causal contribution of conservative OOP resolution, edit-body tier fidelity, `MODULE` exclusion, compact class Tier-2 contracts, role-damped PPR, `IMPORT`/`STUB` Tier-3 caps, bounded-regret anchoring, and Two-Zone budget reservation.

**Current Hypothesis Status:** **UNTESTED ON HELD-OUT DATA** (neither confirmed nor falsified).

---

## 3. Dataset Provenance and Split Validation

- **Source:** Official `princeton-nlp/SWE-bench_Verified` (`split=test`, `500` human-verified GitHub issues).
- **Manifest:** [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json) (`SHA-256: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`).
- **Composition:** `80` unseen tasks across `12` unseen repositories (`django/django`: 32, `sphinx-doc/sphinx`: 8, `sympy/sympy`: 8, `pydata/xarray`: 5, `pylint-dev/pylint`: 5, `matplotlib/matplotlib`: 4, `pytest-dev/pytest`: 4, `scikit-learn/scikit-learn`: 4, `psf/requests`: 4, `astropy/astropy`: 3, `mwaskom/seaborn`: 2, `pallets/flask`: 1).
- **Leakage Verification:** `0` shared repositories with `DEVELOPMENT_AND_CALIBRATION` (`sample_repo`, `billing_demo`, `taskflow_repo`, `graphlox_repo`, `inventory_repo`, `graphlox`).
- **Retrieval-Hint Isolation:** `expected_files_evaluation_only` and `expected_symbols_evaluation_only` are extracted solely from official gold patches for post-hoc ContextBench scoring and never passed to retrieval.
- **Unresolved Dataset Execution Gate:** Local checkout tree SHA-256 computation (`repository_snapshot_sha256`) and Docker container test execution are pending Docker daemon startup (`DOCKER_NOT_RUNNING`).

---

## 4. Model and Execution Configuration

- **Host Measured:** `Apple M2`, `8.0 GiB` unified RAM, `39 GiB` free disk, `Ollama 0.40.22`, `CPython 3.12.11`.
- **Installed Local Models:** `qwen3:1.7b`, `qwen3:0.6b`, `phi3:mini`/`phi3:latest` (`3.8B`), `nomic-embed-text` — none qualifies for the required `7B–14B` target.
- **Commercial API Keys:** All unset (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`).
- **Frozen Target Spec (Ready Once Provisioned):** `temperature=0.0`, `top_p=1.0`, `seed=42`, `max_tokens=2048`, `num_ctx=8192`, `timeout_seconds=180`, identical system prompt and tool schema across all arms ([36_phase_4_model_provisioning_report.md](36_phase_4_model_provisioning_report.md) §5).

---

## 5. Experiment Methodology

Fully preregistered and frozen in [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md):
- **Offline Matrix:** `18 arms × 5 budgets {500, 1000, 2000, 4000, 8000} × 80 tasks = 7,200` deterministic runs + paired HiGHS MILP on strict instances ($|C_{\text{ext}}| \le 150$).
- **Live Core Matrix:** `4 core arms {bm25_flat, aider_repomap_style, adco_v1_1, adco_v1_2_1} × 2 budgets {1000, 4000} × 80 tasks = 640` paired episodes.
- **Staged Live Ablations:** `5 key ablations {A0, A1, A2b, A4b, A5} × 1 budget {2000} × 80 tasks = 400` paired episodes.

---

## 6. Baseline Comparison

- **Held-Out Primary Test Split (`N = 80`):** **`NOT_EXECUTED (BLOCKED)`**.
- **Historical & Dev-Split Context (Strictly Non-Held-Out, Preserved Unmodified):**
  - Prior Phase 1/Post-Acceptance baseline studies ([22_experimental_research_report.md](22_experimental_research_report.md), [24_post_acceptance_adco_investigation.md](24_post_acceptance_adco_investigation.md)) showed that frozen ADCO v1.1 underperformed `bm25_flat` on `qwen3:1.7b` due to 5 architectural flaws (`MODULE` closure bloat, container PPR hub inversion, `IMPORT` Tier-3 competition, high Tier-2 signature fidelity, and unreserved Two-Zone headers).
  - Phase 3's 3-task `DEVELOPMENT_AND_CALIBRATION` offline smoke check (`experiments/results/adco_v1_2_1_offline_dev_smoke_3task.json`) verified software determinism only (`adco_v1_2_1` `100%` budget compliance, `0.975` mean strict MILP optimality ratio; `graphify_bfs_style` overflowed `B=500` at `627` tokens due to its `4*B` char heuristic). **No scientific superiority claim is made from this 3-task dev smoke check.**

---

## 7. ADCO v1.1 Versus ADCO v1.2.1

- **Software Verification (Confirmed):** All `101` automated tests (`78` frozen v1.1 + `23` new v1.2.1 tests) pass with `0` regressions; all 15 protected SHA-256 checksums match bit-for-bit; `adco_v1_2_1` satisfies strict MILP feasibility (`|ind_obj - milp_obj| < 1e-6`), exhaustive brute-force optimality on synthetic graphs, and `Tok(Render) <= B` down to `B = 1`.
- **Held-Out Empirical Comparison (Untested / Blocked):** Whether ADCO v1.2.1's algorithmic corrections translate into statistically significant real-world resolve-rate gains over ADCO v1.1 on unseen multi-file repositories remains **untested** until Stage 4.4 runs.

---

## 8. Ablation Results (`A0–A7`)

- **Registration & Unit Verification (Confirmed):** All 9 single-factor ablations (`A0_no_oop_res`, `A1_v11_fidelity`, `A2a_restore_mod`, `A2b_full_cls_t2`, `A3_no_ppr_damp`, `A4a_allow_imp_t3`, `A4b_allow_stub_t3`, `A5_no_anchor_regret`, `A6_no_tz_reserve`) plus `A7_turn1_direct_zone1` are implemented, locked, and unit-tested in `src/graphlox/benchmarks/v121_harness.py`.
- **Held-Out Causal Attribution (Untested / Blocked):** Pending Stage 4.4 execution on the frozen 80-task manifest.

---

## 9. Statistical Analysis

- **Held-Out Statistical Tests (`McNemar`, `Wilcoxon`, `Cochran's Q`, `Bootstrap 95% CIs`, `Cliff's delta`, `Holm–Bonferroni`):** **`NOT_EXECUTED (BLOCKED)`** — zero held-out outcomes exist yet, and no statistics are manufactured.
- **Pre-Execution Power Analysis (Verified in Spec 28 §29):** At $N = 80$, exact trinomial McNemar power is `85.0%` for `+20 pp` recovery (`p10=0.25, p01=0.05`) under 2-way Holm ($\alpha_{\text{adj}}=0.025$), and `24.0%` for small `+10 pp` BM25 superiority (`p10=0.18, p01=0.08`).

---

## 10. Token Efficiency and Cost Analysis

- **Local/Commercial Telemetry Separation:** Locked by protocol (`research/36`, `research/37`); zero paid API calls were executed during Phase 4 (`total_billed_usd = $0.00`).
- **Held-Out Token Efficiency, Cache-Read/Creation, Output Tokens & Usage-Drop:** **`NOT_EXECUTED (BLOCKED)`**.

---

## 11. Dependency Completeness Analysis

- **Algorithmic Guarantee (Confirmed via Tests & MILP):** Under `solver_regime == "strict"`, ADCO v1.2.1 enforces `tier2_complete_ratio == 1.00` by construction (`assert_strict_feasibility` + identical HiGHS MILP Constraint 3), and explicitly tags any budget-forced degradation under `degraded_recovery` or `bpe_fallback_degraded`.
- **Held-Out Empirical Distribution (`strict` vs. `degraded_recovery` vs. `bpe_fallback_degraded` across `B ∈ {500..8000}`):** **`NOT_EXECUTED (BLOCKED)`**.

---

## 12. Failed Runs, Blockers, and Limitations

### Hard External Blockers Preventing Stage 4.4–4.6 Execution
1. **Model Provisioning Blocker (Stage 4.2):** Host is an `8 GB` Apple M2 with no commercial API keys set; neither `14B` nor `7B` at `num_ctx=8192` fits reliably within the `~5.33 GB` Metal working-set limit without swap/OOM risk.
2. **Docker Container Runtime Blocker (Stage 4.1):** Docker daemon is offline (`DOCKER_NOT_RUNNING`), preventing official SWE-bench test execution across 12 open-source repositories.

### Harness & Dataset Limitations Documented Honestly
3. **Live Execution Driver Gaps (`R4-01`–`R4-04`, Stage 4.0):** Before executing Stage 4.4, a separate live evaluation driver (outside frozen ADCO packages) must implement: (a) per-run `run_status`/`timeout`/`error` capture (`R4-03`), (b) live model telemetry (`cache_read_tokens`, `cache_creation_tokens`, `output_tokens`, `total_billed_usd`, `agent_filesystem_read_tokens`, ContextBench `usage_drop`) (`R4-04`), (c) snapshot-SHA-256 dev-repo blocklisting (`R4-01`), and (d) `uv.lock`/package-version metadata (`R4-02`).
4. **Task-Category Skew in `SWE-bench_Verified`:** `75/80` (`93.75%`) tasks are `bug_fix` and `5/80` (`6.25%`) are `feature`, with `0` pure `refactor`/`test`/`explain` tasks.

### Epistemic Classification Summary
- **Confirmed Findings:**
  1. Offline evaluation harness registers all 18 arms cleanly and preserves strict `Tok(Render) <= B` (`100%`) across ADCO v1.1, ADCO v1.2.1, and `A0–A7`.
  2. Character-budget heuristic baselines (`graphify_bfs_style`, `4*B` chars) overflow strict BPE budgets (`627 > 500` tokens at `3.045` chars/token on `cal_02_base_service`) and are honestly flagged `budget_compliant=False`.
  3. All 80 tasks in `phase_4_dataset_manifest.json` are genuine, human-verified, unseen open-source Python tasks across 12 disjoint repositories.
  4. All 101 automated tests, strict `mypy`, `ruff`, and 15 protected SHA-256 checksums remain 100% intact.
- **Exploratory Findings:** None newly claimed on held-out data; Phase 3 dev smoke check (`0.975` MILP optimality ratio) is strictly a `DEVELOPMENT_AND_CALIBRATION` software check.
- **Inconclusive / Untested Findings:** All held-out scientific claims regarding RQ1 (ADCO v1.2.1 vs. v1.1 resolve rate), RQ2 (ADCO v1.2.1 vs. BM25), RQ3 (`A0–A7` live ablations), prompt-cache savings, and ContextBench `usage-drop` remain **untested**.
- **Unresolved External Limitations:** `8 GB` host RAM ceiling, unset commercial API keys, offline Docker daemon, and `SWE-bench_Verified` category skew.

---

## 13. Reproducibility Instructions (To Ungate and Execute Stages 4.4–4.6)

On a machine with **Docker running** AND either **`>= 16 GB` RAM/VRAM (local Ollama `7B–14B`)** OR **a commercial coding API key**:

1. **Verify frozen codebase & manifest integrity:**
   ```bash
   shasum -a 256 research/datasets/phase_4_dataset_manifest.json
   # Expected: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a
   uv run pytest -q && uv run ruff check . && uv run mypy src/graphlox
   ```
2. **Start Docker & verify SWE-bench container runtime:**
   ```bash
   docker info
   ```
3. **Provision the preregistered model (choose ONE before unblinding):**
   - *Local (`>= 16 GB` host):* `ollama pull qwen2.5-coder:7b-instruct-q4_K_M` (or `14b` on `>= 24 GB` host).
   - *Commercial API:* export `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in shell (never commit keys).
4. **Checkout pinned `base_commit` snapshots & populate `repository_snapshot_sha256`:**
   Clone each of the 12 repositories in `phase_4_dataset_manifest.json` at its exact `base_commit` SHA-1, record `compute_repo_snapshot_sha256(checkout_dir)` per task, and run the `7,200`-run offline matrix via `run_v121_offline_harness(..., dataset_split=DatasetSplit.HELD_OUT_PRIMARY_TEST)`.
5. **Implement the Stage 4.4 external live execution runner** addressing `R4-01`–`R4-04` (without modifying `src/graphlox/optimization/` or `src/graphlox/adco_v121/`), execute the frozen `640`-run live core matrix + optional `400`-run live ablation matrix using the exact decoding/prompt spec in `research/36` §5, and run the preregistered statistical tests in `research/37` §5.2.

---

## 14. Research Conclusions

Phase 4 establishes a **credible, leak-free, preregistered scientific evaluation foundation** for ADCO v1.2.1 — including a verified 80-task / 12-repository unseen dataset manifest, a complete readiness audit, and a frozen statistical protocol — while maintaining strict scientific integrity by **refusing to fabricate held-out results or substitute an underpowered `1.7B` model**. Whether ADCO v1.2.1 improves real-world multi-file coding-agent resolve rate over ADCO v1.1 and BM25 remains an **open empirical question** ready for immediate execution once a qualifying `7B–14B`/commercial model and Docker runtime are attached.

---

## 15. Future Work

1. **Execute Frozen Phase 4 Held-Out Evaluation (Stages 4.4–4.6):** Provision Docker + `>= 16 GB` `qwen2.5-coder:7b/14b` (or frontier API), implement the live Stage 4.4 runner (`R4-01`–`R4-04`), and publish the complete statistical analysis over all `80` frozen `SWE-bench_Verified` tasks.
2. **Supplement Task Category Balance:** Acquire unseen multi-file `FEATURE`, `REFACTOR`, `TEST`, and `EXPLAIN` benchmarks beyond GitHub issue-fixing PRs to evaluate all five `TaskKind` anchor paths (`ANCHOR_TIER3`, `ANCHOR_FEATURE(B_feat)`, `ANCHOR_NONE`) equally.
3. **Multi-Turn Live KV-Cache Benchmark (`A6`, `A7`):** Measure actual provider `cache_read_tokens` and `cache_creation_tokens` across multi-turn Two-Zone coding sessions on a frontier provider supporting prompt caching.
