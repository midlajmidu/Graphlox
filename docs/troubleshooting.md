# Troubleshooting Guide

## 1. `Workspace is not indexed at ...`
Run indexing first before inspecting or generating context:
```bash
uv run graphlox index --root /path/to/repo
```

## 2. `ImportError: Offline MILP oracle requires optional dependency scipy`
SciPy is intentionally optional so core GraphLox stays lightweight. Install the optional `experiments` extra:
```bash
uv sync --frozen --extra dev --extra experiments
```

## 3. `[STALE_EVIDENCE_EXCLUDED: ...]` or `[MISSING_SOURCE_EXCLUDED: ...]`
GraphLox detected via `SourceHashProvider` that a file changed or was deleted on disk after indexing. Re-run incremental indexing so the knowledge graph matches the live workspace:
```bash
uv run graphlox index --root /path/to/repo
```
Or pass `--snapshot-only` if intentionally operating on an offline snapshot without live filesystem verification.

## 4. `[BUDGET_TOO_SMALL]` Output
The requested `--budget` is smaller than the minimum required header/notices plus a single Tier-1 summary block. Increase `--budget` (e.g., `--budget 400` or `--budget 2000`).

## 5. Corrupt Session State (`SessionStateError`)
If a session JSON file in `.graphlox/sessions/` was manually edited or truncated, reset it cleanly to a new epoch:
```bash
uv run graphlox session reset --root /path/to/repo --session <session_id> --reason "recover"
```
Or use `restore_or_reset_session_state(...)` in Python.

## 6. `[PREFIX_RESET: epoch=N (prefix_overflow)]`
Expected `UDD-1.7-C` behavior when a multi-turn Zone-1 stable prefix exceeds a tightened turn budget. GraphLox intentionally starts a new `context_epoch` instead of partially compacting an append-only prefix.
