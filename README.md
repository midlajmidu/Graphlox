# GraphLox

**Working Research Title:** *GraphLox: An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*

> **Status:** Independent Python-first, Apache-2.0 research and software framework implementing Repository Intelligence, Incremental SHA-256 Graph Updates, Conservative OOP Dependency Resolution, Deterministic Candidate Intelligence (`UDD-2`), Frozen **ADCO v1.1** (default) and **ADCO v1.2.1** (opt-in) Context Optimization (with optional SciPy/HiGHS MILP Oracles), Two-Zone Cache-Aware Context Assembly (`UDD-1`), Public Python API, `graphlox` CLI, Agent-Agnostic Delivery & MCP JSON-RPC 2.0 Adapter, Offline Benchmarks, Phase 4 Live Evaluation Runner & Statistical Analysis Pipeline, and Standalone Controlled Pilot Runner.  
> *Note:* Live LLM prompt-cache savings and held-out SWE-bench resolve rates require external LLM API credentials and Docker container execution; no live held-out claims are fabricated offline (see [docs/limitations.md](docs/limitations.md)).

---

## 1. Overview & Architecture

**GraphLox** optimizes repository context supplied to AI coding agents under strict token budgets while preserving 1-hop mandatory dependency contracts (`Tier 3 full_code -> Tier 2 signature`), exact source provenance, freshness safety, and deterministic reproducibility. GraphLox has **zero external knowledge-graph application dependencies** (Strategy D, [ADR-001](docs/decisions/ADR-001-graphify-foundation.md)).

```text
Layer A: Ingestion & Incremental Updates       (src/graphlox/ingestion/, parsing/)
   ▼
Layer B: Knowledge Graph, OOP Resolver & Store (src/graphlox/graph/, persistence/)
   ▼
Layer D: Candidate Intelligence (UDD-2)        (src/graphlox/intelligence/)
   ▼
Layer E: Context Optimization Engines
   ├── ADCO v1.1   [default, frozen]           (src/graphlox/optimization/)
   └── ADCO v1.2.1 [opt-in, frozen]            (src/graphlox/adco_v121/)
   ▼
Layer F: Two-Zone Context Assembly (UDD-1)     (src/graphlox/assembly/)
   ├──► Layer G: Public API, CLI & MCP Adapter (api.py, cli.py, integrations/)
   ├──► Layer H: Offline Benchmarks & Harness  (benchmarks/, experiments/)
   ├──► Layer I: Phase 4 Live Eval & Analysis  (src/graphlox/live_eval/)
   └──► Layer J: Controlled Arm A vs B Pilot   (src/graphlox/pilot/)
```

### Core Capabilities

