"""Python Tree-sitter parser, symbol/span extractor, and syntactic evidence collector.

Supported Python 3.12+ syntax categories:
- Modules (top-level scope + package context derived from relative path)
- Classes (including nested classes, decorators, base-class expressions)
- Functions and methods (sync/async, decorators, parameters, return annotations,
  nested functions, ``@overload`` disambiguation, ``test_*`` test candidates)
- Imports (``import``, ``from ... import``, aliases, relative imports, wildcards)
- Python 3.12 ``type`` alias statements and module/class-level annotated assignments
- Syntactic call expressions, inheritance expressions, and containment relations

Deferred (out of Phase 1.3 scope):
- Cross-file symbol/import resolution and call-target resolution (Phase 1.4)
- Dynamic runtime attributes, metaclasses, and ``exec``/``eval`` constructs
"""

from __future__ import annotations

import time
from typing import Any

import tree_sitter
import tree_sitter_python

from graphlox.models import (
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    SourceFile,
    Symbol,
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)
from graphlox.parsing.models import (
    CallEvidence,
    FileExtractionResult,
    ImportEvidence,
    InheritanceEvidence,
    ParseDiagnostic,
    ParsedPythonFile,
    ParseStatus,
)
from graphlox.parsing.tiers import (
    build_tier1_summary,
    build_tier2_signature,
    build_tier3_full_code,
    format_class_skeleton,
    format_function_skeleton,
    format_module_skeleton,
)


def _node_text(source_bytes: bytes, node: tree_sitter.Node) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _module_qualified_name(relative_path: str) -> str:
    stem = relative_path[:-3] if relative_path.endswith(".py") else relative_path
    parts = [p for p in stem.split("/") if p]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__root__"


def _collect_diagnostics(root: tree_sitter.Node) -> tuple[ParseDiagnostic, ...]:
    """Walk Tree-sitter AST iteratively to collect ERROR and MISSING syntax nodes."""
    diags: list[ParseDiagnostic] = []
    stack: list[tree_sitter.Node] = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            msg = "Missing syntax token" if node.is_missing else "Syntax error"
            diags.append(
                ParseDiagnostic(
                    message=msg,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    start_byte=node.start_byte,
                    end_byte=node.end_byte,
                )
            )
            continue
        if node.has_error:
            stack.extend(reversed(node.children))
    return tuple(diags)


def _make_span(
    symbol: Symbol,
    source_file: SourceFile,
    start_line: int,
    end_line: int,
    start_byte: int,
    end_byte: int,
    parent_span_id: str | None = None,
) -> SymbolSpan:
    return SymbolSpan(
        span_id=f"span_{symbol.symbol_id}",
        symbol_id=symbol.symbol_id,
        file_id=source_file.file_id,
        start_line=start_line,
        end_line=end_line,
        start_byte=start_byte,
        end_byte=end_byte,
        source_hash=source_file.content_hash,
        language="python",
        parent_span_id=parent_span_id,
    )


