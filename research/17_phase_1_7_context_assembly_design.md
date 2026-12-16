# 17 — Phase 1.7 Context Assembly & Rendering Architecture Design

> **Phase:** 1.7 — Stage 1 (Architecture Design & Specification Audit — **Approved for Staged Implementation**)  
> **Date:** 2026-12-14  
> **Approved Decisions:** `UDD-1.7-A` (Append-only tier upgrades with explicit supersession metadata), `UDD-1.7-B` (Static banner → Zone 1 → Turn notices → Zone 2), `UDD-1.7-C` (Explicit `PREFIX_RESET` + new `context_epoch`, no partial Zone-1 compaction), `UDD-1.7-D` (Injected `SourceHashProvider`, zero direct disk I/O, explicit `SNAPSHOT_ONLY` freshness when absent)  
> **Authoritative Frozen Specs:** `research/15_adco_v1_1_specification.md` (ADCO v1.1), `research/16_adco_v1_1_final_consistency_audit.md` (Phase 0.5.1 Audit)  
> **Foundation Strategy:** Strategy D — Independent GraphLox Architecture (`docs/decisions/ADR-001-graphify-foundation.md`, `ADR-002`)  
> **UDD-1 Status:** `Designed` (Phase 0.5.1) → Target of Phase 1.7: `Implemented` *(prompt-cache cost savings remain `Not Experimentally Measured` / `Not Demonstrated` until benchmarked)*

---

## 1. Executive Summary

Phase 1.7 introduces **Layer F — Context Assembly & Rendering** (`src/graphlox/assembly/`), sitting directly downstream of the accepted Phase 1.6 **ADCO v1.1 Optimization Engine** (`src/graphlox/optimization/`). Its objective is to transform ADCO's budget-feasible `ContextSelection` + `CodeGraph` into a **deterministic, provenance-rich, schema-versioned, provider-agnostic `AssembledContext`** that:

1. Renders Tier 1 (`summary`), Tier 2 (`signature`), and Tier 3 (`full_code`) evidence faithfully without silently mutating tiers or leaking unselected source code.
2. Preserves complete, reproducible provenance (repository ID, relative path, symbol ID, qualified name, line range, SHA-256 content hash, tier, relationship provenance, and selection metadata).
3. Implements **UDD-1 (Two-Zone Cache-Aware Context Assembly)** — an immutable, append-only **Zone 1 (Stable Prefix)** plus a deterministic **Zone 2 (Dynamic Turn Delta)** — alongside a **`FRESH_RENDER`** control mode required by ADCO v1.1 §6 and §9 for future A/B cache-cost experiments.
4. Handles **incremental repository and task updates** cleanly via SHA-256 hash verification, stale-hash invalidation events, tier-upgrade deltas, and explicit deletion/removal records so stale code never silently persists.
5. Enforces the authoritative **ADCO v1.1 strict budget invariant `Tok(Render(S, E_S)) <= B`** across the combined two-zone output using the existing `TokenizerInterface` and `MemoizedBlockTokenizer`, with zero token double-counting and zero new third-party dependencies.

---

## 2. Existing Architecture Audit

An audit of `/Users/muhammedmidlaj/Desktop/graphlox` confirms the actual implemented package layout (note minor naming differences vs. early conceptual diagrams in `docs/architecture.md`):

| Conceptual Layer (`docs/architecture.md`) | Actual Implemented Path | Phase | Key Exports & Responsibilities |
| :--- | :--- | :---: | :--- |
| Canonical Data Models | `src/graphlox/models/` | 1.2 | `Repository`, `SourceFile`, `Symbol`, `Relationship`, `SymbolSpan`, `Tier1Summary`, `Tier2Signature`, `Tier3FullCode`, `CodeGraph`, `Candidate`, `SelectedCandidate`, `OmittedDependency`, `ContextSelection`, `ContextTier`, `SCHEMA_VERSION="1.0"` |
| Technology-Independent Protocols | `src/graphlox/interfaces/` | 1.2 | `ParserInterface`, `GraphInterface`, `PersistenceInterface`, `TokenizerInterface`, `OptimizerInterface` |
| Layer A: Ingestion & Parsing | `src/graphlox/ingestion/`, `src/graphlox/parsing/` | 1.3 | `scan_python_repository`, `extract_python_repository`, Tree-sitter parser, exact byte/line spans, `Tier1Summary`/`Tier2Signature`/`Tier3FullCode` builders |
| Layer B: Knowledge Graph & Persistence | `src/graphlox/graph/`, `src/graphlox/persistence/` | 1.4 | `build_code_graph`, query helpers, SQLite + deterministic JSON persistence |
| Layer D: Candidate Intelligence (`UDD-2`) | `src/graphlox/intelligence/` | 1.5 | Deterministic non-LLM requirement extraction, BM25/trigram lexical scoring, soft-damped expansion, canonical fixed-seed PPR, `CandidateIntelligenceResult` |
| Layer E: ADCO v1.1 Optimization Engine | `src/graphlox/optimization/` | 1.6 | `ADCOConfig`, `ADCOObjectiveEvaluator`, 1-hop mandatory bundles, `TiktokenTokenizer`, `MemoizedBlockTokenizer`, `ADCOOptimizer`, `ADCOResult`, optional HiGHS MILP oracle |
| **Layer F: Context Assembly** | **`src/graphlox/assembly/` *(not yet created)*** | **1.7** | **Target of this design document** |

