"""End-to-end mocked integration tests for the GraphLox Controlled Pilot Runner.

Verifies:
- Identical task, model config, system prompt, tools, and limits across Arm A & Arm B.
- Clean git-worktree workspace isolation (zero cross-arm leakage or source mutation).
- Exact ADCO v1.2.1 context generation & pre-injection recording in Arm B.
- Zero GraphLox injection in Arm A (Baseline).
- Exact normalized request/tool/response trace recording in JSONL + SQLite + artifacts.
- Additional file access tracking after initial GraphLox context.
- Patch preservation (both edits and newly created files) & automated test evaluation.
- Resume & duplicate-attempt prevention.
- Side-by-side comparison report clearly separating measured vs unavailable (null) values.
- CLI `pilot validate-config`, `pilot preflight`, and `pilot report`.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from graphlox.cli import main as cli_main
from graphlox.intelligence.expansion import TaskKind
from graphlox.pilot.provider import LiteLLMProvider
from graphlox.pilot.runner import PilotExperimentRunner
from graphlox.pilot.schema import (
    AgentLimitsConfig,
    GraphLoxContextConfig,
    ObservabilityConfig,
    PilotArm,
    PilotExperimentConfig,
    PilotModelConfig,
    PilotRepoConfig,
    PilotTaskConfig,
)
from graphlox.pilot.tools import WorkspaceToolset


def _init_sample_git_repo(repo_dir: Path) -> str:
    """Create a clean temporary Python Git repo with a deliberate bug and unit test."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "calc").mkdir()
    (repo_dir / "tests").mkdir()
    (repo_dir / "calc" / "__init__.py").write_text(
        "from calc.pricing import apply_discount, Invoice\n", encoding="utf-8"
    )
    (repo_dir / "calc" / "rules.py").write_text(
        '"""Discount rules."""\n\n'
        "def clamp_rate(rate: float) -> float:\n"
        '    """Clamp discount rate into [0.0, 1.0]."""\n'
        "    if rate < 0.0:\n"
        "        raise ValueError('Discount rate must be non-negative')\n"
        "    return min(rate, 1.0)\n",
        encoding="utf-8",
    )
    (repo_dir / "calc" / "pricing.py").write_text(
        '"""Invoice pricing."""\n\n'
        "from calc.rules import clamp_rate\n\n"
        "def apply_discount(amount: float, rate: float) -> float:\n"
        '    """Return discounted amount (BUG: adds instead of subtracts)."""\n'
        "    eff = clamp_rate(rate)\n"
        "    return amount * (1.0 + eff)\n\n"
        "class Invoice:\n"
        "    def __init__(self, subtotal: float, rate: float = 0.0) -> None:\n"
        "        self.subtotal = subtotal\n"
        "        self.rate = rate\n\n"
        "    def total(self) -> float:\n"
        "        return apply_discount(self.subtotal, self.rate)\n",
        encoding="utf-8",
    )
    (repo_dir / "tests" / "test_pricing.py").write_text(
        "import pytest\n"
        "from calc.pricing import Invoice, apply_discount\n\n"
        "def test_apply_discount() -> None:\n"
        "    assert apply_discount(100.0, 0.2) == pytest.approx(80.0)\n"
        "    assert Invoice(200.0, 0.25).total() == pytest.approx(150.0)\n\n"
        "def test_negative_rate_rejected() -> None:\n"
        "    with pytest.raises(ValueError):\n"
        "        apply_discount(100.0, -0.1)\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "pilot@graphlox.test"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "GraphLox Pilot"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial buggy repo"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()
    return head


def _tool_call_resp(
    *,
    resp_id: str,
    model: str,
    tool_name: str,
    arguments: dict[str, Any],
    prompt_tokens: int | None,
    completion_tokens: int | None,
    cost: float | None = None,
    cache_read: int | None = None,
) -> dict[str, Any]:
    usage: dict[str, Any] | None = None
    if prompt_tokens is not None or completion_tokens is not None:
        usage = {}
        if prompt_tokens is not None:
            usage["prompt_tokens"] = prompt_tokens
        if completion_tokens is not None:
            usage["completion_tokens"] = completion_tokens
        if cache_read is not None:
            usage["cache_read_input_tokens"] = cache_read
    resp: dict[str, Any] = {
        "id": resp_id,
        "model": model,
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"tc_{resp_id}",
                            "type": "function",
                            "function": {
                                "name": tool_name,
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ],
                },
            }
        ],
    }
    if usage is not None:
        resp["usage"] = usage
    if cost is not None:
        resp["_hidden_params"] = {"response_cost": cost}
    return resp