- **Repository Intelligence & Graph Persistence:** Tree-sitter Python parsing (`tree-sitter-python`), canonical 5-relation `NetworkX MultiDiGraph` (`CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `REFERENCES`), conservative OOP method resolution (`oop_resolver.py`), SQLite + deterministic JSON persistence, and SHA-256 incremental re-indexing.
- **Frozen Optimization Engines:**
  - **ADCO v1.1 (`adco_v1_1`, default):** Submodular-style marginal-gain greedy optimizer with 1-hop mandatory Tier-3 → Tier-2 dependency closure, hard span-containment deduplication, fixed-seed task-weighted PPR, strict final token-budget enforcement (`Tok(Render) <= B`), and optional HiGHS MILP oracle.
  - **ADCO v1.2.1 (`adco_v1_2_1`, opt-in):** Extends v1.1 without modifying it — adding edit-target body preservation, bounded-regret anchor selection, compact class Tier-2 representation, hub-damped PPR, dual-regime (`STRICT` / `RELAXED_DIAGNOSTIC`) dependency handling, and independent HiGHS MILP verification.
- **Two-Zone Context Assembly (`UDD-1`):** Append-only stable Zone 1 prefix + dynamic Zone 2 turn delta, explicit `PREFIX_RESET` on budget overflow, injected `SourceHashProvider` live freshness checks (`VERIFIED_FRESH` / `SNAPSHOT_ONLY` / `STALE` / `MISSING_SOURCE` / `VERIFICATION_ERROR`), and strict stale-source exclusion.
- **Agent Integrations & MCP Adapter:** Provider-agnostic delivery payloads (`DeliveryPayload`) and an in-process JSON-RPC 2.0 `MCPToolHandler` (`src/graphlox/integrations/mcp_adapter.py`). *Limitation:* A standalone long-lived stdio/HTTP MCP server daemon CLI is not yet packaged; agents invoke `MCPToolHandler` programmatically or via the `graphlox` CLI.
- **Evaluation, Live Runner & Statistical Analysis:**
  - Reproducible offline benchmark suite (`src/graphlox/benchmarks/`) and 18-arm ADCO v1.2.1 harness (`v121_harness.py`).
  - Phase 4 live evaluation runner (`src/graphlox/live_eval/`, `graphlox eval`) with atomic JSONL telemetry, Docker test-validation hooks, held-out split guards, and preregistered statistical analysis (`analysis.py` / `graphlox eval analyze`: Cochran's Q, exact two-sided McNemar, Holm–Bonferroni family control, paired Wilcoxon signed-rank, Cliff's delta, deterministic paired bootstrap CIs, and automated 5-gate falsification audit).
  - Standalone controlled Arm A (baseline) vs. Arm B (GraphLox ADCO v1.2.1) coding pilot runner (`src/graphlox/pilot/`, `graphlox pilot`).

---

## 2. Installation

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/):

```bash
# Core + development & test tools (locked in uv.lock)
uv sync --frozen --extra dev

# Optional: include SciPy/HiGHS MILP oracle and exact statistical distributions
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

# Generate strictly budget-compliant ADCO v1.1 (default) or ADCO v1.2.1 context
uv run graphlox context \
  --root /path/to/repo \
  --task "Fix AuthService.verify when calling normalize_token" \
  --budget 2000 \
  --algorithm adco_v1_1 \
  --mode two_zone_append_only \
  --session dev_01

# Opt in to ADCO v1.2.1 (with conservative OOP resolution during indexing)
uv run graphlox index --root /path/to/repo --algorithm adco_v1_2_1 --full
uv run graphlox context \
  --root /path/to/repo \
  --task "Fix AuthService.verify when calling normalize_token" \
  --budget 2000 \
  --algorithm adco_v1_2_1

# Export context or canonical CodeGraph JSON
uv run graphlox export --root /path/to/repo --task "Fix auth" --budget 2000 --output ctx.md

# Run the built-in repo-disjoint offline benchmark suite
uv run graphlox benchmark --root . --budgets 400,1000 --output-dir experiments/results

# Phase 4 live evaluation preflight, manifest validation, and preregistered statistical analysis
uv run graphlox eval validate-manifest --manifest research/datasets/phase_4_dataset_manifest.json
uv run graphlox eval analyze \
  --records /path/to/records.jsonl \
  --manifest research/datasets/phase_4_dataset_manifest.json \
  --output-dir /path/to/analysis_out

# Standalone Arm A vs. Arm B controlled pilot runner (dry/config validation)
uv run graphlox pilot validate-config --config experiments/pilot/pilot_config.example.json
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
    algorithm_version="adco_v1_1",  # or "adco_v1_2_1"
)
print(bundle.rendered_markdown)

# Only advance Zone 1 after confirmed delivery to an AI model:
ws.acknowledge_delivery("session_01", bundle.context)
```

---

## 4. Documentation & Research Index

### Engineering Documentation
- [Architecture Overview](docs/architecture.md) | [ADR-001 Foundation](docs/decisions/ADR-001-graphify-foundation.md) | [ADR-002 Tech Stack](docs/decisions/ADR-002-technology-stack-and-dependency-selection.md)
- [Development Guide](docs/development.md) | [Reproducibility Details](docs/reproducibility.md)
- [Python Parsing](docs/python_parsing.md) | [Knowledge Graph](docs/knowledge_graph.md) | [Candidate Intelligence](docs/candidate_intelligence.md)
- [ADCO v1.1 Optimization Engine](docs/optimization_engine.md) | [Context Assembly (UDD-1)](docs/context_assembly.md)
- [Public Python API](docs/python_api.md) | [CLI Reference](docs/cli.md) | [Agent Integrations & MCP](docs/integrations.md)
- [Benchmarking & Errata](docs/benchmarking.md) | [Pilot Experiment Runner](docs/pilot_runner.md) | [Troubleshooting](docs/troubleshooting.md) | [Known Limitations](docs/limitations.md)

### Frozen Research Specifications & Protocols
- [Frozen ADCO v1.1 Specification](research/15_adco_v1_1_specification.md) | [ADCO v1.1 Consistency Audit](research/16_adco_v1_1_final_consistency_audit.md)
- [Conservative OOP Dependency Resolution Report](research/27_oop_dependency_resolution_phase_2_2_report.md)
- [Frozen ADCO v1.2.1 Specification](research/28_adco_v1_2_1_specification.md) | [ADCO v1.2.1 Consistency Audit](research/30_adco_v1_2_1_independent_consistency_audit.md)
- [Preregistered Phase 4 Experiment Protocol](research/37_phase_4_preregistered_experiment_protocol.md) | [Live Runner Report](research/40_phase_4_live_runner_implementation_report.md)

---

## 5. Verification & CI

Continuous integration runs via [`.github/workflows/ci.yml`](.github/workflows/ci.yml) on Python 3.12 with locked dependencies. Run the exact same verification suite locally:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/graphlox
uv run pytest -q
```

---

## 6. License

Licensed under the **Apache License 2.0** (see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)).
