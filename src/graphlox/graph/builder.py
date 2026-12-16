"""Conservative Python knowledge graph construction and relationship resolution (Phase 1.4).

Converts a Phase 1.3 :class:`RepositoryExtractionResult` into a canonical
:class:`CodeGraph` with conservative cross-file resolution for CONTAINS, IMPORTS,
INHERITS, CALLS, and TESTS relationships. Unresolvable or ambiguous targets are
preserved explicitly and never fabricated.
"""

from __future__ import annotations

from collections import defaultdict

from graphlox.graph.oop_resolver import ConservativeOOPResolver
from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    Symbol,
    SymbolType,
)
from graphlox.parsing.models import FileExtractionResult, RepositoryExtractionResult


def _candidate_module_names(mod_qname: str) -> tuple[str, ...]:
    """Return canonical module name plus ``src.``-stripped alias when present."""
    names = [mod_qname]
    if mod_qname.startswith("src."):
        names.append(mod_qname[4:])
    return tuple(dict.fromkeys(names))


def _resolve_relative_module(
    current_rel_path: str,
    current_mod_qname: str,
    relative_level: int,
    module_name: str | None,
) -> str | None:
    """Resolve a Python relative import (``from .foo import bar``) to a module name."""
    if relative_level <= 0:
        return module_name
    is_pkg_init = current_rel_path.endswith("/__init__.py") or current_rel_path == "__init__.py"
    pkg_parts = current_mod_qname.split(".") if is_pkg_init else current_mod_qname.split(".")[:-1]
    ascend = relative_level - 1
    if ascend > len(pkg_parts):
        return None
    base_parts = pkg_parts[: len(pkg_parts) - ascend] if ascend > 0 else list(pkg_parts)
    if module_name:
        base_parts.extend(module_name.split("."))
    return ".".join(p for p in base_parts if p) or None


def _is_test_symbol(sym: Symbol, file_rel_path: str) -> bool:
    if sym.symbol_type == SymbolType.TEST:
        return True
    fname = file_rel_path.rsplit("/", 1)[-1]
    return fname.startswith("test_") or fname.endswith("_test.py")