class PythonParser:
    """Tree-sitter-backed Python parser conforming to :class:`ParserInterface`."""

    def __init__(self) -> None:
        self._ts_language = tree_sitter.Language(tree_sitter_python.language())
        self._parser = tree_sitter.Parser(self._ts_language)

    @property
    def language(self) -> str:
        return "python"

    @property
    def abi_version(self) -> int:
        return int(self._ts_language.abi_version)

    def parse(self, source_bytes: bytes) -> tree_sitter.Tree:
        """Parse raw UTF-8 Python bytes into a Tree-sitter syntax tree."""
        return self._parser.parse(source_bytes)

    def parse_file(self, source_file: SourceFile, source_bytes: bytes) -> ParsedPythonFile:
        """Parse *source_bytes* and return explicit parse status and syntax diagnostics."""
        tree = self.parse(source_bytes)
        diagnostics = _collect_diagnostics(tree.root_node) if tree.root_node.has_error else ()
        status = ParseStatus.PARTIAL if diagnostics else ParseStatus.OK
        return ParsedPythonFile(
            source_file=source_file,
            source_bytes=source_bytes,
            tree=tree,
            status=status,
            diagnostics=diagnostics,
        )

    def extract_symbols(self, parsed: Any, source_file: SourceFile) -> list[Symbol]:
        """Extract canonical symbols (implements :class:`ParserInterface`)."""
        if isinstance(parsed, ParsedPythonFile):
            return list(self.extract_all(parsed).symbols)
        raise TypeError("PythonParser.extract_symbols expects a ParsedPythonFile")

    def extract_relationships(
        self,
        parsed: Any,
        source_file: SourceFile,
        symbols: list[Symbol],
    ) -> list[Relationship]:
        """Extract syntactic relationships (implements :class:`ParserInterface`)."""
        if isinstance(parsed, ParsedPythonFile):
            return list(self.extract_all(parsed).relationships)
        raise TypeError("PythonParser.extract_relationships expects a ParsedPythonFile")

    def extract_spans(
        self,
        parsed: Any,
        source_bytes: bytes,
        source_file: SourceFile,
        symbols: list[Symbol],
    ) -> list[SymbolSpan]:
        """Extract exact source spans (implements :class:`ParserInterface`)."""
        if isinstance(parsed, ParsedPythonFile):
            return list(self.extract_all(parsed).spans)
        raise TypeError("PythonParser.extract_spans expects a ParsedPythonFile")

    def extract_all(
        self,
        parsed: ParsedPythonFile,
        *,
        include_tier3_content: bool = True,
    ) -> FileExtractionResult:
        """Run full deterministic symbol, span, tier, and syntactic-evidence extraction."""
        t0 = time.perf_counter()
        sf = parsed.source_file
        src = parsed.source_bytes
        root: tree_sitter.Node = parsed.tree.root_node

        symbols: list[Symbol] = []
        spans: list[SymbolSpan] = []
        relationships: list[Relationship] = []
        tier1: list[Tier1Summary] = []
        tier2: list[Tier2Signature] = []
        tier3: list[Tier3FullCode] = []
        import_ev: list[ImportEvidence] = []
        call_ev: list[CallEvidence] = []
        inherit_ev: list[InheritanceEvidence] = []

        # Track duplicate qualified names in the same scope (e.g., @overload) deterministically.
        seen_qnames: dict[tuple[SymbolType, str], int] = {}

        def _next_disambiguator(stype: SymbolType, qname: str) -> str | None:
            key = (stype, qname)
            count = seen_qnames.get(key, 0)
            seen_qnames[key] = count + 1
            return None if count == 0 else f"#{count}"

        # 1. Top-level MODULE symbol.
        mod_qname = _module_qualified_name(sf.relative_path)
        mod_name = mod_qname.rsplit(".", 1)[-1]
        mod_sym = Symbol.create(
            name=mod_name,
            symbol_type=SymbolType.MODULE,
            file_id=sf.file_id,
            language="python",
            qualified_name=mod_qname,
        )
        mod_end_line = max(1, root.end_point[0] + 1) if src else 1
        mod_span = _make_span(mod_sym, sf, 1, mod_end_line, 0, len(src), parent_span_id=None)
        mod_sym = Symbol(
            symbol_id=mod_sym.symbol_id,
            name=mod_sym.name,
            symbol_type=mod_sym.symbol_type,
            file_id=mod_sym.file_id,
            language=mod_sym.language,
            qualified_name=mod_sym.qualified_name,
            span_id=mod_span.span_id,
        )
        symbols.append(mod_sym)
        spans.append(mod_span)

        module_import_lines: list[str] = []
        module_top_decls: list[str] = []

        def _record_calls(body_node: tree_sitter.Node, owner_sym_id: str) -> None:
            """Collect syntactic call expressions inside *body_node* (same scope only)."""
            stack: list[tree_sitter.Node] = list(reversed(body_node.children))
            while stack:
                n = stack.pop()
                if n.type in ("function_definition", "class_definition", "decorated_definition"):
                    continue
                if n.type == "call":
                    fn_node = n.child_by_field_name("function")
                    if fn_node is not None:
                        callee_expr = _node_text(src, fn_node).strip()
                        if callee_expr:
                            loc = f"L{n.start_point[0] + 1}"
                            call_ev.append(
                                CallEvidence(
                                    source_symbol_id=owner_sym_id,
                                    callee_expression=callee_expr,
                                    source_location=loc,
                                )
                            )
                            relationships.append(
                                Relationship(
                                    source_symbol_id=owner_sym_id,
                                    target_symbol_id=f"unresolved::call:{callee_expr}",
                                    relation_type=RelationshipType.CALLS,
                                    provenance="ast",
                                    confidence=0.8,
                                    confidence_level=ConfidenceLevel.EXTRACTED,
                                    evidence=callee_expr,
                                    source_location=loc,
                                    resolution_status=ResolutionStatus.UNRESOLVED,
                                )
                            )
                stack.extend(reversed(n.children))

        def _handle_import(
            node: tree_sitter.Node, parent_sym: Symbol, parent_span: SymbolSpan
        ) -> None:
            raw_text = _node_text(src, node).strip()
            module_import_lines.append(raw_text)
            loc = f"L{node.start_point[0] + 1}"
            mod_ref: str | None = None
            imported_names: list[str] = []
            imported_aliases: list[tuple[str, str]] = []
            alias: str | None = None
            rel_level = 0
            is_wildcard = False

            if node.type == "import_statement":
                for child in node.named_children:
                    if child.type == "dotted_name":
                        imported_names.append(_node_text(src, child).strip())
                    elif child.type == "aliased_import":
                        name_n = child.child_by_field_name("name")
                        alias_n = child.child_by_field_name("alias")
                        if name_n is not None:
                            iname = _node_text(src, name_n).strip()
                            imported_names.append(iname)
                            if alias_n is not None:
                                ialias = _node_text(src, alias_n).strip()
                                alias = ialias
                                imported_aliases.append((iname, ialias))
                mod_ref = imported_names[0] if imported_names else None
            elif node.type == "import_from_statement":
                mod_n = node.child_by_field_name("module_name")
                if mod_n is not None:
                    mod_txt = _node_text(src, mod_n).strip()
                    stripped = mod_txt.lstrip(".")
                    rel_level = len(mod_txt) - len(stripped)
                    mod_ref = stripped or None
                for child in node.named_children:
                    if child == mod_n:
                        continue
                    if child.type == "wildcard_import":
                        is_wildcard = True
                        imported_names.append("*")
                    elif child.type == "dotted_name":
                        imported_names.append(_node_text(src, child).strip())
                    elif child.type == "aliased_import":
                        name_n = child.child_by_field_name("name")
                        alias_n = child.child_by_field_name("alias")
                        if name_n is not None:
                            iname = _node_text(src, name_n).strip()
                            imported_names.append(iname)
                            if alias_n is not None:
                                ialias = _node_text(src, alias_n).strip()
                                alias = ialias
                                imported_aliases.append((iname, ialias))

            qname = f"{parent_sym.qualified_name or parent_sym.name}.import:{raw_text}"
            disamb = _next_disambiguator(SymbolType.IMPORT, qname)
            imp_sym = Symbol.create(
                name=mod_ref or (imported_names[0] if imported_names else raw_text),
                symbol_type=SymbolType.IMPORT,
                file_id=sf.file_id,
                language="python",
                qualified_name=qname,
                parent_scope_id=parent_sym.symbol_id,
                signature=raw_text,
                disambiguator=disamb,
            )
            imp_span = _make_span(
                imp_sym,
                sf,
                node.start_point[0] + 1,
                node.end_point[0] + 1,
                node.start_byte,
                node.end_byte,
                parent_span_id=parent_span.span_id,
            )
            imp_sym = Symbol(
                symbol_id=imp_sym.symbol_id,
                name=imp_sym.name,
                symbol_type=imp_sym.symbol_type,
                file_id=imp_sym.file_id,
                language=imp_sym.language,
                qualified_name=imp_sym.qualified_name,
                parent_scope_id=imp_sym.parent_scope_id,
                span_id=imp_span.span_id,
                signature=imp_sym.signature,
            )
            symbols.append(imp_sym)
            spans.append(imp_span)
            tier1.append(build_tier1_summary(imp_sym, imp_span, sf))
            tier2.append(build_tier2_signature(imp_sym, imp_span, raw_text))
            tier3.append(
                build_tier3_full_code(
                    imp_sym, imp_span, sf, src, include_content=include_tier3_content
                )
            )
            import_ev.append(
                ImportEvidence(
                    source_symbol_id=parent_sym.symbol_id,
                    module_name=mod_ref,
                    imported_names=tuple(imported_names),
                    alias=alias,
                    relative_level=rel_level,
                    is_wildcard=is_wildcard,
                    source_location=loc,
                    imported_aliases=tuple(imported_aliases),
                )
            )
            target_label = mod_ref or ",".join(imported_names) or raw_text
            relationships.append(
                Relationship(
                    source_symbol_id=parent_sym.symbol_id,
                    target_symbol_id=f"unresolved::import:{target_label}",
                    relation_type=RelationshipType.IMPORTS,
                    provenance="ast",
                    confidence=1.0,
                    confidence_level=ConfidenceLevel.EXTRACTED,
                    evidence=raw_text,
                    source_location=loc,
                    resolution_status=ResolutionStatus.UNRESOLVED,
                )
            )
            relationships.append(
                Relationship(
                    source_symbol_id=parent_sym.symbol_id,
                    target_symbol_id=imp_sym.symbol_id,
                    relation_type=RelationshipType.CONTAINS,
                    provenance="ast",
                    confidence=1.0,
                    confidence_level=ConfidenceLevel.EXTRACTED,
                    source_location=loc,
                    resolution_status=ResolutionStatus.RESOLVED,
                )
            )

        def _visit_block(
            block_node: tree_sitter.Node,
            parent_sym: Symbol,
            parent_span: SymbolSpan,
            *,
            in_class: bool,
            class_header_for_members: str | None = None,
            member_decls_out: list[str] | None = None,
        ) -> None:
            for child in block_node.named_children:
                if child.type in ("import_statement", "import_from_statement"):
                    _handle_import(child, parent_sym, parent_span)
                    continue

                outer_node = child
                inner_node = child
                if child.type == "decorated_definition":
                    defn = child.child_by_field_name("definition")
                    if defn is None:
                        continue
                    inner_node = defn

                if inner_node.type == "function_definition":
                    name_n = inner_node.child_by_field_name("name")
                    body_n = inner_node.child_by_field_name("body")
                    if name_n is None or body_n is None:
                        continue
                    fname = _node_text(src, name_n).strip()
                    if not fname:
                        continue
                    is_test = fname.startswith("test_")
                    stype = (
                        SymbolType.TEST
                        if is_test
                        else (SymbolType.METHOD if in_class else SymbolType.FUNCTION)
                    )
                    qname = f"{parent_sym.qualified_name or parent_sym.name}.{fname}"
                    disamb = _next_disambiguator(stype, qname)
                    sig_text = format_function_skeleton(
                        src, outer_node.start_byte, body_n.start_byte
                    )
                    fn_sym = Symbol.create(
                        name=fname,
                        symbol_type=stype,
                        file_id=sf.file_id,
                        language="python",
                        qualified_name=qname,
                        parent_scope_id=parent_sym.symbol_id,
                        signature=sig_text,
                        disambiguator=disamb,
                    )
                    fn_span = _make_span(
                        fn_sym,
                        sf,
                        outer_node.start_point[0] + 1,
                        outer_node.end_point[0] + 1,
                        outer_node.start_byte,
                        outer_node.end_byte,
                        parent_span_id=parent_span.span_id,
                    )
                    fn_sym = Symbol(
                        symbol_id=fn_sym.symbol_id,
                        name=fn_sym.name,
                        symbol_type=fn_sym.symbol_type,
                        file_id=fn_sym.file_id,
                        language=fn_sym.language,
                        qualified_name=fn_sym.qualified_name,
                        parent_scope_id=fn_sym.parent_scope_id,
                        span_id=fn_span.span_id,
                        signature=fn_sym.signature,
                    )
                    symbols.append(fn_sym)
                    spans.append(fn_span)
                    if member_decls_out is not None:
                        member_decls_out.append(sig_text.replace("\n", "\n    "))
                    elif parent_sym.symbol_type == SymbolType.MODULE:
                        module_top_decls.append(sig_text)
                    tier1.append(build_tier1_summary(fn_sym, fn_span, sf))
                    tier2.append(
                        build_tier2_signature(
                            fn_sym,
                            fn_span,
                            sig_text,
                            class_header=class_header_for_members,
                            import_context=tuple(module_import_lines),
                        )
                    )
                    tier3.append(
                        build_tier3_full_code(
                            fn_sym, fn_span, sf, src, include_content=include_tier3_content
                        )
                    )
                    relationships.append(
                        Relationship(
                            source_symbol_id=parent_sym.symbol_id,
                            target_symbol_id=fn_sym.symbol_id,
                            relation_type=RelationshipType.CONTAINS,
                            provenance="ast",
                            confidence=1.0,
                            confidence_level=ConfidenceLevel.EXTRACTED,
                            source_location=f"L{outer_node.start_point[0] + 1}",
                            resolution_status=ResolutionStatus.RESOLVED,
                        )
                    )
                    _record_calls(body_n, fn_sym.symbol_id)
                    _visit_block(body_n, fn_sym, fn_span, in_class=False)
                    continue

                if inner_node.type == "class_definition":
                    name_n = inner_node.child_by_field_name("name")
                    body_n = inner_node.child_by_field_name("body")
                    if name_n is None or body_n is None:
                        continue
                    cname = _node_text(src, name_n).strip()
                    if not cname:
                        continue
                    qname = f"{parent_sym.qualified_name or parent_sym.name}.{cname}"
                    disamb = _next_disambiguator(SymbolType.CLASS, qname)
                    cls_sym = Symbol.create(
                        name=cname,
                        symbol_type=SymbolType.CLASS,
                        file_id=sf.file_id,
                        language="python",
                        qualified_name=qname,
                        parent_scope_id=parent_sym.symbol_id,
                        disambiguator=disamb,
                    )
                    cls_span = _make_span(
                        cls_sym,
                        sf,
                        outer_node.start_point[0] + 1,
                        outer_node.end_point[0] + 1,
                        outer_node.start_byte,
                        outer_node.end_byte,
                        parent_span_id=parent_span.span_id,
                    )
                    # Extract base-class expressions.
                    supers = inner_node.child_by_field_name("superclasses")
                    if supers is not None:
                        for base_child in supers.named_children:
                            base_expr = _node_text(src, base_child).strip()
                            if base_expr:
                                loc = f"L{base_child.start_point[0] + 1}"
                                inherit_ev.append(
                                    InheritanceEvidence(
                                        source_symbol_id=cls_sym.symbol_id,
                                        base_expression=base_expr,
                                        source_location=loc,
                                    )
                                )
                                relationships.append(
                                    Relationship(
                                        source_symbol_id=cls_sym.symbol_id,
                                        target_symbol_id=f"unresolved::base:{base_expr}",
                                        relation_type=RelationshipType.INHERITS,
                                        provenance="ast",
                                        confidence=1.0,
                                        confidence_level=ConfidenceLevel.EXTRACTED,
                                        evidence=base_expr,
                                        source_location=loc,
                                        resolution_status=ResolutionStatus.UNRESOLVED,
                                    )
                                )

                    cls_header_only, _ = format_class_skeleton(
                        src, outer_node.start_byte, body_n.start_byte, ()
                    )
                    cls_sym = Symbol(
                        symbol_id=cls_sym.symbol_id,
                        name=cls_sym.name,
                        symbol_type=cls_sym.symbol_type,
                        file_id=cls_sym.file_id,
                        language=cls_sym.language,
                        qualified_name=cls_sym.qualified_name,
                        parent_scope_id=cls_sym.parent_scope_id,
                        span_id=cls_span.span_id,
                        signature=cls_header_only,
                    )
                    symbols.append(cls_sym)
                    spans.append(cls_span)
                    relationships.append(
                        Relationship(
                            source_symbol_id=parent_sym.symbol_id,
                            target_symbol_id=cls_sym.symbol_id,
                            relation_type=RelationshipType.CONTAINS,
                            provenance="ast",
                            confidence=1.0,
                            confidence_level=ConfidenceLevel.EXTRACTED,
                            source_location=f"L{outer_node.start_point[0] + 1}",
                            resolution_status=ResolutionStatus.RESOLVED,
                        )
                    )
                    member_decls: list[str] = []
                    _visit_block(
                        body_n,
                        cls_sym,
                        cls_span,
                        in_class=True,
                        class_header_for_members=cls_header_only,
                        member_decls_out=member_decls,
                    )
                    cls_header, cls_skel = format_class_skeleton(
                        src, outer_node.start_byte, body_n.start_byte, tuple(member_decls)
                    )
                    if member_decls_out is not None:
                        member_decls_out.append(cls_header)
                    elif parent_sym.symbol_type == SymbolType.MODULE:
                        module_top_decls.append(cls_header)
                    tier1.append(build_tier1_summary(cls_sym, cls_span, sf))
                    tier2.append(
                        build_tier2_signature(
                            cls_sym,
                            cls_span,
                            cls_skel,
                            class_header=cls_header,
                            structural_declarations=tuple(member_decls),
                            import_context=tuple(module_import_lines),
                        )
                    )
                    tier3.append(
                        build_tier3_full_code(
                            cls_sym, cls_span, sf, src, include_content=include_tier3_content
                        )
                    )
                    continue

                if child.type == "type_alias_statement":
                    alias_text = _node_text(src, child).strip()
                    name_n = child.named_children[0] if child.named_children else None
                    tname = _node_text(src, name_n).strip() if name_n is not None else alias_text
                    qname = f"{parent_sym.qualified_name or parent_sym.name}.{tname}"
                    disamb = _next_disambiguator(SymbolType.VARIABLE, qname)
                    tsym = Symbol.create(
                        name=tname,
                        symbol_type=SymbolType.VARIABLE,
                        file_id=sf.file_id,
                        language="python",
                        qualified_name=qname,
                        parent_scope_id=parent_sym.symbol_id,
                        signature=alias_text,
                        disambiguator=disamb,
                    )
                    tspan = _make_span(
                        tsym,
                        sf,
                        child.start_point[0] + 1,
                        child.end_point[0] + 1,
                        child.start_byte,
                        child.end_byte,
                        parent_span_id=parent_span.span_id,
                    )
                    tsym = Symbol(
                        symbol_id=tsym.symbol_id,
                        name=tsym.name,
                        symbol_type=tsym.symbol_type,
                        file_id=tsym.file_id,
                        language=tsym.language,
                        qualified_name=tsym.qualified_name,
                        parent_scope_id=tsym.parent_scope_id,
                        span_id=tspan.span_id,
                        signature=tsym.signature,
                    )
                    symbols.append(tsym)
                    spans.append(tspan)
                    if member_decls_out is not None:
                        member_decls_out.append(alias_text)
                    elif parent_sym.symbol_type == SymbolType.MODULE:
                        module_top_decls.append(alias_text)
                    tier1.append(build_tier1_summary(tsym, tspan, sf))
                    tier2.append(build_tier2_signature(tsym, tspan, alias_text))
                    tier3.append(
                        build_tier3_full_code(
                            tsym, tspan, sf, src, include_content=include_tier3_content
                        )
                    )
                    relationships.append(
                        Relationship(
                            source_symbol_id=parent_sym.symbol_id,
                            target_symbol_id=tsym.symbol_id,
                            relation_type=RelationshipType.CONTAINS,
                            provenance="ast",
                            confidence=1.0,
                            confidence_level=ConfidenceLevel.EXTRACTED,
                            source_location=f"L{child.start_point[0] + 1}",
                            resolution_status=ResolutionStatus.RESOLVED,
                        )
                    )
                    continue

                if child.type == "expression_statement" and child.named_children:
                    expr = child.named_children[0]
                    if (
                        expr.type == "assignment"
                        and expr.child_by_field_name("type") is not None
                        and (in_class or parent_sym.symbol_type == SymbolType.MODULE)
                    ):
                        left_n = expr.child_by_field_name("left")
                        if left_n is not None and left_n.type == "identifier":
                            vname = _node_text(src, left_n).strip()
                            decl_text = _node_text(src, expr).strip()
                            vtype = SymbolType.ATTRIBUTE if in_class else SymbolType.VARIABLE
                            qname = f"{parent_sym.qualified_name or parent_sym.name}.{vname}"
                            disamb = _next_disambiguator(vtype, qname)
                            vsym = Symbol.create(
                                name=vname,
                                symbol_type=vtype,
                                file_id=sf.file_id,
                                language="python",
                                qualified_name=qname,
                                parent_scope_id=parent_sym.symbol_id,
                                signature=decl_text,
                                disambiguator=disamb,
                            )
                            vspan = _make_span(
                                vsym,
                                sf,
                                child.start_point[0] + 1,
                                child.end_point[0] + 1,
                                child.start_byte,
                                child.end_byte,
                                parent_span_id=parent_span.span_id,
                            )
                            vsym = Symbol(
                                symbol_id=vsym.symbol_id,
                                name=vsym.name,
                                symbol_type=vsym.symbol_type,
                                file_id=vsym.file_id,
                                language=vsym.language,
                                qualified_name=vsym.qualified_name,
                                parent_scope_id=vsym.parent_scope_id,
                                span_id=vspan.span_id,
                                signature=vsym.signature,
                            )
                            symbols.append(vsym)
                            spans.append(vspan)
                            if member_decls_out is not None:
                                member_decls_out.append(decl_text)
                            elif parent_sym.symbol_type == SymbolType.MODULE:
                                module_top_decls.append(decl_text)
                            tier1.append(build_tier1_summary(vsym, vspan, sf))
                            tier2.append(build_tier2_signature(vsym, vspan, decl_text))
                            tier3.append(
                                build_tier3_full_code(
                                    vsym, vspan, sf, src, include_content=include_tier3_content
                                )
                            )
                            relationships.append(
                                Relationship(
                                    source_symbol_id=parent_sym.symbol_id,
                                    target_symbol_id=vsym.symbol_id,
                                    relation_type=RelationshipType.CONTAINS,
                                    provenance="ast",
                                    confidence=1.0,
                                    confidence_level=ConfidenceLevel.EXTRACTED,
                                    source_location=f"L{child.start_point[0] + 1}",
                                    resolution_status=ResolutionStatus.RESOLVED,
                                )
                            )
                    # Record top-level module calls (e.g. script entrypoints).
                    if parent_sym.symbol_type == SymbolType.MODULE:
                        _record_calls(child, mod_sym.symbol_id)

        _visit_block(root, mod_sym, mod_span, in_class=False)

        # Finalize module-level Tier 1/2/3 representations.
        mod_skel = format_module_skeleton(mod_qname, SymbolType.MODULE, tuple(module_top_decls))
        tier1.insert(0, build_tier1_summary(mod_sym, mod_span, sf))
        tier2.insert(
            0,
            build_tier2_signature(
                mod_sym,
                mod_span,
                mod_skel,
                structural_declarations=tuple(module_top_decls),
                import_context=tuple(module_import_lines),
            ),
        )
        tier3.insert(
            0,
            build_tier3_full_code(
                mod_sym, mod_span, sf, src, include_content=include_tier3_content
            ),
        )

        return FileExtractionResult(
            source_file=sf,
            parse_status=parsed.status,
            diagnostics=parsed.diagnostics,
            symbols=tuple(symbols),
            spans=tuple(spans),
            relationships=tuple(relationships),
            tier1_summaries=tuple(tier1),
            tier2_signatures=tuple(tier2),
            tier3_code=tuple(tier3),
            import_evidence=tuple(import_ev),
            call_evidence=tuple(call_ev),
            inheritance_evidence=tuple(inherit_ev),
            elapsed_seconds=time.perf_counter() - t0,
        )
