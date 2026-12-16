# Reproducibility Guide

GraphLox is engineered for deterministic, repeatable academic and software-engineering experiments.

## 1. Environment & Dependency Pinning
- **Python:** `>=3.12` (verified on CPython `3.12.11`).
- **Lockfile:** Exact transitive dependency versions are locked in `uv.lock`.
- **Clean reproducible install:**
  ```bash
  uv sync --frozen --extra dev
  # Optional offline MILP oracle (SciPy / HiGHS):
  uv sync --frozen --extra dev --extra experiments
  ```

## 2. Determinism Invariants
- **Parsing & Graph:** Sorted repository paths, line-independent SHA-256 `symbol_id`s, deduplicated canonical relationships, atomic SQLite + sorted JSON serialization.
- **Candidate Intelligence (`UDD-2`):** Strictly deterministic non-LLM requirement extraction, normalized BM25/trigram scoring, fixed-seed Personalized PageRank anchored on $C_0$, deterministic tie-breaking.
- **ADCO v1.1 Optimization:** Deterministic tie-break key `(-density, -delta_F, cost, symbol_id, tier)`, memoized `(content_hash, tier)` BPE counting via pinned `tiktoken` encoding (`cl100k_base`), authoritative final `Tok(Render) <= B` verification.
- **Context Assembly (`UDD-1`):** Canonical SHA-256 `block_id`, `ZonePayload.content_hash`, `AssembledContext.context_hash`, and key-sorted JSON (`schema_version = "1.0"`). Zero wall-clock timestamps inside canonical hashes or rendered prompts.

## 3. Experimental Split & Artifact Controls
- Benchmark manifests verify repository-disjoint `calibration` vs. `test` splits (`verify_repo_disjoint_splits`).
- Every benchmark run records `run_id`, `seed`, `tokenizer_id`, `budgets`, `arms`, and `schema_version` in JSON, CSV, and Markdown artifacts under `experiments/results/`.
- Frozen algorithm specifications (`research/15_adco_v1_1_specification.md`, `research/16_adco_v1_1_final_consistency_audit.md`) are never altered post-freeze.