def build_code_graph(
    extraction: RepositoryExtractionResult,
    *,
    enable_oop_resolution: bool = False,
) -> CodeGraph:
    """Construct a canonical, validated :class:`CodeGraph` from *extraction*.

    Args:
        extraction: Deterministic repository extraction output from Phase 1.3.
        enable_oop_resolution: Opt-in Phase 2.2 conservative OOP call resolution
            (collaborator attribute calls, inherited ``self.base_method()``,
            ``super().method()``, ``cls.method()``, and ``ClassName.method()``).
            Defaults to ``False`` to preserve exact ADCO v1.1 default graph semantics.
    """
    repo = extraction.repository
    meta: dict[str, object] = {
        "root_path": repo.root_path,
        "revision": repo.revision,
        "languages": list(repo.languages),
        "files_scanned": extraction.stats.files_scanned,
        "files_parsed": extraction.stats.files_parsed,
    }
    if enable_oop_resolution:
        meta["oop_resolution_enabled"] = True
    graph = CodeGraph(
        repo_id=repo.repo_id,
        metadata=meta,
    )

    # Pass 1: Register all source files, symbols, spans, tiers, and lookup tables.
    module_by_name: dict[str, str] = {}
    file_to_mod_id: dict[str, str] = {}
    file_to_rel_path: dict[str, str] = {}
    # module_sym_id -> {top_level_symbol_name: [symbol_ids]}
    module_exports: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    # class_sym_id -> {direct_method_name: [symbol_ids]}
    class_methods: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    # file_id -> {top_level_symbol_name: [symbol_ids]}
    file_local_defs: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    for fr in extraction.file_results:
        sf = fr.source_file
        graph.add_source_file(sf)
        file_to_rel_path[sf.file_id] = sf.relative_path

        for sym in fr.symbols:
            if not graph.has_symbol(sym.symbol_id):
                graph.add_symbol(sym)
            if sym.symbol_type == SymbolType.MODULE:
                file_to_mod_id[sf.file_id] = sym.symbol_id
                for mname in _candidate_module_names(sym.qualified_name or sym.name):
                    module_by_name.setdefault(mname, sym.symbol_id)
        for sp in fr.spans:
            graph.add_span(sp)
        for t1 in fr.tier1_summaries:
            graph.add_tier1(t1)
        for t2 in fr.tier2_signatures:
            graph.add_tier2(t2)
        for t3 in fr.tier3_code:
            graph.add_tier3(t3)

        mod_id = file_to_mod_id.get(sf.file_id)
        for sym in fr.symbols:
            if sym.symbol_type == SymbolType.MODULE:
                continue
            if mod_id is not None and sym.parent_scope_id == mod_id:
                if sym.symbol_type != SymbolType.IMPORT:
                    module_exports[mod_id][sym.name].append(sym.symbol_id)
                    file_local_defs[sf.file_id][sym.name].append(sym.symbol_id)
            elif sym.parent_scope_id is not None and sym.symbol_type in (
                SymbolType.METHOD,
                SymbolType.TEST,
                SymbolType.FUNCTION,
            ):
                parent = graph.get_symbol(sym.parent_scope_id)
                if parent is not None and parent.symbol_type == SymbolType.CLASS:
                    class_methods[parent.symbol_id][sym.name].append(sym.symbol_id)

    # Pass 2: Add CONTAINS relationships from extracted containment structure.
    for fr in extraction.file_results:
        for rel in fr.relationships:
            if rel.relation_type == RelationshipType.CONTAINS:
                if graph.has_symbol(rel.source_symbol_id) and graph.has_symbol(
                    rel.target_symbol_id
                ):
                    graph.add_relationship(rel)

    # Pass 3: Resolve IMPORTS conservatively & build per-file local binding tables.
    # file_id -> local_name -> list[target_symbol_id] (symbol or module_id)
    file_symbol_bindings: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    # file_id -> local_alias -> target_module_sym_id
    file_module_bindings: dict[str, dict[str, str]] = defaultdict(dict)

    def _lookup_module(name: str | None) -> str | None:
        if not name:
            return None
        if name in module_by_name:
            return module_by_name[name]
        if f"src.{name}" in module_by_name:
            return module_by_name[f"src.{name}"]
        return None

    for fr in extraction.file_results:
        _resolve_file_imports(
            fr=fr,
            graph=graph,
            file_to_mod_id=file_to_mod_id,
            module_exports=module_exports,
            lookup_module=_lookup_module,
            file_symbol_bindings=file_symbol_bindings,
            file_module_bindings=file_module_bindings,
        )

    # Pass 4: Resolve INHERITS conservatively.
    for fr in extraction.file_results:
        sf = fr.source_file
        local_defs = file_local_defs[sf.file_id]
        sym_binds = file_symbol_bindings[sf.file_id]
        mod_binds = file_module_bindings[sf.file_id]

        for ie in fr.inheritance_evidence:
            targets = _resolve_name_expression(
                expr=ie.base_expression,
                local_defs=local_defs,
                sym_binds=sym_binds,
                mod_binds=mod_binds,
                module_exports=module_exports,
                allowed_types={SymbolType.CLASS},
                graph=graph,
            )
            _emit_resolved_or_unresolved(
                graph=graph,
                source_id=ie.source_symbol_id,
                relation_type=RelationshipType.INHERITS,
                raw_expr=ie.base_expression,
                targets=targets,
                unresolved_prefix="unresolved::base:",
                source_location=ie.source_location,
                provenance="resolver:inherits",
            )

    # Optional Phase 2.2 conservative OOP resolver (strictly opt-in).
    oop_resolver: ConservativeOOPResolver | None = None
    if enable_oop_resolution:

        def _resolve_class_in_file(file_id: str, expr: str) -> list[str]:
            return _resolve_name_expression(
                expr=expr,
                local_defs=file_local_defs[file_id],
                sym_binds=file_symbol_bindings[file_id],
                mod_binds=file_module_bindings[file_id],
                module_exports=module_exports,
                allowed_types={SymbolType.CLASS},
                graph=graph,
            )

        oop_resolver = ConservativeOOPResolver(
            graph=graph,
            class_methods=class_methods,
            file_class_resolver=_resolve_class_in_file,
        )

    # Pass 5: Resolve CALLS conservatively & derive TESTS edges from resolved test calls.
    for fr in extraction.file_results:
        sf = fr.source_file
        local_defs = file_local_defs[sf.file_id]
        sym_binds = file_symbol_bindings[sf.file_id]
        mod_binds = file_module_bindings[sf.file_id]

        for ce in fr.call_evidence:
            caller = graph.get_symbol(ce.source_symbol_id)
            targets = _resolve_call_expression(
                expr=ce.callee_expression,
                caller=caller,
                local_defs=local_defs,
                sym_binds=sym_binds,
                mod_binds=mod_binds,
                module_exports=module_exports,
                class_methods=class_methods,
                graph=graph,
            )
            provenance = "resolver:calls"
            resolved_confidence = 1.0
            resolved_conf_level = ConfidenceLevel.EXTRACTED
            if not targets and oop_resolver is not None:
                oop_hit = oop_resolver.resolve_oop_call(ce.callee_expression, caller)
                if oop_hit is not None and len(oop_hit[0]) == 1:
                    targets, provenance, resolved_confidence, resolved_conf_level = oop_hit
            _emit_resolved_or_unresolved(
                graph=graph,
                source_id=ce.source_symbol_id,
                relation_type=RelationshipType.CALLS,
                raw_expr=ce.callee_expression,
                targets=targets,
                unresolved_prefix="unresolved::call:",
                source_location=ce.source_location,
                provenance=provenance,
                resolved_confidence=resolved_confidence,
                resolved_confidence_level=resolved_conf_level,
            )

            # TESTS: Only when a test symbol has a uniquely resolved call to an impl symbol.
            if (
                len(targets) == 1
                and caller is not None
                and _is_test_symbol(caller, sf.relative_path)
            ):
                tgt_sym = graph.get_symbol(targets[0])
                if tgt_sym is not None and not _is_test_symbol(
                    tgt_sym, file_to_rel_path.get(tgt_sym.file_id, "")
                ):
                    graph.add_relationship(
                        Relationship(
                            source_symbol_id=caller.symbol_id,
                            target_symbol_id=tgt_sym.symbol_id,
                            relation_type=RelationshipType.TESTS,
                            provenance="resolver:test_call",
                            confidence=0.9,
                            confidence_level=ConfidenceLevel.INFERRED,
                            evidence=ce.callee_expression,
                            source_location=ce.source_location,
                            resolution_status=ResolutionStatus.RESOLVED,
                        )
                    )

    return graph


