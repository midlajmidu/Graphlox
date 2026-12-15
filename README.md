# GraphLox

**Working Research Title:** *GraphLox: An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*

> **Status:** **Implementation Complete** — Python-first, independent Apache-2.0 framework implementing Repository Intelligence, Incremental SHA-256 Graph Updates, Deterministic Candidate Intelligence (`UDD-2`), Frozen **ADCO v1.1** Context Optimization (with optional SciPy/HiGHS MILP Oracle), Two-Zone Cache-Aware Context Assembly (`UDD-1`), Public Python API, `graphlox` CLI, Agent-Agnostic Delivery/MCP Contracts, and Reproducible Offline Benchmarking.  
> *Note:* Prompt-cache cost savings and live SWE-bench resolve rates require external LLM API credentials and remain unmeasured offline (see [docs/limitations.md](docs/limitations.md)).

---

## 1. Overview & Architecture

**GraphLox** optimizes repository context supplied to AI coding agents under strict token budgets while preserving 1-hop mandatory dependency contracts (`Tier 3 full_code -> Tier 2 signature`), source provenance, and deterministic reproducibility. GraphLox has **zero external knowledge-graph application dependencies** (Strategy D, [ADR-001](docs/decisions/ADR-001-graphify-foundation.md)).

```text
Layer A: Ingestion & Incremental Updates (src/graphlox/ingestion/, parsing/)
   ▼
Layer B: Knowledge Graph & Persistence   (src/graphlox/graph/, persistence/)
   ▼
Layer D: Candidate Intelligence (UDD-2)  (src/graphlox/intelligence/)
   ▼
Layer E: ADCO v1.1 Optimization Engine   (src/graphlox/optimization/)
   ▼
Layer F: Two-Zone Context Assembly (UDD-1) (src/graphlox/assembly/)
   ├──► Layer G: Public API, CLI & Agent Integrations (api.py, cli.py, integrations/)
   └──► Layer H: Reproducible Offline Benchmarks      (benchmarks/, experiments/)
```

---

## 2. Installation

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/):

```bash
# Core + dev tools (locked in uv.lock)
uv sync --frozen --extra dev

# Optional: include SciPy/HiGHS offline MILP oracle
uv sync --frozen --extra dev --extra experiments
```

---

## 3. Quickstart

### Command-Line Interface

```bash
# Initialize and index a Python repository
uv run graphlox init --root /path/to/repo
uv run graphlox index --root /path/to/repo
uv run graphlox inspect --root /path/to/repo

# Generate strictly budget-compliant ADCO v1.1 context
uv run graphlox context \
  --root /path/to/repo \
  --task "Fix AuthService.verify when calling normalize_token" \
  --budget 2000 \
  --mode two_zone_append_only \
  --session dev_01

# Export context or run the built-in repo-disjoint 10-task offline benchmark
uv run graphlox export --root /path/to/repo --task "Fix auth" --budget 2000 --output ctx.md
uv run graphlox benchmark --root . --budgets 400,1000 --output-dir experiments/results
```

### Python API

```python
from graphlox import AssemblyMode, GraphLoxWorkspace, TaskKind

ws = GraphLoxWorkspace("/path/to/repo")
ws.index()
bundle = ws.build_context(
    "Fix AuthService.verify when calling normalize_token",
    token_budget=1500,
    mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
    task_kind=TaskKind.BUG_FIX,
    session_id="session_01",
)
print(bundle.rendered_markdown)

# Only advance Zone 1 after confirmed delivery to an AI model:
ws.acknowledge_delivery("session_01", bundle.context)
```

---

## 4. Documentation Index

- [Architecture Overview](docs/architecture.md)
- [Development & Reproducibility Guide](docs/development.md) | [Reproducibility Details](docs/reproducibility.md)
- [Python Parsing](docs/python_parsing.md) | [Knowledge Graph](docs/knowledge_graph.md) | [Candidate Intelligence](docs/candidate_intelligence.md)
- [ADCO v1.1 Optimization Engine](docs/optimization_engine.md) | [Context Assembly (UDD-1)](docs/context_assembly.md)
- [Public Python API](docs/python_api.md) | [CLI Reference](docs/cli.md) | [Agent Integrations & MCP](docs/integrations.md)
- [Benchmarking](docs/benchmarking.md) | [Troubleshooting](docs/troubleshooting.md) | [Known Limitations](docs/limitations.md)
- [Frozen ADCO v1.1 Spec](research/15_adco_v1_1_specification.md) | [Phase 0.5.1 Consistency Audit](research/16_adco_v1_1_final_consistency_audit.md)

---

## 5. Verification

```bash
uv run pytest --cov=graphlox --cov-report=term-missing
uv run ruff check .
uv run ruff format --check .
uv run mypy src/graphlox
```

## 6. License

Licensed under the **Apache License 2.0** (see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)).
# Graphlox
