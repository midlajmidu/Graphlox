# Context Assembly & Rendering (`Phase 1.7`)

> **Current Status:** **Complete (Stages 1.7.1–1.7.6 Implemented & Verified)** — supports both `AssemblyMode.FRESH_RENDER` (experimental control arm) and `AssemblyMode.TWO_ZONE_APPEND_ONLY` (UDD-1 multi-turn stable prefix + dynamic delta).  
> **Prompt-Cache Verification Status:** UDD-1 Two-Zone Assembly is **`Implemented` (deterministic)**. Net provider-billed cache savings vs. `FRESH_RENDER` remain **`Not Experimentally Measured` / `Not Demonstrated`** until live-LLM A/B experiments are run (Phase 0.5.1 Audit A).  
> **Authoritative Specs:** [research/15_adco_v1_1_specification.md](../research/15_adco_v1_1_specification.md) | [research/17_phase_1_7_context_assembly_design.md](../research/17_phase_1_7_context_assembly_design.md)

---

## 1. Architecture (`src/graphlox/assembly/`)

| Module | Responsibility |
| :--- | :--- |
| `models.py` | Immutable, schema-versioned (`1.0`) models: `AssemblyMode`, `ZoneKind`, `DeltaEventKind`, `FreshnessStatus`, `AssemblyConfig`, `EvidenceProvenance`, `ContextBlock`, `EdgeRecord`, `DeltaEvent`, `ZonePayload`, `SessionAssemblyState`, `AssembledContext`, canonical JSON & SHA-256 helpers |
| `provenance.py` | Verified `EvidenceProvenance` and deduplicated `EdgeRecord` construction from `CodeGraph` + optional `CandidateIntelligenceResult` + injected `SourceHashProvider` (zero disk I/O) |
| `renderer.py` | Canonical single-turn `FRESH_RENDER` path reusing Phase 1.6 `render_symbol_block`, `render_edge_line`, `induced_edges_for_state`, `BLOCK_SEPARATOR` |
| `session.py` | UDD-1 Two-Zone session state machine: `create_session_state`, `acknowledge_delivery`, `reconcile_two_zone_turn`, `reset_session_epoch`, `restore_session_state`, `restore_or_reset_session_state` |
| `budget.py` | Combined `Tok(Render) <= B` verification across Banner + Zone 1 + Notices + Zone 2 + Edges, Zone-2-first trimming, and explicit `UDD-1.7-C` `PREFIX_RESET` on prefix overflow |
| `assembler.py` | Unified `ContextAssembler` implementing `ContextAssemblerInterface` for both `FRESH_RENDER` and `TWO_ZONE_APPEND_ONLY` |

---

## 2. Approved Design Invariants (`UDD-1.7-A` – `UDD-1.7-D`)

- **`UDD-1.7-A` (Append-Only Tier Upgrades):** Previously delivered Zone-1 blocks are never replaced in place. Tier upgrades (`Tier 2 -> Tier 3`) emit a new Zone-2 `ContextBlock` with `supersedes_block_id`, `supersedes_tier`, `[SUPERSEDES: ...]` marker, and `DeltaEventKind.TIER_UPGRADED`.
- **`UDD-1.7-B` (Canonical Section Order):** (1) Static Banner → (2) Stable Zone 1 Prefix → (3) Turn-Specific Notices → (4) Dynamic Zone 2 Delta + Preserved Dependencies. Turn-varying notices never mutate Zone 1.
- **`UDD-1.7-C` (Prefix Overflow Policy):** If Zone 1 + banner + notices exceed `token_budget`, GraphLox emits `DeltaEventKind.PREFIX_RESET`, increments `context_epoch`, clears Zone 1, and rebuilds cleanly from the current selection without partially compacting an append-only prefix.
- **`UDD-1.7-D` (Injected Hash Verification & Fail-Closed Freshness):**
  - `VERIFIED_FRESH` / `SNAPSHOT_ONLY` (strictly when `hash_provider is None`) → **eligible** for rendering.
  - `STALE`, `MISSING_SOURCE`, and `VERIFICATION_FAILED` (provider exception or malformed SHA-256) → **excluded across all tiers** with explicit exclusion notices, `ProvenanceIssue` records, and in-band `OmittedDependency` reporting if exclusion breaks a Tier-3 mandatory dependency.
- **Explicit Delivery Acknowledgment:** Context enters Zone 1 **only** after the caller explicitly calls `acknowledge_delivery(session_state, assembled)`. Generating or exporting context never assumes model delivery.
