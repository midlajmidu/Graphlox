# 08 — Experimental Design

> **Status:** Controlled Experimental Protocol (Provisional)

To ensure fair, scientifically valid comparisons across all baselines and GraphLox variants, experiments will adhere to the following controls:

## 1. Identical Repository Snapshots
- Every baseline and experimental run must execute against the exact same pinned Git commit of each target repository.

## 2. Identical Tasks
- All arms must be evaluated on the exact same task prompts and issue descriptions.

## 3. Same Model and Settings
- Underlying LLM(s), temperature, max-turn limits, and system prompts (outside of context-retrieval tool descriptions) must be held constant across arms.

## 4. Equal Token Budgets Where Applicable
- When evaluating budget-constrained retrieval, all compared methods must operate under equivalent per-turn or per-task token ceilings.

## 5. Repeated Runs
- Stochastic agent runs will be repeated across multiple seeds/trials to measure variance and stability.

## 6. Ablation Studies
- Planned ablations include disabling task-aware ranking, disabling adaptive expansion, and varying token budgets.

## 7. Statistical Evaluation
- Report mean, variance/standard deviation, and appropriate statistical significance tests rather than single-run point estimates.

## 8. Reproducibility
- Log all configurations, environment versions, random seeds, and raw trajectories in `experiments/results/` (excluded from Git if large, with summary tables committed).
