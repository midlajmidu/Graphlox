"""Regression test suite proving remediation of audit findings B1 through B8.

Every test directly reproduces an audit finding and verifies the fix using
mocked/local fixtures with zero real API calls.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from graphlox.intelligence.expansion import TaskKind
from graphlox.live_eval.schema import RunStatus
from graphlox.pilot import (
    AgentLimitsConfig,
    GraphLoxContextConfig,
    LiteLLMProvider,
    ObservabilityConfig,
    PilotArm,
    PilotConfigError,
    PilotExperimentConfig,
    PilotExperimentRunner,
    PilotModelConfig,
    PilotRepoConfig,
    PilotTaskConfig,
    WorkspaceToolset,
    aggregate_usage_totals,
    build_comparison_summary,
    build_litellm_request_kwargs,
    build_sanitized_subprocess_env,
    create_isolated_workspace,
    evaluate_workspace,
    load_pilot_config,
    render_comparison_markdown,
)
from graphlox.pilot.observability import LangfusePilotObserver
from graphlox.pilot.schema import ModelCallRecord, ModelCallUsage


def _init_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "pkg").mkdir()
    (repo_dir / "tests").mkdir()
    (repo_dir / "pkg" / "__init__.py").write_text("from pkg.ops import calc\n", encoding="utf-8")
    (repo_dir / "pkg" / "helper.py").write_text(
        "def scale(n: int) -> int:\n    return n * 2\n", encoding="utf-8"
    )
    (repo_dir / "pkg" / "ops.py").write_text(
        "from pkg.helper import scale\n\ndef calc(n: int) -> int:\n    return scale(n) + 1\n",
        encoding="utf-8",
    )
    (repo_dir / "tests" / "test_ops.py").write_text(
        "from pkg.ops import calc\n\ndef test_existing() -> None:\n    assert calc(0) == 1\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "remed@graphlox.test"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "GraphLox Remediation"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo_dir, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()


# ---------------------------------------------------------------------------
# B1: Secure test execution & sanitized subprocess environment
# ---------------------------------------------------------------------------


def test_b1_run_tests_blocks_arbitrary_python_uv_paths_and_sanitizes_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")

    repo = tmp_path / "repo"
    _init_repo(repo)

    # Inject sensitive secrets into process env
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-must-not-leak-12345")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret-must-not-leak-12345")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-secret-must-not-leak-12345")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-public-must-not-leak-12345")

    # Verify env sanitizer strips all sensitive keys
    safe_env = build_sanitized_subprocess_env()
    for forbidden in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_PUBLIC_KEY",
    ):
        assert forbidden not in safe_env

    ts = WorkspaceToolset(
        workspace_root=repo,
        default_test_command=(sys.executable, "-m", "pytest", "-q"),
        limits=AgentLimitsConfig(),
    )

    # 1. Original exploit repro: python3 -c reading outside file & env var -> BLOCKED
    tr_py = ts.execute(
        call_id="b1_py",
        turn_index=1,
        tool_name="run_tests",
        raw_arguments={
            "command": (
                f"python3 -c \"print(open('{outside_secret}').read(), "
                "__import__('os').environ.get('ANTHROPIC_API_KEY'))\""
            )
        },
    )
    assert tr_py.ok is False
    assert "TOP_SECRET_OUTSIDE" not in tr_py.output
    assert "sk-ant-secret" not in tr_py.output
    assert "prohibited" in (tr_py.error or "").lower()

    # 2. uv run arbitrary command -> BLOCKED
    tr_uv = ts.execute(
        call_id="b1_uv",
        turn_index=1,
        tool_name="run_tests",
        raw_arguments={"command": f"uv run cat {outside_secret}"},
    )
    assert tr_uv.ok is False

    # 3. pytest with absolute path or parent traversal or dangerous flag -> BLOCKED
    for bad_cmd in (
        f"pytest -q {outside_secret}",
        "pytest -q ../outside_secret.txt",
        "pytest -o addopts=--help tests/test_ops.py",
        "pytest -c /etc/passwd tests/test_ops.py",
    ):
        tr = ts.execute(
            call_id="b1_bad",
            turn_index=1,
            tool_name="run_tests",
            raw_arguments={"command": bad_cmd},
        )
        assert tr.ok is False, f"Expected rejection for {bad_cmd!r}"

    # 4. Legitimate in-workspace pytest subset works AND sees sanitized env (zero secrets)
    (repo / "tests" / "test_env_clean.py").write_text(
        "import os\n"
        "def test_no_secrets_in_env() -> None:\n"
        "    assert 'ANTHROPIC_API_KEY' not in os.environ\n"
        "    assert 'OPENAI_API_KEY' not in os.environ\n"
        "    assert 'LANGFUSE_SECRET_KEY' not in os.environ\n"
        "    assert 'LANGFUSE_PUBLIC_KEY' not in os.environ\n",
        encoding="utf-8",
    )
    tr_ok = ts.execute(
        call_id="b1_ok",
        turn_index=1,
        tool_name="run_tests",
        raw_arguments={"command": "pytest -q tests/test_env_clean.py -k test_no_secrets"},
    )
    assert tr_ok.ok is True
    assert "exit_code: 0" in tr_ok.output


# ---------------------------------------------------------------------------
# B2 & B6: LiteLLM/Anthropic compatibility, nullable content, effective request_params
# ---------------------------------------------------------------------------


def test_b2_b6_anthropic_request_params_nullable_content_and_exact_reconstruction(
    tmp_path: Path,
) -> None:
    # 1. Config loader rejects simultaneous temperature + top_p on Anthropic models
    bad_cfg = tmp_path / "bad_anth.json"
    bad_cfg.write_text(
        json.dumps(
            {
                "experiment_id": "bad_anth",
                "repo": {"repo_id": "a/b", "repo_url": "https://x", "local_path": "/tmp/x"},
                "model": {
                    "model": "anthropic/claude-sonnet-4-20250514",
                    "temperature": 0.0,
                    "top_p": 1.0,
                },
                "tasks": [{"task_id": "t1", "title": "T", "description": "Fix"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PilotConfigError, match="both 'temperature' and 'top_p'"):
        load_pilot_config(bad_cfg)

    # 2. Example config constructs Anthropic-safe LiteLLM kwargs (no top_p, no seed, drop_params)
    ex_cfg = load_pilot_config("experiments/pilot/pilot_config.example.json")
    assert ex_cfg.model.top_p is None
    assert ex_cfg.model.seed is None
    assert ex_cfg.model.drop_params is True

    # Even if PilotModelConfig is instantiated in Python with top_p & seed for Anthropic,
    # build_litellm_request_kwargs omits unsupported seed and conflicting top_p!
    anth_cfg = PilotModelConfig(
        model="anthropic/claude-sonnet-4-20250514",
        temperature=0.0,
        top_p=1.0,
        seed=42,
        drop_params=True,
    )
    captured_kwargs: dict[str, Any] = {}

    def _capture_completion(**kwargs: Any) -> dict[str, Any]:
        captured_kwargs.update(copy.deepcopy(kwargs))
        return {
            "id": "msg_01",
            "model": "claude-sonnet-4-20250514",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,  # Must be preserved as None, NOT coerced to ""!
                        "tool_calls": [
                            {
                                "id": "tc_1",
                                "type": "function",
                                "function": {"name": "list_files", "arguments": "{}"},
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 250,
                "completion_tokens": 30,
                "cache_read_input_tokens": 100,
            },
        }

    prov = LiteLLMProvider(completion_fn=_capture_completion)
    tools = [{"type": "function", "function": {"name": "list_files", "parameters": {}}}]
    msgs = [{"role": "user", "content": "hi"}]
    out = prov.complete(messages=msgs, tools=tools, model_config=anth_cfg)

    assert "top_p" not in captured_kwargs
    assert "seed" not in captured_kwargs
    assert captured_kwargs["temperature"] == 0.0
    assert captured_kwargs["drop_params"] is True
    assert captured_kwargs["tool_choice"] == "auto"

    # Effective request_params + messages + tools reconstruct exact outgoing kwargs!
    reconstructed = {
        **out.request_params,
        "messages": list(out.normalized_messages),
        "tools": list(out.tool_definitions),
    }
    assert reconstructed == captured_kwargs

    # Nullable assistant content preserved faithfully
    assert out.assistant_message is not None
    assert out.assistant_message["content"] is None
    assert out.usage.raw_usage == {
        "prompt_tokens": 250,
        "completion_tokens": 30,
        "cache_read_input_tokens": 100,
    }

    # OpenAI models still receive seed & top_p when explicitly provided
    oai_cfg = PilotModelConfig(
        model="openai/gpt-4.1-2025-04-14", temperature=0.0, top_p=0.95, seed=42
    )
    oai_kw, oai_params = build_litellm_request_kwargs(
        norm_messages=msgs, norm_tools=tools, model_config=oai_cfg
    )
    assert oai_kw["top_p"] == 0.95
    assert oai_kw["seed"] == 42
    assert oai_params["seed"] == 42


# ---------------------------------------------------------------------------
# B3: Valid pilot tasks & independent post-run acceptance tests
# ---------------------------------------------------------------------------


def test_b3_zero_edit_fails_independent_acceptance_tests_and_patch_stays_clean(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_b3"
    commit = _init_repo(repo)

    # Independent acceptance test stored OUTSIDE the repo requiring calc(3) == 10 (fails on base!)
    acc_test = tmp_path / "test_accept_calc.py"
    acc_test.write_text(
        "from pkg.ops import calc\n\ndef test_accept_calc_requires_edit() -> None:\n"
        "    assert calc(3) == 10\n",
        encoding="utf-8",
    )

    # Existing repo test passes on base repo (exit 0)
    ev_base_only = evaluate_workspace(
        workspace_path=repo,
        test_command=(sys.executable, "-m", "pytest", "-q", "tests/test_ops.py"),
    )
    assert ev_base_only.passed is True

    # With independent acceptance test, zero-edit agent MUST FAIL!
    def _zero_edit_mock(**_kwargs: Any) -> dict[str, Any]:
        return {
            "id": "noop",
            "model": "mock-model",
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "No edits."}}
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        }

    cfg = PilotExperimentConfig(
        experiment_id="b3_zero_edit",
        description="B3 independent acceptance test verification",
        repo=PilotRepoConfig(
            repo_id="b3/pkg",
            repo_url="https://example.invalid/b3.git",
            local_path=str(repo),
            base_commit=commit,
            default_test_command=(sys.executable, "-m", "pytest", "-q", "tests/test_ops.py"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="b3_t1",
                title="Update calc to return scale(n) + 4",
                description="Change `calc` in `pkg/ops.py` so `calc(3) == 10`.",
                acceptance_test_files=(str(acc_test),),
            ),
        ),
        model=PilotModelConfig(model="openai/gpt-4.1-2025-04-14"),
        output_dir=str(tmp_path / "out_b3"),
    )
    runner = PilotExperimentRunner(cfg, provider=LiteLLMProvider(completion_fn=_zero_edit_mock))
    res = runner.run(resume=False, arms=[PilotArm.BASELINE])
    rec = res.executed_records[0]
    assert rec.evaluation is not None
    assert rec.evaluation.used_independent_acceptance_tests is True
    assert rec.evaluation.passed is False
    assert rec.changed_files == ()  # staged acceptance test did NOT pollute patch/changed_files!

    # Also verify example 3-task config has consistent IDs and existing acceptance test files
    ex_cfg = load_pilot_config("experiments/pilot/pilot_config.example.json")
    assert [t.task_id for t in ex_cfg.tasks] == [
        "pilot_itsd_001_reject_empty_secret_keys",
        "pilot_itsd_002_timestamp_signer_get_age",
        "pilot_itsd_003_verify_signature_key_index",
    ]
    for t in ex_cfg.tasks:
        assert len(t.acceptance_test_files) == 1
        assert Path(t.acceptance_test_files[0]).is_file()


# ---------------------------------------------------------------------------
# B4: NUL-delimited patch extraction, spaces, transient exclusions, cleanup
# ---------------------------------------------------------------------------


def test_b4_spaces_in_filenames_transient_exclusions_cleanup_and_git_apply(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_b4"
    _init_repo(repo)

    ws = create_isolated_workspace(source_repo_path=repo, label="b4_test")
    parent_dir = ws.path.parent

    # Create file with spaces, normal edit, and transient artifacts (.coverage, htmlcov, etc.)
    (ws.path / "file with spaces.py").write_text("MSG = 'hello spaces'\n", encoding="utf-8")
    (ws.path / "pkg" / "ops.py").write_text(
        "from pkg.helper import scale\n\ndef calc(n: int) -> int:\n    return scale(n) + 4\n",
        encoding="utf-8",
    )
    (ws.path / ".coverage").write_text("binary_cov_stub", encoding="utf-8")
    (ws.path / ".coverage.12345").write_text("parallel_cov", encoding="utf-8")
    (ws.path / "htmlcov").mkdir()
    (ws.path / "htmlcov" / "index.html").write_text("<html/>", encoding="utf-8")
    (ws.path / "build").mkdir()
    (ws.path / "build" / "out.o").write_text("obj", encoding="utf-8")
    (ws.path / "dist").mkdir()
    (ws.path / "dist" / "pkg.whl").write_text("whl", encoding="utf-8")

    patch, changed, patch_sha = ws.capture_patch_and_changed_files()
    assert patch_sha is not None
    assert changed == ("file with spaces.py", "pkg/ops.py")
    assert ".coverage" not in patch
    assert "htmlcov" not in patch
    assert "build/out.o" not in patch
    assert "dist/pkg.whl" not in patch
    assert "file with spaces.py" in patch

    # Verify extracted patch applies cleanly to a fresh clone via `git apply --check`
    patch_file = tmp_path / "b4.patch"
    patch_file.write_text(patch, encoding="utf-8")
    fresh = tmp_path / "fresh_clone"
    subprocess.run(["git", "clone", str(repo), str(fresh)], check=True, capture_output=True)
    apply_proc = subprocess.run(
        ["git", "-C", str(fresh), "apply", "--check", str(patch_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert apply_proc.returncode == 0, apply_proc.stderr

    # Verify cleanup deletes BOTH workspace AND auto-created temporary parent directory!
    ws.cleanup()
    assert not ws.path.exists()
    assert not parent_dir.exists()


# ---------------------------------------------------------------------------
# B5: Local tokenizer_id, raw_usage, strict partial cache-token aggregation
# ---------------------------------------------------------------------------


def test_b5_partial_cache_tokens_never_fabricate_zero_and_local_tokenizer_labeled() -> None:
    def _mk_call(idx: int, cache_r: int | None) -> ModelCallRecord:
        return ModelCallRecord(
            call_index=idx,
            turn_index=idx,
            request_timestamp_utc="2026-12-15T00:00:00Z",
            response_timestamp_utc="2026-12-15T00:00:01Z",
            latency_ms=10.0,
            model_requested="anthropic/claude-sonnet-4-20250514",
            model_reported="claude-sonnet-4-20250514",
            response_id=f"r{idx}",
            normalized_messages=(),
            tool_definitions=(),
            assistant_message={"role": "assistant", "content": "ok"},
            tool_results_after_call=(),
            finish_reason="stop",
            usage=ModelCallUsage(
                input_tokens=100,
                output_tokens=20,
                total_tokens=120,
                cache_read_tokens=cache_r,
                usage_source="litellm_provider_usage",
                raw_usage={"prompt_tokens": 100, "completion_tokens": 20},
            ),
        )

    # Call 1 reports cache_read=50, Call 2 has cache_read=None -> total MUST be None (not 50!)
    partial = aggregate_usage_totals(
        (_mk_call(1, 50), _mk_call(2, None)),
        initial_graphlox_context_tokens=300,
        initial_context_tokenizer_id="tiktoken:cl100k_base",
    )
    assert partial.total_cache_read_tokens is None
    assert partial.calls_with_cache_read == 1
    assert partial.calls_total == 2
    assert partial.initial_context_tokenizer_id == "tiktoken:cl100k_base"
    assert partial.to_dict()["initial_context_token_source"] == "local_tokenizer_estimate"

    # When ALL calls report cache_read -> total is summed cleanly
    complete = aggregate_usage_totals(
        (_mk_call(1, 50), _mk_call(2, 75)),
        initial_graphlox_context_tokens=300,
        initial_context_tokenizer_id="tiktoken:cl100k_base",
    )
    assert complete.total_cache_read_tokens == 125
    assert complete.calls_with_cache_read == 2


# ---------------------------------------------------------------------------
# B7 & B8: Reread context files, blocked tool traces, max_turns TIMED_OUT,
#          infra error recording + observer flush, report excludes failed runs
# ---------------------------------------------------------------------------


def test_b7_b8_rereads_blocked_traces_max_turns_infra_errors_and_report_filtering(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_b7_b8"
    commit = _init_repo(repo)

    # 1. Verify B7 (reread & tool_accessed) + B8 (blocked tool trace + max_turns)
    step = {"n": 0}

    def _mock_b7_b8(**_kwargs: Any) -> dict[str, Any]:
        step["n"] += 1
        # Turn 1 reads pkg/ops.py (already in ADCO context) and tests/test_ops.py.
        # With max_tool_calls=1, the second call is blocked and recorded in tool_traces.
        return {
            "id": f"m{step['n']}",
            "model": "mock-model",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"tc_{step['n']}_1",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": json.dumps({"path": "pkg/ops.py"}),
                                },
                            },
                            {
                                "id": f"tc_{step['n']}_2",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": json.dumps({"path": "tests/test_ops.py"}),
                                },
                            },
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 200, "completion_tokens": 20},
        }

    cfg = PilotExperimentConfig(
        experiment_id="b7_b8_exp",
        description="B7/B8 test",
        repo=PilotRepoConfig(
            repo_id="b7/pkg",
            repo_url="https://example.invalid/b7.git",
            local_path=str(repo),
            base_commit=commit,
            default_test_command=(sys.executable, "-m", "pytest", "-q"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="t_reread",
                title="Fix calc",
                description="Inspect `calc` in `pkg/ops.py` calling `scale` in `pkg/helper.py`.",
                task_kind=TaskKind.BUG_FIX,
            ),
        ),
        model=PilotModelConfig(model="openai/gpt-4.1-2025-04-14"),
        limits=AgentLimitsConfig(max_turns=1, max_tool_calls=1),
        graphlox=GraphLoxContextConfig(algorithm_version="adco_v1_2_1", token_budget=1000),
        output_dir=str(tmp_path / "out_b7_b8"),
    )

    runner = PilotExperimentRunner(cfg, provider=LiteLLMProvider(completion_fn=_mock_b7_b8))
    res = runner.run(resume=False, arms=[PilotArm.GRAPHLOX])
    rec = res.executed_records[0]

    # B8: Exhausting max_turns produces TIMED_OUT + termination_reason="max_turns_reached"
    assert rec.status == RunStatus.TIMED_OUT
    assert rec.termination_reason == "max_turns_reached"
    assert rec.run_key not in runner.store.completed_run_keys()

    # B8: Blocked tool call is recorded in tool_traces AND SQLite tool_calls!
    assert rec.total_tool_calls == 1
    assert len(rec.tool_traces) == 2
    assert rec.tool_traces[0].blocked_by_limit is False
    assert rec.tool_traces[1].blocked_by_limit is True
    assert rec.tool_traces[1].ok is False
    with sqlite3.connect(runner.store.sqlite_path) as conn:
        blocked_cnt = conn.execute(
            "SELECT COUNT(*) FROM tool_calls WHERE blocked_by_limit = 1"
        ).fetchone()[0]
    assert blocked_cnt == 1

    # B7: pkg/ops.py was in initial_context_files and read via tool -> reread_context_files
    assert "pkg/ops.py" in rec.initial_context_files
    assert "pkg/ops.py" in rec.tool_accessed_files
    assert "pkg/ops.py" in rec.reread_context_files

    # B8: Report excludes TIMED_OUT/FAILED runs from tasks_completed!
    summary = build_comparison_summary(
        experiment_id="b7_b8_exp", records=runner.store.load_records()
    )
    assert summary["aggregate"]["arm_b_graphlox"]["tasks_attempted"] == 1
    assert summary["aggregate"]["arm_b_graphlox"]["tasks_completed"] == 0
    assert summary["aggregate"]["arm_b_graphlox"]["tasks_failed_or_incomplete"] == 1
    md = render_comparison_markdown(summary)
    assert "Local Estimate" in md
    assert "reread_context_files" in md

    # 2. Verify B8: unexpected infra exception persists INFRASTRUCTURE_ERROR & flushes Langfuse
    flushed = {"count": 0, "updated": 0}

    class _FakeTrace:
        def generation(self, **_kw: Any) -> None:
            pass

        def span(self, **_kw: Any) -> None:
            pass

        def update(self, **_kw: Any) -> None:
            flushed["updated"] += 1

    class _FakeLangfuse:
        def trace(self, **_kw: Any) -> _FakeTrace:
            return _FakeTrace()

        def flush(self) -> None:
            flushed["count"] += 1

    obs = LangfusePilotObserver(ObservabilityConfig(langfuse_enabled=True), client=_FakeLangfuse())
    bad_runner = PilotExperimentRunner(
        cfg,
        provider=LiteLLMProvider(completion_fn=_mock_b7_b8),
        observer=obs,
        store=runner.store,
    )
    # Force an unhandled error during Arm B context generation via monkeypatching module function
    import graphlox.pilot.runner as runner_mod

    orig_gen = runner_mod.generate_arm_b_context

    def _boom(**_kw: Any) -> Any:
        raise RuntimeError("Simulated ADCO infrastructure crash")

    runner_mod.generate_arm_b_context = _boom
    try:
        err_res = bad_runner.run(resume=False, arms=[PilotArm.GRAPHLOX])
    finally:
        runner_mod.generate_arm_b_context = orig_gen

    err_rec = err_res.executed_records[0]
    assert err_rec.status == RunStatus.INFRASTRUCTURE_ERROR
    assert err_rec.termination_reason == "infrastructure_error"
    assert "Simulated ADCO infrastructure crash" in (err_rec.error or "")
    assert flushed["updated"] >= 1
    assert flushed["count"] >= 1
