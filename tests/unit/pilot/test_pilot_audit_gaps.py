"""Targeted mocked audit tests closing verification gaps identified in pre-pilot audit.

Tests confirmed properties that were previously under-tested:
1. Exact multi-turn request/tool/response reconstruction from persisted ``model_calls.json``
   compared against the exact outgoing ``completion_fn`` payloads across all turns.
2. Symlink escape blocking on file tools (``read_file``, ``edit_file``, ``list_files``,
   ``search_code``) pointing outside the workspace.
3. Explicit cross-arm isolation (files created/edited by Arm A are absent from Arm B).
4. ``git apply --check`` validity of persisted ``final.patch`` on a fresh checkout
   (including newly created files).
5. ``max_tool_calls`` guardrail stops tool execution while keeping chat history valid.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from graphlox.intelligence.expansion import TaskKind
from graphlox.pilot.provider import LiteLLMProvider
from graphlox.pilot.runner import PilotExperimentRunner
from graphlox.pilot.schema import (
    AgentLimitsConfig,
    GraphLoxContextConfig,
    ObservabilityConfig,
    PilotExperimentConfig,
    PilotModelConfig,
    PilotRepoConfig,
    PilotTaskConfig,
)
from graphlox.pilot.tools import TOOL_DEFINITIONS, WorkspaceToolset


def _make_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "pkg").mkdir()
    (repo_dir / "tests").mkdir()
    (repo_dir / "pkg" / "__init__.py").write_text("from pkg.core import double\n", encoding="utf-8")
    (repo_dir / "pkg" / "core.py").write_text(
        "def double(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )
    (repo_dir / "tests" / "test_core.py").write_text(
        "from pkg.core import double\n\ndef test_double() -> None:\n    assert double(4) == 8\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "audit@graphlox.test"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "GraphLox Audit"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo_dir, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_file_tools_block_symlinks_escaping_workspace(tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("OUTSIDE_SECRET_CONTENT\n", encoding="utf-8")

    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "inside.py").write_text("VALUE = 1\n", encoding="utf-8")
    (ws / "escape_link.txt").symlink_to(outside)

    ts = WorkspaceToolset(
        workspace_root=ws,
        default_test_command=(sys.executable, "-m", "pytest", "-q"),
        limits=AgentLimitsConfig(),
    )

    tr_read = ts.execute(
        call_id="s1", turn_index=1, tool_name="read_file", raw_arguments={"path": "escape_link.txt"}
    )
    assert tr_read.ok is False
    assert "escapes workspace boundary" in (tr_read.error or "")

    tr_edit = ts.execute(
        call_id="s2",
        turn_index=1,
        tool_name="edit_file",
        raw_arguments={
            "path": "escape_link.txt",
            "old_text": "OUTSIDE_SECRET_CONTENT",
            "new_text": "PWNED",
        },
    )
    assert tr_edit.ok is False
    assert outside.read_text(encoding="utf-8") == "OUTSIDE_SECRET_CONTENT\n"

    tr_list = ts.execute(call_id="s3", turn_index=1, tool_name="list_files", raw_arguments={})
    assert tr_list.ok is True
    assert "escape_link.txt" not in tr_list.output
    assert "inside.py" in tr_list.output

    tr_search = ts.execute(
        call_id="s4",
        turn_index=1,
        tool_name="search_code",
        raw_arguments={"query": "OUTSIDE_SECRET_CONTENT"},
    )
    assert tr_search.ok is True
    assert "No matches found" in tr_search.output


def test_multiturn_request_reconstruction_cross_arm_isolation_and_git_apply(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    commit = _make_git_repo(repo)
    sent_payloads: list[tuple[str, dict[str, Any]]] = []
    arm_turns: dict[str, int] = {"A": 0, "B": 0}

    def _mock_completion(**kwargs: Any) -> dict[str, Any]:
        u_msg = kwargs["messages"][1]["content"]
        arm = "B" if "## GraphLox ADCO v1.2.1 Repository Context" in u_msg else "A"
        sent_payloads.append((arm, copy.deepcopy(kwargs)))
        arm_turns[arm] += 1
        t = arm_turns[arm]

        if arm == "A":
            if t == 1:
                # Arm A creates a marker file + edits pkg/core.py over two tool calls
                return {
                    "id": "a1",
                    "model": "mock-claude",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_a_1",
                                        "type": "function",
                                        "function": {
                                            "name": "edit_file",
                                            "arguments": json.dumps(
                                                {
                                                    "path": "pkg/arm_a_only.py",
                                                    "old_text": "",
                                                    "new_text": "MARKER = 'A'\n",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "call_a_2",
                                        "type": "function",
                                        "function": {
                                            "name": "edit_file",
                                            "arguments": json.dumps(
                                                {
                                                    "path": "pkg/core.py",
                                                    "old_text": "return x + 1",
                                                    "new_text": "return x * 2",
                                                }
                                            ),
                                        },
                                    },
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 40},
                }
            return {
                "id": "a2",
                "model": "mock-claude",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Arm A done."},
                    }
                ],
                "usage": {"prompt_tokens": 700, "completion_tokens": 20},
            }

        # Arm B lists files first to verify Arm A's marker file is NOT present, then fixes core.py
        if t == 1:
            return {
                "id": "b1",
                "model": "mock-claude",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_b_1",
                                    "type": "function",
                                    "function": {"name": "list_files", "arguments": "{}"},
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 450, "completion_tokens": 25},
            }
        if t == 2:
            return {
                "id": "b2",
                "model": "mock-claude",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_b_2",
                                    "type": "function",
                                    "function": {
                                        "name": "edit_file",
                                        "arguments": json.dumps(
                                            {
                                                "path": "pkg/core.py",
                                                "old_text": "return x + 1",
                                                "new_text": "return x * 2",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 600, "completion_tokens": 35},
            }
        return {
            "id": "b3",
            "model": "mock-claude",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Arm B done."},
                }
            ],
            "usage": {"prompt_tokens": 720, "completion_tokens": 20},
        }

    cfg = PilotExperimentConfig(
        experiment_id="audit_recon_v1",
        description="Audit reconstruction and cross-arm isolation",
        repo=PilotRepoConfig(
            repo_id="audit/pkg",
            repo_url="https://example.invalid/audit/pkg.git",
            local_path=str(repo),
            base_commit=commit,
            default_test_command=(sys.executable, "-m", "pytest", "-q"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="audit_t1",
                title="Fix double",
                description="Fix `double` in `pkg/core.py` to return `x * 2`.",
                task_kind=TaskKind.BUG_FIX,
            ),
        ),
        model=PilotModelConfig(model="openai/gpt-4.1-2025-04-14", temperature=0.0),
        limits=AgentLimitsConfig(max_turns=6, max_tool_calls=10),
        graphlox=GraphLoxContextConfig(algorithm_version="adco_v1_2_1", token_budget=1000),
        observability=ObservabilityConfig(langfuse_enabled=False),
        output_dir=str(tmp_path / "runs"),
    )

    runner = PilotExperimentRunner(cfg, provider=LiteLLMProvider(completion_fn=_mock_completion))
    res = runner.run(resume=False)
    rec_a, rec_b = res.executed_records

    # 1. Verify exact persisted model_calls.json matches EVERY outgoing payload verbatim
    for arm_label, rec in (("A", rec_a), ("B", rec_b)):
        art_path = runner.store.experiment_dir / "artifacts" / rec.attempt_id / "model_calls.json"
        persisted_calls = json.loads(art_path.read_text(encoding="utf-8"))
        actual_arm_payloads = [p for a, p in sent_payloads if a == arm_label]
        assert len(persisted_calls) == len(actual_arm_payloads)
        for saved, sent in zip(persisted_calls, actual_arm_payloads, strict=True):
            assert saved["normalized_messages"] == sent["messages"]
            assert saved["tool_definitions"] == sent["tools"]
            assert saved["tool_definitions"] == list(TOOL_DEFINITIONS)
        # Subsequent turn messages MUST start with prior turn's messages + assistant + tool results
        for prev, nxt in zip(persisted_calls, persisted_calls[1:], strict=False):
            expected_prefix = (
                prev["normalized_messages"]
                + [prev["assistant_message"]]
                + prev["tool_results_after_call"]
            )
            assert nxt["normalized_messages"] == expected_prefix

    # 2. Cross-arm isolation: Arm B's list_files did NOT see Arm A's marker file
    b_list_output = rec_b.tool_traces[0].output
    assert "pkg/arm_a_only.py" not in b_list_output
    assert "pkg/core.py" in b_list_output
    assert rec_a.changed_files == ("pkg/arm_a_only.py", "pkg/core.py")
    assert rec_b.changed_files == ("pkg/core.py",)

    # 3. Persisted git-worktree patch (including newly created file!) applies cleanly via git apply
    patch_a_path = runner.store.experiment_dir / "artifacts" / rec_a.attempt_id / "final.patch"
    verify_clone = tmp_path / "verify_clone"
    subprocess.run(["git", "clone", str(repo), str(verify_clone)], check=True, capture_output=True)
    apply_proc = subprocess.run(
        ["git", "-C", str(verify_clone), "apply", "--check", str(patch_a_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert apply_proc.returncode == 0, apply_proc.stderr


def test_max_tool_calls_limit_blocks_excess_tool_execution(tmp_path: Path) -> None:
    repo = tmp_path / "repo_lim"
    commit = _make_git_repo(repo)
    turn_n = {"n": 0}

    def _mock_tool_spam(**_kwargs: Any) -> dict[str, Any]:
        turn_n["n"] += 1
        if turn_n["n"] <= 2:
            return {
                "id": f"m{turn_n['n']}",
                "model": "mock-model",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": f"tc_{turn_n['n']}",
                                    "type": "function",
                                    "function": {"name": "list_files", "arguments": "{}"},
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            }
        return {
            "id": "m3",
            "model": "mock-model",
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "Stopped."}}
            ],
            "usage": {"prompt_tokens": 150, "completion_tokens": 10},
        }

    cfg = PilotExperimentConfig(
        experiment_id="audit_limit_v1",
        description="Verify max_tool_calls guardrail",
        repo=PilotRepoConfig(
            repo_id="audit/lim",
            repo_url="https://example.invalid/audit/lim.git",
            local_path=str(repo),
            base_commit=commit,
            default_test_command=(sys.executable, "-m", "pytest", "-q"),
        ),
        tasks=(
            PilotTaskConfig(
                task_id="lim_t1",
                title="Limit test",
                description="Inspect `double` in `pkg/core.py`.",
            ),
        ),
        model=PilotModelConfig(model="openai/gpt-4.1-2025-04-14"),
        limits=AgentLimitsConfig(max_turns=5, max_tool_calls=1),
        output_dir=str(tmp_path / "out_lim"),
    )

    runner = PilotExperimentRunner(cfg, provider=LiteLLMProvider(completion_fn=_mock_tool_spam))
    res = runner.run(resume=False, arms=[])  # ensure empty arms no-op works
    assert len(res.executed_records) == 0

    from graphlox.pilot.schema import PilotArm

    res_a = runner.run(resume=False, arms=[PilotArm.BASELINE])
    rec = res_a.executed_records[0]
    assert rec.total_tool_calls == 1  # second call was blocked by max_tool_calls=1
    assert "Tool-call limit reached (1)" in rec.model_calls[1].tool_results_after_call[0]["content"]
