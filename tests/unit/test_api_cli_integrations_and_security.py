"""Tests for Phase 1.8 Public API, Phase 1.9 CLI, Phase 1.11 Agent Delivery/MCP, and Security."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from graphlox import (
    AgentContextBridge,
    AssemblyMode,
    DeliveryAcknowledgment,
    DeliveryStatus,
    FileSystemSourceHashProvider,
    GraphLoxWorkspace,
    TaskKind,
)
from graphlox.cli import main as cli_main
from graphlox.integrations import MCPToolHandler

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1] / "fixtures" / "python_repositories" / "sample_repo"
)


def _copy_fixture(tmp_path: Path) -> Path:
    dest = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, dest)
    return dest


def test_public_workspace_api_end_to_end_and_security_controls(tmp_path: Path) -> None:
    repo = _copy_fixture(tmp_path)

    # Security: add a malicious-looking Python file that would raise if executed.
    # GraphLox MUST parse statically via Tree-sitter without ever executing repo code!
    (repo / "pkg" / "untrusted.py").write_text(
        "import os\nos.system('exit 99')\nraise RuntimeError('MUST_NOT_EXECUTE')\n",
        encoding="utf-8",
    )

    # Security: symlink escaping repo root must be rejected by FileSystemSourceHashProvider.
    outside = tmp_path / "secret_outside.py"
    outside.write_text("SECRET = 'top_secret'\n", encoding="utf-8")
    escape_link = repo / "pkg" / "escape_link.py"
    escape_link.symlink_to(outside)

    ws = GraphLoxWorkspace(repo)
    ws.init()
    idx = ws.index()
    assert idx.persisted is True
    info = ws.inspect()
    assert info["symbol_count"] > 0

    # Hash provider rejects traversal, outside symlinks, and mismatched repo_id.
    hp = FileSystemSourceHashProvider(repo, ws.repo_id)
    assert hp.get_source_hash(ws.repo_id, "../secret_outside.py") is None
    assert hp.get_source_hash(ws.repo_id, "pkg/escape_link.py") is None
    assert hp.get_source_hash("wrong_repo", "pkg/service.py") is None
    assert hp.get_source_hash(ws.repo_id, "pkg/service.py") is not None

    # Build context -> export -> explicit delivery ack -> Turn 2 Zone-1 reuse!
    b1 = ws.build_context(
        "Fix `AuthService.verify` in pkg/service.py",
        token_budget=400,
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        task_kind=TaskKind.BUG_FIX,
        session_id="dev_sess",
    )
    assert b1.context.within_budget
    assert b1.context.stable_zone.blocks == ()

    md_path = ws.export_context(b1, tmp_path / "out.md", fmt="markdown")
    json_path = ws.export_context(b1, tmp_path / "out.json", fmt="json")
    graph_json = ws.export_graph_json(tmp_path / "graph.json")
    assert md_path.exists() and json_path.exists() and graph_json.exists()

    # Exporting to disk does NOT mark context delivered to model!
    assert ws.load_session("dev_sess") is None

    # Explicit acknowledgment persists Zone 1 for Turn 2.
    s1 = ws.acknowledge_delivery("dev_sess", b1.context)
    assert s1.delivered_to_model is True
    assert ws.list_sessions() == ["dev_sess"]

    b2 = ws.build_context(
        "Fix `AuthService.verify` and inspect `normalize_token`",
        token_budget=500,
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        session_id="dev_sess",
    )
    assert len(b2.context.stable_zone.blocks) > 0
    assert b2.context.total_tokens <= 500

    # Session reset increments context_epoch.
    reset_s = ws.reset_session("dev_sess", reason="test_reset")
    assert reset_s.context_epoch == s1.context_epoch + 1


def test_agent_delivery_bridge_and_mcp_jsonrpc_adapter(tmp_path: Path) -> None:
    repo = _copy_fixture(tmp_path)
    ws = GraphLoxWorkspace(repo)
    ws.index()

    bridge = AgentContextBridge(ws)
    env = bridge.prepare_context(
        "Fix `AuthService.verify` in pkg/service.py",
        token_budget=400,
        session_id="agent_1",
    )
    assert env.status == DeliveryStatus.PREPARED
    exported = bridge.export_envelope(env, tmp_path / "env.json", fmt="json")
    assert exported.status == DeliveryStatus.EXPORTED
    assert ws.load_session("agent_1") is None  # Export != model delivery!

    # Mismatched context_hash is rejected cleanly.
    bad_ack = DeliveryAcknowledgment(
        delivery_id=env.delivery_id,
        context_hash="0" * 64,
        session_id="agent_1",
        turn_index=env.turn_index,
    )
    bad_receipt = bridge.acknowledge_delivery(bad_ack)
    assert bad_receipt.status == DeliveryStatus.REJECTED

    # Valid acknowledgment advances session state.
    good_ack = DeliveryAcknowledgment(
        delivery_id=env.delivery_id,
        context_hash=env.context_hash,
        session_id="agent_1",
        turn_index=env.turn_index,
        agent_id="claude_code",
    )
    receipt = bridge.acknowledge_delivery(good_ack)
    assert receipt.status == DeliveryStatus.DELIVERED_ACKNOWLEDGED
    assert receipt.next_session_state is not None
    assert receipt.next_session_state.delivered_to_model is True

    # MCP JSON-RPC 2.0 adapter works with zero external SDKs (including MCP handshake).
    handler = MCPToolHandler(ws)
    init_resp = json.loads(
        handler.handle_jsonrpc_message(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                }
            )
        )
    )
    assert init_resp["result"]["serverInfo"]["name"] == "graphlox"
    assert (
        handler.handle_jsonrpc_message(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )
        == ""
    )
    list_resp = json.loads(
        handler.handle_jsonrpc_message(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        )
    )
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert {
        "graphlox_index",
        "graphlox_inspect",
        "graphlox_get_context",
        "graphlox_acknowledge_delivery",
    } <= tool_names

    call_resp = json.loads(
        handler.handle_jsonrpc_message(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "graphlox_get_context",
                        "arguments": {
                            "task": "Fix AuthService.verify",
                            "budget": 350,
                            "session_id": "mcp_sess",
                        },
                    },
                }
            )
        )
    )
    env_data = json.loads(call_resp["result"]["content"][0]["text"])
    assert env_data["total_tokens"] <= 350

    ack_resp = json.loads(
        handler.handle_jsonrpc_message(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "graphlox_acknowledge_delivery",
                        "arguments": {
                            "delivery_id": env_data["delivery_id"],
                            "context_hash": env_data["context_hash"],
                            "session_id": "mcp_sess",
                            "turn_index": env_data["turn_index"],
                        },
                    },
                }
            )
        )
    )
    ack_data = json.loads(ack_resp["result"]["content"][0]["text"])
    assert ack_data["status"] == "delivered_acknowledged"


def test_cli_end_to_end_subcommands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _copy_fixture(tmp_path)

    assert cli_main(["init", "--root", str(repo), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "initialized"

    assert cli_main(["index", "--root", str(repo), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["symbol_count"] > 0

    assert cli_main(["inspect", "--root", str(repo), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["source_file_count"] > 0

    assert cli_main(["validate", "--root", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    assert (
        cli_main(
            [
                "context",
                "--root",
                str(repo),
                "--task",
                "Fix AuthService.verify",
                "--budget",
                "400",
                "--session",
                "cli_s1",
                "--ack",
                "--format",
                "json",
            ]
        )
        == 0
    )
    ctx_out = json.loads(capsys.readouterr().out)
    assert ctx_out["assembled_context"]["total_tokens"] <= 400

    assert cli_main(["session", "list", "--root", str(repo)]) == 0
    assert "cli_s1" in json.loads(capsys.readouterr().out)["sessions"]

    assert cli_main(["session", "inspect", "--root", str(repo), "--session", "cli_s1"]) == 0
    assert json.loads(capsys.readouterr().out)["delivered_to_model"] is True

    assert cli_main(["session", "reset", "--root", str(repo), "--session", "cli_s1"]) == 0
    assert json.loads(capsys.readouterr().out)["context_epoch"] == 2

    out_md = tmp_path / "exported.md"
    assert (
        cli_main(
            [
                "export",
                "--root",
                str(repo),
                "--task",
                "Fix AuthService.verify",
                "--budget",
                "400",
                "--output",
                str(out_md),
            ]
        )
        == 0
    )
    assert out_md.exists()

    # Error handling returns non-zero exit status cleanly.
    assert cli_main(["inspect", "--root", str(tmp_path / "nonexistent_dir")]) == 1
