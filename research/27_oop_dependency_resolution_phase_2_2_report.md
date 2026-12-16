# 27 — Phase 2.2 Engineering Report: Conservative OOP Dependency Resolution

> **Phase:** 2.2 — Conservative Python OOP Dependency Resolution (Addressing Audit 26 Finding `C-03`)  
> **Date:** 2026-12-15  
> **Verdict:** **`PASS`**  
> **Strict Preservation Verified:** Zero modifications to ADCO v1.1 (`15`, `16`), ADCO v1.2 draft (`25`), Phase 2.1 audit (`26`), `src/graphlox/optimization/`, existing historical experimental results, `Tier1Summary`/`Tier2Signature`/`Tier3FullCode` stored representations, graph schema (canonical 5 `RelationshipType` values preserved), `/Users/muhammedmidlaj/Desktop/graphify-upstream` (`27692ddc`), or Git history (`HEAD` `5bd9499`, zero commits).

---

## 1. Executive Summary

Phase 2.2 audited and extended GraphLox's Python graph builder to conservatively resolve object-oriented call relationships that Phase 2.1 Audit Finding `C-03` identified as unresolved (`self.<attr>.<method>()`, inherited `self.base_method()`, `super().method()`, `cls.method()`, and `ClassName.method()`), plus a read-only method-override query (`find_method_overrides`), **without** changing default graph-building behavior, **without** introducing a new `RelationshipType` (`USES_TYPE` / `OVERRIDES`), **without** mutating parser models or stored Tier-2/Tier-3 representations, and **without** implementing ADCO v1.2.

