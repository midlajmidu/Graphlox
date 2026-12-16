# 40 — Phase 4.4A Live Evaluation Runner Implementation Report

> **Phase:** 4.4A — Live Evaluation Runner Infrastructure Implementation  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Architecture Plan:** [39_phase_4_live_runner_implementation_plan.md](39_phase_4_live_runner_implementation_plan.md)  
> **Authoritative Protocol:** [37_phase_4_preregistered_experiment_protocol.md](37_phase_4_preregistered_experiment_protocol.md)  
> **Date:** 2026-12-15  
> **Phase 4.4A Acceptance Verdict:** **`PASS`** *(All infrastructure requirements and `R4-01`–`R4-04` implemented & verified with mocked unit/integration tests; real external API/Docker execution clearly distinguished as pending external prerequisites)*

---

## 1. Executive Summary

Phase 4.4A implemented GraphLox's isolated Phase 4 live evaluation runner package (`src/graphlox/live_eval/`) and CLI integration (`graphlox eval ...`) without touching a single line of frozen ADCO v1.1 (`src/graphlox/optimization/`), frozen ADCO v1.2.1 (`src/graphlox/adco_v121/`), existing offline benchmark harnesses (`v121_harness.py`, `baselines.py`), frozen research documents, historical experiment results, or upstream Graphify (`27692ddc`).

- **Test Suite:** `112 passed`, `0 failed` (`101` pre-existing tests + `11` new comprehensive mocked unit/integration tests across 3 test suites; `89%` overall package coverage across `9,834` statements).
- **Static Quality Gates:** `ruff check .` (exit `0`), `ruff format --check .` (`206 files already formatted`, exit `0`), `mypy src/graphlox` (`Success: no issues found in 81 source files`, exit `0`).
- **Real Manifest Dry-Run Verification:** `uv run graphlox eval dry-run` validated the frozen 80-task / 12-repo manifest (`SHA-256: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`, `640` planned core runs) cleanly with `attempted=0` (zero API or Docker calls) and reported exact missing external prerequisites (`ANTHROPIC_API_KEY`, Docker daemon, local checkouts).

---

## 2. R4-01 Through R4-04 Traceability Matrix

| Audit ID | Requirement (`research/34` §4) | Implementation Module(s) | Automated Test Verification |
|---|---|---|---|
| **R4-01** | Dual development-repo leakage guard checking BOTH directory/repo name AND known dev `repo_snapshot_sha256` hashes so renamed copies cannot enter `HELD_OUT_PRIMARY_TEST`. | `src/graphlox/live_eval/dataset.py` (`KNOWN_DEV_SNAPSHOT_SHA256S`, `collect_live_dev_snapshot_hashes`, `load_and_validate_manifest`, `verify_task_snapshot`) | `test_dataset_and_reproducibility.py::test_snapshot_verification_missing_modified_and_renamed_dev_repo_r4_01` (copies `billing_demo` to `totally_innocent_unseen_name` and confirms rejection by snapshot SHA-256!) |
| **R4-02** | Embed `uv.lock` SHA-256, Git HEAD revision, Python version, runner version, OS/arch, and installed package versions (`tiktoken`, `scipy`, `tree-sitter`, `networkx`) on every run per Spec 28 §32. | `src/graphlox/live_eval/reproducibility.py` (`collect_reproducibility_metadata`, `compute_file_sha256`, `collect_package_versions`), `schema.py` (`ReproducibilityMetadata`) | `test_dataset_and_reproducibility.py::test_r4_02_reproducibility_metadata_captures_lockfile_and_packages` |
| **R4-03** | Explicit per-run status (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `TIMED_OUT`, `INFRASTRUCTURE_ERROR`, `CANCELLED`), timeout/exception capture, and immutable attempt preservation across retries. | `src/graphlox/live_eval/schema.py` (`RunStatus`, `FailureCategory`), `store.py` (`LiveEvalResultStore`), `orchestrator.py` (`_execute_item_with_retries`) | `test_docker_store_orchestrator_cli.py::test_orchestrator_dry_run_confirmation_retries_resume_concurrency_and_export` (verifies failed `att001` preserved alongside succeeded `att002`, duplicate `attempt_id` rejected) |
| **R4-04** | Provider-neutral live LLM runner, SWE-bench Docker test-container execution, strict retrieved/read/model-visible/modified file separation, honest ContextBench `usage_drop`, and null-safe cache/billed-cost telemetry (`None` when unavailable, never `0`). | `src/graphlox/live_eval/providers.py`, `agent.py`, `docker_runner.py`, `schema.py` (`ProviderUsage`, `AgentTelemetry`, `ValidationTelemetry`) | `test_providers_and_agent.py` (Anthropic/OpenAI mocked auth, streaming, 401/429/503/timeout, null cost & usage, `usage_drop`, file/token separation) + `test_docker_store_orchestrator_cli.py` (all 6 Docker states + cleanup) |

