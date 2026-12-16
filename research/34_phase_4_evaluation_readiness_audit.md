# 34 — Phase 4 Evaluation Readiness Audit (Stage 4.0)

> **Stage:** 4.0 — Evaluation Harness & Infrastructure Readiness Audit  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Audited Code:** `src/graphlox/benchmarks/v121_harness.py`, `src/graphlox/benchmarks/baselines.py`, `src/graphlox/benchmarks/runner.py`, `src/graphlox/benchmarks/models.py`  
> **Date:** 2026-12-15  
> **Preservation Status:** Zero modifications to ADCO v1.1, ADCO v1.2.1, frozen research specs, historical results, or upstream Graphify (`27692ddc`).

---

## 1. Executive Readiness Verdict

| Evaluation Layer | Readiness Status | Summary |
|---|---|---|
| **Offline Deterministic Retrieval Harness (`v121_harness.py`)** | **`READY_WITH_MINOR_GAPS`** | All 18 arms registered, consistent inputs/budgets, deterministic SHA-256 tree hashing, leak-free split guard, honest baseline budget-violation reporting; 4 minor hardening items documented for Stage 4.4. |
| **Live End-to-End Coding-Agent Evaluation Layer** | **`NOT_READY (GAPS_IDENTIFIED)`** | `v121_harness.py` executes offline deterministic context retrieval only; live model execution, timeout/exception recording, ContextBench `usage-drop`, and provider cache/billed-USD telemetry require a dedicated Stage 4.4 runner once Stages 4.1–4.2 gates pass. |

---

## 2. Ten-Point Verification Matrix (`src/graphlox/benchmarks/v121_harness.py`)

| # | Audit Requirement | Verification Result | Exact Source Evidence | Findings / Required Hardening |
|---|---|---|---|---|
| 1 | **All 18 experiment arms registered** | **`PASS`** | `v121_harness.py:49-68` (`V121_ALL_OFFLINE_ARMS`), `ablation_config_for_arm` (`:124-155`) | Exact 18 arms: 5 baselines (`naive_file_scan`, `bm25_flat`, `aider_repomap_style`, `pacms_flat_submodular`, `graphify_bfs_style`), 2 frozen v1.1 arms (`adco_v1_1`, `adco_v1_1_oop`), reference `adco_v1_2_1`, 9 single-factor ablations (`A0_no_oop_res`, `A1_v11_fidelity`, `A2a_restore_mod`, `A2b_full_cls_t2`, `A3_no_ppr_damp`, `A4a_allow_imp_t3`, `A4b_allow_stub_t3`, `A5_no_anchor_regret`, `A6_no_tz_reserve`) + `A7_turn1_direct_zone1`. Every ablation changes strictly one factor. |
| 2 | **Baselines use consistent inputs & token budgets** | **`PASS`** | `v121_harness.py:330-346, 368-518` | All arms receive the exact same `task.task_text`, `task.task_kind`, `task.explicit_constraints`, `token_budget`, `TiktokenTokenizer(cl100k_base)`, and cached `CodeGraph` (with `enable_oop_resolution` explicitly controlled and logged per record). |
| 3 | **Immutable, hash-identified repository snapshots** | **`PASS`** | `v121_harness.py:104-121` (`compute_repo_snapshot_sha256`), `:436, :489` | Computes deterministic SHA-256 tree hash over sorted relative paths + bytes of all `.py` files (excluding dotfiles and `__pycache__`) and records `repo_snapshot_sha256` on every single row. |
| 4 | **Dev/calibration tasks cannot enter held-out split** | **`PASS (HARDEN_HASH)`** | `v121_harness.py:71-101` (`KNOWN_DEVELOPMENT_REPO_NAMES`, `validate_dataset_split`) | Rejects `sample_repo`, `billing_demo`, `taskflow_repo`, `graphlox_repo`, `inventory_repo`, `graphlox` under `DatasetSplit.HELD_OUT_PRIMARY_TEST`. **Hardening Note (R4-01):** Currently checks directory basename (`Path(task.repo_root).resolve().name.lower()`); should also cross-check known dev `repo_snapshot_sha256` digests in the live Stage 4.4 runner so a renamed copy of a dev repo cannot bypass the guard. |
| 5 | **Held-out split guard works correctly** | **`PASS`** | `tests/unit/adco_v121/test_integration_and_regression.py:216-226` | Verified via automated test asserting `ValueError("Data-leakage guard violated")` when `billing_demo` is passed under `HELD_OUT_PRIMARY_TEST`. |
| 6 | **Results are reproducible** | **`PASS`** | `v121_harness.py:236-261, 530-552` | Zero randomness in retrieval/optimization, sorted JSON keys (`sort_keys=True`), records `tokenizer_id`, `python_version`, `run_id`, `dataset_split`, `repo_snapshot_sha256`, and writes versioned files (`adco_v1_2_1_offline_<run_id>.{json,csv}`) without overwriting prior results. **Hardening Note (R4-02):** Should also record `uv.lock` SHA-256 and `tiktoken`/`scipy`/`tree-sitter` package versions in report metadata per Spec 28 §32. |
| 7 | **Token accounting is consistent** | **`PASS`** | `v121_harness.py:328, 442-443, 497-498`; `baselines.py:56-63` | Every arm's final rendered prompt text is counted by the exact same `TiktokenTokenizer("cl100k_base").count_rendered_context(...)`. |
| 8 | **Failed and incomplete runs are recorded** | **`GAP (R4-03)`** | `v121_harness.py:368-518` | **Finding:** `run_v121_offline_harness` has no `try/except` around per-task/arm execution and no `run_status` (`completed`/`failed`/`timeout`/`incomplete`) or `error_message` field on `V121OfflineRecord`. An unhandled exception mid-suite would abort the sweep rather than recording a structured failed run. Must be added in the Stage 4.4 execution harness without altering algorithms. |
| 9 | **Distinguishes model-visible context from filesystem reads** | **`GAP (R4-04)`** | `v121_harness.py:158-233` | Offline `V121OfflineRecord` accurately records `exact_tokens` of model-visible rendered context (zero filesystem reads inside assembly per UDD-1.7-D). However, for live agentic execution (Stage 4.4), a live harness must separately track `model_visible_context_tokens`, `agent_filesystem_read_tokens`, `cache_read_tokens`, `cache_creation_tokens`, `output_tokens`, `agent_turns`, `total_billed_usd`, and ContextBench `usage_drop`. |
| 10 | **Baseline budget violations reported, not silently discarded** | **`PASS`** | `v121_harness.py:443, 498`; `experiments/results/adco_v1_2_1_offline_dev_smoke_3task.json` | Confirmed directly: the single `graphify_bfs_style` budget violation (`exact_tokens=627 > 500`) was faithfully persisted with `"budget_compliant": false` and never dropped or truncated post-hoc. |