### Key Audited Contracts in Existing Code

- **`ContextSelection` (`src/graphlox/models/context.py`):** Immutable dataclass storing `token_budget`, `estimated_token_cost`, `selected_candidates: tuple[SelectedCandidate, ...]`, `matchable_coverage`, `total_coverage`, `unresolved_explicit_requirements: tuple[str, ...]`, `omitted_dependencies: tuple[OmittedDependency, ...]`, `optimization_metadata`, and `schema_version = "1.0"`. Enforces `total_coverage < 1.0` whenever `unresolved_explicit_requirements` is non-empty.
- **`ADCOResult` (`src/graphlox/optimization/engine.py`):** Wraps `selection: ContextSelection`, `rendered_text: str`, `exact_rendered_tokens: int`, `working_budget: int`, `objective_value: float`, `stopping_reason: StoppingReason`, `chosen_branch: str`, `downgraded_targets: tuple[str, ...]`, and cache/timing telemetry.
- **Tier & Span Models (`src/graphlox/models/source_span.py`, `source_file.py`):**
  - `SourceFile` carries `file_id`, `repo_id`, `relative_path` (POSIX-normalized), `language`, `content_hash` (64-char lowercase SHA-256), `size_bytes`, `last_indexed_revision`.
  - `SymbolSpan` carries 1-based inclusive `(start_line, end_line)`, 0-based end-exclusive `(start_byte, end_byte)`, and `source_hash` (SHA-256).
  - `Tier1Summary`, `Tier2Signature`, `Tier3FullCode` are already stored in `CodeGraph` and retrievable via `get_tier1`, `get_tier2`, `get_tier3`.
- **Existing Optimizer Rendering Primitives (`src/graphlox/optimization/tokenizer.py`):**
  - `BLOCK_SEPARATOR = "\n---\n"`
  - `render_symbol_block(graph, symbol_id, tier)` — deterministic `[T1]`, `[T2]`, `[T3]` block rendering.
  - `render_edge_line(rel)` & `induced_edges_for_state(graph, state)` — sorted non-unresolved induced edges.
  - `render_complete_context(graph, state, *, unresolved_explicit, omitted_dependencies, degraded_dependencies, downgraded_targets)` — single-turn complete prompt rendering used for Phase 1.6 final budget verification.
  - `compute_working_budget(total_budget, header_tokens, bpe_margin_ratio=0.02)` — `B - c_header - ceil(0.02 * B)`.

---

## 3. Current Implementation Reuse Analysis

To avoid duplicating Phase 1.2–1.6 logic or causing rendering drift between ADCO optimization and Phase 1.7 assembly:

| Existing Component | Reuse Strategy in Phase 1.7 | Rationale |
| :--- | :--- | :--- |
| `TokenizerInterface`, `TiktokenTokenizer`, `MemoizedBlockTokenizer` | **Direct reuse** (dependency-injected into assembler) | Guarantees identical BPE token counts and `(content_hash, tier)` cache keys across Layers E and F. |
| `render_symbol_block`, `render_edge_line`, `induced_edges_for_state`, `BLOCK_SEPARATOR` | **Direct reuse** inside `assembly/renderer.py` | Prevents any mismatch between Phase 1.6's per-block token estimates and Phase 1.7's rendered output. |
| `compute_working_budget` | **Direct reuse** | Preserves ADCO v1.1 §4.1 working-budget semantics without creating a competing budget formula. |
| `ContextSelection`, `SelectedCandidate`, `OmittedDependency`, `ContextTier`, `SCHEMA_VERSION` | **Direct reuse (read-only input)** | Preserves Phase 1.2–1.6 model contracts; `AssembledContext` wraps/references them without mutating `ContextSelection`. |
| `mandatory_dependencies_for` (`optimization/bundles.py`) | **Direct reuse** during two-zone overflow fallback | Ensures mandatory 1-hop dependency protection stays consistent if Zone-2 or Zone-1 trimming is triggered. |
| `ADCOOptimizer`, `ADCOObjectiveEvaluator`, `intelligence/*` | **Untouched** | Strict separation of concerns: Phase 1.7 does not alter retrieval, PPR, or ADCO v1.1 optimization. |

---

## 4. Proposed Context Assembly Architecture

Phase 1.7 adds a dedicated, self-contained package **`src/graphlox/assembly/`** plus a technology-independent protocol **`ContextAssemblerInterface`** in `src/graphlox/interfaces/assembly.py`:

