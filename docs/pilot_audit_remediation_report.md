# GraphLox Pilot Runner — Phase 2 Critical Audit Remediation Report

> **Date:** 2026-12-15  
> **Scope:** Full remediation of pre-execution audit findings **B1–B8** on `src/graphlox/pilot/` and `experiments/pilot/`.  
> **Final Readiness Verdict:** **`READY FOR PILOT`** *(All 8 audit findings remediated and verified with regression tests, live base-repo acceptance failure checks, static checks, and frozen-artifact preservation; zero real API calls executed.)*

---

## 1. Issue-by-Issue Remediation Matrix (B1–B8)

### B1 — Secure Test Execution & Environment Sanitization (Priority 1 Blocker)
- **Root Cause:** `WorkspaceToolset._tool_run_tests` previously allowlisted arbitrary `python`, `python3`, and `uv` commands without path/flag validation and inherited the full parent `os.environ`. Empirical audit reproduction proved `python3 -c "print(open('<outside>').read(), __import__('os').environ.get('ANTHROPIC_API_KEY'))"` succeeded, reading files outside the assigned repository and leaking live API credentials into tool output.
- **Changed Files:** `src/graphlox/pilot/tools.py`, `src/graphlox/pilot/evaluation.py`, `src/graphlox/pilot/__init__.py`.
- **Fix Implemented:**
  - Restricted `run_tests` strictly to the pre-configured `default_test_command` or a narrow `pytest` subset (`cmd[0] == "pytest"`) allowing only safe boolean/value flags (`-q`, `-v`, `-vv`, `-x`, `-s`, `--tb=*`, `-k`, `--maxfail`) and relative positional targets resolved inside `self._root` via `_resolve_safe_path` (explicitly rejecting `python`, `python3`, `uv`, shell tokens, absolute paths, `..` traversal, escaping symlinks, and `-c`/`-o`/`-p` plugin/config flags).
  - Added `build_sanitized_subprocess_env()` stripping all `*_API_KEY`, `*_SECRET*`, `*_TOKEN*`, `*_PASSWORD*`, `*_CREDENTIAL*`, `*_PRIVATE_KEY*`, `ANTHROPIC_*`, `OPENAI_*`, `GEMINI_*`, `OPENROUTER_*`, `LANGFUSE_*`, `LITELLM_*`, `AWS_*`, and `GITHUB_*` variables from every `run_tests` and `evaluate_workspace` subprocess.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b1_run_tests_blocks_arbitrary_python_uv_paths_and_sanitizes_env` (reproduces the exact `python3 -c` escape + API-key leak, `uv run`, absolute/parent pytest paths, `-o`/`-c` flags, and verifies an in-workspace test sees zero secret env vars).
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** Host-process `pytest` executes repository Python code without OS-level containerization (acceptable for trusted public pilot repos; untrusted repos should run inside a container).

---

### B2 — LiteLLM & Anthropic Compatibility (Priority 1 Blocker)
- **Root Cause:** `PilotModelConfig` defaulted `top_p=1.0` and `seed=42`, and `LiteLLMProvider.complete()` forwarded `temperature`, `top_p`, and `seed` unconditionally without `drop_params=True`. Anthropic rejects unsupported `seed` via LiteLLM and Claude 4 rejects specifying both `temperature` and `top_p` simultaneously. Additionally, `extract_assistant_message` coerced `content=None` to `""`.
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/provider.py`, `src/graphlox/pilot/config.py`, `experiments/pilot/pilot_config.example.json`.
- **Fix Implemented:**
  - Made `temperature` and `top_p` optional (`top_p: float | None = None`, `seed: int | None = None`, `drop_params: bool = True`).
  - Added `is_anthropic_model()` and `build_litellm_request_kwargs()` to omit `None` params, omit `seed` and conflicting `top_p` for Anthropic models, and pass `drop_params=True` when enabled.
  - Updated `load_pilot_config()` to reject simultaneous `temperature` + `top_p` on Anthropic models up front.
  - Preserved nullable `assistant_message["content"]` (`None` stays `None`).
  - Updated `experiments/pilot/pilot_config.example.json` to set `top_p: null`, `seed: null`, `drop_params: true`.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b2_b6_anthropic_request_params_nullable_content_and_exact_reconstruction`.
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** Live Anthropic API round-trip cannot be executed until `ANTHROPIC_API_KEY` and `litellm` are provisioned by the user.

---

### B3 — Valid Pilot Tasks & Independent Post-Run Acceptance Tests (Priority 1 Blocker)
- **Root Cause:** The original `pilot_config.example.json` evaluated tasks solely against existing `itsdangerous@2.2.0` tests that already passed (`exit_code=0`) without any edits, allowing zero-edit solutions to score `PASS`, and had mismatched task IDs/titles (`reject_empty_salt`, `timestamp_negative_max_age`, `url_safe_max_length`). Additionally, `tests/test_itsdangerous/test_timed.py` required `freezegun` (missing in core venv, causing pytest exit `2`).
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/config.py`, `src/graphlox/pilot/evaluation.py`, `src/graphlox/pilot/runner.py`, `experiments/pilot/pilot_config.example.json`, and 3 new independent acceptance test files under `experiments/pilot/acceptance_tests/`:
  - `test_pilot_itsd_001_empty_secret_keys.py`
  - `test_pilot_itsd_002_timestamp_get_age.py`
  - `test_pilot_itsd_003_verify_signature_key_index.py`
