# Agent-Agnostic Integration Guide (`Phase 1.11`)

GraphLox is **strictly agent-agnostic** and introduces **zero mandatory LLM provider SDKs**. Any coding agent (Claude Code, Codex, Cursor, custom Python agents, or MCP hosts) integrates via `src/graphlox/integrations/`.

## 1. Core Delivery Principle: Generation $\neq$ Model Delivery

GraphLox never assumes that scanning files, building a `ContextSelection`, or exporting a file to disk means an AI model actually consumed that context. Delivery follows an explicit three-step lifecycle:

1. **`PREPARED`:** `AgentContextBridge.prepare_context(...)` produces an immutable `ContextDeliveryEnvelope` carrying `delivery_id`, `context_hash`, `session_id`, `turn_index`, `context_epoch`, `total_tokens`, `evidence_symbol_ids`, `rendered_markdown`, and `assembled_context`. Zone 1 is **not** modified.
2. **`EXPORTED` (optional):** `bridge.export_envelope(env, path, fmt="markdown"|"json")` writes the envelope to disk. Zone 1 is **still not** modified.
3. **`DELIVERED_ACKNOWLEDGED`:** Once the host agent sends the prompt to its model, it submits a `DeliveryAcknowledgment(delivery_id, context_hash, session_id, turn_index, agent_id)`. `bridge.acknowledge_delivery(ack)` verifies `context_hash` and promotes delivered Zone-2 blocks into Zone 1, returning a `DeliveryReceipt`. Mismatched hashes return `DeliveryStatus.REJECTED`.

## 2. Python Integration Example

```python
from graphlox import AgentContextBridge, DeliveryAcknowledgment, GraphLoxWorkspace

ws = GraphLoxWorkspace("/path/to/repo")
ws.index()
bridge = AgentContextBridge(ws)

# Turn 1
env = bridge.prepare_context("Fix token normalization bug", token_budget=2000, session_id="agent_1")
# ... host agent sends env.rendered_markdown to LLM ...
receipt = bridge.acknowledge_delivery(
    DeliveryAcknowledgment(
        delivery_id=env.delivery_id,
        context_hash=env.context_hash,
        session_id="agent_1",
        turn_index=env.turn_index,
        agent_id="my_coding_agent",
    )
)
assert receipt.status.value == "delivered_acknowledged"
```

## 3. Optional Zero-Dependency MCP Adapter (`MCPToolHandler`)

`graphlox.integrations.MCPToolHandler` implements JSON-RPC 2.0 `tools/list` and `tools/call` handling using only Python's standard library (no external MCP SDK required). Exposed tools:
- `graphlox_index`
- `graphlox_inspect`
- `graphlox_get_context`
- `graphlox_acknowledge_delivery`
- `graphlox_reset_session`

Any stdio or HTTP transport loop can feed incoming JSON-RPC lines to `handler.handle_jsonrpc_message(raw_line)` and write the returned JSON string back to the client.
