# 35 — Phase 4 Dataset Acquisition & Validation Report (Stage 4.1)

> **Stage:** 4.1 — Held-Out Dataset Acquisition & Validation  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Manifest Artifact:** [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json)  
> **Manifest SHA-256:** `feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`  
> **Date:** 2026-12-15  
> **Stage 4.1 Gate Verdict:** **`PARTIAL (Manifest Acquired & Verified; Executable Docker Test Runtime Blocked Locally)`**

---

## 1. Acquisition Summary & Provenance

The held-out primary evaluation manifest was deterministically acquired from the official human-verified benchmark **`princeton-nlp/SWE-bench_Verified`** (HuggingFace Datasets Server, `split=test`, `500` total human-verified GitHub issue resolution tasks across `12` open-source Python repositories).

- **Zero Fabrication Policy:** Every task ID, Git `base_commit` SHA-1, `problem_statement`, `FAIL_TO_PASS` test specification, `PASS_TO_PASS` regression count, difficulty rating, and independent evaluation-only `expected_files`/`expected_symbols` list was extracted directly from upstream `SWE-bench_Verified` records.
- **Zero Development Leakage:** All `12` repositories are **100% disjoint** from GraphLox's `DEVELOPMENT_AND_CALIBRATION` repositories (`sample_repo`, `billing_demo`, `taskflow_repo`, `graphlox_repo`, `inventory_repo`, `graphlox`).

---

## 2. Selection Rules & Composition (`N = 80` Tasks, `12` Unseen Repositories)

| Criterion | Count | Share | Notes |
|---|---:|---:|---|
| **Strictly `>= 2` `.py` files in gold `patch`** | `70` | `87.5%` | Exhaustive inclusion of all `70` multi-file Python gold patches in `SWE-bench_Verified` (spanning `10` unseen repos). |
| **Cross-file contract & test tasks (`1` patch `.py` + `>= 1` test `.py`)** | `10` | `12.5%` | Deterministically selected (lexicographical `instance_id`) across underrepresented repos (`psf/requests`: 4, `pallets/flask`: 1, `pytest-dev/pytest`: 2, `scikit-learn/scikit-learn`: 2, `mwaskom/seaborn`: 1) to cover all `12` repositories and reach $N = 80$ (`85.0%` McNemar power for `+20 pp` recovery at 2-way Holm $\alpha_{\text{adj}}=0.025$). |
| **Total Tasks (`>= 75` required)** | **`80`** | **`100%`** | **`80/80`** touch `>= 2` distinct `.py` files across `patch ∪ test_patch` and carry non-empty `FAIL_TO_PASS` tests. |

### 2.1 Repository Distribution (`12` Unseen Repositories, `>= 8` Required)

| Repository | Total Tasks | Strictly `>=2`-File Gold Patches | Unique `base_commit` SHAs | Overlap with Dev Split? |
|---|---:|---:|---:|---|
| `django/django` | 32 | 32 | 32 | None |
| `sphinx-doc/sphinx` | 8 | 8 | 8 | None |
| `sympy/sympy` | 8 | 8 | 8 | None |
| `pydata/xarray` | 5 | 5 | 5 | None |
| `pylint-dev/pylint` | 5 | 5 | 5 | None |
| `matplotlib/matplotlib` | 4 | 4 | 4 | None |
| `pytest-dev/pytest` | 4 | 2 | 4 | None |
| `scikit-learn/scikit-learn` | 4 | 2 | 4 | None |
| `psf/requests` | 4 | 0 | 4 | None |
| `astropy/astropy` | 3 | 3 | 3 | None |
| `mwaskom/seaborn` | 2 | 1 | 2 | None |
| `pallets/flask` | 1 | 0 | 1 | None |
| **Total** | **80** | **70** | **80** | **0 overlaps (Verified)** |

### 2.2 Difficulty & Task Category Distribution

- **Human-Verified Difficulty (`SWE-bench_Verified`):**
  - `<15 min fix`: `12` (`15.0%`)
  - `15 min - 1 hour`: `43` (`53.75%`)
  - `1-4 hours`: `23` (`28.75%`)
  - `>4 hours`: `2` (`2.5%`)
- **Task Category Breakdown (Deterministic Heuristic from `problem_statement`):**
  - `bug_fix`: `75` (`93.75%`)
  - `feature`: `5` (`6.25%`)
  - `refactor` / `test` / `explain`: `0` (explicitly documented limitation below).

---

## 3. Retrieval-Hint Isolation Guarantee

Every task record stores `expected_files_evaluation_only` and `expected_symbols_evaluation_only` derived strictly from the official upstream gold `patch` independently of GraphLox. Under the frozen Phase 4 protocol:
1. Retrieval and optimization arms (`bm25_flat`, `adco_v1_1`, `adco_v1_2_1`, `A0–A7`, etc.) receive **ONLY** `task_description` (`problem_statement`), `task_category`, and the checked-out `base_commit` repository snapshot.
2. `expected_files_evaluation_only`, `expected_symbols_evaluation_only`, `test_files`, and `fail_to_pass_tests` are **never** passed as explicit constraints, seeds, or hints to any retrieval method.

---

## 4. Validation Gaps & Local Execution Blocker

| Check | Status | Exact Technical Evidence |
|---|---|---|
| `>= 75` unseen tasks acquired & verified | **`PASS`** | `80` human-verified tasks from `princeton-nlp/SWE-bench_Verified`. |
| `>= 8` unseen repositories represented | **`PASS`** | `12` unseen repositories (`0` overlap with `DEVELOPMENT_AND_CALIBRATION`). |
| Immutable upstream Git commit pins | **`PASS`** | `80/80` tasks pinned to exact `base_commit` SHA-1 and `environment_setup_commit`. |
| **Checked-out `.py` tree SHA-256 & runnable test containers** | **`BLOCKED`** | `/usr/local/bin/docker` is installed, but `docker info` returns **`DOCKER_NOT_RUNNING`**. Official SWE-bench test execution across legacy Python 3.6–3.11 + C/Cython extensions (`scikit-learn`, `matplotlib`, `astropy`, `django`, `sympy`, `xarray`) requires Docker-isolated `swebench` evaluation images. Accordingly, `repository_snapshot_sha256` is explicitly kept `null` (`snapshot_checkout_status: "pending_local_checkout_and_docker_runtime"`) rather than fabricated. |
| **Task category balance (`REFACTOR`/`TEST`/`EXPLAIN`)** | **`LIMITATION`** | Because `SWE-bench_Verified` consists of issue-resolution PRs (`75` `bug_fix`, `5` `feature`), primary held-out power applies to bug-fix/issue resolution; separate unseen multi-file `FEATURE`/`REFACTOR`/`TEST`/`EXPLAIN` tasks remain needed for category-stratified claims. |

### Stage 4.1 Verdict: **`PARTIAL` (Manifest Frozen; Local Container Execution Blocked Until Docker Runtime Is Started)**
