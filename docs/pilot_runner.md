# GraphLox Controlled Coding Experiment Runner (Pilot) — Architecture, Design & Runbook

> **Scope:** Standalone development pilot runner comparing **Arm A (Baseline)** vs. **Arm B (GraphLox ADCO v1.2.1)** under a controlled multi-turn coding-agent loop.  
> **Non-Research-Validation Notice:** This is a development pilot tool, **NOT** the formal Phase 4 held-out evaluation. Pilot results over small manually crafted tasks must not be used to claim scientific superiority.

---

## 1. Stage 1 Infrastructure Audit (Reused vs. New)

An audit of `src/graphlox/live_eval/`, `src/graphlox/adco_v121/`, `src/graphlox/cli.py`, and existing persistence/tokenization packages determined:

| Capability | Existing Infrastructure | Pilot Strategy |
|---|---|---|
| **ADCO v1.2.1 context generation & rendering** | `extract_python_repository`, `build_code_graph(..., enable_oop_resolution=True)`, `generate_candidates_v121`, `ADCOv121Assembler`, `TiktokenTokenizer` | **Reused read-only** via `src/graphlox/pilot/context.py`. Zero edits to frozen ADCO v1.1 or v1.2.1. |
| **Credential redaction & run status enums** | `live_eval.providers.CredentialRedactor`, `live_eval.schema.RunStatus`, `live_eval.store._atomic_write_text` | **Reused directly**; `PilotCredentialRedactor` extends `CredentialRedactor` for Langfuse (`pk-lf-`, `sk-lf-`) and OpenRouter keys. |
| **CLI entry point** | `src/graphlox/cli.py` (`graphlox`) | **Extended additively** with `graphlox pilot <action>`. Existing subcommands and `adco_v1_1` default untouched. |
| **Multi-turn tool-calling agent loop** | Missing (`live_eval.agent.AgentRunner` is frozen single-turn unified-diff SWE-bench execution) | **Implemented isolated** in `src/graphlox/pilot/agent.py` & `tools.py`. |
| **LiteLLM Python SDK provider** | Missing (`live_eval.providers` uses stdlib `urllib` without tool calling) | **Implemented isolated** in `src/graphlox/pilot/provider.py` with dynamic `importlib` loading and mock injection. |
| **Optional Langfuse observability** | Missing | **Implemented isolated** in `src/graphlox/pilot/observability.py` (strictly optional, privacy-redacted by default). |
| **Git worktree isolation + JSONL/SQLite trace store + side-by-side comparison** | Missing | **Implemented isolated** in `workspace.py`, `store.py`, `evaluation.py`, `report.py`, and `runner.py`. |

---

## 2. Controlled Experiment Architecture

```
                         PilotExperimentConfig (JSON)
                    [Guard: rejects 80 Phase 4 held-out IDs
                     & rejects embedded API secrets]
                                      │
                                      ▼
                           PilotExperimentRunner
               ┌──────────────────────┴──────────────────────┐
               │ Clean Git Worktree A                        │ Clean Git Worktree B
               │ (same base commit,                          │ (same base commit,
               │  same tree SHA-256)                         │  same tree SHA-256)
               ▼                                             ▼
       Arm A: Baseline                              Arm B: GraphLox
       - NO GraphLox context                        - Run frozen ADCO v1.2.1
       - Same task, system prompt,                  - Save exact context, nodes,
         model config, tool schemas,                  tiers, spans & BPE tokens
         turn/tool limits                           - Inject exact context into Turn 1
               │                                             │
               └──────────────────────┬──────────────────────┘
                                      ▼
                     ControlledCodingAgent (identical loop)
                     - Pre-call snapshot of normalized messages & tools
                     - LiteLLMProvider (`litellm.completion` + `completion_cost`)
                     - WorkspaceToolset (`list_files`, `search_code`,
                       `read_file`, `edit_file`, `run_tests`)
                     - Optional LangfusePilotObserver (privacy-configurable)
                                      │
                                      ▼
              Post-Run Patch Capture + Automated Test Suite Evaluation
                                      │
                                      ▼
      Authoritative Store (`runs.jsonl` + `pilot.sqlite` + `artifacts/<attempt_id>/`)
                                      │
                                      ▼
          Side-by-Side Reports (`comparison_report.md` & `comparison_report.json`)
```

### Key Controlled-Design Guarantees

