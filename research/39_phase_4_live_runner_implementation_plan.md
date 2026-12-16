# 39 — Phase 4.4A Live Evaluation Runner Architecture & Implementation Plan

> **Stage:** 4.4A.1 — Architecture Design & Implementation Plan  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Authoritative Protocol:** [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md)  
> **Readiness Audit Basis:** [34_phase_4_evaluation_readiness_audit.md](34_phase_4_evaluation_readiness_audit.md) (`R4-01`–`R4-04`)  
> **Model Provisioning Basis:** [36_phase_4_model_provisioning_report.md](36_phase_4_model_provisioning_report.md)  
> **Date:** 2026-12-15

---

## 1. Architectural Isolation & Preservation Boundary

To ensure zero behavioral drift in GraphLox's research algorithms:
- **Completely Isolated Package:** All live evaluation runner infrastructure lives under `src/graphlox/live_eval/`.
- **Zero Edits to Frozen Packages:** `src/graphlox/optimization/` (ADCO v1.1), `src/graphlox/adco_v121/` (ADCO v1.2.1), `src/graphlox/benchmarks/v121_harness.py`, `src/graphlox/benchmarks/baselines.py`, all frozen specifications (`15`, `16`, `28`–`38`), `research/datasets/phase_4_dataset_manifest.json`, historical results, and `/Users/muhammedmidlaj/Desktop/graphify-upstream` remain **100% unmodified**.
- **Read-Only Reuse:** The runner delegates context extraction directly to existing `run_arm` (`baselines.py`), `ADCOv121Assembler`, `ablation_config_for_arm`, and `TiktokenTokenizer` without duplicating or altering any retrieval or optimization logic.

---

## 2. Exact Mapping of Readiness Audit Requirements (`R4-01`–`R4-04`)

Retrieved verbatim from [34_phase_4_evaluation_readiness_audit.md](34_phase_4_evaluation_readiness_audit.md) §4:

| Audit ID | Original Audit Requirement | Target Module(s) | Exact Implementation Design |
|---|---|---|---|
| **R4-01** | `validate_dataset_split` checks directory basename only, not known dev `repo_snapshot_sha256` hashes. Add snapshot-hash blocklist check alongside basename check. | `live_eval/dataset.py` | Dual blocklist enforcing BOTH canonical dev repo names AND known dev repository tree SHA-256 digests (`KNOWN_DEV_SNAPSHOT_SHA256S`, populated from `manifest_18task_4repo.json` & live dev checks), rejecting any renamed copy of a dev repo under `HELD_OUT_PRIMARY_TEST`. |
| **R4-02** | `V121OfflineReport` does not yet embed `uv.lock` SHA-256 and package versions (`tiktoken`, `scipy`, `tree-sitter`). Record full dependency/lockfile manifest per Spec 28 §32. | `live_eval/reproducibility.py`, `live_eval/schema.py` | `ReproducibilityMetadata` records `manifest_sha256`, `repo_snapshot_sha256`, `base_commit`, `graphlox_revision`, `python_version`, `uv_lock_sha256`, `package_versions` (`tiktoken`, `scipy`, `tree-sitter`, `networkx`), `runner_version`, `os_platform`, `machine_arch`, and UTC `execution_timestamp`. |
| **R4-03** | Offline harness lacks per-run `run_status` (`completed`/`failed`/`timeout`/`incomplete`) and exception capture. Wrap every Stage 4.4 run in structured status/error/timeout logging so failed runs are never dropped. | `live_eval/schema.py`, `live_eval/store.py`, `live_eval/orchestrator.py` | Explicit `RunStatus` enum (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `TIMED_OUT`, `INFRASTRUCTURE_ERROR`, `CANCELLED`) + `FailureCategory` + `attempt_id`. Every run persists atomically (including failures/timeouts); retries create a new `attempt_id` and NEVER overwrite earlier attempts. |
| **R4-04** | No live LLM execution loop, test-container validation runner, ContextBench `usage-drop`, or provider cache/billed-cost accounting inside `v121_harness.py`. | `live_eval/providers.py`, `live_eval/agent.py`, `live_eval/docker_runner.py`, `live_eval/schema.py` | Provider-neutral model abstraction (`AnthropicMessagesProvider`, `OpenAIChatProvider`, `OllamaLocalProvider`), consistent `AgentRunner` separating retrieved / read / model-visible / modified files without token double-counting, honest `usage_drop` (`None` when unavailable), `SubprocessDockerRunner` with container cleanup, and `ProviderUsage` using `None` (never `0`) for unavailable cache or cost fields. |