```text
Inputs:
  CodeGraph + ADCOResult (or ContextSelection) + Optional[CandidateIntelligenceResult]
  + SessionAssemblyState (for multi-turn UDD-1) + AssemblyConfig
        │
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    src/graphlox/assembly/ (Layer F)                     │
│                                                                         │
│  1. models.py      — EvidenceProvenance, ContextBlock, EdgeRecord,      │
│                      DeltaEvent, ZonePayload, SessionAssemblyState,     │
│                      AssembledContext (all frozen, JSON-serializable)   │
│  2. provenance.py  — Builds verified EvidenceProvenance from CodeGraph, │
│                      SourceFile, SymbolSpan, CandidateFeatureRecord     │
│  3. renderer.py    — Canonical deterministic block/section renderer     │
│                      (delegating to optimization/tokenizer.py helpers)  │
│  4. session.py     — UDD-1 Two-Zone state machine: hash verification,   │
│                      stale invalidation, upgrade/removal delta builder, │
│                      explicit delivery acknowledgment                   │
│  5. budget.py      — Combined Zone-1 + Zone-2 exact Tok(Render) <= B    │
│                      verifier & Zone-2-first / Zone-1-compaction        │
│                      deterministic overflow cascade                     │
│  6. assembler.py   — ContextAssembler (implements                       │
│                      ContextAssemblerInterface); supports               │
│                      TWO_ZONE_APPEND_ONLY and FRESH_RENDER modes        │
└─────────────────────────────────────────────────────────────────────────┘
        │
        ▼
Output: AssembledContext
  ├── Structured representation (zone1, zone2, edges, notices, provenance)
  ├── Canonical textual prompt (rendered_text, Tok(rendered_text) <= B)
  ├── Deterministic JSON serialization (to_dict / to_json / from_dict)
  └── Updated immutable SessionAssemblyState + AssemblyTelemetry
```

---

## 5. Context Data Model & Schema

All Phase 1.7 models use `@dataclass(frozen=True, slots=True)`, deterministic `to_dict()` / `from_dict()` round-trips, and `schema_version: str = SCHEMA_VERSION` (`"1.0"`, with a dedicated `context_schema_version: str = "1.0"` field for independent evolution of the context envelope).

### 5.1 Core Models (`src/graphlox/assembly/models.py`)

1. **`AssemblyMode(StrEnum)`:**
   - `TWO_ZONE_APPEND_ONLY = "two_zone_append_only"` (UDD-1 default for multi-turn sessions)
   - `FRESH_RENDER = "fresh_render"` (single-zone re-sorted control arm per ADCO v1.1 §6 & §9)
2. **`ZoneKind(StrEnum)`:** `ZONE_1_STABLE_PREFIX = "zone_1_stable_prefix"`, `ZONE_2_DYNAMIC_DELTA = "zone_2_dynamic_delta"`, `FRESH_SINGLE_ZONE = "fresh_single_zone"`.
3. **`DeltaEventKind(StrEnum)`:** `ADDED`, `TIER_UPGRADED`, `STALE_INVALIDATED`, `REMOVED`, `PREFIX_COMPACTED`, `PREFIX_RESET`.
4. **`EvidenceProvenance`:**
   - `repo_id: str`
   - `file_id: str`
   - `relative_path: str`
   - `symbol_id: str`
   - `symbol_name: str`
   - `qualified_name: str | None`
   - `symbol_type: str`
   - `start_line: int | None`
   - `end_line: int | None`
   - `content_hash: str | None` (SHA-256 of `SourceFile.content_hash` / `SymbolSpan.source_hash`)
   - `block_hash: str` (SHA-256 of the canonical rendered block text)
   - `selection_provenance: str | None` (e.g., `"seed"`, `"expanded:calls"`, `"mandatory_dep"`)
   - `matched_requirement_ids: tuple[str, ...]`
5. **`ContextBlock`:**
   - `symbol_id: str`
   - `tier: ContextTier`
   - `zone: ZoneKind`
   - `turn_first_added: int`
   - `rendered_block: str`
   - `token_cost: int`
   - `provenance: EvidenceProvenance`
6. **`EdgeRecord`:**
   - `source_symbol_id: str`, `target_symbol_id: str`, `relation_type: str`, `confidence_level: str`, `resolution_status: str`, `provenance: str`, `source_location: str | None`, `rendered_line: str`.
7. **`DeltaEvent`:**
   - `event_kind: DeltaEventKind`, `symbol_id: str`, `turn: int`, `previous_tier: ContextTier | None`, `new_tier: ContextTier | None`, `previous_hash: str | None`, `new_hash: str | None`, `reason: str`.
8. **`ZonePayload`:**
   - `zone: ZoneKind`, `blocks: tuple[ContextBlock, ...]`, `rendered_text: str`, `token_count: int`, `prefix_hash: str` (SHA-256 of `rendered_text` — enables exact prefix-stability assertions across turns!).