1. **Identical Experimental Conditions:** Both arms receive the exact same LiteLLM `model`, `temperature`, `top_p`, `max_tokens`, `seed`, `system_prompt`, `user_task`, OpenAI/LiteLLM `TOOL_DEFINITIONS`, `max_turns`, `max_tool_calls`, repository commit SHA, working-tree SHA-256, and post-run `test_command`.
2. **Clean Workspace Isolation:** For Git repositories, each arm runs in a fresh `git worktree add --detach` at `base_commit` (dirty/untracked files in the source repo never leak, and Arm A/Arm B cannot interfere). Non-Git fixtures fall back cleanly to `clean_copy` with pristine baseline diffing.
3. **Exact Pre-Call Request & Context Recording:**
   - Before every model call, `LiteLLMProvider.complete` deep-copies and stores exact normalized `messages` and `tool_definitions`, plus request/response UTC timestamps, latency, model identifier, finish reason, assistant output, and tool results supplied back to the model.
   - Arm B records `selected_nodes`, `selected_tiers`, `selected_spans` (file, line start/end, tier, source hash), `rendered_context`, `rendered_context_sha256`, and `initial_context_tokens` strictly separate from cumulative `total_model_input_tokens` across all turns.
   - Additional files accessed via tools after initial GraphLox context are recorded in `additional_files_accessed`.
4. **Honest Telemetry (`None` / JSON `null`):** Unavailable `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens`, or `cost_usd` remain strictly `null` (never fabricated as `0`). If any turn lacks a provider metric, the aggregated run total stays `null` while `calls_with_*` counts expose partial coverage.
5. **Authoritative Local Storage & Optional Langfuse:** `runs.jsonl`, `pilot.sqlite` (`experiments`, `runs`, `model_calls`, `tool_calls`), and `artifacts/<attempt_id>/` (`graphlox_context.txt`, `graphlox_context_metadata.json`, `model_calls.json`, `tool_traces.json`, `final.patch`, `test_stdout.log`, `test_stderr.log`) are always written atomically. Langfuse is completely optional and defaults to `capture_prompts_and_code: false` (replacing raw code/prompts with SHA-256 + length fingerprints).
6. **Resume & Duplicate Prevention:** Completed `(task_id, arm)` pairs are skipped when resuming (`--no-resume` forces fresh attempts with incremented `attempt_id`); duplicate `attempt_id` writes are rejected so retries never overwrite earlier attempts.

---

## 3. New and Modified Files

### New Package (`src/graphlox/pilot/`)
- `src/graphlox/pilot/__init__.py` — Public exports.
- `src/graphlox/pilot/schema.py` — Immutable configuration, telemetry, trace, and run record schemas.
- `src/graphlox/pilot/config.py` — JSON config loader enforcing held-out task rejection and zero embedded secrets.
- `src/graphlox/pilot/provider.py` — LiteLLM Python SDK abstraction, usage/cost extraction, and secret redaction.
- `src/graphlox/pilot/observability.py` — Optional Langfuse observer with configurable code-privacy redaction.
- `src/graphlox/pilot/workspace.py` — Clean git-worktree / clean-copy workspace isolation and patch capture.
- `src/graphlox/pilot/context.py` — Read-only ADCO v1.2.1 context generation and span extraction for Arm B.
- `src/graphlox/pilot/tools.py` — Sandboxed repository toolset (`list_files`, `search_code`, `read_file`, `edit_file`, `run_tests`).
- `src/graphlox/pilot/agent.py` — Controlled multi-turn coding-agent loop shared identically by Arm A & Arm B.
- `src/graphlox/pilot/evaluation.py` — Automated post-run test suite executor.
- `src/graphlox/pilot/store.py` — Atomic JSONL + SQLite + per-attempt artifact persistence store.
- `src/graphlox/pilot/report.py` — Side-by-side Markdown & JSON comparison report generator.
- `src/graphlox/pilot/runner.py` — Top-level `PilotExperimentRunner` orchestrator and preflight checks.

### Modified Existing Files (Additive Only)
- `src/graphlox/cli.py` — Added `graphlox pilot {validate-config,preflight,run,report}` subcommand group.

### Pilot Configuration, Templates, Mocked Examples & Tests
- `experiments/pilot/pilot_config.example.json` — Manual 3-task development pilot config targeting `pallets/itsdangerous` (disjoint from all 12 Phase 4 SWE-bench repos).
- `experiments/pilot/.env.pilot.example` — Environment variable template without credentials.
- `experiments/pilot/requirements-pilot.txt` — Optional `litellm` and `langfuse` dependency spec (keeps core `pyproject.toml` and `uv.lock` untouched).
- `experiments/pilot/mocked_example/pilot_mocked_demo_v1/` — Complete mocked example records (`runs.jsonl`, `pilot.sqlite`, `artifacts/...`, `comparison_report.md`, `comparison_report.json`) generated via mocked LiteLLM responses (zero paid API calls).
- `tests/unit/pilot/test_provider_observability_and_config.py` — Unit tests for LiteLLM usage/missing-usage handling, credential redaction, config safety guards, and optional Langfuse privacy controls.
- `tests/unit/pilot/test_pilot_runner_integration.py` — End-to-end mocked integration tests for Arm A vs Arm B isolation, exact ADCO v1.2.1 injection, trace persistence, patch capture, test evaluation, resume, failure/null handling, and CLI.
- `docs/pilot_runner.md` — This architecture, design, verification, and runbook document.

