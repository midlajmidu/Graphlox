# 41 — Phase 4 Experiment Matrix Reconciliation (Stage 4.4B.1)

> **Stage:** 4.4B.1 — Experiment Matrix Reconciliation  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Authoritative Protocol:** [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md) (§3–§4)  
> **Inspected Code:** `src/graphlox/benchmarks/v121_harness.py`, `src/graphlox/benchmarks/baselines.py`, `src/graphlox/live_eval/orchestrator.py`, `src/graphlox/live_eval/agent.py`, `src/graphlox/cli.py`  
> **Date:** 2026-12-15  
> **Reconciliation Verdict:** **`PASS — EXACT MATCH (Zero Discrepancy Between Implementation and Frozen Protocol)`**

---

## 1. Resolution of the `640` Planned Runs Question

The Phase 4.4A dry-run reported:
- **Tasks:** `80` (across `12` unseen repositories)
- **Registered Experiment Arms:** `18` total (in `V121_ALL_OFFLINE_ARMS`)
- **Live Core Dry-Run Planned Runs:** **`640`**

### Exact Independent Calculation
The `640` count does **NOT** represent `80 tasks × 8 arms`. It is:
$$\mathbf{80\text{ tasks} \times 4\text{ Live Core Arms} \times 2\text{ Live Core Budgets } \{1000, 4000\} = 640\text{ paired live runs}}$$

This matches the frozen Phase 4.3 Preregistered Experiment Protocol ([37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md) §4.2) and Spec 28 §30.2 **100% verbatim**:
1. **Live LLM Core Matrix (`LIVE_CORE_ARMS × LIVE_CORE_BUDGETS`):**
   - `4` core arms (`bm25_flat`, `aider_repomap_style`, `adco_v1_1`, `adco_v1_2_1`) × `2` budgets (`1000`, `4000`) × `80` tasks = **`640` runs**.
2. **Staged Live Ablation Matrix (`STAGED_LIVE_ABLATION_ARMS × STAGED_LIVE_ABLATION_BUDGETS`, optional post-core):**
   - `5` key ablations (`A0_no_oop_res`, `A1_v11_fidelity`, `A2b_full_cls_t2`, `A4b_allow_stub_t3`, `A5_no_anchor_regret`) × `1` anchor budget (`2000`) × `80` tasks = **`400` runs**.
3. **Offline Deterministic Matrix (`V121_ALL_OFFLINE_ARMS × V121_DEFAULT_BUDGETS`, zero LLM cost):**
   - All `18` registered arms × `5` budgets (`500`, `1000`, `2000`, `4000`, `8000`) × `80` tasks = **`7,200` runs** (+ paired HiGHS MILP oracle on strict instances with $|C_{\text{ext}}| \le 150$).
4. **Multi-Turn Live Cache Study (`A6_no_tz_reserve`, `A7_turn1_direct_zone1`):**
   - Separate secondary multi-turn session study per `research/37` §3 & `research/28` §28 (not mixed into the single-turn `640`-run core matrix).

---

## 2. Complete 18-Arm Traceability Table

