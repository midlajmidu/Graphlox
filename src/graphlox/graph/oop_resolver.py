"""Conservative object-oriented dependency resolution for Python CodeGraphs (Phase 2.2).

Strictly opt-in via ``build_code_graph(..., enable_oop_resolution=True)`` so existing
default graph construction and frozen ADCO v1.1 behavior remain unchanged.

Principles:
- Uses only existing AST/symbol/tier metadata and resolved ``INHERITS`` / ``IMPORTS`` scope.
- Never guesses targets by repository-wide method name matching.
- Ambiguous types, multiple-inheritance method conflicts, dynamic assignments, and
  unannotated attributes remain explicitly unresolved.
- Emits only canonical ``RelationshipType.CALLS`` edges (zero schema changes).
- Provides read-only :func:`find_method_overrides` without adding a new relationship type.
"""

from __future__ import annotations

import ast
import textwrap
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    RelationshipType,
    ResolutionStatus,
    Symbol,
    SymbolType,
)

# Resolution result: (target_symbol_ids, provenance, confidence, confidence_level)
OOPCallResolution = tuple[list[str], str, float, ConfidenceLevel]


@dataclass(frozen=True, slots=True)
class MethodOverrideInfo:
    """Read-only conservative record of a subclass method overriding an ancestor method."""

    child_class_id: str
    child_method_id: str
    parent_class_id: str
    parent_method_id: str
    method_name: str
    inheritance_depth: int
    is_dunder: bool


@dataclass(frozen=True, slots=True)
class AttributeTypeBinding:
    """Resolved static type binding for a single class attribute."""

    attribute_name: str
    target_class_id: str | None  # None indicates explicit ambiguity or unresolved type
    ambiguous: bool
    evidence: str


def _unwrap_single_type_expr(node: ast.expr) -> tuple[str | None, bool]:
    """Extract a single non-None class type expression from an AST annotation node.

    Returns ``(type_expr, is_ambiguous)``.
    - ``ClassName`` / ``mod.ClassName`` -> ``("ClassName", False)``
    - ``Optional[T]`` or ``T | None`` -> unwraps ``None`` recursively
    - ``Union[A, B]`` / ``A | B`` (two non-None types) -> ``(None, True)``
    - Generic containers (``list[T]``, ``dict[K, V]``) or unsupported -> ``(None, False)``
    """
    # PEP 563 string forward reference inside annotations: `"WarehouseService"`
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            parsed = ast.parse(node.value, mode="eval")
            return _unwrap_single_type_expr(parsed.body)
        except SyntaxError:
            return None, False

    if isinstance(node, ast.Constant) and node.value is None:
        return None, False

    if isinstance(node, ast.Name):
        if node.id in {"None", "Any", "object", "Self"}:
            return None, False
        return node.id, False

    if isinstance(node, ast.Attribute):
        dotted = _dotted_expr_name(node)
        if dotted is not None:
            return dotted, False
        return None, False

    # PEP 604 union: `T | None` or `A | B`
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        parts = _collect_bitor_union(node)
        return _resolve_union_members(parts)

    if isinstance(node, ast.Subscript):
        base = _dotted_expr_name(node.value)
        if base is None:
            return None, False
        base_short = base.rsplit(".", 1)[-1]
        if base_short == "Optional":
            return _unwrap_single_type_expr(node.slice)
        if base_short == "Annotated":
            if isinstance(node.slice, ast.Tuple) and node.slice.elts:
                return _unwrap_single_type_expr(node.slice.elts[0])
            return None, False
        if base_short == "Union":
            members = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
            return _resolve_union_members(members)
        # Parameterized generic class (e.g., `Repository[User]` -> base class `Repository`)
        if base_short not in {
            "list",
            "dict",
            "set",
            "tuple",
            "frozenset",
            "Callable",
            "Mapping",
            "Sequence",
            "Iterable",
            "Iterator",
            "Collection",
            "ClassVar",
            "Final",
        }:
            return base, False
        if base_short in {"ClassVar", "Final"}:
            return _unwrap_single_type_expr(node.slice)
        return None, False

    return None, False