def _resolve_file_imports(
    *,
    fr: FileExtractionResult,
    graph: CodeGraph,
    file_to_mod_id: dict[str, str],
    module_exports: dict[str, dict[str, list[str]]],
    lookup_module: object,
    file_symbol_bindings: dict[str, dict[str, list[str]]],
    file_module_bindings: dict[str, dict[str, str]],
) -> None:
    sf = fr.source_file
    cur_mod_id = file_to_mod_id.get(sf.file_id)
    cur_mod_sym = graph.get_symbol(cur_mod_id) if cur_mod_id else None
    cur_mod_qname = (
        (cur_mod_sym.qualified_name or cur_mod_sym.name) if cur_mod_sym is not None else ""
    )

    assert callable(lookup_module)

    for imp in fr.import_evidence:
        target_mod_name = _resolve_relative_module(
            sf.relative_path, cur_mod_qname, imp.relative_level, imp.module_name
        )
        target_mod_id: str | None = lookup_module(target_mod_name)

        # Case A: `import pkg.mod` or `import pkg.mod as alias` (relative_level == 0 and
        # imported_names contains the module itself).
        if (
            imp.relative_level == 0
            and not imp.is_wildcard
            and imp.imported_names == (imp.module_name,)
        ):
            if target_mod_id is not None:
                local_key = imp.alias or (imp.module_name or "")
                file_module_bindings[sf.file_id][local_key] = target_mod_id
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=imp.source_symbol_id,
                        target_symbol_id=target_mod_id,
                        relation_type=RelationshipType.IMPORTS,
                        provenance="resolver:import_module",
                        confidence=1.0,
                        confidence_level=ConfidenceLevel.EXTRACTED,
                        evidence=imp.module_name,
                        source_location=imp.source_location,
                        resolution_status=ResolutionStatus.RESOLVED,
                    )
                )
            else:
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=imp.source_symbol_id,
                        target_symbol_id=f"unresolved::import:{imp.module_name or ''}",
                        relation_type=RelationshipType.IMPORTS,
                        provenance="resolver:import_external",
                        confidence=1.0,
                        confidence_level=ConfidenceLevel.EXTRACTED,
                        evidence=imp.module_name,
                        source_location=imp.source_location,
                        resolution_status=ResolutionStatus.UNRESOLVED,
                    ),
                    require_endpoints=False,
                )
            continue

        # Case B: Wildcard import (`from mod import *`)
        if imp.is_wildcard:
            if target_mod_id is not None:
                exports = module_exports.get(target_mod_id, {})
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=imp.source_symbol_id,
                        target_symbol_id=target_mod_id,
                        relation_type=RelationshipType.IMPORTS,
                        provenance="resolver:import_wildcard",
                        confidence=0.8,
                        confidence_level=ConfidenceLevel.INFERRED,
                        evidence=f"from {target_mod_name} import *",
                        source_location=imp.source_location,
                        resolution_status=ResolutionStatus.RESOLVED,
                    )
                )
                for ename, sids in exports.items():
                    if not ename.startswith("_"):
                        file_symbol_bindings[sf.file_id][ename].extend(sids)
            else:
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=imp.source_symbol_id,
                        target_symbol_id=f"unresolved::import:{target_mod_name or '*'}",
                        relation_type=RelationshipType.IMPORTS,
                        provenance="resolver:import_wildcard_unresolved",
                        confidence=1.0,
                        confidence_level=ConfidenceLevel.EXTRACTED,
                        evidence=f"from {imp.module_name or ''} import *",
                        source_location=imp.source_location,
                        resolution_status=ResolutionStatus.UNRESOLVED,
                    ),
                    require_endpoints=False,
                )
            continue

        # Case C: `from mod import name [as alias]` (may import symbols or submodules)
        alias_map = dict(imp.imported_aliases)
        for idx, name in enumerate(imp.imported_names):
            local_name = alias_map.get(
                name, imp.alias if (imp.alias and len(imp.imported_names) == 1) else name
            )
            resolved_ids: list[str] = []
            if target_mod_id is not None:
                resolved_ids.extend(module_exports.get(target_mod_id, {}).get(name, ()))
            # Also check if `target_mod_name.name` is a submodule in the repository.
            submod_name = f"{target_mod_name}.{name}" if target_mod_name else name
            submod_id: str | None = lookup_module(submod_name)
            if submod_id is not None:
                file_module_bindings[sf.file_id][local_name] = submod_id
                if submod_id not in resolved_ids:
                    resolved_ids.append(submod_id)

            if len(resolved_ids) == 1:
                tid = resolved_ids[0]
                file_symbol_bindings[sf.file_id][local_name].append(tid)
                graph.add_relationship(
                    Relationship(
                        source_symbol_id=imp.source_symbol_id,
                        target_symbol_id=tid,
                        relation_type=RelationshipType.IMPORTS,
                        provenance="resolver:import_from",
                        confidence=1.0,
                        confidence_level=ConfidenceLevel.EXTRACTED,
                        evidence=f"{target_mod_name or ''}.{name}",
                        source_location=imp.source_location,
                        resolution_status=ResolutionStatus.RESOLVED,
                    )
                )
            elif len(resolved_ids) > 1:
                file_symbol_bindings[sf.file_id][local_name].extend(resolved_ids)
                for tid in resolved_ids:
                    graph.add_relationship(
                        Relationship(
                            source_symbol_id=imp.source_symbol_id,
                            target_symbol_id=tid,
                            relation_type=RelationshipType.IMPORTS,
                            provenance="resolver:import_from_ambiguous",
                            confidence=0.5,
                            confidence_level=ConfidenceLevel.AMBIGUOUS,
                            evidence=f"{target_mod_name or ''}.{name}",
                            source_location=imp.source_location,
                            resolution_status=ResolutionStatus.PARTIAL,
                        )
                    )
            else:
                unresolved_target = f"unresolved::import:{target_mod_name or ''}.{name}"
                if idx >= 0:
                    graph.add_relationship(
                        Relationship(
                            source_symbol_id=imp.source_symbol_id,
                            target_symbol_id=unresolved_target,
                            relation_type=RelationshipType.IMPORTS,
                            provenance="resolver:import_unresolved",
                            confidence=1.0,
                            confidence_level=ConfidenceLevel.EXTRACTED,
                            evidence=f"{imp.module_name or ''}.{name}",
                            source_location=imp.source_location,
                            resolution_status=ResolutionStatus.UNRESOLVED,
                        ),
                        require_endpoints=False,
                    )


