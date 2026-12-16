# GraphLox Offline Benchmark Report (`offline_10task_eval`)

- **Tokenizer:** `tiktoken:0.14.0:cl100k_base`
- **Budgets:** `[400, 1000]`
- **Seed:** `42`
- **Repo-disjoint splits verified:** `True`
- **Live-LLM metrics:** `not_run_offline` (no paid model API calls executed)

| Arm | Runs | Mean Tokens | Budget Compliance | Mean P | Mean R | Mean F1 | Dep. Completeness | Missing Mand. Deps | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_file_scan` | 20 | 690.1 | 100.0% | 0.026 | 0.150 | 0.044 | 7.1% | 209 | 1.56 |
| `bm25_flat` | 20 | 686.2 | 100.0% | 0.282 | 0.475 | 0.302 | 19.0% | 157 | 17.63 |
| `aider_repomap_style` | 20 | 621.5 | 100.0% | 0.253 | 0.650 | 0.347 | 100.0% | 0 | 5.03 |
| `pacms_flat_submodular` | 20 | 690.5 | 100.0% | 0.112 | 0.625 | 0.186 | 15.7% | 190 | 81.51 |
| `graphify_bfs_style` | 20 | 637.2 | 50.0% | 0.337 | 0.850 | 0.438 | 100.0% | 0 | 1.34 |
| `adco_v1_1_fresh` | 20 | 660.6 | 100.0% | 0.133 | 0.650 | 0.217 | 74.8% | 9 | 1027.77 |
| `adco_v1_1_two_zone` | 20 | 659.1 | 100.0% | 0.141 | 0.650 | 0.226 | 79.8% | 8 | 1047.47 |
| `adco_ablation_no_ppr` | 20 | 660.5 | 100.0% | 0.109 | 0.650 | 0.184 | 84.6% | 8 | 1253.83 |
| `adco_ablation_no_bundling` | 20 | 690.5 | 100.0% | 0.112 | 0.625 | 0.186 | 15.7% | 190 | 81.87 |
| `milp_oracle` | 20 | 680.6 | 100.0% | 0.148 | 0.750 | 0.243 | 100.0% | 0 | 178.49 |

## Notes
- Offline deterministic evaluation: live LLM metrics (resolve rate, test pass rate, provider cache-read tokens, billed USD) are recorded as None/not_run_offline.
- graphify_bfs_style is a clean-room BFS + char_budget simulation; no upstream Graphify source code is copied or imported.