9. **`SessionAssemblyState`:**
   - `session_id: str`, `repo_id: str`, `turn_index: int`, `zone1_entries: tuple[ContextBlock, ...]` (strictly ordered by `(turn_first_added, symbol_id)`), `delivered_to_model: bool` (explicit delivery flag — never assumed true merely because files were read!), `total_invalidations: int`, `total_compactions: int`.
10. **`AssembledContext`:**
    - `schema_version: str`, `context_schema_version: str`, `assembly_mode: AssemblyMode`, `session_id: str | None`, `turn_index: int`, `repo_id: str`, `tokenizer_id: str`, `token_budget: int`, `exact_rendered_tokens: int`, `zone1: ZonePayload`, `zone2: ZonePayload`, `edges: tuple[EdgeRecord, ...]`, `unresolved_explicit_requirements: tuple[str, ...]`, `in_band_omitted_dependencies: tuple[OmittedDependency, ...]`, `out_of_band_omitted_dependencies: tuple[OmittedDependency, ...]`, `degraded_dependencies: tuple[str, ...]`, `downgraded_targets: tuple[str, ...]`, `delta_events: tuple[DeltaEvent, ...]`, `matchable_coverage: float`, `total_coverage: float`, `rendered_text: str`, `next_session_state: SessionAssemblyState`.

### 5.2 Schema Evolution Policy
- `AssembledContext` carries both `schema_version` (repository/model schema `"1.0"`) and `context_schema_version` (`"1.0"`).
- Additive optional fields bump minor (`1.x`) with backward-compatible defaults in `from_dict()`.
- Breaking structural changes bump major (`2.0`) and require explicit migration or version rejection in `from_dict()`.

---

## 6. Rendering Design

### 6.1 Fidelity & Non-Mutation Rules
- The renderer consumes `ContextSelection.selected_candidates` and **never** silently upgrades or downgrades a symbol's tier.
- **Tier 1 (`summary`):** Renders `[T1] <path> <loc> | <summary>` only. Never reads or emits signature or body text.
- **Tier 2 (`signature`):** Renders `[T2] <path> | <qualified_name>\n[class_header]\n<signature_text>` only. Never emits function/class body code.
- **Tier 3 (`full_code`):** Renders `[T3] <path> L<start>-L<end> | <qualified_name>\n<content>` (or explicit `ref=<source_ref>` if lazy and content is not hydrated). Never includes unselected symbols' full code.

### 6.2 Canonical Section Layout & Ordering (Approved `UDD-1.7-B`)
All sections are joined by `BLOCK_SEPARATOR = "\n---\n"` (matching `optimization/tokenizer.py`) in strict prefix-preserving order:

1. **Static Banner:** `# GraphLox Selected Context`
2. **Zone 1 — Stable Prefix (`TWO_ZONE_APPEND_ONLY` mode only, when non-empty):**
   - Header: `# Zone 1: Stable Context Prefix`
   - Blocks ordered strictly by **`(turn_first_added, symbol_id)`** (ADCO v1.1 §6). Never reordered or mutated across turns within a context epoch.
3. **Turn-Specific Notices (placed AFTER Zone 1 so turn notices never mutate the stable prefix):**
   - `[UNRESOLVED_EXPLICIT_REQUIREMENT: <req> (not found in graph)]` (sorted deterministically)
   - `[PRIMARY_TARGET_DOWNGRADED: <symbol_id>]`
   - `[DEPENDENCY_DEGRADED: <symbol_id>]`
   - `[DEPENDENCY_OMITTED: <src> -> <dst> (<reason>)]` (in-band selected-Tier-3 drops only; rejected-bundle logs remain out-of-band)
   - `[STALE_EVIDENCE_INVALIDATED: <symbol_id> (...)]` / `[EVIDENCE_REMOVED: <symbol_id> (...)]`
4. **Zone 2 — Dynamic Turn Delta (`TWO_ZONE_APPEND_ONLY`) or Evidence Section (`FRESH_RENDER`):**
   - Header: `# Zone 2: Turn <turn_index> Context Delta` (or `# Evidence` in `FRESH_RENDER`)
   - Blocks ordered strictly by **`(relative_path, start_line_or_0, symbol_id)`** (ADCO v1.1 §6). Tier upgrades carry explicit supersession metadata referencing the prior Zone-1 block (`UDD-1.7-A`).
   - Preserved Dependency Edges (`# Preserved Dependencies`): induced non-unresolved `EDGE ...` lines for all currently active symbols across Zone 1 $\cup$ Zone 2, sorted canonically.

---

## 7. Provenance Design

