# GraphLox Public Python API (`Phase 1.8`)

All primary user-facing classes are exported directly from the top-level `graphlox` package so callers never need to import deep internal modules.

## Quickstart Example

```python
from graphlox import (
    AssemblyMode,
    GraphLoxConfig,
    GraphLoxWorkspace,
    TaskKind,
)

# 1. Open and initialize a local Python repository workspace
ws = GraphLoxWorkspace("/path/to/repo", config=GraphLoxConfig(default_budget=2000))
ws.init()

# 2. Index (subsequent calls perform incremental SHA-256 updates automatically)
update = ws.index()
print(f"Indexed {len(update.graph.symbols())} symbols (reparsed={update.files_reparsed})")

# 3. Generate budget-compliant ADCO v1.1 + UDD-1 context
bundle = ws.build_context(
    "Fix AuthService.verify when calling normalize_token",
    token_budget=1500,
    mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
    task_kind=TaskKind.BUG_FIX,
    session_id="session_01",
)
print(f"Tokens: {bundle.context.total_tokens}/{bundle.context.token_budget}")
print(bundle.rendered_markdown)

# 4. ONLY after the prompt is actually delivered to an AI model, acknowledge delivery
next_session = ws.acknowledge_delivery("session_01", bundle.context)

# 5. Export Markdown or JSON artifacts
ws.export_context(bundle, "context.md", fmt="markdown")
ws.export_context(bundle, "context.json", fmt="json")
ws.export_graph_json("code_graph.json")
```

## Core Public Types

| Export | Purpose |
| :--- | :--- |
| `GraphLoxWorkspace` | Stateful repository facade (`init`, `index`, `inspect`, `load_graph`, `build_context`, `acknowledge_delivery`, `load_session`, `reset_session`, `export_context`, `export_graph_json`) |
| `GraphLoxConfig` | Immutable workspace configuration (`state_dir_name`, `default_budget`, `default_mode`, `default_task_kind`, `adco_config`) |
| `GraphLoxContextBundle` | Complete result bundling `intelligence`, `adco_result`, `assembly_result`, `rendered_markdown`, `to_dict()`, `to_json()` |
| `FileSystemSourceHashProvider` | Safe live `SourceHashProvider` rejecting path traversal and external symlinks |
| `ADCOOptimizer`, `ADCOConfig` | Direct access to the frozen ADCO v1.1 optimization engine |
| `ContextAssembler`, `AssemblyConfig`, `AssemblyMode` | Direct access to the pure, I/O-free Phase 1.7 context assembler |
| `AgentContextBridge`, `DeliveryAcknowledgment` | Agent-agnostic delivery & acknowledgment contracts |