- **Fix Implemented:**
  - Added `acceptance_test_files` and `acceptance_test_command` to `PilotTaskConfig` and `evaluate_workspace()`.
  - `PilotExperimentRunner` captures the agent's clean `final.patch` *before* staging `acceptance_test_files` into `_graphlox_pilot_acceptance_tests/` for post-run evaluation, then deletes the staged directory inside `finally`.
  - Corrected all 3 task IDs (`pilot_itsd_001_reject_empty_secret_keys`, `pilot_itsd_002_timestamp_signer_get_age`, `pilot_itsd_003_verify_signature_key_index`), titles, descriptions, constraints, and dependency-free `test_command`s.
  - Added `preflight()` validation confirming every configured acceptance test file exists on disk.
- **Regression Test & Live Base-Repo Verification:**
  - `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b3_zero_edit_fails_independent_acceptance_tests_and_patch_stays_clean` (proves zero-edit fails acceptance while base tests pass, and acceptance tests do not pollute `changed_files`).
  - Live execution against untouched `/tmp/graphlox_pilot_repos/itsdangerous` (`2.2.0`, commit `096c8d42545d3b68ea21a4f890fb2b2d8979c0bd`):
    - `pilot_itsd_001_reject_empty_secret_keys`: `exit_code=1`, `passed=False` (`3 failed, 59 passed`)
    - `pilot_itsd_002_timestamp_signer_get_age`: `exit_code=1`, `passed=False` (`2 failed, 59 passed`)
    - `pilot_itsd_003_verify_signature_key_index`: `exit_code=1`, `passed=False` (`2 failed, 17 passed`)
- **Verification Result:** **`PASS`** (all 3 fail with `exit_code=1` on untouched base repo).
- **Remaining Limitations:** 3 manually defined pilot tasks remain a development sanity check, not a statistically representative benchmark.

---

### B4 — Patch Extraction & Temporary Directory Cleanup (Priority 1 Blocker)
- **Root Cause:** `git status --porcelain -uall` quoted untracked filenames with spaces, causing unchecked `git add -N` to fail silently and drop all untracked files; transient artifacts (`.coverage`, `htmlcov/`, `build/`, `dist/`) were not excluded; and auto-created `/tmp/graphlox_<label>_xxxxx/` parent directories leaked after `cleanup()`.
- **Changed Files:** `src/graphlox/pilot/workspace.py`.
- **Fix Implemented:**
  - Switched to NUL-delimited `git status --porcelain -uall -z` and `git diff --name-only -z HEAD` with `_parse_porcelain_z_untracked()`.
  - Added `_is_transient_rel_path()` excluding `.coverage`, `.coverage.*`, `coverage.xml`, `htmlcov`, `build`, `dist`, `*.egg-info`, `.tox`, `.nox`, `.hypothesis`, `.eggs`, `.git`, `.graphlox`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.venv`.
  - Checked `returncode` on `git status`, `git add -N`, `git diff`, and `git diff --name-only` (raising `RuntimeError` on failure).
  - Tracked `owned_parent_dir` in `IsolatedWorkspace`, ran `git worktree prune`, and removed `owned_parent_dir` cleanly in `cleanup()`.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b4_spaces_in_filenames_transient_exclusions_cleanup_and_git_apply` (proves `"file with spaces.py"` + normal edit captured, `.coverage`/`.coverage.*`/`htmlcov`/`build`/`dist` excluded, `git apply --check` succeeds on fresh clone, and both workspace and temp parent dir removed).
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** Binary file edits created inside `clean_copy` (non-git) mode remain text-decoded via `errors="replace"` (git-worktree mode uses native `git diff`).