Every `ContextBlock` attaches a verified `EvidenceProvenance` constructed from `CodeGraph`:
- **Mandatory fields:** `repo_id`, `file_id`, `relative_path`, `symbol_id`, `symbol_name`, `symbol_type`, `block_hash`.
- **Span/Hash fields:** `start_line`, `end_line`, `content_hash` populated from `SymbolSpan` (preferred) and `SourceFile.content_hash` (fallback when a symbol has no span). If both are missing, `content_hash = None` and an explicit warning/provenance flag is recorded — hashes are never fabricated.
- **Selection/Requirement provenance:** Optional `CandidateIntelligenceResult` enriches `selection_provenance` (`seed`, `expanded:<rel>`, `mandatory_dep`) and `matched_requirement_ids` (sorted tuple of `req_id`s where `match_score > 0`). When `CandidateIntelligenceResult` is omitted (e.g., assembling directly from a persisted `ContextSelection`), those fields default to `None` / `()`.
- **Relationship provenance:** Every `EdgeRecord` preserves `relation_type`, `confidence_level`, `resolution_status`, `provenance` (`ast` / `resolver`), and `source_location`.

---

## 8. UDD-1: Two-Zone Context Assembly Architecture

Directly implements frozen `research/15_adco_v1_1_specification.md` §6 and `research/16_adco_v1_1_final_consistency_audit.md` §7:

### 8.1 Delivery Semantics (Filesystem Read $\neq$ Model Delivery)
- Reading or indexing a file in `CodeGraph` does **not** place it into Zone 1.
- A `ContextBlock` only enters `SessionAssemblyState.zone1_entries` after a turn's `AssembledContext` is finalized and committed via `SessionAssemblyState.commit_delivered(...)` (or `mark_delivered=True` when the caller confirms the assembled prompt was actually sent to the model).
- On Turn 1 (fresh session, empty `zone1_entries`), all selected blocks are emitted in Zone 2 (`turn_first_added = 1`). Once marked delivered, those blocks become Zone 1 for Turn 2 (ordered by `(1, symbol_id)`).

### 8.2 Transition Rules (Turn $\tau - 1 \to$ Turn $\tau$)

For each entry $b$ in `prev_state.zone1_entries` and each selected candidate $(v, \ell_{\text{new}})$ in Turn $\tau$'s `ContextSelection`:

| Case | Condition | Zone 1 Action | Zone 2 Action | Logged `DeltaEvent` |
| :--- | :--- | :--- | :--- | :--- |
| **Unchanged retained** | $v \in \text{Zone 1}$, live `content_hash == b.content_hash`, $v$ still selected at $\ell_{\text{new}} \le b.\text{tier}$ | **Keep in place (byte-identical)** | Omit from Zone 2 (no duplication) | *(none)* |
| **New evidence** | $v \notin \text{Zone 1}$, $v$ selected at $\ell_{\text{new}}$ | Unchanged | Emit $(v, \ell_{\text{new}})$ in Zone 2 | `ADDED` |
| **Tier upgrade** | $v \in \text{Zone 1}$, hash unchanged, $\ell_{\text{new}} > b.\text{tier}$ (e.g. `T2 -> T3`) | **Keep prior block in Zone 1** (preserves prefix!) | Emit upgraded $(v, \ell_{\text{new}})$ in Zone 2 | `TIER_UPGRADED` |
| **Stale hash changed** | $v \in \text{Zone 1}$, live `content_hash != b.content_hash` (file edited!) | **Invalidate & remove from Zone 1** (breaks prefix transparently) | Re-emit fresh $(v, \ell_{\text{new}})$ if still selected, else `[EVIDENCE_REMOVED]` | `STALE_INVALIDATED` |
| **Symbol deleted / renamed** | $v \in \text{Zone 1}$, $v$ no longer exists in `CodeGraph` | **Invalidate & remove from Zone 1** | Emit `[EVIDENCE_REMOVED: v (deleted_from_graph)]` | `REMOVED` |
| **Unselected in Turn $\tau$ (still fresh)** | $v \in \text{Zone 1}$, hash unchanged, $v$ not in Turn $\tau$'s selection | **Keep in Zone 1** (append-only prefix stability!) unless compacted for budget | *(none)* | *(none)* |

> **Honest Research Note (Phase 0.5.1 Audit A):** Retaining unchanged Zone-1 blocks across turns creates a **prefix-bloat vs. cache-read trade-off**. Net token/cost savings of `TWO_ZONE_APPEND_ONLY` over `FRESH_RENDER` are **not claimed** in Phase 1.7; both modes are implemented cleanly so Phase 2+ experiments can measure `{uncached_input, cache_creation, cache_read, output}` and provider-billed USD empirically.

---

## 9. Incremental Update Lifecycle

Phase 1.7 supports **both** full single-turn assembly (`FRESH_RENDER` / Turn 1) and **incremental multi-turn updates** (`TWO_ZONE_APPEND_ONLY`):