---

## 3. Architecture & Modules Created / Modified

### New Isolated Package (`src/graphlox/live_eval/`)
| Module | Responsibility |
|---|---|
| `src/graphlox/live_eval/schema.py` | Versioned schema (`4.4a.1`), `RunStatus`, `FailureCategory`, `DockerExecutionStatus`, `ReproducibilityMetadata`, `ModelMetadata`, `ProviderUsage`, `RetrievalTelemetry`, `AgentTelemetry`, `ValidationTelemetry`, `AttemptArtifactRefs`, `LiveRunRecord`, `PreflightReport`. |
| `src/graphlox/live_eval/dataset.py` | Strict manifest loader & SHA-256 verifier, deterministic tree hashing (`compute_repository_tree_sha256`), duplicate/unknown/modified/missing snapshot rejection, dual R4-01 dev-name + dev-hash guard. |
| `src/graphlox/live_eval/reproducibility.py` | R4-02 collector (`uv.lock` SHA-256, Git HEAD, Python version, tracked package versions, OS/arch, UTC timestamp). |
| `src/graphlox/live_eval/providers.py` | Provider-neutral interface (`AnthropicMessagesProvider`, `OpenAIChatProvider`, `OllamaLocalProvider`), env-only keys, `CredentialRedactor`, streaming callback, retryable error hierarchy (`AuthenticationError`, `RateLimitError` + `Retry-After`, `ProviderTimeoutError`, `ProviderUnavailableError`), zero silent fallback to weaker models. |
| `src/graphlox/live_eval/agent.py` | `ArmContextExtractor` (read-only delegation to all 18 preregistered arms), `AgentRunner` (identical frozen prompt & settings across arms), unified diff extraction, strict file/token separation, honest `usage_drop`. |
| `src/graphlox/live_eval/docker_runner.py` | `DockerExecutorInterface` & `SubprocessDockerRunner`: daemon preflight (`docker info`), isolated `--network none` per-task containers with `--memory`/`--cpus` limits, guaranteed `finally: docker rm -f` cleanup, exact infra-vs-agent failure separation. |
| `src/graphlox/live_eval/store.py` | Thread-safe atomic (`mkstemp` + `fsync` + `os.replace`) JSONL + separate per-attempt raw-artifact store, immutable retry attempt preservation, resume index, duplicate-run prevention, JSON/CSV summary export. |
| `src/graphlox/live_eval/orchestrator.py` | Deterministic paired task-arm permutation (`seed=42`), concurrency (`ThreadPoolExecutor`), rate-limit pacing, preflight report, `--dry-run`, mandatory `confirm_held_out=True` gate, resume. |
| `src/graphlox/live_eval/__init__.py` | Public exports for the `live_eval` package. |

### Modified Existing Files (Additive CLI Only)
- `src/graphlox/cli.py`: Added `graphlox eval <action>` subcommand group (`preflight`, `validate-manifest`, `verify-snapshots`, `check-provider`, `check-docker`, `plan`, `dry-run`, `run`, `resume`, `export-summary`). Existing CLI subcommands remain unchanged.

### New Test Suites (`tests/unit/live_eval/`)
- `tests/unit/live_eval/test_dataset_and_reproducibility.py`
- `tests/unit/live_eval/test_providers_and_agent.py`
- `tests/unit/live_eval/test_docker_store_orchestrator_cli.py`

---

## 4. Security & Reproducibility Controls