def _final_resp(
    *,
    resp_id: str,
    model: str,
    content: str,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    cost: float | None = None,
    cache_read: int | None = None,
) -> dict[str, Any]:
    resp: dict[str, Any] = {
        "id": resp_id,
        "model": model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
    }
    if prompt_tokens is not None or completion_tokens is not None:
        usage: dict[str, Any] = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        }
        if cache_read is not None:
            usage["cache_read_input_tokens"] = cache_read
        resp["usage"] = usage
    if cost is not None:
        resp["_hidden_params"] = {"response_cost": cost}
    return resp


def test_workspace_toolset_safety_and_operations(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_sample_git_repo(repo)
    ts = WorkspaceToolset(
        workspace_root=repo,
        default_test_command=(sys.executable, "-m", "pytest", "-q"),
        limits=AgentLimitsConfig(),
    )

    # Path traversal blocked
    tr_bad = ts.execute(
        call_id="c1", turn_index=1, tool_name="read_file", raw_arguments={"path": "../etc/passwd"}
    )
    assert tr_bad.ok is False
    assert "traversal is prohibited" in (tr_bad.error or "").lower()

    # Shell injection in run_tests blocked
    tr_inj = ts.execute(
        call_id="c2",
        turn_index=1,
        tool_name="run_tests",
        raw_arguments={"command": "pytest -q && rm -rf /"},
    )
    assert tr_inj.ok is False
    assert "Disallowed shell operator" in (tr_inj.error or "")

    # Normal list_files / search_code / read_file / edit_file / run_tests
    tr_ls = ts.execute(call_id="c3", turn_index=1, tool_name="list_files", raw_arguments={})
    assert tr_ls.ok is True and "calc/pricing.py" in tr_ls.output

    tr_search = ts.execute(
        call_id="c4",
        turn_index=1,
        tool_name="search_code",
        raw_arguments={"query": "apply_discount"},
    )
    assert tr_search.ok is True and "calc/pricing.py" in tr_search.files_accessed

    tr_read = ts.execute(
        call_id="c5",
        turn_index=1,
        tool_name="read_file",
        raw_arguments={"path": "calc/pricing.py", "start_line": 1, "end_line": 10},
    )
    assert tr_read.ok is True and tr_read.files_accessed == ("calc/pricing.py",)


def test_controlled_pilot_runner_arm_a_vs_arm_b_resume_and_reports(tmp_path: Path) -> None:
    repo_dir = tmp_path / "sample_repo"
    commit_sha = _init_sample_git_repo(repo_dir)
    # Also create an untracked dirty file in source repo to prove git worktree isolation!
    (repo_dir / "UNTRACKED_DIRTY.txt").write_text("must not leak", encoding="utf-8")

    # Inspect incoming messages dynamically so Arm A explores (list -> read -> edit -> test -> stop)
    # while Arm B receives ADCO v1.2.1 context directly (edit -> read test -> run_tests -> stop).
    observed_requests: list[dict[str, Any]] = []
    arm_step: dict[str, int] = {"A": 0, "B": 0}

    def _mock_completion(**kwargs: Any) -> dict[str, Any]:
        observed_requests.append(kwargs)
        user_msg = kwargs["messages"][1]["content"]
        is_graphlox = "## GraphLox ADCO v1.2.1 Repository Context" in user_msg
        arm_key = "B" if is_graphlox else "A"
        arm_step[arm_key] += 1
        step = arm_step[arm_key]
        model = "claude-sonnet-4-20250514"

        if arm_key == "A":
            # Arm A (Baseline): must explore first (5 turns, higher cumulative input tokens)
            if step == 1:
                return _tool_call_resp(
                    resp_id="a1",
                    model=model,
                    tool_name="list_files",
                    arguments={},
                    prompt_tokens=600,
                    completion_tokens=40,
                    cost=0.0020,
                )
            if step == 2:
                return _tool_call_resp(
                    resp_id="a2",
                    model=model,
                    tool_name="read_file",
                    arguments={"path": "calc/pricing.py"},
                    prompt_tokens=900,
                    completion_tokens=45,
                    cost=0.0030,
                )
            if step == 3:
                return _tool_call_resp(
                    resp_id="a3",
                    model=model,
                    tool_name="edit_file",
                    arguments={
                        "path": "calc/pricing.py",
                        "old_text": "return amount * (1.0 + eff)",
                        "new_text": "return amount * (1.0 - eff)",
                    },
                    prompt_tokens=1300,
                    completion_tokens=60,
                    cost=0.0042,
                )
            if step == 4:
                return _tool_call_resp(
                    resp_id="a4",
                    model=model,
                    tool_name="run_tests",
                    arguments={},
                    prompt_tokens=1500,
                    completion_tokens=30,
                    cost=0.0046,
                )
            return _final_resp(
                resp_id="a5",
                model=model,
                content="Fixed apply_discount in calc/pricing.py; pytest passed.",
                prompt_tokens=1700,
                completion_tokens=50,
                cost=0.0052,
            )

        # Arm B (GraphLox): already has apply_discount + clamp_rate in initial context!
        if step == 1:
            return _tool_call_resp(
                resp_id="b1",
                model=model,
                tool_name="edit_file",
                arguments={
                    "path": "calc/pricing.py",
                    "old_text": "return amount * (1.0 + eff)",
                    "new_text": "return amount * (1.0 - eff)",
                },
                prompt_tokens=850,
                completion_tokens=55,
                cost=0.0028,
                cache_read=0,
            )
        if step == 2:
            # Access an additional file (tests/test_pricing.py) + create a small helper note file
            return _tool_call_resp(
                resp_id="b2",
                model=model,
                tool_name="read_file",
                arguments={"path": "tests/test_pricing.py"},
                prompt_tokens=950,
                completion_tokens=35,
                cost=0.0025,
                cache_read=700,
            )
        if step == 3:
            return _tool_call_resp(
                resp_id="b3",
                model=model,
                tool_name="run_tests",
                arguments={},
                prompt_tokens=1100,
                completion_tokens=30,
                cost=0.0027,
                cache_read=800,
            )
        return _final_resp(
            resp_id="b4",
            model=model,
            content="Fixed apply_discount using ADCO v1.2.1 context; pytest passed.",
            prompt_tokens=1200,
            completion_tokens=45,
            cost=0.0030,
            cache_read=900,
        )

    out_dir = tmp_path / "pilot_runs"
    cfg = PilotExperimentConfig(
        experiment_id="pilot_mock_test_v1",
        description="Automated test comparing Arm A vs Arm B",
        repo=PilotRepoConfig(
            repo_id="demo/calc",
            repo_url="https://example.com/demo/calc.git",
            local_path=str(repo_dir),
            base_commit=commit_sha,
            default_test_command=(sys.executable, "-m", "pytest", "-q"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="task_fix_discount",
                title="Fix apply_discount sign bug",
                description=(
                    "Fix `apply_discount` in `calc/pricing.py`: it currently adds the "
                    "clamped discount rate from `clamp_rate` instead of subtracting it."
                ),
                task_kind=TaskKind.BUG_FIX,
            ),
        ),
        model=PilotModelConfig(model="anthropic/claude-sonnet-4-20250514", temperature=0.0),
        limits=AgentLimitsConfig(max_turns=10, max_tool_calls=20),
        graphlox=GraphLoxContextConfig(algorithm_version="adco_v1_2_1", token_budget=1200),
        observability=ObservabilityConfig(langfuse_enabled=False),
        output_dir=str(out_dir),
    )

    provider = LiteLLMProvider(completion_fn=_mock_completion)
    runner = PilotExperimentRunner(cfg, provider=provider)
    pf = runner.preflight()
    assert pf.ready is True
    assert pf.total_planned_runs == 2
    assert pf.remaining_runs == 2

    res = runner.run(resume=True)
    assert len(res.executed_records) == 2
    assert res.skipped_completed == 0

    rec_a, rec_b = res.executed_records
    assert rec_a.arm == PilotArm.BASELINE
    assert rec_b.arm == PilotArm.GRAPHLOX

    # 1. Identical task, model config, system prompt, limits, commit SHA, working tree SHA
    assert rec_a.user_task == rec_b.user_task
    assert rec_a.model_config == rec_b.model_config
    assert rec_a.system_prompt == rec_b.system_prompt
    assert rec_a.limits == rec_b.limits
    assert rec_a.workspace.commit_sha == commit_sha
    assert rec_b.workspace.commit_sha == commit_sha
    assert rec_a.workspace.working_tree_sha256 == rec_b.workspace.working_tree_sha256
    assert rec_a.workspace.workspace_path != rec_b.workspace.workspace_path
    assert rec_a.workspace.source_is_dirty is True
    assert rec_a.workspace.workspace_git_status == ""  # dirty file did not leak!
    assert "return amount * (1.0 + eff)" in (repo_dir / "calc" / "pricing.py").read_text()

    # 2. Baseline has NO GraphLox injection; Arm B has exact ADCO v1.2.1 context saved
    assert rec_a.graphlox_context is None
    assert rec_a.usage_totals.initial_graphlox_context_tokens is None
    first_user_a = rec_a.model_calls[0].normalized_messages[1]["content"]
    assert "## GraphLox ADCO v1.2.1 Repository Context" not in first_user_a

    assert rec_b.graphlox_context is not None
    assert rec_b.graphlox_context.algorithm_version == "adco_v1_2_1"
    assert rec_b.graphlox_context.budget_compliant is True
    assert rec_b.graphlox_context.initial_context_tokens > 0
    assert len(rec_b.graphlox_context.selected_nodes) > 0
    assert len(rec_b.graphlox_context.selected_spans) > 0
    first_user_b = rec_b.model_calls[0].normalized_messages[1]["content"]
    assert rec_b.graphlox_context.rendered_context in first_user_b

    # 3. Initial GraphLox context tokens strictly distinct from cumulative model input tokens
    assert rec_a.usage_totals.total_model_input_tokens == 600 + 900 + 1300 + 1500 + 1700
    assert rec_b.usage_totals.total_model_input_tokens == 850 + 950 + 1100 + 1200
    assert (
        rec_b.usage_totals.initial_graphlox_context_tokens
        == rec_b.graphlox_context.initial_context_tokens
    )
    assert rec_b.usage_totals.total_cache_read_tokens == 2400
    assert rec_b.usage_totals.total_cost_usd == pytest.approx(0.011)

    # 4. Additional files accessed after initial GraphLox context recorded
    assert "tests/test_pricing.py" in rec_b.all_files_accessed
    assert rec_b.changed_files == ("calc/pricing.py",)
    assert rec_a.changed_files == ("calc/pricing.py",)

    # 5. Automated post-run test evaluation passed for both arms & patches persisted
    assert rec_a.evaluation is not None and rec_a.evaluation.passed is True
    assert rec_b.evaluation is not None and rec_b.evaluation.passed is True
    assert rec_a.final_patch_sha256 is not None
    assert rec_b.final_patch_sha256 is not None

    # Verify per-attempt artifacts and exact request reconstruction
    exp_dir = runner.store.experiment_dir
    patch_b = (exp_dir / "artifacts" / rec_b.attempt_id / "final.patch").read_text(encoding="utf-8")
    assert "-    return amount * (1.0 + eff)" in patch_b
    assert "+    return amount * (1.0 - eff)" in patch_b
    ctx_file = (exp_dir / "artifacts" / rec_b.attempt_id / "graphlox_context.txt").read_text(
        encoding="utf-8"
    )
    assert ctx_file == rec_b.graphlox_context.rendered_context

    # Verify authoritative SQLite & JSONL parity
    assert runner.store.jsonl_path.is_file()
    assert runner.store.sqlite_path.is_file()
    with sqlite3.connect(runner.store.sqlite_path) as conn:
        run_cnt = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        call_cnt = conn.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0]
        tool_cnt = conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0]
    assert run_cnt == 2
    assert call_cnt == 9  # 5 Arm A + 4 Arm B
    assert tool_cnt == 7  # 4 Arm A + 3 Arm B

    # 6. Duplicate attempt_id rejected & resume skips already-completed runs
    with pytest.raises(ValueError, match="Duplicate attempt_id"):
        runner.store.append_record(rec_a)

    res_resume = runner.run(resume=True)
    assert len(res_resume.executed_records) == 0
    assert res_resume.skipped_completed == 2

    # 7. Side-by-side comparison report created & accurate
    md_text = res.comparison_md_path.read_text(encoding="utf-8")
    assert "Arm A (Baseline)" in md_text
    assert "Arm B (GraphLox)" in md_text
    assert "Development pilot comparison only" in md_text
    assert "-31.67%" in md_text  # (4100 - 6000) / 6000 = -31.67%

    # 8. CLI report regeneration & validate-config work cleanly
    rc_val = cli_main(
        ["pilot", "validate-config", "--config", "experiments/pilot/pilot_config.example.json"]
    )
    assert rc_val == 0
    rc_rep = cli_main(
        [
            "pilot",
            "report",
            "--output-dir",
            str(out_dir),
            "--experiment-id",
            cfg.experiment_id,
            "--format",
            "json",
        ]
    )
    assert rc_rep == 0