1. **Source file modified:** `CodeGraph` is refreshed (via Phase 1.3/1.4 re-extraction/update) with a new `SourceFile.content_hash` and `SymbolSpan.source_hash`. During Turn $\tau$ assembly, `session.py` compares every Zone-1 entry's stored `content_hash` against the current `CodeGraph` (and optional live file-hash callback). Any mismatch triggers `STALE_INVALIDATED` — stale code can **never** silently remain in Zone 1.
2. **Selected symbol modified (same file):** Caught immediately by `content_hash` mismatch (and `block_hash` mismatch if rendered text changed).
3. **Dependency changed:** Induced `EDGE` lines are always recomputed fresh from the current `CodeGraph` in Zone 2 (`# Preserved Dependencies`), so added/removed/changed edges are always up-to-date without mutating Zone 1.
4. **Symbol deleted:** `graph.has_symbol(sid)` is `False` → Zone-1 entry is evicted with `DeltaEvent(REMOVED)` and explicit `[EVIDENCE_REMOVED]` notice.
5. **Symbol renamed:** Because `Symbol.symbol_id` is path-and-name-derived, a renamed symbol appears as a deleted old `symbol_id` (`REMOVED` from Zone 1) plus a new `symbol_id` (`ADDED` in Zone 2).
6. **Task requirements changed:** New `ContextSelection` from ADCO v1.1 drives new `ADDED` / `TIER_UPGRADED` blocks in Zone 2 while unchanged Zone-1 blocks remain stable.
7. **Repository graph updated (new revision):** Any `repo_id` mismatch resets `SessionAssemblyState` cleanly (`PREFIX_RESET`); same-repo incremental updates are reconciled per-symbol by `content_hash` + `block_hash`.

---

## 10. Token Accounting & Budget Enforcement

Phase 1.7 enforces **one unified budget policy** consistent with ADCO v1.1 §4.1:

$$\text{Tok}\big(\text{Render}(\text{Zone 1}, \text{Zone 2}, E_S, \text{Notices})\big) \le B$$

### Rules & Accounting Guarantees
1. **Single authoritative tokenizer:** Uses the injected `TokenizerInterface` (default `TiktokenTokenizer("cl100k_base")`) wrapped in `MemoizedBlockTokenizer`.
2. **Zero double-counting:**
   - Unchanged Zone-1 blocks are never emitted in Zone 2.
   - `exact_rendered_tokens` is always computed via a single `tokenizer.count_rendered_context(full_rendered_text)` call over the final concatenated string (`Banner + Zone 1 + Zone 2 + Notices + Edges`), which naturally includes all headers, `\n---\n` delimiters, and cross-block BPE boundary effects.
   - Per-zone telemetry (`zone1.token_count`, `zone2.token_count`) is reported for observability, while `exact_rendered_tokens` is authoritative for `<= B`.
3. **Two-Zone Overflow Cascade (preserving Zone-1 prefix stability first):**
   - If `exact_rendered_tokens <= B`: return immediately (fast path).
   - **Stage A — Trim Zone 2 first** (keeps Zone 1 byte-identical!): apply the deterministic ADCO v1.1 §4.1 lowest-density cascade to Zone-2 blocks (Step 1 optional Zone-2 blocks → Step 2 non-seed mandatory deps `T2->T1` → Step 3 non-seed `T3->T2` → Step 4 seed `T3->T2` with `[PRIMARY_TARGET_DOWNGRADED]` → Step 5 Tier-1 dep pointer with `[DEPENDENCY_OMITTED]`).
   - **Stage B — Explicit Prefix Reset only if needed (`UDD-1.7-C`):** When Zone 1 + mandatory headers/notices alone exceed `B`, do **not** partially compact the existing append-only prefix. Instead, emit `DeltaEvent(PREFIX_RESET)`, increment `context_epoch`, clear Zone 1, and re-assemble cleanly within `B`.
   - **Stage C — Extreme budget floor (Step 6):** If even minimal notices/header exceed `B`, return `[BUDGET_TOO_SMALL]` (or `""` if `B < Tok("[BUDGET_TOO_SMALL]")`), guaranteeing `exact_rendered_tokens <= B` unconditionally.

---

## 11. Error Handling & Edge Cases

| Edge Case | Deterministic Behavior |
| :--- | :--- |
| Empty `ContextSelection` (`0` candidates) | Valid `AssembledContext` with banner + any `[UNRESOLVED_EXPLICIT_REQUIREMENT]` notices; `exact_rendered_tokens <= B`. |
| Missing `Tier1`/`Tier2`/`Tier3` payload in `CodeGraph` | Fall back to existing `render_symbol_block` metadata fallback (`sym.qualified_name` / `sym.signature`) without upgrading tier or fabricating code. |
| Lazy `Tier3FullCode` (`content=None`, `source_ref` set) | Renders `ref=<source_ref>` deterministically (does not perform surprise disk I/O inside renderer). |
| Missing `Symbol` in `CodeGraph` during assembly | Skip block rendering, emit explicit `DeltaEvent(REMOVED, reason="missing_from_graph")`, never crash. |
| `token_budget <= 0` | Raise `ValueError` immediately (consistent with `ContextSelection` and `ADCOOptimizer`). |
| Unresolved explicit requirement notices alone exceed `B` | Stage C returns `[BUDGET_TOO_SMALL]` (or `""`) while preserving `unresolved_explicit_requirements` in structured metadata and `all_explicit_requirements_resolved == False`. |
| `SessionAssemblyState` belongs to different `repo_id` | Emit `PREFIX_RESET` event, clear Zone 1, assemble fresh for the new repository. |

