# 18 — Phase 1.7 Staged Implementation Plan

> **Phase:** 1.7 — Context Assembly & Rendering (Layer F)  
> **Companion Design Doc:** `research/17_phase_1_7_context_assembly_design.md`  
> **Date:** 2026-12-14  
> **Status:** Proposed — Awaiting User Approval before Stage 2 Implementation  
> **Strict Constraints:** Zero modifications to frozen ADCO v1.1 specs (`15`, `16`), zero new runtime dependencies, zero Graphify coupling, zero regressions on Phase 1.2–1.6 tests.

---

## 1. Stage Overview & Dependency Graph

Phase 1.7 is divided into **6 small, independently testable stages** (Stages 1.7.1 – 1.7.6). Each stage must pass `pytest`, `ruff check`, `ruff format --check`, and `mypy --strict` before moving to the next.

```text
Stage 1.7.1: Assembly Models, Schema & Interface Protocol
        │
        ▼
Stage 1.7.2: Provenance Builder & Canonical Single-Turn Renderer (FRESH_RENDER)
        │
        ▼
Stage 1.7.3: UDD-1 Two-Zone Session State Machine & Stale-Hash Invalidation
        │
        ▼
Stage 1.7.4: Two-Zone Token Accounting & Deterministic Overflow Cascade
        │
        ▼
Stage 1.7.5: Unified ContextAssembler & End-to-End Pipeline Integration
        │
        ▼
Stage 1.7.6: Final Verification, Dogfood Audit & Documentation
```

---

## 2. Detailed Stage Breakdown

### Stage 1.7.1 — Assembly Data Models, Schema & Interface Protocol
- **Objective:** Establish the versioned, immutable data contracts and `ContextAssemblerInterface` protocol with zero runtime side effects.
- **Files to create:**
  - `src/graphlox/interfaces/assembly.py` (`ContextAssemblerInterface`)
  - `src/graphlox/assembly/__init__.py`
  - `src/graphlox/assembly/models.py` (`AssemblyMode`, `ZoneKind`, `DeltaEventKind`, `AssemblyConfig`, `EvidenceProvenance`, `ContextBlock`, `EdgeRecord`, `DeltaEvent`, `ZonePayload`, `SessionAssemblyState`, `AssembledContext`)
  - `tests/unit/assembly/test_assembly_models.py`
- **Files to modify:**
  - `src/graphlox/interfaces/__init__.py` (export `ContextAssemblerInterface`)
- **Dependencies:** Existing `src/graphlox/models/` (`ContextTier`, `OmittedDependency`, `SCHEMA_VERSION`).
- **Acceptance criteria:**
  - All models are `@dataclass(frozen=True, slots=True)` with strict `__post_init__` validation (e.g., `token_budget > 0`, `exact_rendered_tokens <= token_budget`, `turn_index >= 1`).
  - Deterministic `to_dict()` / `from_dict()` / `to_json()` round-trips pass with byte-identical sorted JSON.
  - `SessionAssemblyState.commit_delivered(...)` explicitly models delivery confirmation (`delivered_to_model`).
  - `mypy --strict` and `ruff` clean.
- **Regression requirement:** All 51 existing tests pass unchanged.

---

### Stage 1.7.2 — Provenance Builder & Canonical Single-Turn Renderer (`FRESH_RENDER`)
- **Objective:** Build verified `EvidenceProvenance` and `EdgeRecord` objects from `CodeGraph` and implement canonical single-turn rendering that reuses `optimization/tokenizer.py` primitives verbatim.
- **Files to create:**
  - `src/graphlox/assembly/provenance.py` (`build_evidence_provenance`, `build_edge_records`)
  - `src/graphlox/assembly/renderer.py` (`build_context_block`, `render_zone_payload`, `render_assembled_document`)
  - `tests/unit/assembly/test_provenance_and_rendering.py`