| Experiment arm | Frozen protocol requirement (`research/37` §3) | Live/offline classification | Tasks per arm | Planned runs (Live Core / Staged Live / Offline) | Implementation |
|---|---|---|---:|---:|---|
| `naive_file_scan` | Sequential symbol scan baseline up to `B` | Offline-only | 80 | `0` / `0` / `400` | `baselines.py:240-263` (`run_arm`), `agent.py:216` |
| `bm25_flat` | Flat lexical BM25 Tier-3 packing baseline | **Live Core** + Offline | 80 | **`160`** / `0` / `400` | `baselines.py:213-238` (`run_arm`), `orchestrator.py:45` |
| `aider_repomap_style` | Fixed-seed PPR Tier-2 binary-search map baseline | **Live Core** + Offline | 80 | **`160`** / `0` / `400` | `baselines.py:185-211` (`run_arm`), `orchestrator.py:46` |
| `pacms_flat_submodular` | Submodular coverage without mandatory bundling | Offline-only | 80 | `0` / `0` / `400` | `baselines.py:140-183` (`run_arm`), `agent.py:216` |
| `graphify_bfs_style` | Clean-room depth-2 BFS + `4*B` char heuristic | Offline-only | 80 | `0` / `0` / `400` | `baselines.py:265-303` (`run_arm`), `agent.py:216` |
| `adco_v1_1` | Frozen ADCO v1.1 reference (`oop=False`) | **Live Core** + Offline | 80 | **`160`** / `0` / `400` | `baselines.py:87-102` (`adco_v1_1_fresh`), `orchestrator.py:47` |
| `adco_v1_1_oop` | Graph-held-constant control (v1.1 on OOP graph) | Offline (+ optional live control) | 80 | `0` / `0` / `400` | `v121_harness.py:464-475`, `agent.py:213-224` |
| `adco_v1_2_1` | Reference ADCO v1.2.1 (`oop=True`, all defaults) | **Live Core** + Offline | 80 | **`160`** / `0` / `400` | `adco_v121/assembly.py`, `orchestrator.py:48` |
| `A0_no_oop_res` | Single-factor ablation: `enable_oop_resolution=False` | Offline + **Staged Live (`B=2000`)** | 80 | `0` / **`80`** / `400` | `v121_harness.py:128-129`, `orchestrator.py:53` |
| `A1_v11_fidelity` | Single-factor ablation: frozen v1.1 $\eta_{1.1}$ | Offline + **Staged Live (`B=2000`)** | 80 | `0` / **`80`** / `400` | `v121_harness.py:130-138`, `orchestrator.py:54` |
| `A2a_restore_mod` | Single-factor ablation: restore `MODULE` in $M_{1.2}$ | Offline-only | 80 | `0` / `0` / `400` | `v121_harness.py:139-140`, `agent.py:160` |
| `A2b_full_cls_t2` | Single-factor ablation: full method-list class T2 | Offline + **Staged Live (`B=2000`)** | 80 | `0` / **`80`** / `400` | `v121_harness.py:141-142`, `orchestrator.py:55` |
| `A3_no_ppr_damp` | Single-factor ablation: $\gamma_{\text{mod}}=\gamma_{\text{cls}}=1.0$ | Offline-only | 80 | `0` / `0` / `400` | `v121_harness.py:143-144`, `agent.py:160` |
| `A4a_allow_imp_t3` | Single-factor ablation: allow `IMPORT` at Tier 3 | Offline-only | 80 | `0` / `0` / `400` | `v121_harness.py:145-146`, `agent.py:160` |
| `A4b_allow_stub_t3` | Single-factor ablation: allow `CONFIRMED_STUB` at T3 | Offline + **Staged Live (`B=2000`)** | 80 | `0` / **`80`** / `400` | `v121_harness.py:147-148`, `orchestrator.py:56` |
| `A5_no_anchor_regret` | Single-factor ablation: $\lambda_{\text{anchor}}=1.00$ | Offline + **Staged Live (`B=2000`)** | 80 | `0` / **`80`** / `400` | `v121_harness.py:149-150`, `orchestrator.py:57` |
| `A6_no_tz_reserve` | Single-factor ablation: disable Two-Zone reserve | Offline + Multi-Turn Study | 80 | `0` / `0` / `400` | `v121_harness.py:151-152`, `agent.py:173` |
| `A7_turn1_direct_zone1` | Multi-turn ablation: Turn-1 direct Zone-1 emission | Offline + Multi-Turn Study | 80 | `0` / `0` / `400` | `v121_harness.py:153-154`, `agent.py:173` |
| **TOTAL (18 Arms)** | **All 18 arms registered verbatim** | **4 Core / 5 Staged / 18 Offline** | **80** | **`640` / `400` / `7,200`** | **100% matched (`build_paired_schedule`)** |

---

## 3. Verification Checks Performed

All seven reconciliation checks executed directly against `load_and_validate_manifest("research/datasets/phase_4_dataset_manifest.json")` and `build_paired_schedule(...)`:

1. **Every required live core arm included:** `LIVE_CORE_ARMS == ("bm25_flat", "aider_repomap_style", "adco_v1_1", "adco_v1_2_1")` — **PASS**.
2. **No required arm omitted:** All `18` registered arms exist in `V121_ALL_OFFLINE_ARMS`, all `4` core arms in `LIVE_CORE_ARMS`, all `5` staged live ablations in `STAGED_LIVE_ABLATION_ARMS` (added as an explicit read-only constant in `orchestrator.py` during Stage 4.4B.1 so staged ablation runs cannot drift) — **PASS**.
3. **Zero duplicated runs:** `len(schedule) == len(set(p.run_key for p in schedule))` verified for Core (`640`), Staged Ablations (`400`), and Offline (`7,200`) — **PASS**.
4. **Offline-only arms excluded from default live core runs:** Confirmed — **PASS**.
5. **Ablations match frozen protocol definitions:** Every `ablation_config_for_arm(arm)` parameter verified against `research/37` §3 — **PASS**.
6. **Task-level pairing preserved:** Every single one of the `80` tasks appears exactly `8` times (`4 arms × 2 budgets`) in the Core schedule and `5` times (`5 ablations × 1 budget`) in the Staged Ablation schedule — **PASS**.
7. **Deterministic ordering:** Two independent calls to `build_paired_schedule(..., seed=42)` produced byte-for-byte identical tuples — **PASS**.