---

## 12. Determinism Guarantees

1. **Canonical ordering:** Zone 1 sorted strictly by `(turn_first_added, symbol_id)`; Zone 2 sorted strictly by `(relative_path, start_line or 0, symbol_id)`; edges sorted by `(source_symbol_id, relation_type, target_symbol_id, source_location or "")`; notices sorted lexicographically.
2. **Input-order invariance:** Shuffling `ContextSelection.selected_candidates`, `omitted_dependencies`, or `unresolved_explicit_requirements` produces byte-identical `rendered_text`, `zone1.prefix_hash`, and `to_json()` (`json.dumps(..., sort_keys=True)`).
3. **No non-deterministic sources:** Zero wall-clock timestamps inside `rendered_text`, `prefix_hash`, or canonical `to_dict()` fields; zero random numbers; zero LLM calls.

---

## 13. Testing Strategy

1. **Determinism tests:** Byte-identical `rendered_text` and JSON across repeated runs and permuted input candidate/edge orders; full `AssembledContext.from_dict(ctx.to_dict()) == ctx` round-trip.
2. **Tier correctness tests:** Assert Tier 1 output never contains signature/body lines; Tier 2 never contains full body lines; Tier 3 renders exact span content; assembler never upgrades/downgrades tiers outside explicit budget fallback.
3. **Provenance tests:** Verify `repo_id`, `relative_path`, `symbol_id`, `qualified_name`, `start_line`, `end_line`, `content_hash`, `block_hash`, and `EdgeRecord` provenance on every block; verify graceful handling when spans or `CandidateIntelligenceResult` are absent.
4. **Two-Zone (UDD-1) lifecycle tests:**
   - Turn 1 → Turn 2 with unchanged selection: `zone1.prefix_hash` is byte-identical and Zone 2 has zero duplicate blocks.
   - Turn 2 with new symbol added: Zone 1 prefix byte-identical; new symbol appears in Zone 2 (`ADDED`).
   - Turn 2 with tier upgrade (`T2 -> T3`): Zone 1 prefix byte-identical; upgraded block appears in Zone 2 (`TIER_UPGRADED`).
   - Turn 2 with edited file hash: stale block invalidated from Zone 1 (`STALE_INVALIDATED`) and refreshed in Zone 2; stale content absent from `rendered_text`.
   - Turn 2 with deleted/renamed symbol: evicted from Zone 1 (`REMOVED`) with explicit notice.
   - `delivered_to_model=False` vs. `True`: undelivered Turn 1 does not pollute Turn 2's Zone 1.
   - `FRESH_RENDER` vs. `TWO_ZONE_APPEND_ONLY`: both modes run cleanly on identical inputs.
5. **Budget compliance tests:** Strict `exact_rendered_tokens <= B` across normal, tight (`B=150`), extreme (`B=10`), Zone-2 overflow (Zone 1 stays intact!), and Zone-1 prefix-bloat overflow (`PREFIX_COMPACTED` fires).
6. **Regression tests:** All existing 51 Phase 1.2–1.6 tests remain passing with zero changes to ADCO v1.1 objective or selection behavior.

---

## 14. Required Architecture Decisions (14-Point Evaluation)