- **Files to modify:** None.
- **Dependencies:** Stage 1.7.1; reuses `render_symbol_block`, `render_edge_line`, `induced_edges_for_state`, `BLOCK_SEPARATOR`, `MemoizedBlockTokenizer` from `src/graphlox/optimization/tokenizer.py`.
- **Acceptance criteria:**
  - Tier 1 renders summaries only; Tier 2 renders signatures only; Tier 3 renders full code only (or `ref=...` when lazy); zero silent tier mutation.
  - Every `ContextBlock` has verified `repo_id`, `file_id`, `relative_path`, `symbol_id`, `symbol_name`, `symbol_type`, `start_line`, `end_line`, `content_hash`, and `block_hash`.
  - Optional `CandidateIntelligenceResult` enriches `selection_provenance` and `matched_requirement_ids`; assembling without it succeeds deterministically.
  - Input permutation invariance: shuffling `selected_candidates` produces byte-identical `rendered_text` and JSON.
  - Missing symbols or spans degrade cleanly without crashing or fabricating hashes.
- **Regression requirement:** All existing tests + Stage 1.7.1 tests pass.

---

### Stage 1.7.3 — UDD-1 Two-Zone Session State Machine & Incremental Invalidation
- **Objective:** Implement the immutable, append-only Zone 1 (Stable Prefix) + Zone 2 (Dynamic Turn Delta) reconciliation engine and incremental update lifecycle.
- **Files to create:**
  - `src/graphlox/assembly/session.py` (`reconcile_two_zone_turn`, `detect_stale_entries`, `create_initial_session`)
  - `tests/unit/assembly/test_two_zone_session.py`
- **Files to modify:** None.
- **Dependencies:** Stages 1.7.1 and 1.7.2.
- **Acceptance criteria:**
  - Zone 1 ordering strictly follows `(turn_first_added, symbol_id)`; Zone 2 ordering strictly follows `(relative_path, start_line or 0, symbol_id)`.
  - Unchanged Turn 1 → Turn 2 selection produces identical `zone1.prefix_hash` and zero duplicate blocks in Zone 2.
  - New symbols emit `DeltaEvent(ADDED)` in Zone 2 while keeping `zone1.prefix_hash` byte-identical.
  - Tier upgrades (`T2 -> T3`) keep Zone 1 byte-identical and emit the upgraded block in Zone 2 with `DeltaEvent(TIER_UPGRADED)`.
  - File/content hash changes invalidate the stale Zone-1 entry (`DeltaEvent(STALE_INVALIDATED)`), emit `[STALE_EVIDENCE_INVALIDATED: ...]`, and refresh the block in Zone 2 — stale content never remains in output.
  - Deleted/renamed symbols evict the old Zone-1 entry (`DeltaEvent(REMOVED)`) with explicit `[EVIDENCE_REMOVED: ...]`.
  - `repo_id` mismatch triggers clean `DeltaEvent(PREFIX_RESET)`.
  - Undelivered turn states (`delivered_to_model=False`) do not enter Zone 1.
- **Regression requirement:** All existing + Stages 1.7.1–1.7.2 tests pass.

---

### Stage 1.7.4 — Two-Zone Token Accounting & Deterministic Overflow Cascade
- **Objective:** Guarantee authoritative `Tok(Render(Zone 1, Zone 2, Edges, Notices)) <= B` with zero double-counting, preserving Zone-1 prefix stability before compacting Zone 1.
- **Files to create:**
  - `src/graphlox/assembly/budget.py` (`enforce_two_zone_budget`)
  - `tests/unit/assembly/test_two_zone_budget.py`
- **Files to modify:** None.
- **Dependencies:** Stages 1.7.1–1.7.3; reuses `TokenizerInterface`, `MemoizedBlockTokenizer`, and `mandatory_dependencies_for`.
- **Acceptance criteria:**
  - Single final `tokenizer.count_rendered_context(full_rendered_text)` is authoritative and always `<= token_budget`.
  - Stage A trims Zone 2 first using ADCO v1.1 §4.1 lowest-density ordering so Zone 1 remains byte-identical whenever possible.
  - Stage B compacts Zone 1 (unselected leftovers first, then lowest-density / oldest entries) only when Zone 1 + mandatory headers/notices alone exceed `B`, logging `DeltaEvent(PREFIX_COMPACTED)`.
  - Stage C handles extreme budgets via `[BUDGET_TOO_SMALL]` (or `""`), guaranteeing `exact_rendered_tokens <= B` for any `B >= 1`.
  - Unresolved explicit requirement notices stay in-band and `total_coverage < 1.0` invariant is preserved.