- **Credential Isolation:** API keys are read strictly from environment variables (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`). `CredentialRedactor` strips exact active keys and standard secret prefixes (`sk-ant-...`, `sk-...`, `AIza...`, `Bearer ...`) from HTTP error messages, persisted JSONL lines, and raw artifact files.
- **No Silent Degradation:** Missing credentials fail preflight immediately (`AuthenticationError`); the runner never falls back to a weaker local model.
- **Accidental Held-Out Run Protection:** Executing against `HELD_OUT_PRIMARY_TEST` raises `HeldOutConfirmationError` unless `--confirm-held-out` (`confirm_held_out=True`) is explicitly supplied.
- **Honest Telemetry:** Unavailable usage, cache-read, cache-creation, billed-cost, or `usage_drop` metrics are serialized strictly as JSON `null` (`None`), never `0`.

---

## 5. Verification Boundary: Mocked vs. Live External Integration

| Capability | Verified via Mocked Unit/Integration Tests? | Verified Against Live External Service? | Notes |
|---|---|---|---|
| Manifest & R4-01/R4-02 validation | **YES** (against real frozen 80-task manifest & local dev repos) | **YES** (local filesystem) | Real `phase_4_dataset_manifest.json` validated (`80` tasks, `12` repos). |
| Anthropic / OpenAI / Ollama provider logic | **YES** (mocked HTTP 200/401/429/503/timeout & streaming) | **NO (External Blocker)** | `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` unset; zero paid API calls executed. |
| Docker SWE-bench container runner | **YES** (mocked `docker info`, `run`, `rm -f`, rc `0/1/99/125`, timeout) | **NO (External Blocker)** | Local Docker daemon is offline (`DOCKER_NOT_RUNNING`). |
| Orchestrator dry-run / preflight / atomic store / resume | **YES** (unit tests + live CLI `dry-run` on 80-task manifest) | **YES** (local dry-run) | `640` planned core runs validated with `attempted=0`. |

---

## 6. Preservation Verification (100% Unchanged)

- **Git `HEAD`:** `5bd9499147f68ab534d4becd066432fd50bc0c75` (zero commits created).
- **Graphify Upstream:** `27692ddcecec0e183315329e8f418a7c1ff62244` (clean, untouched).
- **All 25 Protected Files Verified Bit-for-Bit Identical (SHA-256 Match):**
  - All 7 files in `src/graphlox/optimization/*.py` (frozen ADCO v1.1)
  - All 9 files in `src/graphlox/adco_v121/*.py` (frozen ADCO v1.2.1)
  - `src/graphlox/benchmarks/v121_harness.py` & `src/graphlox/benchmarks/baselines.py`
  - `research/28_adco_v1_2_1_specification.md`, `research/34`–`38`, and `research/datasets/phase_4_dataset_manifest.json`

---

## 7. Exact Commands for Preflight, Dry-Run, and Authorized Held-Out Execution

### Preflight & Dry-Run (Safe Today — Zero API Calls, Zero Docker Runs)
```bash
uv run graphlox eval validate-manifest --manifest research/datasets/phase_4_dataset_manifest.json
uv run graphlox eval check-provider --provider anthropic
uv run graphlox eval check-docker
uv run graphlox eval plan --manifest research/datasets/phase_4_dataset_manifest.json
uv run graphlox eval dry-run --manifest research/datasets/phase_4_dataset_manifest.json --provider anthropic
```

### Authorized Held-Out Execution (Only After Docker + Snapshots + API Key Are Ready)
```bash
export ANTHROPIC_API_KEY="<your-key>"  # or export OPENAI_API_KEY="<your-key>"
uv run graphlox eval verify-snapshots \
  --manifest research/datasets/phase_4_dataset_manifest.json \
  --snapshots-dir /path/to/swebench_checkouts

uv run graphlox eval preflight \
  --manifest research/datasets/phase_4_dataset_manifest.json \
  --snapshots-dir /path/to/swebench_checkouts \
  --provider anthropic \
  --model claude-sonnet-4-20250514

uv run graphlox eval run \
  --manifest research/datasets/phase_4_dataset_manifest.json \
  --manifest-sha256 feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a \
  --snapshots-dir /path/to/swebench_checkouts \
  --provider anthropic \
  --model claude-sonnet-4-20250514 \
  --experiment-id phase4_held_out_core_v1 \
  --confirm-held-out

# Resume safely after interruption or export summary:
uv run graphlox eval resume --experiment-id phase4_held_out_core_v1 --snapshots-dir /path/to/swebench_checkouts --confirm-held-out
uv run graphlox eval export-summary --experiment-id phase4_held_out_core_v1 --format csv
```
