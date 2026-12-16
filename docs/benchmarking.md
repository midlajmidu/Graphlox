# Benchmarking & Experimental Evaluation (`Phases 1.12–1.15`)

GraphLox includes a reproducible offline benchmark harness under `src/graphlox/benchmarks/` and CLI support via `graphlox benchmark`.

## 1. Comparison Arms

| Arm | Description |
| :--- | :--- |
| `naive_file_scan` | Sequential full-code repository dump until token budget |
| `bm25_flat` | Conventional BM25 lexical ranking packing Tier-3 blocks under budget |
| `aider_repomap_style` | Fixed-seed PPR ranking + binary-search signature-only (Tier 2) packing |
| `pacms_flat_submodular` | Budgeted submodular coverage + utility greedy without mandatory 1-hop bundling |
| `graphify_bfs_style` | Clean-room fixed-depth (`depth=2`) BFS + post-hoc `char_budget` simulation (zero Graphify source code copied) |
| `adco_v1_1_fresh` | Frozen ADCO v1.1 + `FRESH_RENDER` (experimental control arm) |
| `adco_v1_1_two_zone` | Frozen ADCO v1.1 + `TWO_ZONE_APPEND_ONLY` (UDD-1) |
| `adco_ablation_no_ppr` | ADCO v1.1 ablation with `w_dep=0.0` |
| `adco_ablation_no_bundling` | ADCO v1.1 ablation removing mandatory 1-hop `Tier 3 -> Tier 2` closure |
| `milp_oracle` | Optional offline SciPy/HiGHS MILP oracle (`--include-milp`, requires `--extra experiments`) |

*Note:* Upstream Graphify (if evaluated directly) remains strictly isolated in a separate environment under `experiments/baselines/` and is never imported by `src/graphlox/`.

## 2. Offline vs. Live-LLM Metrics (Strict Honesty Policy)

- **Measured offline deterministically:** `input_tokens` (exact `tiktoken` rendered count), `budget_compliant` (`<= B`), `precision`, `recall`, `f1`, `dependency_completeness`, `missing_mandatory_deps`, `explicit_requirements_resolved`, `retrieval_latency_ms`, and per-tier symbol counts.
- **Explicitly `None` / `not_run_offline` without live model APIs:** `task_success`, `test_pass_rate`, `cache_creation_tokens`, `cache_read_tokens`, `output_tokens`, `billed_cost_usd`, `agent_turns`, and `usage_drop`. GraphLox **never** fabricates or estimates billed provider cache savings offline.

## 3. Running the Built-in Repo-Disjoint 10-Task Suite

```bash
uv run graphlox benchmark \
  --root . \
  --budgets 400,1000 \
  --run-id offline_10task_eval \
  --output-dir experiments/results \
  --include-milp
```

This persists reproducible JSON, CSV, and Markdown tables into `experiments/results/` and verifies that `calibration` (`sample_repo`) and `test` (`graphlox_src`) splits are strictly repository-disjoint.

## 4. Engineering Erratum — `A1_v11_fidelity` Ablation Schedule (Pre-Sync Remediation)

During the Pre-Commit Reconciliation Audit (prior to any Phase 4 held-out execution), a transcription discrepancy was identified in `src/graphlox/benchmarks/v121_harness.py::ablation_config_for_arm("A1_v11_fidelity")`:

- **Discrepancy:** The original hardcoded literals copied a table-order typo from `research/28_adco_v1_2_1_specification.md` (§28, line 600), setting Tier-1 fidelity to `0.25` for all task kinds and permuting Tier-2 fidelities across `REFACTOR` (`0.60`), `TEST` (`0.65`), and `FEATURE` (`0.55`).
- **Authoritative Frozen v1.1 Schedule:** `src/graphlox/optimization/config.py::DEFAULT_TIER_FIDELITIES` defines `BUG_FIX=(0.0, 0.20, 0.55, 1.0)`, `FEATURE=(0.0, 0.20, 0.60, 1.0)`, `REFACTOR=(0.0, 0.20, 0.65, 1.0)`, `TEST=(0.0, 0.20, 0.55, 1.0)`, `EXPLAIN=(0.0, 0.30, 0.70, 1.0)`.
- **Correction:** `ablation_config_for_arm("A1_v11_fidelity")` now derives all five `TaskKind` tuples dynamically from `graphlox.optimization.config.DEFAULT_TIER_FIDELITIES` with zero duplicated constants and zero changes to frozen ADCO v1.1 (`src/graphlox/optimization/`), frozen ADCO v1.2.1 (`src/graphlox/adco_v121/`), or frozen research documents (`research/15`, `28`, `37`).
- **Historical Data Impact:** Zero impact on formal Phase 4 held-out evaluation (0 runs executed). Historical dev-smoke artifacts (`experiments/results/adco_v1_2_1_offline_dev_smoke_3task.{json,csv}`) remain preserved untouched as historical records.
