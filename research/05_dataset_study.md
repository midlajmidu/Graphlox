# 05 — Dataset Study

This document tracks candidate benchmarks for evaluating GraphLox and defines the selection criteria.

## 1. Candidate Datasets

1. **SWE-bench** (and subsets such as SWE-bench Lite / Verified)
2. **ContextBench**
3. **RepoBench**

## 2. Dataset Selection Criteria

Each candidate dataset will be evaluated against the following criteria before final selection:

- **License:** Permissive terms allowing academic benchmarking and reproducible evaluation.
- **Repository availability:** Publicly accessible repository snapshots with pinned commits.
- **Task format:** Clear problem descriptions, ground-truth patches, or context-retrieval targets.
- **Languages:** Primarily Python initially, with potential for multi-language evaluation later.
- **Evaluation harness:** Availability of deterministic, containerized, or scripted test execution.
- **Reproducibility:** Ability to run identical tasks repeatedly across baselines.
- **Suitability for context optimization research:** Whether tasks require multi-file reasoning where context selection meaningfully impacts token usage and success.

## 3. Evaluation Status

- **SWE-bench:** *Pending detailed audit.*
- **ContextBench:** *Pending detailed audit.*
- **RepoBench:** *Pending detailed audit.*
