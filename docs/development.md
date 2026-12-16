# GraphLox Development & Reproducibility Guide

> **Status:** Complete Framework Active — `uv` environment, `uv.lock`, full Python library, `graphlox` CLI, and reproducible benchmark harness are established.  
> **Reference:** [ADR-002: Technology Stack & Dependency Selection](decisions/ADR-002-technology-stack-and-dependency-selection.md)

---

## 1. Supported Python Version
- **Minimum Python:** `>=3.12` (verified with `uv` on CPython `3.12.11` and system Python `3.13.3`).

## 2. Environment Setup (`uv` Workflow)

```bash
# Create .venv and install core + dev dependencies from uv.lock
uv sync --extra dev

# Optional: include the offline HiGHS MILP oracle (scipy)
uv sync --extra dev --extra experiments
```

## 3. Dependency Management & Lockfile Policy
1. **Direct Dependency Separation (`pyproject.toml`):**
   - `dependencies` (core runtime): `tree-sitter`, `tree-sitter-python`, `networkx`, `tiktoken` (NumPy is intentionally omitted from core until directly needed).
   - `[project.optional-dependencies] experiments`: `scipy` (HiGHS MILP oracle).
   - `[project.optional-dependencies] dev`: `pytest`, `pytest-cov`, `ruff`, `mypy`.
2. **Transitive Locking:** Exact resolved versions are locked in `uv.lock`. Always verify clean installs via `uv sync --frozen --extra dev`.
3. **Optional External Baselines:** Third-party comparison tools (such as optional Graphify Baseline Arm 5) live in isolated environments under `experiments/baselines/` and are never added to `pyproject.toml`.

## 4. Verification Commands

```bash
# Run test suite with coverage
uv run pytest --cov=graphlox --cov-report=term-missing

# Lint and format checks
uv run ruff check .
uv run ruff format --check .

# Strict static type checking
uv run mypy src/graphlox
```

## 5. Third-Party Notices
Direct runtime, optional, and development dependencies are documented in [THIRD_PARTY_NOTICES](../THIRD_PARTY_NOTICES).