def _resolve_name_expression(
    *,
    expr: str,
    local_defs: dict[str, list[str]],
    sym_binds: dict[str, list[str]],
    mod_binds: dict[str, str],
    module_exports: dict[str, dict[str, list[str]]],
    allowed_types: set[SymbolType] | None,
    graph: CodeGraph,
) -> list[str]:
    """Conservatively resolve a simple or module-qualified identifier expression."""
    cleaned = expr.strip()
    if not cleaned:
        return []
    candidates: list[str] = []
    if "." not in cleaned:
        if cleaned in local_defs:
            candidates.extend(local_defs[cleaned])
        elif cleaned in sym_binds:
            candidates.extend(sym_binds[cleaned])
    else:
        head, tail = cleaned.split(".", 1)
        if "." not in tail and head in mod_binds:
            mod_id = mod_binds[head]
            candidates.extend(module_exports.get(mod_id, {}).get(tail, ()))
    unique = list(dict.fromkeys(candidates))
    if allowed_types is None:
        return unique
    return [
        sid
        for sid in unique
        if (sym := graph.get_symbol(sid)) is not None and sym.symbol_type in allowed_types
    ]


def _resolve_call_expression(
    *,
    expr: str,
    caller: Symbol | None,
    local_defs: dict[str, list[str]],
    sym_binds: dict[str, list[str]],
    mod_binds: dict[str, str],
    module_exports: dict[str, dict[str, list[str]]],
    class_methods: dict[str, dict[str, list[str]]],
    graph: CodeGraph,
) -> list[str]:
    """Conservatively resolve a static call expression without speculative name matching."""
    cleaned = expr.strip()
    if not cleaned:
        return []
    # Conservative `self.method()` resolution: ONLY direct method on caller's enclosing class.
    if cleaned.startswith("self.") and cleaned.count(".") == 1 and caller is not None:
        method_name = cleaned.split(".", 1)[1]
        if caller.parent_scope_id is not None:
            parent = graph.get_symbol(caller.parent_scope_id)
            if parent is not None and parent.symbol_type == SymbolType.CLASS:
                return list(
                    dict.fromkeys(class_methods.get(parent.symbol_id, {}).get(method_name, ()))
                )
        return []

    return _resolve_name_expression(
        expr=cleaned,
        local_defs=local_defs,
        sym_binds=sym_binds,
        mod_binds=mod_binds,
        module_exports=module_exports,
        allowed_types={
            SymbolType.FUNCTION,
            SymbolType.CLASS,
            SymbolType.METHOD,
            SymbolType.TEST,
        },
        graph=graph,
    )