---

## 3. Component Architecture (11 Separated Responsibilities)

```text
phase_4_dataset_manifest.json + Local Checkouts
   │
   ▼
[1-2] live_eval/dataset.py         Manifest validation, SHA-256 verification,
      live_eval/reproducibility.py deterministic tree hashing, R4-01 dev-hash guard,
                                   R4-02 uv.lock & package-version metadata
   │
   ▼
[3-4] live_eval/agent.py           ArmContextExtractor (delegates unchanged to
      (Context + Agent Execution)  v1.1 / v1.2.1 / A0-A7 / baselines), frozen prompt,
                                   read-only tool tracking, patch & usage_drop capture
   │
   ├──► [5] live_eval/providers.py Provider-neutral API (Anthropic / OpenAI / Ollama),
   │                               env-only credentials, CredentialRedactor, rate-limit
   │                               & timeout handling, null-safe usage/cache/cost
   │
   ├──► [6-8] live_eval/docker_runner.py  SWE-bench Docker daemon check, isolated per-task
   │                                      containers, patch apply, test command execution,
   │                                      guaranteed cleanup, infra vs agent failure split
   │
   ├──► [9-10] live_eval/schema.py  Versioned immutable LiveRunRecord (JSON null for
   │           live_eval/store.py   unavailable telemetry), atomic os.replace JSONL +
   │                                separate raw-output/log artifacts, attempt preservation
   │
   └──► [11] live_eval/orchestrator.py  Paired deterministic scheduling (seed=42),
             cli.py (`graphlox eval`)   concurrency, pacing, resume, duplicate prevention,
                                        preflight report, --dry-run, --confirm-held-out
```

---

## 4. Deterministic Repository Tree Hashing Specification (Stage 4.4A.2)

`compute_repository_tree_sha256(repo_root)`:
- **Included files:** All regular files under `repo_root` (source `.py`, configs, tests, docs, build specs) traversed in strict lexicographical POSIX relative-path order.
- **Excluded directories (strictly VCS/runtime/cache noise only — never excluding source or test files):** `.git`, `.hg`, `.svn`, `.graphlox`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.venv`, `venv`, `node_modules`, `.eggs`.
- **Excluded files:** `.DS_Store`, `*.pyc`, `*.pyo`.
- **Hash construction:** `SHA-256` streaming `relative_posix_path.encode("utf-8") + b"\x00" + str(len(raw_bytes)).encode("ascii") + b"\x00" + raw_bytes + b"\x00"`.
- **Integrity Rule:** Never substitutes `manifest_sha256` for `repo_snapshot_sha256` and never invents a snapshot hash if the checkout directory is missing or unreadable.

---

## 5. Security & Credential Protection Rules

1. API keys are read exclusively from environment variables (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`).
2. `CredentialRedactor` strips exact active secret values AND common key prefixes (`sk-ant-...`, `sk-...`, `AIza...`, `Bearer ...`) from all logs, error messages, exception traces, and serialized artifacts.
3. Missing credentials trigger an explicit preflight error (`AuthenticationError`) — never silently falling back to a local or weaker model.
4. Held-out execution is **always blocked** unless the caller explicitly passes `confirm_held_out=True` (CLI `--confirm-held-out`), and dry-run never invokes models or Docker.
