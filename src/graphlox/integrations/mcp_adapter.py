"""Optional zero-dependency MCP-compatible JSON-RPC 2.0 adapter (Phase 1.11).

Isolated strictly in ``src/graphlox/integrations/`` with zero external SDK dependencies.
Any MCP stdio/HTTP host can dispatch ``tools/list`` and ``tools/call`` JSON-RPC requests
through :class:`MCPToolHandler`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from graphlox.api import GraphLoxWorkspace
from graphlox.assembly import AssembledContext, AssemblyMode
from graphlox.integrations.delivery import AgentContextBridge, DeliveryAcknowledgment
from graphlox.intelligence import TaskKind

TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "graphlox_index",
        "description": "Index or incrementally update the repository knowledge graph.",
        "inputSchema": {
            "type": "object",
            "properties": {"full_rebuild": {"type": "boolean", "default": False}},
        },
    },
    {
        "name": "graphlox_inspect",
        "description": "Inspect repository graph statistics and active assembly sessions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "graphlox_get_context",
        "description": (
            "Optimize and assemble budget-compliant context for a coding task using ADCO v1.1. "
            "Does not advance Zone 1 until graphlox_acknowledge_delivery is called."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["task"],
            "properties": {
                "task": {"type": "string"},
                "budget": {"type": "integer", "default": 4096},
                "mode": {
                    "type": "string",
                    "enum": ["two_zone_append_only", "fresh_render"],
                    "default": "two_zone_append_only",
                },
                "task_kind": {
                    "type": "string",
                    "enum": ["bug_fix", "feature", "refactor", "test", "explain"],
                    "default": "bug_fix",
                },
                "session_id": {"type": "string"},
                "explicit_constraints": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "graphlox_acknowledge_delivery",
        "description": "Explicitly acknowledge model delivery of a prepared context envelope.",
        "inputSchema": {
            "type": "object",
            "required": ["delivery_id", "context_hash", "session_id", "turn_index"],
            "properties": {
                "delivery_id": {"type": "string"},
                "context_hash": {"type": "string"},
                "session_id": {"type": "string"},
                "turn_index": {"type": "integer"},
                "agent_id": {"type": "string", "default": "mcp_client"},
            },
        },
    },
    {
        "name": "graphlox_reset_session",
        "description": "Reset a two-zone assembly session to a fresh context epoch.",
        "inputSchema": {
            "type": "object",
            "required": ["session_id"],
            "properties": {
                "session_id": {"type": "string"},
                "reason": {"type": "string", "default": "mcp_reset"},
            },
        },
    },
)


class MCPToolHandler:
    """Stateless-transport JSON-RPC 2.0 handler exposing GraphLox tools to MCP clients."""

    def __init__(self, workspace: GraphLoxWorkspace) -> None:
        self._workspace = workspace
        self._bridge = AgentContextBridge(workspace)

    def list_tools(self) -> list[dict[str, Any]]:
        return [dict(t) for t in TOOL_SCHEMAS]

    def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        if name == "graphlox_index":
            res = self._workspace.index(force_full_rebuild=bool(args.get("full_rebuild", False)))
            return {
                "repo_id": res.graph.repo_id,
                "files_reparsed": res.files_reparsed,
                "files_reused_from_cache": res.files_reused_from_cache,
                "full_rebuild_performed": res.full_rebuild_performed,
            }
        if name == "graphlox_inspect":
            return self._workspace.inspect()
        if name == "graphlox_get_context":
            env = self._bridge.prepare_context(
                str(args["task"]),
                token_budget=int(args["budget"]) if "budget" in args else None,
                mode=AssemblyMode(str(args.get("mode", AssemblyMode.TWO_ZONE_APPEND_ONLY.value))),
                task_kind=TaskKind(str(args.get("task_kind", TaskKind.BUG_FIX.value))),
                explicit_constraints=tuple(str(c) for c in args.get("explicit_constraints", ())),
                session_id=str(args["session_id"]) if args.get("session_id") else None,
            )
            return env.to_dict()
        if name == "graphlox_acknowledge_delivery":
            raw_ctx = args.get("assembled_context")
            ctx = AssembledContext.from_dict(raw_ctx) if isinstance(raw_ctx, Mapping) else None
            ack = DeliveryAcknowledgment(
                delivery_id=str(args["delivery_id"]),
                context_hash=str(args["context_hash"]),
                session_id=str(args["session_id"]),
                turn_index=int(args["turn_index"]),
                agent_id=str(args.get("agent_id", "mcp_client")),
            )
            receipt = self._bridge.acknowledge_delivery(ack, assembled_context=ctx)
            return {
                "delivery_id": receipt.delivery_id,
                "context_hash": receipt.context_hash,
                "session_id": receipt.session_id,
                "turn_index": receipt.turn_index,
                "status": receipt.status.value,
                "reason": receipt.reason,
            }
        if name == "graphlox_reset_session":
            state = self._workspace.reset_session(
                str(args["session_id"]), reason=str(args.get("reason", "mcp_reset"))
            )
            return state.to_dict()
        raise ValueError(f"Unknown GraphLox MCP tool: {name!r}")

    def handle_jsonrpc_message(self, raw_message: str) -> str:
        """Process a single JSON-RPC 2.0 request string and return a JSON-RPC 2.0 response."""
        req_id: Any = None
        try:
            payload = json.loads(raw_message)
            if not isinstance(payload, Mapping):
                raise ValueError("JSON-RPC payload must be an object")
            req_id = payload.get("id")
            method = str(payload.get("method", ""))
            params = payload.get("params") or {}
            if method == "initialize":
                result: Any = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "graphlox", "version": "0.1.0"},
                }
            elif method == "notifications/initialized":
                return ""
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                tool_name = str(params["name"])
                tool_args = params.get("arguments", {})
                tool_result = self.call_tool(tool_name, tool_args)
                result = {
                    "content": [{"type": "text", "text": json.dumps(tool_result, sort_keys=True)}]
                }
            else:
                return json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    },
                    sort_keys=True,
                )
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}, sort_keys=True)
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": str(exc)},
                },
                sort_keys=True,
            )