---

## 4. Required API Credentials & Configuration Before Running Real Experiments

**No real API calls have been executed.** Before running the first 3-task pilot against a commercial model provider, you must provision:

1. **LiteLLM Python SDK** (isolated from core `uv.lock` via `uv run --with litellm` or `requirements-pilot.txt`):
   - `litellm>=1.60.0,<2.0.0`
   - Optional: `langfuse>=2.50.0,<4.0.0` (only if `observability.langfuse_enabled` is set to `true`).
2. **One Model-Provider API Key in Environment Variables** (matching `model.model` / `model.api_key_env`):
   - For default `anthropic/claude-sonnet-4-20250514`: export `ANTHROPIC_API_KEY`.
   - Or switch `model.model` to `openai/gpt-4.1-2025-04-14` and export `OPENAI_API_KEY` (or `gemini/...` + `GEMINI_API_KEY`, `openrouter/...` + `OPENROUTER_API_KEY`).
3. **Optional Langfuse Credentials** (only if `langfuse_enabled: true`):
   - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and optionally `LANGFUSE_HOST`.
   - Decide whether to keep `capture_prompts_and_code: false` (default, fingerprint-only) or opt in to `true` for public OSS repos.
4. **Local Clone of the Pilot Target Repository** (`pallets/itsdangerous` at tag `2.2.0` for the example config) with `pytest` available in the active Python environment.

---

## 5. Step-by-Step Instructions to Run the First Three-Task Pilot

```bash
# 1. Clone the pilot public repository (disjoint from all 12 Phase 4 held-out repos)
mkdir -p /tmp/graphlox_pilot_repos
git clone https://github.com/pallets/itsdangerous.git /tmp/graphlox_pilot_repos/itsdangerous
git -C /tmp/graphlox_pilot_repos/itsdangerous checkout 2.2.0

# 2. Export your model provider API key (never put keys in JSON configs or commit .env)
export ANTHROPIC_API_KEY="<your-anthropic-api-key>"

# (Optional) If enabling Langfuse in your config:
# export LANGFUSE_PUBLIC_KEY="<pk-lf-...>"
# export LANGFUSE_SECRET_KEY="<sk-lf-...>"
# export LANGFUSE_HOST="https://cloud.langfuse.com"

# 3. Validate the pilot configuration (zero API calls)
uv run graphlox pilot validate-config \
  --config experiments/pilot/pilot_config.example.json

# 4. Run zero-cost preflight check (verifies repo path, LiteLLM SDK, env key, resume status)
uv run --with litellm graphlox pilot preflight \
  --config experiments/pilot/pilot_config.example.json

# 5. Execute the 3-task Arm A vs Arm B pilot (6 controlled runs total; auto-resumes if interrupted)
uv run --with litellm graphlox pilot run \
  --config experiments/pilot/pilot_config.example.json

# 6. Inspect the generated side-by-side comparison report and authoritative records:
#   experiments/pilot/runs/pilot_itsdangerous_3task_v1/comparison_report.md
#   experiments/pilot/runs/pilot_itsdangerous_3task_v1/comparison_report.json
#   experiments/pilot/runs/pilot_itsdangerous_3task_v1/runs.jsonl
#   experiments/pilot/runs/pilot_itsdangerous_3task_v1/pilot.sqlite
#   experiments/pilot/runs/pilot_itsdangerous_3task_v1/artifacts/<attempt_id>/
```

---

## 6. Known Limitations & Outstanding Work

1. **No Real-Model Execution Yet:** All verification to date uses deterministic mocked LiteLLM responses (`\$0.00` spent). Real token reduction and pass-rate comparisons remain unmeasured until API credentials are provided and a live pilot is executed.
2. **Host-Process Test Execution (Not Containerized):** Unlike the formal Phase 4 SWE-bench Docker runner, the lightweight pilot runner executes `run_tests` and post-run evaluation directly inside an isolated git worktree on the host using allowlisted test commands and timeouts. Run only on trusted repositories, or wrap execution in a container for untrusted code.
3. **Single-Injection Initial Context (Turn 1):** By default (`assembly_mode: "fresh_render"`), Arm B injects ADCO v1.2.1 context once in the initial user message; dynamic multi-turn GraphLox re-querying tools during later turns are left as future pilot extensions.
4. **Provider Cost Coverage:** LiteLLM cost reporting (`_hidden_params.response_cost` / `litellm.completion_cost`) depends on LiteLLM's local pricing table for the configured model; unsupported or custom models yield `cost_usd: null` rather than estimated figures.
5. **Development-Pilot Sample Size:** Three manually authored tasks on one repository cannot establish statistical significance or generalize to the 80-task Phase 4 held-out benchmark.