---

### B5 — Token Telemetry Provenance & Cache Aggregation (Priority 2)
- **Root Cause:** `GraphLoxContextRecord` omitted `tokenizer_id`, `ModelCallUsage` discarded `raw_usage`, and `aggregate_usage_totals` summed partial `cache_read_tokens`/`cache_creation_tokens` (`if cr_vals else None`), silently treating missing turns as `0`.
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/context.py`, `src/graphlox/pilot/provider.py`, `src/graphlox/pilot/store.py`, `src/graphlox/pilot/report.py`.
- **Fix Implemented:**
  - Stored `tokenizer_id` (e.g., `tiktoken:0.14.0:cl100k_base`) and `initial_context_token_source: "local_tokenizer_estimate"` on `GraphLoxContextRecord`, `PilotUsageTotals`, SQLite `runs`, and comparison reports.
  - Preserved exact JSON-safe `raw_usage` on `ModelCallUsage` and SQLite `model_calls.raw_usage_json`.
  - Enforced strict all-calls completeness (`len(vals) == total_calls`) for `total_cache_read_tokens` and `total_cache_creation_tokens` (leaving partial aggregates strictly `None` and displaying `incomplete (X/Y calls; null)` in Markdown reports).
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b5_partial_cache_tokens_never_fabricate_zero_and_local_tokenizer_labeled`.
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** Provider-native tokenizers (e.g., Anthropic's tokenizer) still differ slightly from local `tiktoken` counts used by ADCO budget enforcement; both are now clearly labeled and separated.

---

### B6 — Exact Request Reconstruction (Priority 2)
- **Root Cause:** `ModelCallRecord` stored `normalized_messages` and `tool_definitions`, but omitted effective per-call LiteLLM request parameters (`temperature`, `top_p`, `max_tokens`, `timeout`, `tool_choice`, `drop_params`, `seed`, `api_base`, `extra_params`) and coerced `assistant_message.content=None` to `""`.
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/provider.py`, `src/graphlox/pilot/agent.py`, `src/graphlox/pilot/store.py`.
- **Fix Implemented:**
  - Captured redacted effective `request_params` on `ChatCompletionOutcome`, `ModelCallRecord`, `model_calls.json`, and SQLite `model_calls.request_params_json`.
  - Preserved `assistant_message["content"]` without `None -> ""` coercion.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b2_b6_anthropic_request_params_nullable_content_and_exact_reconstruction` (verifies `{**out.request_params, "messages": ..., "tools": ...} == captured_kwargs` verbatim) and `tests/unit/pilot/test_pilot_audit_gaps.py::test_multiturn_request_reconstruction_cross_arm_isolation_and_git_apply`.
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** LiteLLM's internal wire-level translation (OpenAI chat schema -> Anthropic Messages wire JSON) happens inside the LiteLLM SDK itself.

---

### B7 — File-Access & Context Re-Read Tracking (Priority 2)
- **Root Cause:** `additional_files_accessed = accessed_via_tools - initial_set` hid files that were initially included in Arm B's GraphLox context (e.g. at Tier 1/2) and later re-read via `read_file`, while `tool_accessed_files` was not persisted as a top-level field.
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/agent.py`, `src/graphlox/pilot/runner.py`, `src/graphlox/pilot/report.py`.
- **Fix Implemented:**
  - Added `tool_accessed_files` (all files accessed via tools) and `reread_context_files` (`accessed_via_tools & initial_set`) alongside `initial_context_files`, `additional_files_accessed` (`accessed_via_tools - initial_set`), and `all_files_accessed`.
  - Reported all four sets distinctly in `comparison_report.json` and `comparison_report.md`.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b7_b8_rereads_blocked_traces_max_turns_infra_errors_and_report_filtering`.
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** File accesses that occur indirectly inside `run_tests` subprocesses (e.g., pytest importing modules) are not counted as agent file-read tool calls.

---

### B8 — Execution Lifecycle, Failure Persistence & Reporting Semantics (Priority 2)
- **Root Cause:** Exhausting `max_turns` left `status=RunStatus.COMPLETED`; tool calls blocked by `max_tool_calls` were omitted from `tool_traces`; unhandled exceptions in `_execute_single_arm` crashed without persisting a failure record or flushing Langfuse; and `report.py` counted failed/incomplete runs in `tasks_completed`.
- **Changed Files:** `src/graphlox/pilot/schema.py`, `src/graphlox/pilot/agent.py`, `src/graphlox/pilot/runner.py`, `src/graphlox/pilot/store.py`, `src/graphlox/pilot/report.py`.
- **Fix Implemented:**
  - Set `status=RunStatus.TIMED_OUT` and `termination_reason="max_turns_reached"` when `max_turns` is exhausted (never marked `COMPLETED`, not skipped on `resume=True`).
  - Appended `ToolCallTrace(..., ok=False, blocked_by_limit=True)` and notified observer whenever `max_tool_calls` blocks a call, persisting `blocked_by_limit` in JSONL and SQLite.
  - Wrapped `_execute_single_arm` in `try/except/finally` to persist `RunStatus.INFRASTRUCTURE_ERROR` records and flush observability hooks even on unexpected exceptions (`run()` also flushes inside `finally`).
  - Updated `report.py` to separate `tasks_attempted`, `tasks_completed` (strictly `status == COMPLETED`), and `tasks_failed_or_incomplete`.
- **Regression Test:** `tests/unit/pilot/test_pilot_remediation_b1_b8.py::test_b7_b8_rereads_blocked_traces_max_turns_infra_errors_and_report_filtering`.
- **Verification Result:** **`PASS`** (exit `0`).
- **Remaining Limitations:** If the host process is killed with `SIGKILL` mid-turn before `append_record`, that in-flight attempt is not persisted (standard atomic-commit trade-off; resume safely re-runs incomplete keys).

---

## 2. Full Verification Summary

| Verification Gate | Result | Exit Code |
|---|---|---:|
| `uv run pytest -q` | **`129 passed`, `0 failed`** (`123` prior + `6` new B1–B8 regression tests) | `0` |
| `uv run ruff check .` | `All checks passed!` | `0` |
| `uv run ruff format --check .` | `236 files already formatted` | `0` |
| `uv run mypy src/graphlox` | `Success: no issues found in 94 source files` | `0` |
| `uv run graphlox pilot validate-config --config experiments/pilot/pilot_config.example.json` | `valid: true` (3 tasks, `adco_v1_2_1`, zero held-out overlap) | `0` |
| Untouched `pallets/itsdangerous@2.2.0` acceptance-test verification | All 3 acceptance suites failed with `exit_code=1` (`passed=False`) and zero temp-dir leaks | `0` |
| Patch `git apply --check` verification (including filenames with spaces & new files) | Clean apply on fresh Git clone (`returncode=0`) | `0` |
| Frozen Research Preservation (25 SHA-256 checksums + Git `HEAD`) | All 25 frozen files (`uv.lock`, `pyproject.toml`, `optimization/*.py`, `adco_v121/*.py`, `v121_harness.py`, `baselines.py`, `research/15`, `16`, `28`, `37`, `phase_4_dataset_manifest.json`) bit-for-bit identical; `HEAD` unchanged (`f80cc5d4`), zero commits | `0` |

---

## 3. Final Readiness Decision

### **VERDICT: `READY FOR PILOT`**

All 8 audit findings (**B1–B8**) have been remediated and verified by regression tests and live base-repository acceptance checks, with zero modifications to frozen research specifications/algorithms and zero real API calls executed. The runner is ready for the user to supply `ANTHROPIC_API_KEY` (or another configured provider key) and execute the first controlled 3-task development pilot with `uv run --with litellm graphlox pilot run --config experiments/pilot/pilot_config.example.json`.
