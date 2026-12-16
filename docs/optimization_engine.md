# ADCO v1.1 Optimization Engine (`Phase 1.6`)

> **Specification Compliance:** This implementation strictly follows the frozen **ADCO v1.1** specification (`research/15_adco_v1_1_specification.md`) and Phase 0.5.1 consistency audit (`research/16_adco_v1_1_final_consistency_audit.md`).

## 1. Architecture (`src/graphlox/optimization/`)
- **`config.py` (`ADCOConfig`):** Explicit weights (`w_rel`, `w_dep`, `w_cov`), task-conditioned strictly increasing tier fidelities $\eta(\ell, \kappa)$, stopping thresholds (`gamma_cov`, `epsilon_util`, `max_iterations`, `max_depth`), and BPE working-margin ratio (`0.02`).
- **`objective.py` (`ADCOObjectiveEvaluator`):** Single authoritative evaluator computing $F(S) = \sum_{v:S(v)>0} u(v, S(v)) + w_{\text{cov}} \cdot \text{Cov}_{\text{match}}(S, \mathcal{R})$ and exact marginal gain $\Delta F(\mathcal{B} \mid S) = F(S \oplus \mathcal{B}) - F(S)$ with zero tier-upgrade double-counting. Preserves dual `matchable_coverage` vs. `total_coverage`.
- **`bundles.py`:** Strictly 1-hop `Tier 3 -> Tier 2` mandatory dependency bundles (enclosing class/module, local imports, direct 1-hop calls, inheritance contracts; Tier 2 never cascades), hard span-containment deduplication ($x_{u,3} + x_{v,3} \le 1$), and 3-step graceful degradation with explicit `[DEPENDENCY_OMITTED: v -> u (budget)]` notices.
- **`tokenizer.py` (`TiktokenTokenizer`, `MemoizedBlockTokenizer`):** Deterministic local BPE counting with `(content_hash, tier)` memoization, newline-isolated delimiters (`\n---\n`), working budget $B_{\text{work}} = B - c_{\text{header}} - \lceil 0.02 B \rceil$, and complete-render verification.
- **`engine.py` (`ADCOOptimizer`):** Bundle-aware marginal density greedy ($\Delta F / \Delta c$) with deterministic tie-breaking `(-density, -delta_F, cost, symbol_id, tier)`, best-of-two / Tier-3 seed anchor safeguard comparing $F(S_{\text{greedy}})$ vs. $F(S_{\text{single}})$, all 4 explicit stopping conditions (including `has_code_tier3`), and authoritative `Tok(Render(S, E_S)) <= B` 6-step fallback cascade.
- **`milp_oracle.py` (`solve_adco_milp_oracle`):** Optional offline HiGHS MILP oracle (`scipy.optimize.milp`) over $|C| \le 100$ using continuous $p_{r,v,\ell} \in [0, 1]$ exact $\max$-coverage linearization and $q_e \in [0, 1]$ edge-token linearization. Core GraphLox runs without SciPy.

## 2. Scope Boundary & Known Limitations
- **Phase 1.7 deferred:** Two-Zone Stable Prefix + Dynamic Delta session assembly, cross-turn prefix persistence, and prompt-cache measurement are intentionally excluded from Phase 1.6.
- No worst-case $(1 - 1/e)$ approximation guarantee is claimed for greedy selection under mandatory dependency constraints (use the optional offline MILP oracle to measure empirical optimality gaps on small pools).
