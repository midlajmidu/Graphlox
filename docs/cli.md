# GraphLox CLI Reference (`Phase 1.9`)

GraphLox ships a zero-extra-dependency CLI registered as `graphlox` (`graphlox.cli:main`).

## Commands

### `graphlox init`
Initialize a `.graphlox/` workspace directory, SQLite database, and `config.json`.
```bash
uv run graphlox init --root /path/to/repo --budget 4096 --format markdown
```

### `graphlox index`
Index or incrementally re-index Python files in the repository.
```bash
# Incremental update (reparses only added/modified/renamed files)
uv run graphlox index --root /path/to/repo --format json

# Clean full rebuild
uv run graphlox index --root /path/to/repo --full
```

### `graphlox inspect`
Display repository graph statistics (file/symbol/relationship counts) and persisted sessions.
```bash
uv run graphlox inspect --root /path/to/repo --format markdown
```

### `graphlox context`
Run requirement extraction, candidate intelligence, ADCO v1.1 optimization, and context assembly for a coding task.
```bash
uv run graphlox context \
  --root /path/to/repo \
  --task "Fix AuthService.verify when calling normalize_token" \
  --budget 2000 \
  --mode two_zone_append_only \
  --task-kind bug_fix \
  --session dev_01 \
  --format markdown
```
- Pass `--ack` **only** when confirming the emitted prompt was actually delivered to an AI model (advances Zone 1 for subsequent turns).
- Pass `--mode fresh_render` for stateless single-turn rendering (experimental control arm).
- Pass `--snapshot-only` to skip live filesystem hash checks (marks evidence `SNAPSHOT_ONLY`).
- Pass `--constraint <symbol_or_rule>` (repeatable) to add explicit user requirements.

### `graphlox export`
Export optimized context (Markdown or JSON) or a canonical `CodeGraph` JSON snapshot to a file (does **not** assume model delivery).
```bash
uv run graphlox export --root /path/to/repo --task "Fix auth" --budget 2000 --output ctx.md
uv run graphlox export --root /path/to/repo --graph-only --output graph.json
```

### `graphlox session`
Manage persistent UDD-1 multi-turn assembly sessions:
```bash
uv run graphlox session list --root /path/to/repo
uv run graphlox session inspect --root /path/to/repo --session dev_01
uv run graphlox session reset --root /path/to/repo --session dev_01 --reason "new_branch"
```

### `graphlox validate`
Verify workspace configuration and persisted SQLite graph integrity.
```bash
uv run graphlox validate --root /path/to/repo
```

### `graphlox benchmark`
Run the reproducible offline benchmark harness across all configured arms and token budgets.
```bash
uv run graphlox benchmark \
  --root . \
  --budgets 400,1000 \
  --run-id offline_eval \
  --output-dir experiments/results \
  --include-milp
```

## Exit Codes
- `0`: Success.
- `1`: Workspace, validation, or runtime error (details written to `stderr`).
- `2`: Invalid CLI arguments or missing required flags.
