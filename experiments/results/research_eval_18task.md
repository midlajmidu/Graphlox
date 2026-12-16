# GraphLox Offline Benchmark Report (`research_eval_18task`)

- **Tokenizer:** `tiktoken:0.14.0:cl100k_base`
- **Budgets:** `[400, 1000, 2000]`
- **Seed:** `42`
- **Repo-disjoint splits verified:** `True`
- **Live-LLM metrics:** `not_run_offline` (no paid model API calls executed)

| Arm | Runs | Mean Tokens | Budget Compliance | Mean P | Mean R | Mean F1 | Dep. Completeness | Missing Mand. Deps | Mean Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_file_scan` | 54 | 1120.1 | 100.0% | 0.028 | 0.176 | 0.048 | 16.5% | 700 | 2.32 |
| `bm25_flat` | 54 | 1118.4 | 100.0% | 0.276 | 0.728 | 0.351 | 31.6% | 459 | 7.83 |
| `aider_repomap_style` | 54 | 1049.3 | 100.0% | 0.217 | 0.741 | 0.314 | 100.0% | 0 | 3.79 |
| `pacms_flat_submodular` | 54 | 1117.6 | 100.0% | 0.129 | 0.802 | 0.216 | 25.5% | 643 | 94.58 |
| `graphify_bfs_style` | 54 | 770.2 | 57.4% | 0.299 | 0.880 | 0.413 | 100.0% | 0 | 2.14 |
| `adco_v1_1_fresh` | 54 | 985.1 | 100.0% | 0.157 | 0.806 | 0.252 | 87.7% | 17 | 842.16 |
| `adco_v1_1_two_zone` | 54 | 989.3 | 100.0% | 0.163 | 0.806 | 0.258 | 91.4% | 15 | 827.28 |
| `adco_ablation_no_ppr` | 54 | 1030.7 | 100.0% | 0.133 | 0.830 | 0.222 | 89.6% | 19 | 1028.69 |
| `adco_ablation_no_bundling` | 54 | 1117.6 | 100.0% | 0.129 | 0.802 | 0.216 | 25.5% | 643 | 91.59 |
| `milp_oracle` | 54 | 1098.2 | 100.0% | 0.156 | 0.846 | 0.255 | 100.0% | 0 | 189.78 |

## Notes
- Offline deterministic evaluation: live LLM metrics (resolve rate, test pass rate, provider cache-read tokens, billed USD) are recorded as None/not_run_offline.
- graphify_bfs_style is a clean-room BFS + char_budget simulation; no upstream Graphify source code is copied or imported.