def test_pilot_handles_failing_tests_new_files_and_unavailable_usage(tmp_path: Path) -> None:
    repo_dir = tmp_path / "plain_repo"
    # Non-git directory tests clean_copy isolation mode + new-file patch capture + null usage
    (repo_dir / "pkg").mkdir(parents=True)
    (repo_dir / "tests").mkdir(parents=True)
    (repo_dir / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "pkg" / "math_ops.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    (repo_dir / "tests" / "test_math_ops.py").write_text(
        "from pkg.math_ops import add\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    step = {"n": 0}

    def _mock_no_usage(**kwargs: Any) -> dict[str, Any]:
        step["n"] += 1
        # Creates a new file without fixing the bug, and emits NO usage metadata at all
        if step["n"] in (1, 3):
            return _tool_call_resp(
                resp_id=f"u{step['n']}",
                model="mock-model",
                tool_name="edit_file",
                arguments={"path": "pkg/notes.py", "old_text": "", "new_text": "NOTE = 1\n"},
                prompt_tokens=None,
                completion_tokens=None,
                cost=None,
            )
        return _final_resp(
            resp_id=f"u{step['n']}",
            model="mock-model",
            content="Created notes file.",
            prompt_tokens=None,
            completion_tokens=None,
            cost=None,
        )

    cfg = PilotExperimentConfig(
        experiment_id="pilot_fail_null_usage",
        description="Test failing eval & null usage reporting",
        repo=PilotRepoConfig(
            repo_id="demo/plain",
            repo_url="https://example.com/demo/plain.git",
            local_path=str(repo_dir),
            default_test_command=(sys.executable, "-m", "pytest", "-q"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="task_add_bug",
                title="Fix add bug",
                description="Fix `add` in `pkg/math_ops.py` so `add(2, 3) == 5`.",
                task_kind=TaskKind.BUG_FIX,
            ),
        ),
        model=PilotModelConfig(model="openai/gpt-4.1-2025-04-14"),
        output_dir=str(tmp_path / "out"),
    )
    runner = PilotExperimentRunner(cfg, provider=LiteLLMProvider(completion_fn=_mock_no_usage))
    res = runner.run(resume=False)
    rec_a, rec_b = res.executed_records

    assert rec_a.workspace.isolation_mode == "clean_copy"
    assert rec_a.workspace.working_tree_sha256 == rec_b.workspace.working_tree_sha256
    assert rec_a.changed_files == ("pkg/notes.py",)
    assert rec_b.changed_files == ("pkg/notes.py",)
    assert rec_a.evaluation is not None and rec_a.evaluation.passed is False
    assert rec_b.evaluation is not None and rec_b.evaluation.passed is False
    assert rec_a.usage_totals.total_model_input_tokens is None
    assert rec_b.usage_totals.total_model_input_tokens is None
    assert rec_a.usage_totals.total_cost_usd is None
    assert rec_b.usage_totals.initial_graphlox_context_tokens is not None

    md = res.comparison_md_path.read_text(encoding="utf-8")
    assert "unavailable (null)" in md
    assert "FAIL" in md