def _emit_resolved_or_unresolved(
    *,
    graph: CodeGraph,
    source_id: str,
    relation_type: RelationshipType,
    raw_expr: str,
    targets: list[str],
    unresolved_prefix: str,
    source_location: str,
    provenance: str,
    resolved_confidence: float = 1.0,
    resolved_confidence_level: ConfidenceLevel = ConfidenceLevel.EXTRACTED,
) -> None:
    if len(targets) == 1:
        graph.add_relationship(
            Relationship(
                source_symbol_id=source_id,
                target_symbol_id=targets[0],
                relation_type=relation_type,
                provenance=provenance,
                confidence=resolved_confidence,
                confidence_level=resolved_confidence_level,
                evidence=raw_expr,
                source_location=source_location,
                resolution_status=ResolutionStatus.RESOLVED,
            )
        )
    elif len(targets) > 1:
        for tid in targets:
            graph.add_relationship(
                Relationship(
                    source_symbol_id=source_id,
                    target_symbol_id=tid,
                    relation_type=relation_type,
                    provenance=f"{provenance}_ambiguous",
                    confidence=0.5,
                    confidence_level=ConfidenceLevel.AMBIGUOUS,
                    evidence=raw_expr,
                    source_location=source_location,
                    resolution_status=ResolutionStatus.PARTIAL,
                )
            )
    else:
        graph.add_relationship(
            Relationship(
                source_symbol_id=source_id,
                target_symbol_id=f"{unresolved_prefix}{raw_expr}",
                relation_type=relation_type,
                provenance=f"{provenance}_unresolved",
                confidence=1.0,
                confidence_level=ConfidenceLevel.EXTRACTED,
                evidence=raw_expr,
                source_location=source_location,
                resolution_status=ResolutionStatus.UNRESOLVED,
            ),
            require_endpoints=False,
        )