| # | Decision | Recommended Approach | Alternatives Considered | Rationale | Research / Arch. Implications | New Dep? |
| :-: | :--- | :--- | :--- | :--- | :--- | :---: |
| 1 | Dedicated package/module? | Dedicated `src/graphlox/assembly/` package | Extending `optimization/tokenizer.py` | Matches `docs/architecture.md` Layer F; keeps Phase 1.6 optimizer isolated from multi-turn session state | Clean layer boundary for Phase 1.8 integrations & Phase 2 experiments | No |
| 2 | Separate structured context from `ContextSelection`? | Yes — new `AssembledContext` model | Mutating `ContextSelection` with rendered text/zones | `ContextSelection` is the optimization contract; `AssembledContext` is the session-aware delivery contract | Preserves Phase 1.2–1.6 immutability and tests | No |
| 3 | Canonical context schema | Versioned frozen dataclasses (`AssembledContext`, `ZonePayload`, `ContextBlock`, `EdgeRecord`, `DeltaEvent`) with `to_dict`/`to_json` | Raw markdown string only; Pydantic models | Deterministic stdlib JSON + zero new dependencies; consumable by CLI, MCP, or benchmarks | Provider-agnostic; easy to inspect and diff in research artifacts | No |
| 4 | Tier 1/2/3 representation | Reuse `render_symbol_block` from `optimization/tokenizer.py` wrapped in `ContextBlock` | Independent template renderer | Guarantees 100% token-count consistency between Phase 1.6 and Phase 1.7 | Zero token-estimate drift | No |
| 5 | Mandatory provenance metadata | `repo_id`, `file_id`, `relative_path`, `symbol_id`, `symbol_name`, `symbol_type`, `block_hash` (+ optional `start_line`, `end_line`, `content_hash`, `selection_provenance`, `matched_requirement_ids`) | Minimal `(symbol_id, tier)` only | Minimum set needed for ContextBench line-level evaluation and stale-hash verification | Supports reproducible audit trails | No |
| 6 | Stable vs. dynamic zone representation | Explicit `ZonePayload` objects (`zone1`, `zone2`) + `SessionAssemblyState` | Flat list with boolean flag | Makes `zone1.prefix_hash` and per-zone token counts first-class and directly testable | Directly supports UDD-1 A/B experiments | No |
| 7 | Identifying unchanged evidence | Compare `(symbol_id, content_hash, block_hash, tier)` against current `CodeGraph` | File `mtime` or path only | Content-addressed SHA-256 is deterministic and immune to clock/filesystem skew | Prevents silent stale context | No |
| 8 | Representing additions, updates, removals | Typed `DeltaEvent` list + deterministic in-band notices for invalidations/removals | Implicit diffing without event log | Enables transparent telemetry (`cache_prefix_invalidated`, `PREFIX_COMPACTED`) per ADCO v1.1 §6 | Essential for empirical cache-break analysis | No |
| 9 | Deterministic ordering | Zone 1: `(turn_first_added, symbol_id)`; Zone 2: `(relative_path, start_line or 0, symbol_id)` | Utility-descending re-sort every turn | Exact match to frozen ADCO v1.1 §6; preserves KV-cache prefix stability | Enables controlled A/B vs. `FRESH_RENDER` | No |
| 10 | Final token accounting across both zones | Single `count_rendered_context(full_text) <= B` + Zone-2-first / Zone-1-compaction cascade | Separate independent budgets for Zone 1 and Zone 2 | Prevents double-counting and respects hard `Tok(Render) <= B` invariant | Fully compatible with ADCO v1.1 §4.1 | No |
| 11 | Existing interfaces to reuse | `TokenizerInterface`, `GraphInterface` (`CodeGraph`), `ContextSelection`, `ADCOResult` | New parallel tokenizer/graph protocols | Preserves Phase 1.2 protocol cleanliness | Zero redundant abstractions | No |
| 12 | New interfaces/models needed | `ContextAssemblerInterface` (`interfaces/assembly.py`) + `assembly/models.py` | Concrete class only | Keeps Layer F pluggable for future experimental assemblers | Matches Layers A–E protocol pattern | No |
| 13 | Schema evolution | Dual `schema_version` + `context_schema_version` (`"1.0"`); additive minor, explicit major | Unversioned JSON | Protects saved experiment artifacts across research iterations | Reproducibility requirement | No |
| 14 | Phase 1.7 vs. later phases | **1.7:** Rendering, provenance, UDD-1 Two-Zone + `FRESH_RENDER`, incremental invalidation, budget enforcement. **1.8+:** CLI/MCP adapters, provider SDKs, prompt-cache A/B experiments | Bundling MCP server or LLM provider calls into 1.7 | Keeps Layer F strictly provider-agnostic and deterministic | Clean incremental verification | No |

---

## 15. Explicit Scope Boundaries

### In Scope for Phase 1.7
- `src/graphlox/interfaces/assembly.py` (`ContextAssemblerInterface`)
- `src/graphlox/assembly/` (`models.py`, `provenance.py`, `renderer.py`, `session.py`, `budget.py`, `assembler.py`, `__init__.py`)
- Both `TWO_ZONE_APPEND_ONLY` (UDD-1) and `FRESH_RENDER` modes
- Deterministic textual + JSON serialization, provenance tracking, stale-hash invalidation, and combined two-zone `Tok(Render) <= B` enforcement
- Unit & integration tests under `tests/unit/assembly/` and `tests/integration/`
- Documentation (`docs/context_assembly.md` and status update in `docs/architecture.md`)

### Explicitly Out of Scope for Phase 1.7
- Any modification to ADCO v1.1 objective, PPR, expansion, bundles, or frozen research documents (`15`, `16`)
- Agent integrations (MCP server, CLI commands, Claude/OpenAI/Gemini SDK adapters) → **Phase 1.8**
- Provider-side prompt-cache experiments or billed-USD telemetry collection → **Phase 2 (Evaluation)**
- LLM-based summarization or semantic compression (explicitly prohibited by UDD-1 / ADCO v1.1)
- New third-party dependencies (zero additions to `pyproject.toml` or `uv.lock`)