---

## 3. Forensic Investigation of the Phase 3 Non-Compliant Baseline Record

During the Phase 3 dev-split smoke validation (`experiments/results/adco_v1_2_1_offline_dev_smoke_3task.json`, `162` total records), **161/162** records satisfied `exact_tokens <= token_budget` (`100%` compliance across all `adco_v1_2_1`, `A0–A7`, and `adco_v1_1` runs). The single non-compliant record was:

- **Task:** `cal_02_base_service` (`sample_repo`, `task_kind="refactor"`)
- **Arm:** `graphify_bfs_style` (`algorithm_version="baseline"`, `enable_oop_resolution=False`)
- **Requested Budget:** `token_budget = 500`
- **Measured Tokens (`cl100k_base`):** `exact_tokens = 627` (`+127` tokens / **`+25.4%` overflow**)
- **Rendered Character Length:** `1,909` characters (`<= 2,000` character budget)
- **Measured Density:** **`3.045` characters per `cl100k_base` token** (`10` selected Tier-1 symbols + `# Preserved Dependencies` edge section)

### Root Cause (Exact Source Evidence)
In `src/graphlox/benchmarks/baselines.py:287-296`:
```python
char_budget = token_budget * 4
state = {}
for sid in visited:
    trial = dict(state)
    trial[sid] = ContextTier.TIER_1_SUMMARY
    rendered_try, _ = _render_state_and_count(graph, trial, tokenizer, unresolved)
    if len(rendered_try) <= char_budget:
        state = trial
    else:
        break
```
1. `graphify_bfs_style` intentionally models Graphify's clean-room fixed-depth-2 BFS with a character-length heuristic (`char_budget = 4 * token_budget = 2,000` chars) and **no BPE tokenizer enforcement**.
2. Dense structured software context (file paths, hexadecimal `sym_...` identifiers, punctuation, and `EDGE sym_a --calls[extracted]--> sym_b` lines) tokenizes at `~3.05` chars/token rather than prose's `~4.0` chars/token.
3. Consequently, `1,909` characters passed the `2,000`-character check while overflowing the `500`-token BPE budget by `25.4%`.

### Classification & Policy Decision
- **Defect in GraphLox/ADCO?** **No.** Every ADCO v1.1, ADCO v1.2.1, and ablation arm (`A0–A7`) achieved **`100%` (`108/108`)** strict BPE budget compliance on the exact same tasks and budgets.
- **Should `graphify_bfs_style` be silently patched to enforce BPE?** **No.** Preserving the heuristic baseline faithfully measures the real-world budget-overflow risk of character-approximated graph retrieval, and `v121_harness.py` transparently flags every overflow via `budget_compliant=False`. Historical artifacts remain completely unmodified.

---

## 4. Summary of Harness Gaps Identified for Stage 4.4 Live Execution

| Gap ID | Severity | Description | Required Action (Without Modifying ADCO Algorithms) |
|---|---|---|---|
| **R4-01** | Low | `validate_dataset_split` checks directory basename only, not known dev `repo_snapshot_sha256` hashes. | Add snapshot-hash blocklist check alongside basename check in the Stage 4.4 execution driver. |
| **R4-02** | Low | `V121OfflineReport` does not yet embed `uv.lock` SHA-256 and package versions (`tiktoken`, `scipy`, `tree-sitter`). | Record full dependency/lockfile manifest in Stage 4.4 run metadata per Spec 28 §32. |
| **R4-03** | Medium | Offline harness lacks per-run `run_status` (`completed`/`failed`/`timeout`/`incomplete`) and exception capture. | Wrap every Stage 4.4 run in structured status/error/timeout logging so failed runs are never dropped. |
| **R4-04** | High (for Live Study) | No live LLM execution loop, test-container validation runner, ContextBench `usage-drop`, or provider cache/billed-cost accounting inside `v121_harness.py`. | Implement as an external Stage 4.4 experiment runner strictly after Stage 4.1 (executable dataset) and Stage 4.2 (stronger model) gates pass. |