- **Regression requirement:** All existing + Stages 1.7.1–1.7.3 tests pass.

---

### Stage 1.7.5 — Unified `ContextAssembler` & End-to-End Pipeline Integration
- **Objective:** Wire Stages 1.7.1–1.7.4 into `ContextAssembler` (implementing `ContextAssemblerInterface`), supporting both `AssemblyMode.TWO_ZONE_APPEND_ONLY` and `AssemblyMode.FRESH_RENDER`, and verify end-to-end with the full Phase 1.3–1.6 pipeline on `sample_repo`.
- **Files to create:**
  - `src/graphlox/assembly/assembler.py` (`ContextAssembler`)
  - `tests/integration/test_context_assembly_pipeline.py`
- **Files to modify:**
  - `src/graphlox/assembly/__init__.py` (public exports)
- **Dependencies:** Stages 1.7.1–1.7.4.
- **Acceptance criteria:**
  - `isinstance(ContextAssembler(), ContextAssemblerInterface)` is `True`.
  - End-to-end 3-turn simulation on `sample_repo` (Turn 1 initial bug fix → Turn 2 unchanged/expanded query → Turn 3 simulated file edit + re-extraction) verifies:
    - Turn 1→2 prefix stability (`zone1.prefix_hash` unchanged)
    - Turn 3 stale-hash invalidation and fresh content delivery
    - `TWO_ZONE_APPEND_ONLY` vs. `FRESH_RENDER` comparison on identical tasks/budgets
    - Strict `exact_rendered_tokens <= B` at `B = 150`, `B = 400`, `B = 1000`
    - Deterministic JSON serialization round-trip
- **Regression requirement:** Full suite (`tests/unit/` + `tests/integration/`) passes with exit code `0`.

---

### Stage 1.7.6 — Final Verification, Dogfood Audit & Documentation
- **Objective:** Run full verification gates, dogfood `ContextAssembler` on GraphLox's own repository across multi-turn sessions, and update project architecture docs.
- **Files to create:**
  - `docs/context_assembly.md`
- **Files to modify:**
  - `docs/architecture.md` (update Phase 1.7 status boundary)
  - `README.md` (update current development status banner)
- **Dependencies:** Stage 1.7.5.
- **Acceptance criteria:**
  - All 4 verification commands exit with code `0`:
    - `uv run pytest --cov=graphlox --cov-report=term-missing`
    - `uv run ruff check .`
    - `uv run ruff format --check .`
    - `uv run mypy src/graphlox`
  - `research/15_adco_v1_1_specification.md`, `research/16_adco_v1_1_final_consistency_audit.md`, `pyproject.toml`, and `uv.lock` remain completely unchanged.
  - Documentation clearly states UDD-1 status as **`Implemented`** (and **`Not Experimentally Measured` / `Not Demonstrated`** for cache savings).

---

## 3. Approved Design Decisions (Resolved Prior to Stage 1.7.1)

| ID | Topic | Approved Decision |
| :-: | :--- | :--- |
| **UDD-1.7-A** | **Append-only tier upgrades** | Never silently replace previously delivered Zone-1 evidence. Tier upgrades emit a new Zone-2 `ContextBlock` with explicit supersession metadata (`supersedes_block_id`, `supersedes_tier`) and `DeltaEventKind.TIER_UPGRADED`. |
| **UDD-1.7-B** | **Canonical zone ordering** | Strict combined order: (1) Static banner → (2) Stable Zone 1 prefix → (3) Turn-specific notices → (4) Dynamic Zone 2. Turn-specific content never mutates Zone 1. |
| **UDD-1.7-C** | **Prefix overflow policy** | Use explicit `DeltaEventKind.PREFIX_RESET` and increment `context_epoch` (new context epoch). Do **not** partially compact the existing append-only prefix. |
| **UDD-1.7-D** | **Hash verification** | Inject a `SourceHashProvider` protocol (`src/graphlox/interfaces/assembly.py`); assembly performs zero direct filesystem reads. Without a live provider, freshness is explicitly recorded as `FreshnessStatus.SNAPSHOT_ONLY` (unverified against current filesystem). |