def _collect_bitor_union(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _collect_bitor_union(node.left) + _collect_bitor_union(node.right)
    return [node]


def _resolve_union_members(members: list[ast.expr]) -> tuple[str | None, bool]:
    non_none: list[str] = []
    for m in members:
        if isinstance(m, ast.Constant) and m.value is None:
            continue
        if isinstance(m, ast.Name) and m.id == "None":
            continue
        expr_str, amb = _unwrap_single_type_expr(m)
        if amb:
            return None, True
        if expr_str is None:
            # Union includes an unresolvable/dynamic branch (e.g. `Foo | Any` or `Foo | dict`)
            return None, True
        if expr_str not in non_none:
            non_none.append(expr_str)
    if len(non_none) == 1:
        return non_none[0], False
    if len(non_none) > 1:
        return None, True
    return None, False


def _dotted_expr_name(node: ast.expr) -> str | None:
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _extract_ctor_type_expr(expr: ast.expr) -> str | None:
    """Return class expression if *expr* is a direct constructor call ``Cls(...)``."""
    if isinstance(expr, ast.Call):
        dotted = _dotted_expr_name(expr.func)
        if dotted is not None and not dotted.startswith(("self.", "cls.")):
            return dotted
    return None


def _parse_class_attr_annotation(signature: str) -> tuple[str | None, bool]:
    """Parse ``attr: TypeExpr [= ...]`` into ``(type_expr, is_ambiguous)``."""
    try:
        mod = ast.parse(signature.strip())
    except SyntaxError:
        return None, False
    if len(mod.body) == 1 and isinstance(mod.body[0], ast.AnnAssign):
        return _unwrap_single_type_expr(mod.body[0].annotation)
    return None, False


def _parse_init_attribute_evidence(
    init_source: str,
) -> dict[str, list[tuple[str | None, bool, str]]]:
    """Conservatively extract ``self.<attr>`` type candidates from ``__init__`` source.

    Returns ``attr_name -> list[(type_expr, is_ambiguous, evidence_kind)]``.
    Only inspects direct body statements of ``__init__`` (never guesses dynamic setattr).
    """
    dedented = textwrap.dedent(init_source)
    try:
        mod = ast.parse(dedented)
    except SyntaxError:
        return {}
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for stmt in mod.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_node = stmt
            break
    if fn_node is None:
        return {}

    # 1. Collect parameter type annotations from __init__ signature
    param_types: dict[str, tuple[str | None, bool]] = {}
    all_args = [
        *fn_node.args.posonlyargs,
        *fn_node.args.args,
        *fn_node.args.kwonlyargs,
    ]
    for arg in all_args:
        if arg.arg in {"self", "cls"}:
            continue
        if arg.annotation is not None:
            param_types[arg.arg] = _unwrap_single_type_expr(arg.annotation)

    # 2. Walk statements inside __init__ (excluding nested defs/classes)
    evidence: dict[str, list[tuple[str | None, bool, str]]] = defaultdict(list)

    def _visit_stmts(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(stmt, ast.AnnAssign):
                if (
                    isinstance(stmt.target, ast.Attribute)
                    and isinstance(stmt.target.value, ast.Name)
                    and stmt.target.value.id == "self"
                ):
                    t_expr, amb = _unwrap_single_type_expr(stmt.annotation)
                    evidence[stmt.target.attr].append((t_expr, amb, "init_ann_assign"))
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        _record_rhs_evidence(target.attr, stmt.value, param_types, evidence)
            elif isinstance(stmt, ast.If):
                _visit_stmts(stmt.body)
                _visit_stmts(stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith, ast.Try)):
                _visit_stmts(stmt.body)
                if isinstance(stmt, ast.Try):
                    for h in stmt.handlers:
                        _visit_stmts(h.body)
                    _visit_stmts(stmt.orelse)
                    _visit_stmts(stmt.finalbody)

    _visit_stmts(fn_node.body)
    return evidence


def _record_rhs_evidence(
    attr_name: str,
    value: ast.expr,
    param_types: Mapping[str, tuple[str | None, bool]],
    evidence: dict[str, list[tuple[str | None, bool, str]]],
) -> None:
    # Case 1: `self._x = param` where param is annotated
    if isinstance(value, ast.Name):
        if value.id in param_types:
            t_expr, amb = param_types[value.id]
            evidence[attr_name].append((t_expr, amb, "init_param_assign"))
        else:
            # Unannotated local/param -> explicitly mark unknown so we don't hide rebinding
            evidence[attr_name].append((None, False, "init_unannotated_assign"))
        return

    # Case 2: `self._x = SomeClass(...)` direct constructor call
    ctor = _extract_ctor_type_expr(value)
    if ctor is not None:
        evidence[attr_name].append((ctor, False, "init_ctor_assign"))
        return

    # Case 3: `self._x = param or DefaultClass(...)`
    if isinstance(value, ast.BoolOp) and isinstance(value.op, ast.Or) and len(value.values) == 2:
        lhs, rhs = value.values
        if isinstance(lhs, ast.Name) and lhs.id in param_types:
            t_lhs, amb_lhs = param_types[lhs.id]
            evidence[attr_name].append((t_lhs, amb_lhs, "init_or_param"))
            ctor_rhs = _extract_ctor_type_expr(rhs)
            if ctor_rhs is not None:
                evidence[attr_name].append((ctor_rhs, False, "init_or_default_ctor"))
            else:
                evidence[attr_name].append((None, True, "init_or_unknown_rhs"))
            return

    # Case 4: `self._x = param if param is not None else DefaultClass(...)`
    if isinstance(value, ast.IfExp):
        branches = (value.body, value.orelse)
        for br in branches:
            if isinstance(br, ast.Name) and br.id in param_types:
                t_b, amb_b = param_types[br.id]
                evidence[attr_name].append((t_b, amb_b, "init_ifexp_param"))
            else:
                ctor_b = _extract_ctor_type_expr(br)
                if ctor_b is not None:
                    evidence[attr_name].append((ctor_b, False, "init_ifexp_ctor"))
                else:
                    evidence[attr_name].append((None, True, "init_ifexp_unknown"))
        return

    # Any other dynamic expression -> untyped / opaque
    evidence[attr_name].append((None, False, "init_dynamic_assign"))


class ConservativeOOPResolver:
    """Deterministic, conservative OOP call & hierarchy resolver over a CodeGraph."""

    def __init__(
        self,
        *,
        graph: CodeGraph,
        class_methods: Mapping[str, Mapping[str, list[str]]],
        file_class_resolver: Callable[[str, str], list[str]],
    ) -> None:
        self._graph = graph
        self._class_methods = class_methods
        self._resolve_class_in_file = file_class_resolver
        # class_id -> direct resolved parent class IDs (deterministic sorted order)
        self._direct_parents: dict[str, tuple[str, ...]] = {}
        # class_id -> set of all resolved ancestor class IDs (including self)
        self._ancestors_cache: dict[str, frozenset[str]] = {}
        # class_id -> attr_name -> AttributeTypeBinding
        self._attr_bindings: dict[str, dict[str, AttributeTypeBinding]] = {}

        self._build_inheritance_index()
        self._build_attribute_type_index()

    def _build_inheritance_index(self) -> None:
        for sym in self._graph.symbols():
            if sym.symbol_type != SymbolType.CLASS:
                continue
            parents: list[str] = []
            for rel in self._graph.outgoing_relationships(sym.symbol_id, RelationshipType.INHERITS):
                if (
                    rel.resolution_status == ResolutionStatus.RESOLVED
                    and rel.target_symbol_id != sym.symbol_id
                ):
                    tgt = self._graph.get_symbol(rel.target_symbol_id)
                    if tgt is not None and tgt.symbol_type == SymbolType.CLASS:
                        if tgt.symbol_id not in parents:
                            parents.append(tgt.symbol_id)
            self._direct_parents[sym.symbol_id] = tuple(sorted(parents))

    def _ancestors_of(self, class_id: str) -> frozenset[str]:
        cached = self._ancestors_cache.get(class_id)
        if cached is not None:
            return cached
        visited: set[str] = {class_id}
        q: deque[str] = deque([class_id])
        while q:
            cur = q.popleft()
            for p in self._direct_parents.get(cur, ()):
                if p not in visited:
                    visited.add(p)
                    q.append(p)
        res = frozenset(visited)
        self._ancestors_cache[class_id] = res
        return res

    def _is_subclass(self, sub_id: str, base_id: str) -> bool:
        return base_id in self._ancestors_of(sub_id)

    def _resolve_consistent_class_set(self, class_ids: list[str]) -> str | None:
        """Return a single unambiguous static type from *class_ids*, or ``None`` if ambiguous.

        Conservative subtyping rule:
        - If all candidates resolve to the same class -> return that class.
        - If one candidate is a common superclass of all others (e.g., ``policy: DiscountPolicy``
          with default ``PercentageDiscount(...)`` where ``PercentageDiscount`` inherits from
          ``DiscountPolicy``) -> return the declared superclass contract ``DiscountPolicy``.
        - Otherwise (unrelated classes, e.g., ``ClassA`` and ``ClassB``) -> ambiguous (``None``).
        """
        unique = list(dict.fromkeys(class_ids))
        if not unique:
            return None
        if len(unique) == 1:
            return unique[0]
        # Check if there is a unique common superclass among the candidates
        super_cands = [
            cand for cand in unique if all(self._is_subclass(other, cand) for other in unique)
        ]
        if len(super_cands) == 1:
            return super_cands[0]
        return None

    def _build_attribute_type_index(self) -> None:
        # Index class-level SymbolType.ATTRIBUTE children per class
        class_attrs: dict[str, list[Symbol]] = defaultdict(list)
        for sym in self._graph.symbols():
            if sym.symbol_type == SymbolType.ATTRIBUTE and sym.parent_scope_id is not None:
                class_attrs[sym.parent_scope_id].append(sym)

        for cls_sym in sorted(
            (s for s in self._graph.symbols() if s.symbol_type == SymbolType.CLASS),
            key=lambda s: s.symbol_id,
        ):
            raw_evidence: dict[str, list[tuple[str | None, bool, str]]] = defaultdict(list)

            # Source 1: Class-level annotated attributes (`attr: ServiceType`)
            for attr_sym in sorted(
                class_attrs.get(cls_sym.symbol_id, ()), key=lambda s: s.symbol_id
            ):
                if attr_sym.signature:
                    t_expr, amb = _parse_class_attr_annotation(attr_sym.signature)
                    if t_expr is not None or amb:
                        raw_evidence[attr_sym.name].append((t_expr, amb, "class_attribute"))

            # Source 2: `__init__` parameter annotations & `self.<attr>` assignments
            init_ids = self._class_methods.get(cls_sym.symbol_id, {}).get("__init__", ())
            if len(init_ids) == 1:
                t3 = self._graph.get_tier3(init_ids[0])
                if t3 is not None and t3.content:
                    init_ev = _parse_init_attribute_evidence(t3.content)
                    for aname, entries in init_ev.items():
                        raw_evidence[aname].extend(entries)

            bindings: dict[str, AttributeTypeBinding] = {}
            for aname, entries in sorted(raw_evidence.items()):
                if any(amb for _, amb, _ in entries):
                    bindings[aname] = AttributeTypeBinding(aname, None, True, "ambiguous_type_expr")
                    continue

                # If class-level or init annotated assignment exists alongside unannotated local,
                # annotated type is authoritative unless a conflicting concrete class is assigned.
                resolved_classes: list[str] = []
                had_unresolved_type = False
                ev_tags: list[str] = []
                for t_expr, _, tag in entries:
                    ev_tags.append(tag)
                    if t_expr is None:
                        continue
                    matches = self._resolve_class_in_file(cls_sym.file_id, t_expr)
                    if len(matches) == 1:
                        resolved_classes.append(matches[0])
                    elif len(matches) > 1:
                        had_unresolved_type = True
                    else:
                        # External/unresolvable class type (e.g., stdlib or missing import)
                        had_unresolved_type = True

                if had_unresolved_type:
                    bindings[aname] = AttributeTypeBinding(
                        aname, None, True, "unresolved_or_ambiguous_class"
                    )
                    continue

                if not resolved_classes:
                    continue

                # If dynamic/unannotated assignment occurred WITHOUT an explicit annotation,
                # refuse to guess the attribute type!
                has_explicit_ann = any(
                    tag in {"class_attribute", "init_ann_assign", "init_param_assign"}
                    for tag in ev_tags
                )
                has_opaque_assign = any(
                    tag in {"init_unannotated_assign", "init_dynamic_assign"} for tag in ev_tags
                )
                if has_opaque_assign and not has_explicit_ann:
                    bindings[aname] = AttributeTypeBinding(aname, None, True, "dynamic_rebind")
                    continue

                chosen = self._resolve_consistent_class_set(resolved_classes)
                if chosen is not None:
                    bindings[aname] = AttributeTypeBinding(
                        aname, chosen, False, "+".join(dict.fromkeys(ev_tags))
                    )
                else:
                    bindings[aname] = AttributeTypeBinding(aname, None, True, "conflicting_types")

            self._attr_bindings[cls_sym.symbol_id] = bindings

    def _lookup_method_on_class(
        self,
        class_id: str,
        method_name: str,
        *,
        include_self: bool,
    ) -> tuple[list[str], int]:
        """Conservatively locate *method_name* on *class_id* or nearest unambiguous ancestor.

        Returns ``(unique_method_ids, depth)``.
        - ``depth == 0`` means direct definition on *class_id*.
        - If multiple distinct methods exist at the nearest defining depth (multiple-inheritance
          ambiguity), returns ``([], depth)`` so the call remains unresolved.
        """
        if include_self:
            direct = list(dict.fromkeys(self._class_methods.get(class_id, {}).get(method_name, ())))
            if len(direct) == 1:
                return direct, 0
            if len(direct) > 1:
                return [], 0

        visited: set[str] = {class_id}
        frontier: list[str] = list(self._direct_parents.get(class_id, ()))
        depth = 1
        while frontier:
            found_at_depth: list[str] = []
            next_frontier: list[str] = []
            for anc_id in frontier:
                if anc_id in visited:
                    continue
                visited.add(anc_id)
                methods = self._class_methods.get(anc_id, {}).get(method_name, ())
                for mid in methods:
                    if mid not in found_at_depth:
                        found_at_depth.append(mid)
                if not methods:
                    for p in self._direct_parents.get(anc_id, ()):
                        if p not in visited and p not in next_frontier:
                            next_frontier.append(p)
            if found_at_depth:
                return (found_at_depth, depth) if len(found_at_depth) == 1 else ([], depth)
            frontier = sorted(next_frontier)
            depth += 1
        return [], -1

    def _lookup_attribute_type(self, class_id: str, attr_name: str) -> AttributeTypeBinding | None:
        """Look up static attribute type on *class_id* or nearest unambiguous ancestor."""
        direct = self._attr_bindings.get(class_id, {}).get(attr_name)
        if direct is not None:
            return direct

        visited: set[str] = {class_id}
        frontier: list[str] = list(self._direct_parents.get(class_id, ()))
        while frontier:
            found: list[AttributeTypeBinding] = []
            next_frontier: list[str] = []
            for anc_id in frontier:
                if anc_id in visited:
                    continue
                visited.add(anc_id)
                b = self._attr_bindings.get(anc_id, {}).get(attr_name)
                if b is not None:
                    found.append(b)
                else:
                    for p in self._direct_parents.get(anc_id, ()):
                        if p not in visited and p not in next_frontier:
                            next_frontier.append(p)
            if found:
                if any(b.ambiguous or b.target_class_id is None for b in found):
                    return AttributeTypeBinding(attr_name, None, True, "inherited_ambiguous")
                cls_ids = [b.target_class_id for b in found if b.target_class_id is not None]
                chosen = self._resolve_consistent_class_set(cls_ids)
                if chosen is not None:
                    return AttributeTypeBinding(attr_name, chosen, False, "inherited_attr_binding")
                return AttributeTypeBinding(attr_name, None, True, "inherited_conflict")
            frontier = sorted(next_frontier)
        return None

    @staticmethod
    def _is_classmethod_receiver(caller: Symbol) -> bool:
        sig = caller.signature or ""
        if "@classmethod" in sig:
            return True
        # Check first formal parameter name == `cls`
        paren = sig.find("(")
        if paren != -1:
            inside = sig[paren + 1 :]
            first = inside.split(",", 1)[0].split(")", 1)[0].split(":", 1)[0].strip()
            return first == "cls"
        return False

    def resolve_oop_call(self, expr: str, caller: Symbol | None) -> OOPCallResolution | None:
        """Attempt conservative OOP call resolution; return ``None`` if not an OOP pattern."""
        cleaned = expr.strip()
        if not cleaned:
            return None

        enclosing_cls: Symbol | None = None
        if caller is not None and caller.parent_scope_id is not None:
            parent = self._graph.get_symbol(caller.parent_scope_id)
            if parent is not None and parent.symbol_type == SymbolType.CLASS:
                enclosing_cls = parent

        # 1. `super().method`
        if cleaned.startswith("super().") and cleaned.count(".") == 1:
            if enclosing_cls is None:
                return ([], "resolver:oop_super_call", 0.95, ConfidenceLevel.INFERRED)
            mname = cleaned.split(".", 1)[1]
            targets, _ = self._lookup_method_on_class(
                enclosing_cls.symbol_id, mname, include_self=False
            )
            return (targets, "resolver:oop_super_call", 0.95, ConfidenceLevel.INFERRED)

        # 2. `self.base_method` (fallback when direct self.method not defined on enclosing class)
        if cleaned.startswith("self.") and cleaned.count(".") == 1:
            if enclosing_cls is None:
                return None
            mname = cleaned.split(".", 1)[1]
            targets, depth = self._lookup_method_on_class(
                enclosing_cls.symbol_id, mname, include_self=False
            )
            if depth >= 1:
                return (targets, "resolver:oop_inherited_call", 0.9, ConfidenceLevel.INFERRED)
            return ([], "resolver:oop_inherited_call", 0.9, ConfidenceLevel.INFERRED)

        # 3. `self.<attr>.<method>` (collaborator attribute call)
        if cleaned.startswith("self.") and cleaned.count(".") == 2:
            if enclosing_cls is None:
                return ([], "resolver:oop_collaborator_call", 0.85, ConfidenceLevel.INFERRED)
            _, attr_name, mname = cleaned.split(".", 2)
            binding = self._lookup_attribute_type(enclosing_cls.symbol_id, attr_name)
            if binding is None or binding.ambiguous or binding.target_class_id is None:
                return ([], "resolver:oop_collaborator_call", 0.85, ConfidenceLevel.INFERRED)
            targets, _ = self._lookup_method_on_class(
                binding.target_class_id, mname, include_self=True
            )
            return (targets, "resolver:oop_collaborator_call", 0.85, ConfidenceLevel.INFERRED)

        # 4. `cls.<method>` (classmethod receiver call)
        if cleaned.startswith("cls.") and cleaned.count(".") == 1:
            if enclosing_cls is None or caller is None or not self._is_classmethod_receiver(caller):
                return ([], "resolver:oop_cls_call", 0.95, ConfidenceLevel.INFERRED)
            mname = cleaned.split(".", 1)[1]
            targets, _ = self._lookup_method_on_class(
                enclosing_cls.symbol_id, mname, include_self=True
            )
            return (targets, "resolver:oop_cls_call", 0.95, ConfidenceLevel.INFERRED)

        # 5. `ClassName.method` or `mod.ClassName.method`
        if caller is not None and "." in cleaned and not cleaned.startswith(("self.", "cls.")):
            parts = cleaned.rsplit(".", 1)
            cls_expr, mname = parts[0], parts[1]
            if cls_expr and mname.isidentifier():
                cls_matches = self._resolve_class_in_file(caller.file_id, cls_expr)
                if len(cls_matches) == 1:
                    targets, _ = self._lookup_method_on_class(
                        cls_matches[0], mname, include_self=True
                    )
                    return (targets, "resolver:oop_class_call", 0.95, ConfidenceLevel.INFERRED)

        return None


def find_method_overrides(graph: CodeGraph) -> tuple[MethodOverrideInfo, ...]:
    """Conservatively identify subclass methods overriding unambiguous ancestor methods.

    Read-only query over existing ``CONTAINS`` + ``INHERITS`` edges; adds zero new graph
    edges and preserves the canonical five ``RelationshipType`` values.
    """
    class_methods: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    direct_parents: dict[str, tuple[str, ...]] = {}

    for sym in graph.symbols():
        if sym.symbol_type == SymbolType.CLASS:
            parents: list[str] = []
            for rel in graph.outgoing_relationships(sym.symbol_id, RelationshipType.INHERITS):
                if (
                    rel.resolution_status == ResolutionStatus.RESOLVED
                    and rel.target_symbol_id != sym.symbol_id
                ):
                    tgt = graph.get_symbol(rel.target_symbol_id)
                    if tgt is not None and tgt.symbol_type == SymbolType.CLASS:
                        if tgt.symbol_id not in parents:
                            parents.append(tgt.symbol_id)
            direct_parents[sym.symbol_id] = tuple(sorted(parents))
        elif sym.symbol_type == SymbolType.METHOD and sym.parent_scope_id is not None:
            parent = graph.get_symbol(sym.parent_scope_id)
            if parent is not None and parent.symbol_type == SymbolType.CLASS:
                class_methods[parent.symbol_id][sym.name].append(sym.symbol_id)

    overrides: list[MethodOverrideInfo] = []
    for cls_id in sorted(direct_parents):
        for mname, mids in sorted(class_methods.get(cls_id, {}).items()):
            if len(mids) != 1:
                continue  # Skip overloaded/duplicate method definitions conservatively
            child_mid = mids[0]
            # BFS ancestors to find nearest unambiguous overridden method
            visited: set[str] = {cls_id}
            frontier = list(direct_parents.get(cls_id, ()))
            depth = 1
            while frontier:
                matches: list[tuple[str, str]] = []
                next_frontier: list[str] = []
                for anc_id in frontier:
                    if anc_id in visited:
                        continue
                    visited.add(anc_id)
                    anc_mids = class_methods.get(anc_id, {}).get(mname, ())
                    if len(anc_mids) == 1:
                        matches.append((anc_id, anc_mids[0]))
                    elif not anc_mids:
                        for p in direct_parents.get(anc_id, ()):
                            if p not in visited and p not in next_frontier:
                                next_frontier.append(p)
                if matches:
                    if len(matches) == 1:
                        parent_cid, parent_mid = matches[0]
                        overrides.append(
                            MethodOverrideInfo(
                                child_class_id=cls_id,
                                child_method_id=child_mid,
                                parent_class_id=parent_cid,
                                parent_method_id=parent_mid,
                                method_name=mname,
                                inheritance_depth=depth,
                                is_dunder=mname.startswith("__") and mname.endswith("__"),
                            )
                        )
                    break
                frontier = sorted(next_frontier)
                depth += 1

    overrides.sort(
        key=lambda o: (o.child_class_id, o.method_name, o.parent_class_id, o.child_method_id)
    )
    return tuple(overrides)