Key outcomes:
- Implemented dedicated conservative resolver [oop_resolver.py](file:///Users/muhammedmidlaj/Desktop/graphlox/src/graphlox/graph/oop_resolver.py) hooked opt-in into [builder.py](file:///Users/muhammedmidlaj/Desktop/graphlox/src/graphlox/graph/builder.py) via `build_code_graph(extraction, *, enable_oop_resolution: bool = False)`.
- **Default behavior preserved bit-for-bit:** With default `enable_oop_resolution=False`, graph structure, metadata, serialization, and ADCO v1.1 optimization outputs remain byte-for-byte identical.
- **Zero false positives across 5 real repositories (`+48` newly resolved OOP `CALLS` edges):** `billing_demo` (`+1`), `taskflow_repo` (`+4`), `inventory_repo` (`+4`), `sample_repo` (`+0`), and `graphlox/src` (`+39`, all 39 manually inspected at `100%` precision).
- **Full verification passing (`exit 0`):** `78 passed` (`5` new comprehensive OOP test suites + `73` existing tests), `90%` coverage (`5,839` stmts), `ruff check` clean, `ruff format --check` clean, `mypy --strict` clean (`62` source files), and full SQLite + JSON round-trip persistence verified with zero schema migration.

---

## 2. Existing Implementation Findings (Pre-Phase 2.2 Audit)

Direct inspection of `src/graphlox/parsing/python_parser.py` and `src/graphlox/graph/builder.py` established:
1. **Call expression extraction was already sufficient:** `python_parser.py:241-253` (`_record_calls`) already extracts exact syntactic callee strings (`self.method`, `self._warehouse.reserve_stock`, `super().__init__`, `cls.from_dict`, `SymbolSpan.from_dict`) into `CallEvidence` — requiring **zero changes** to `python_parser.py` or `parsing/models.py`.
2. **Existing Pass 5 resolver was strictly single-hop direct `self.method()`:** `builder.py:464-472` checked `cleaned.startswith("self.") and cleaned.count(".") == 1`, looking up ONLY `class_methods[parent.symbol_id][method_name]`. All collaborator calls (`count(".") == 2`), inherited `self.base_method()` calls, `super().method()`, `cls.method()`, and `ClassName.method()` fell through to `UNRESOLVED`.
3. **Existing `INHERITS` edges and `Tier3FullCode` / `SymbolType.ATTRIBUTE` metadata were already present:** Pass 4 (`builder.py:159-184`) already resolved `CLASS -> CLASS` `INHERITS` edges, class attributes were already indexed as `SymbolType.ATTRIBUTE` with `signature = "attr: TypeExpr"`, and `__init__` source was available in `Tier3FullCode.content` (when `include_tier3_content=True`).

---

## 3. Supported & Unsupported Resolution Matrix

| Call Pattern / Capability | Existing Support (`default`) | Phase 2.2 Opt-In Support (`enable_oop_resolution=True`) | Static Evidence Required | Ambiguity / Missing-Evidence Behavior | Implementation Status |
|---|---|---|---|---|---|
| `self.method()` | Direct enclosing class only (`builder.py:464-472`) | Preserved identically (takes priority over ancestor lookup) | Direct `METHOD` child of `caller.parent_scope_id` (`CLASS`) | Unresolved if absent/overloaded | **Implemented and verified** |
| `self.attr.method()` | Not supported (`UNRESOLVED`) | Supported (`resolver:oop_collaborator_call`, `INFERRED`, `0.85`) | Local class-level `ATTRIBUTE` annotation, `__init__` parameter/attribute type annotation, direct constructor call `Cls(...)`, or annotated `param or SubClass()` where `SubClass` inherits from declared base; resolved strictly in class's file import scope (or unambiguous ancestor attribute binding) | Union of $\ge 2$ non-`None` types, conflicting rebinds, unannotated params, external/unresolvable types, dynamic `setattr`, or multi-ancestor conflict → **Remains `UNRESOLVED`** | **Implemented and verified** |
| `self.base_method()` | Not supported (`UNRESOLVED`) | Supported (`resolver:oop_inherited_call`, `INFERRED`, `0.90`) | Resolved `INHERITS` hierarchy BFS from enclosing class; unique defining method at nearest ancestor depth | Multiple-inheritance conflict ($\ge 2$ distinct ancestors define method at nearest depth) → **Remains `UNRESOLVED`** | **Implemented and verified** |
| `super().method()` | Not supported (`UNRESOLVED`) | Supported (`resolver:oop_super_call`, `INFERRED`, `0.95`) | Resolved `INHERITS` ancestors strictly at depth $\ge 1$ (never self-recursing to enclosing class) | Multiple-inheritance conflict at nearest depth or external base (`Exception`, `object`) → **Remains `UNRESOLVED`** | **Implemented and verified** |
| `cls.method()` | Not supported (`UNRESOLVED`) | Supported (`resolver:oop_cls_call`, `INFERRED`, `0.95`) | Enclosing `CLASS` + caller verified as `@classmethod` or first formal parameter `cls`; direct or unambiguous inherited method | Local variable named `cls` inside a normal `self` method → **Rejected (`UNRESOLVED`)** | **Implemented and verified** |
| `ClassName.method()` / `mod.ClassName.method()` | Not supported (`UNRESOLVED`) | Supported (`resolver:oop_class_call`, `INFERRED`, `0.95`) | `ClassName` / `mod.ClassName` uniquely resolves to a single `SymbolType.CLASS` via file's `local_defs`/`sym_binds`/`mod_binds`; direct or unambiguous inherited method | Ambiguous class import or non-existent method → **Remains `UNRESOLVED`** | **Implemented and verified** |
| Method override query (`find_method_overrides`) | Not supported | Supported as **read-only query** (`MethodOverrideInfo`) | Existing `CONTAINS` + resolved `INHERITS` + unique method name at nearest ancestor depth | Multiple-inheritance override conflict or overloaded method → **Omitted** (no guess); **zero new graph edges added** | **Implemented and verified** |
| `super(Cls, self).method()` (explicit 2-arg `super`) | Not supported | Not implemented | Explicit class argument resolution | Remains `UNRESOLVED` | **Not implemented** |
| Chained attribute calls (`self.a.b.method()`) | Not supported | Not implemented | Multi-step attribute type propagation | Remains `UNRESOLVED` | **Not implemented** |
| Local variable instance calls (`calc.calculate_total()`) | Not supported | Not implemented (out of Phase 2.2 scope) | Intra-procedural local-variable type inference | Remains `UNRESOLVED` | **Not implemented** |
| Dynamic `setattr` / `getattr` / duck-typed protocols / runtime DI | Not supported | Explicitly excluded | Runtime type flow | Remains `UNRESOLVED` | **Unsupported by current static analysis architecture** |
| Method-level `OVERRIDES` / `USES_TYPE` graph edges | Not supported | Explicitly excluded (preserves 5-edge schema) | Requires separate schema ADR | N/A | **Not implemented (explicitly deferred)** |

---

## 4. Resolution Architecture & Implementation Details

- **New Module:** [src/graphlox/graph/oop_resolver.py](file:///Users/muhammedmidlaj/Desktop/graphlox/src/graphlox/graph/oop_resolver.py)
  - `ConservativeOOPResolver`: Constructed after Pass 4 (`INHERITS`) only when `enable_oop_resolution=True`.
    1. `_build_inheritance_index()`: Indexes sorted unique `RESOLVED` `CLASS -> CLASS` `INHERITS` parents with cycle-safe BFS (`_ancestors_of`) so circular inheritance (`A <-> B`) terminates cleanly.
    2. `_build_attribute_type_index()`: Parses class-level `SymbolType.ATTRIBUTE` signatures and `__init__` bodies (from `Tier3FullCode.content` via stdlib `ast.parse` — zero disk I/O, graceful degradation when `include_tier3_content=False`). Unwraps `Optional[T]`, `T | None`, `Annotated[T, ...]`, `ClassVar[T]`, `Final[T]`, and PEP 563 string annotations; rejects multi-type unions (`A | B`), dynamic/unannotated rebinds, and conflicting non-subtype classes.
    3. `_resolve_consistent_class_set()`: Resolves `param: Base | None = None; self._p = param or Sub()` cleanly to the declared base contract `Base` *iff* `Sub` is a verified subclass of `Base` via `INHERITS`; otherwise marks ambiguous.
    4. `resolve_oop_call()`: Runs strictly as a fallback when existing `_resolve_call_expression` returns `[]`, ensuring direct `self.method()`, local calls, imported calls, and `mod.func()` retain exact priority.
  - `find_method_overrides(graph)`: Standalone deterministic read-only query returning sorted `tuple[MethodOverrideInfo, ...]` (including `inheritance_depth` and `is_dunder`) over existing `CONTAINS` + `INHERITS` edges.
- **Minimal Hook in Builder:** [src/graphlox/graph/builder.py](file:///Users/muhammedmidlaj/Desktop/graphlox/src/graphlox/graph/builder.py)
  - Added keyword-only `enable_oop_resolution: bool = False` to `build_code_graph`.
  - When `False`, `ConservativeOOPResolver` is never constructed and `metadata` is untouched (`"oop_resolution_enabled"` omitted), guaranteeing 100% identical serialized graphs.
  - Extended `_emit_resolved_or_unresolved` with default-preserving `resolved_confidence=1.0, resolved_confidence_level=ConfidenceLevel.EXTRACTED` so OOP-resolved edges accurately carry `ConfidenceLevel.INFERRED` and provenance tags (`resolver:oop_*`).
- **Public Exports:** Exported `AttributeTypeBinding`, `ConservativeOOPResolver`, `MethodOverrideInfo`, and `find_method_overrides` in [src/graphlox/graph/__init__.py](file:///Users/muhammedmidlaj/Desktop/graphlox/src/graphlox/graph/__init__.py).

---

## 5. False-Positive Prevention Strategy

1. **Zero repository-wide name matching:** Target classes are resolved *exclusively* through the owning class's file-local definitions and resolved import bindings (`_resolve_name_expression` restricted to `{SymbolType.CLASS}`).
2. **Strict ambiguity rejection:** Multi-type unions (`A | B`), `Any`/`object`, conflicting attribute assignments, dynamic `setattr`, unannotated parameters, and multiple-inheritance method collisions at the nearest ancestor depth all return `[]` (`UNRESOLVED`).
3. **`@classmethod` / `cls` receiver verification:** `cls.method()` resolves only when the caller has `@classmethod` or `cls` as its first formal parameter, preventing false resolution on local variables named `cls`.
4. **Cycle-safe deterministic traversal:** All parent lists, symbol iterations, and BFS frontiers are sorted by canonical `symbol_id` with explicit `visited` sets, ensuring order independence and safe termination on circular imports/inheritance.
5. **Conservative confidence provenance:** Every OOP-resolved edge carries `ConfidenceLevel.INFERRED` (`0.85`–`0.95`) and explicit `resolver:oop_*` provenance rather than `EXTRACTED` (`1.0`).

---

## 6. Test Coverage & Verification Results

New test suite: [tests/unit/graph/test_oop_resolution.py](file:///Users/muhammedmidlaj/Desktop/graphlox/tests/unit/graph/test_oop_resolution.py) (`5` comprehensive test functions covering all required categories: collaborator positive/negative cases, inheritance/`super()`/overrides/multiple-inheritance ambiguity/diamond inheritance, `cls`/`ClassName`/`@staticmethod`/`@classmethod`/fake-`cls` guard, circular inheritance/dynamic `setattr`/determinism/SQLite+JSON persistence/`include_tier3_content=False`, and bit-for-bit default-mode ADCO v1.1 preservation).

| Verification Command | Result | Exit Code |
|---|---|---:|
| `uv run pytest tests/unit/graph/test_oop_resolution.py -v` | **5 passed** in `0.39s` | `0` |
| `uv run pytest --cov=graphlox --cov-report=term-missing -q` | **78 passed** (`90%` total coverage, `5,839` stmts; `oop_resolver.py` `78%`, `builder.py` `92%`) | `0` |
| `uv run ruff check .` | `All checks passed!` | `0` |
| `uv run ruff format --check .` | `166 files already formatted` | `0` |
| `uv run mypy src/graphlox` | `Success: no issues found in 62 source files` | `0` |
| SQLite + JSON round-trip compatibility across 5 real repos | All 5 OOP-enriched graphs saved & reloaded with exact relationship counts & resolved calls | `0` |
| Determinism check across repeated runs on all 5 real repos | Exact identical `to_dict()["relationships"]` across repeated runs | `0` |
| Before/after default ADCO v1.1 regression on all 5 real repos | Byte-for-byte identical default graphs, objectives, and rendered markdown | `0` |

---

## 7. Before/After Graph Behavior Comparison Across 5 Real Repositories

| Repository | Total `CALLS` | Resolved `CALLS` (Default → OOP Opt-In) | Unresolved `CALLS` (Default → OOP Opt-In) | Newly Resolved OOP Breakdown | `find_method_overrides` | Default ADCO v1.1 Objective (`B=600`, Unchanged) |
|---|---:|---:|---:|---|---:|---:|
| `sample_repo` | `9` | `2 → 2` (`+0`) | `7 → 7` | None | `0` | `4.0299` (identical) |
| `billing_demo` | `18` | `8 → 9` (`+1`) | `10 → 9` | `+1` collaborator (`self._policy.apply -> DiscountPolicy.apply`) | `1` | `3.1690` (identical) |
| `taskflow_repo` | `40` | `12 → 16` (`+4`) | `28 → 24` | `+3` collaborator (`self._policy.compute_delay`, `self._ledger.record` ×2), `+1` super (`super().__init__`) | `2` | `3.5097` (identical) |
| `inventory_repo` | `41` | `15 → 19` (`+4`) | `26 → 22` | `+4` collaborator (`_policy.minimum_buffer`, `_warehouse.reserve_stock`, `_pricing.compute_line_total`, `_audit.record_event`) | `1` | `3.2049` (identical) |
| `graphlox_src` (`src/`) | `3,398` | `550 → 589` (`+39`) | `2,848 → 2,809` | `+16` collaborator, `+2` `cls.*`, `+21` `ClassName.*` (all 39 manually inspected: **0 false positives**) | `0` | `2.6785` (identical) |

---

## 8. Known Limitations & Compatibility Assessment

1. **Known Limitations:**
   - Local variable method calls (`wh.reserve_stock()`, `calc.calculate_total()`), chained attribute calls (`self.a.b.c()`), 2-argument `super(Cls, self).m()`, and runtime dynamic dispatch remain intentionally unresolved.
   - When `include_tier3_content=False`, `__init__` body analysis is skipped (only class-level `SymbolType.ATTRIBUTE` annotations are used).
   - Polymorphic dynamic dispatch resolves to the statically declared base contract (e.g., `self._policy.apply -> DiscountPolicy.apply`), not concrete runtime subclasses injected by external callers.
2. **Compatibility Assessment:**
   - **Graph Schema:** 100% unchanged (`SCHEMA_VERSION` intact, canonical 5 `RelationshipType` values unchanged).
   - **Persistence:** SQLite (`SQLiteGraphStore`) and JSON (`JSONGraphStore`) round-trip OOP-enriched graphs with zero migration.
   - **ADCO v1.1 Preservation:** 100% preserved by default (`enable_oop_resolution=False`).
   - **Stored Tiers:** `Tier1Summary`, `Tier2Signature`, and `Tier3FullCode` are completely unmodified.

---

## 9. Remaining Work Before ADCO v1.2.1 Freeze

Phase 2.2 resolves the OOP call-resolution gap from Audit 26 Finding `C-03` (`self._attr.method()`, `self.base_method()`, `super().method()`, `cls.method()`, `ClassName.method()`, plus read-only override detection). Remaining specification prerequisites for **ADCO v1.2.1** (documented in [26_adco_v1_2_independent_technical_audit.md](26_adco_v1_2_independent_technical_audit.md) §9) remain:
1. Finalize Audit A choice (**Option A1 vs. A2 vs. A3**) for mandatory dependency consistency between greedy and MILP.
2. Unify the `FEATURE` contract anchor bundle $\mathcal{B}_{\text{feat}}$ under $\Phi_{\text{anc}}(S)$ and align paired dual-MILP evaluation (Audits B–C).
3. Remove `USES_TYPE` from Spec 25.1 (now cleanly replaced by opt-in conservative OOP `CALLS` resolution over the existing 5-edge schema!), fix the 9-type `SymbolType` partition, specify non-mutating compact class headers, and fix Two-Zone `T_zone1` + stale-invalidation pre-budgeting (Audits D–E).
4. Reassign `graphlox_repo` and `inventory_repo` out of the held-out test set and correct the Holm–Bonferroni sample-size calculation and single-factor ablations (Audit F).

---

## 10. Phase 2.2 Verdict

### **`PASS`**

All completion criteria in Phase 2.2 are satisfied with zero schema changes, zero regressions, zero false positives across 5 real repositories, and full preservation of frozen ADCO v1.1 and upstream references.
