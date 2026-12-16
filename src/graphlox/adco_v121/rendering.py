"""Non-mutating compact class Tier-2 rendering and isolated token accounting for ADCO v1.2.1.

Implements Spec 28:
- §14: Pure deterministic ``render_compact_class_tier2(graph, class_symbol_id)`` without
  mutating stored ``Tier2Signature`` or ``CodeGraph`` objects.
- §14.1 (5): Isolated tokenizer cache keys ``(profile, content_hash, symbol_id, tier)``.
- §21.2: Exact Zone-2 block + separator + supersession cost ``c_block^z2(v, ell | z_v)``.
- §23: Deduplicated canonical edge lines ``(source_id, relation_type, target_id)``.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Mapping

from graphlox.interfaces import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextTier,
    Relationship,
    RelationshipType,
    ResolutionStatus,
    SymbolType,
)
from graphlox.optimization.tokenizer import (
    BLOCK_SEPARATOR,
    render_edge_line,
    render_symbol_block,
)

PROFILE_V1_2_COMPACT = "v1_2_compact"
PROFILE_V1_1_FULL = "v1_1_full"
_MAX_ENUM_OR_CONST_MEMBERS = 12
_MAX_DOCSTRING_CHARS = 200
_MAX_SIMPLE_ASSIGN_CHARS = 80
_MAX_INLINE_ABSTRACT_METHODS = 5


def _is_abstractmethod_decorator(dec: ast.expr) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id == "abstractmethod"
    if isinstance(target, ast.Attribute):
        return target.attr == "abstractmethod"
    return False


def _is_simple_literal_expr(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        return isinstance(node.operand, ast.Constant)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_simple_literal_expr(el) for el in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            (k is None or _is_simple_literal_expr(k)) and _is_simple_literal_expr(v)
            for k, v in zip(node.keys, node.values, strict=True)
        )
    if isinstance(node, ast.Call):
        # Support Enum auto() or simple enum constructor calls like Color("red")
        return all(_is_simple_literal_expr(a) for a in node.args) and all(
            _is_simple_literal_expr(kw.value) for kw in node.keywords
        )
    return False


def _format_first_paragraph_docstring(doc: str) -> str:
    first_para = doc.strip().split("\n\n", 1)[0].strip()
    compact = " ".join(line.strip() for line in first_para.splitlines() if line.strip())
    if len(compact) > _MAX_DOCSTRING_CHARS:
        compact = compact[: _MAX_DOCSTRING_CHARS - 3].rstrip() + "..."
    escaped = compact.replace('"""', r"\"\"\"")
    return f'    """{escaped}"""'


def render_compact_class_tier2(graph: CodeGraph, class_symbol_id: str) -> str:
    """Pure, deterministic, non-mutating compact class Tier-2 contract (Spec 28 §14).

    Handles ordinary classes, dataclasses, enums (capped at 12 members), ABCs
    (inline ``@abstractmethod`` signatures only when no ``__init__`` and ``<= 5``),
    and nested classes (1-line header only). Never mutates stored ``Tier2Signature``.
    """
    sym = graph.get_symbol(class_symbol_id)
    if sym is None:
        return ""
    if sym.symbol_type != SymbolType.CLASS:
        t2 = graph.get_tier2(class_symbol_id)
        return t2.signature_text if t2 is not None else (sym.signature or sym.name)

    t2 = graph.get_tier2(class_symbol_id)
    t3 = graph.get_tier3(class_symbol_id)

    # 1. Header & decorators & base classes
    if t2 is not None and t2.class_header:
        header_text = t2.class_header.strip()
    elif sym.signature:
        header_text = sym.signature.strip()
    else:
        header_text = f"class {sym.name}:"

    # Parse Tier-3 class AST if available (non-mutating, read-only)
    cls_node: ast.ClassDef | None = None
    if t3 is not None and t3.content:
        from graphlox.adco_v121.intelligence import _parse_dedented_snippet

        parsed = _parse_dedented_snippet(t3.content)
        if parsed is not None:
            for item in parsed.body:
                if isinstance(item, ast.ClassDef):
                    cls_node = item
                    break

    body_lines: list[str] = []

    # 2. First paragraph of class docstring (<= 200 chars)
    if cls_node is not None:
        doc = ast.get_docstring(cls_node)
        if doc:
            body_lines.append(_format_first_paragraph_docstring(doc))

    # Collect direct graph children via CONTAINS
    direct_children = []
    for rel in graph.outgoing_relationships(class_symbol_id):
        if (
            rel.relation_type == RelationshipType.CONTAINS
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.target_symbol_id != class_symbol_id
        ):
            child = graph.get_symbol(rel.target_symbol_id)
            if child is not None:
                direct_children.append(child)

    def _child_sort_key(child_sym_id: str) -> tuple[int, str]:
        sp = graph.get_span(child_sym_id)
        if sp is not None:
            return (sp.start_line, child_sym_id)
        return (0, child_sym_id)

    # 3a. Direct type-annotated class attributes (SymbolType.ATTRIBUTE)
    seen_attr_names: set[str] = set()
    attr_children = sorted(
        (c for c in direct_children if c.symbol_type == SymbolType.ATTRIBUTE),
        key=lambda c: _child_sort_key(c.symbol_id),
    )
    for attr in attr_children:
        sig = (attr.signature or attr.name).strip()
        if sig:
            body_lines.append(f"    {sig}")
            seen_attr_names.add(attr.name)

    # 3b. Unannotated simple class constants / Enum members (capped at 12)
    if cls_node is not None:
        simple_assigns: list[str] = []
        for stmt in cls_node.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
            ):
                var_name = stmt.targets[0].id
                if var_name in seen_attr_names:
                    continue
                if _is_simple_literal_expr(stmt.value):
                    rendered_assign = f"{var_name} = {ast.unparse(stmt.value)}"
                    if len(rendered_assign) <= _MAX_SIMPLE_ASSIGN_CHARS:
                        simple_assigns.append(rendered_assign)
            elif (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id not in seen_attr_names
            ):
                # Include annotated fields even if parser omitted an ATTRIBUTE node.
                ann_str = ast.unparse(stmt.annotation)
                if stmt.value is not None and _is_simple_literal_expr(stmt.value):
                    rendered_ann = f"{stmt.target.id}: {ann_str} = {ast.unparse(stmt.value)}"
                else:
                    rendered_ann = f"{stmt.target.id}: {ann_str}"
                if len(rendered_ann) <= _MAX_SIMPLE_ASSIGN_CHARS + 40:
                    body_lines.append(f"    {rendered_ann}")
                    seen_attr_names.add(stmt.target.id)

        if simple_assigns:
            for line in simple_assigns[:_MAX_ENUM_OR_CONST_MEMBERS]:
                body_lines.append(f"    {line}")
            remaining = len(simple_assigns) - _MAX_ENUM_OR_CONST_MEMBERS
            if remaining > 0:
                body_lines.append(f"    # ... (+{remaining} more)")

    # 3c. Nested classes: 1-line header only (never nested class bodies)
    nested_classes = sorted(
        (c for c in direct_children if c.symbol_type == SymbolType.CLASS),
        key=lambda c: _child_sort_key(c.symbol_id),
    )
    for ncls in nested_classes:
        body_lines.append(f"    class {ncls.name}: ...")

    # 3d. Direct __init__ method signature (header + parameter annotations + ..., no body)
    init_children = sorted(
        (c for c in direct_children if c.symbol_type == SymbolType.METHOD and c.name == "__init__"),
        key=lambda c: _child_sort_key(c.symbol_id),
    )
    has_init = bool(init_children)
    if init_children:
        init_sym = init_children[0]
        init_t2 = graph.get_tier2(init_sym.symbol_id)
        init_sig = (
            init_t2.signature_text.strip()
            if init_t2 is not None and init_t2.signature_text
            else (init_sym.signature or "def __init__(self): ...").strip()
        )
        for line in init_sig.splitlines():
            body_lines.append(f"    {line}")

    # 3e. ABC @abstractmethod rule (Spec 28 §14.1 (4)):
    # Include @abstractmethod signatures ONLY if class defines no __init__ and has <= 5
    # @abstractmethod declarations; otherwise emit concise summary comment.
    if cls_node is not None and not has_init:
        abstract_nodes: list[ast.FunctionDef | ast.AsyncFunctionDef] = [
            stmt
            for stmt in cls_node.body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(_is_abstractmethod_decorator(d) for d in stmt.decorator_list)
        ]
        if abstract_nodes:
            if len(abstract_nodes) <= _MAX_INLINE_ABSTRACT_METHODS:
                for fn in abstract_nodes:
                    prefix = "async def" if isinstance(fn, ast.AsyncFunctionDef) else "def"
                    args_str = ast.unparse(fn.args)
                    ret_str = f" -> {ast.unparse(fn.returns)}" if fn.returns is not None else ""
                    body_lines.append("    @abstractmethod")
                    body_lines.append(f"    {prefix} {fn.name}({args_str}){ret_str}: ...")
            else:
                names_csv = ", ".join(fn.name for fn in abstract_nodes)
                body_lines.append(f"    # abstract methods: {names_csv}")

    if not body_lines:
        body_lines.append("    ...")

    return header_text + "\n" + "\n".join(body_lines)


def render_symbol_block_v121(
    graph: CodeGraph,
    symbol_id: str,
    tier: ContextTier,
    *,
    use_compact_class_tier2: bool = True,
) -> str:
    """Render a canonical newline-isolated block for ``(symbol_id, tier)`` under ADCO v1.2.1."""
    if tier == ContextTier.EXCLUDED:
        return ""
    sym = graph.get_symbol(symbol_id)
    if sym is None:
        return ""

    if (
        tier == ContextTier.TIER_2_SIGNATURE
        and sym.symbol_type == SymbolType.CLASS
        and use_compact_class_tier2
    ):
        sf = graph.get_source_file(sym.file_id)
        rel_path = sf.relative_path if sf is not None else sym.file_id
        compact_body = render_compact_class_tier2(graph, symbol_id)
        return f"[T2] {rel_path} | {sym.qualified_name or sym.name}\n{compact_body}"

    return render_symbol_block(graph, symbol_id, tier)


def render_supersession_prefix(
    prev_block_id: str,
    prev_tier: ContextTier,
    new_tier: ContextTier,
) -> str:
    """Exact UDD-1.7-A supersession prefix line (Spec 28 §21.2)."""
    return f"[SUPERSEDES: {prev_block_id} (tier {int(prev_tier)} -> tier {int(new_tier)})]\n"


def canonical_dedup_edge_key(rel: Relationship) -> tuple[str, str, str]:
    """Deduplicated canonical edge triple ``(source_id, relation_type, target_id)`` (§23)."""
    return (rel.source_symbol_id, rel.relation_type.value, rel.target_symbol_id)


def deduplicated_induced_edges(
    graph: CodeGraph,
    active_state: Mapping[str, ContextTier],
) -> list[tuple[tuple[str, str, str], str]]:
    """Return sorted deduplicated ``((src, rel_type, tgt), edge_line)`` over *active_state*."""
    selected = {sid for sid, t in active_state.items() if t > ContextTier.EXCLUDED}
    if len(selected) < 2:
        return []
    by_triple: dict[tuple[str, str, str], list[Relationship]] = {}
    for sid in sorted(selected):
        for rel in graph.outgoing_relationships(sid):
            if (
                rel.resolution_status != ResolutionStatus.UNRESOLVED
                and rel.target_symbol_id in selected
            ):
                triple = canonical_dedup_edge_key(rel)
                by_triple.setdefault(triple, []).append(rel)

    out: list[tuple[tuple[str, str, str], str]] = []
    for triple in sorted(by_triple):
        # Deterministic representative: sort by rendered line.
        lines = sorted({render_edge_line(r) for r in by_triple[triple]})
        out.append((triple, lines[0]))
    return out


def deduplicated_edges_for_universe(
    graph: CodeGraph,
    universe_ids: set[str],
) -> list[tuple[tuple[str, str, str], str]]:
    """Return all deduplicated canonical edges induced by *universe_ids* (``E~_C``, §23)."""
    state = {sid: ContextTier.TIER_1_SUMMARY for sid in universe_ids}
    return deduplicated_induced_edges(graph, state)


class ADCOv121BlockTokenizer:
    """Profile-isolated memoized block & edge tokenizer for ADCO v1.2.1 (Spec 28 §14.1, §21.2).

    Cache keys explicitly include the rendering profile tag
    ``(profile, content_hash, symbol_id, tier)`` so v1.2.1 compact class renderings can
    NEVER collide with frozen ADCO v1.1 token counts.
    """

    def __init__(
        self,
        tokenizer: TokenizerInterface,
        *,
        use_compact_class_tier2: bool = True,
    ) -> None:
        self._tokenizer = tokenizer
        self._use_compact = use_compact_class_tier2
        self._profile = PROFILE_V1_2_COMPACT if use_compact_class_tier2 else PROFILE_V1_1_FULL
        self._block_cache: dict[tuple[str, str, str, ContextTier], int] = {}
        self._raw_block_cache: dict[tuple[str, str, str, ContextTier], int] = {}
        self._edge_cache: dict[str, int] = {}
        self._hits = 0
        self._misses = 0
        self._sep_tokens = self._tokenizer.count_tokens(BLOCK_SEPARATOR)

    @property
    def tokenizer(self) -> TokenizerInterface:
        return self._tokenizer

    @property
    def profile(self) -> str:
        return self._profile

    @property
    def sep_tokens(self) -> int:
        return self._sep_tokens

    @property
    def cache_hits(self) -> int:
        return self._hits

    @property
    def cache_misses(self) -> int:
        return self._misses

    def render_block(self, graph: CodeGraph, symbol_id: str, tier: ContextTier) -> str:
        return render_symbol_block_v121(
            graph,
            symbol_id,
            tier,
            use_compact_class_tier2=self._use_compact,
        )

    def raw_block_tokens(self, graph: CodeGraph, symbol_id: str, tier: ContextTier) -> int:
        """Exact token count of rendered block text without separator."""
        if tier == ContextTier.EXCLUDED:
            return 0
        block = self.render_block(graph, symbol_id, tier)
        if not block:
            return 0
        chash = hashlib.sha256(block.encode("utf-8")).hexdigest()
        key = (self._profile, chash, symbol_id, tier)
        cached = self._raw_block_cache.get(key)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1
        toks = self._tokenizer.count_tokens(block)
        self._raw_block_cache[key] = toks
        return toks

    def block_tokens_with_sep(self, graph: CodeGraph, symbol_id: str, tier: ContextTier) -> int:
        """Memoized token count for ``(symbol_id, tier)`` including ``\\n---\\n`` separator."""
        if tier == ContextTier.EXCLUDED:
            return 0
        block = self.render_block(graph, symbol_id, tier)
        if not block:
            return 0
        chash = hashlib.sha256(block.encode("utf-8")).hexdigest()
        key = (self._profile, chash, symbol_id, tier)
        cached = self._block_cache.get(key)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1
        toks = self._tokenizer.count_tokens(block) + self._sep_tokens
        self._block_cache[key] = toks
        return toks

    def zone2_block_tokens(
        self,
        graph: CodeGraph,
        symbol_id: str,
        tier: ContextTier,
        *,
        zone1_tier: ContextTier = ContextTier.EXCLUDED,
        zone1_block_id: str | None = None,
    ) -> int:
        """Exact ``c_block^z2(v, ell | z_v)`` including separator and supersession line (§21.2)."""
        if tier <= zone1_tier:
            return 0
        base = self.block_tokens_with_sep(graph, symbol_id, tier)
        if zone1_tier > ContextTier.EXCLUDED:
            blk_id = zone1_block_id or f"blk_{symbol_id[:16]}"
            sup_line = render_supersession_prefix(blk_id, zone1_tier, tier)
            return base + self._tokenizer.count_tokens(sup_line)
        return base

    def edge_line_tokens(self, edge_line: str) -> int:
        cached = self._edge_cache.get(edge_line)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1
        toks = self._tokenizer.count_tokens(edge_line + "\n")
        self._edge_cache[edge_line] = toks
        return toks

    def induced_edge_tokens_for_state(
        self,
        graph: CodeGraph,
        active_state: Mapping[str, ContextTier],
    ) -> int:
        """Exact additive token cost of deduplicated induced edges over *active_state*."""
        edges = deduplicated_induced_edges(graph, active_state)
        return sum(self.edge_line_tokens(line) for _, line in edges)

    def state_zone2_additive_tokens(
        self,
        graph: CodeGraph,
        active_state: Mapping[str, ContextTier],
        *,
        zone1_tiers: Mapping[str, ContextTier] | None = None,
        zone1_block_ids: Mapping[str, str] | None = None,
        include_edges: bool = True,
    ) -> int:
        """Exact additive Zone-2 + deduplicated combined-edge cost matching MILP Constraint 6."""
        z_map = zone1_tiers or {}
        z_ids = zone1_block_ids or {}
        total = 0
        for sid, tier in active_state.items():
            z_t = z_map.get(sid, ContextTier.EXCLUDED)
            if tier > z_t:
                total += self.zone2_block_tokens(
                    graph,
                    sid,
                    tier,
                    zone1_tier=z_t,
                    zone1_block_id=z_ids.get(sid),
                )
        if include_edges:
            total += self.induced_edge_tokens_for_state(graph, active_state)
        return total

    def incremental_bundle_cost(
        self,
        graph: CodeGraph,
        current_state: Mapping[str, ContextTier],
        bundle: Mapping[str, ContextTier],
        *,
        zone1_tiers: Mapping[str, ContextTier] | None = None,
        zone1_block_ids: Mapping[str, str] | None = None,
        include_edges: bool = True,
    ) -> int:
        """Exact incremental additive cost ``Delta c_mode(B | S)`` matching MILP Constraint 6."""
        z_map = zone1_tiers or {}
        z_ids = zone1_block_ids or {}
        delta = 0
        newly_active: set[str] = set()
        already_active = {sid for sid, t in current_state.items() if t > ContextTier.EXCLUDED}

        for sid, new_tier in bundle.items():
            old_tier = current_state.get(sid, ContextTier.EXCLUDED)
            if new_tier <= old_tier:
                continue
            z_t = z_map.get(sid, ContextTier.EXCLUDED)
            old_z2_cost = (
                self.zone2_block_tokens(
                    graph, sid, old_tier, zone1_tier=z_t, zone1_block_id=z_ids.get(sid)
                )
                if old_tier > z_t
                else 0
            )
            new_z2_cost = (
                self.zone2_block_tokens(
                    graph, sid, new_tier, zone1_tier=z_t, zone1_block_id=z_ids.get(sid)
                )
                if new_tier > z_t
                else 0
            )
            delta += new_z2_cost - old_z2_cost
            if old_tier == ContextTier.EXCLUDED:
                newly_active.add(sid)

        if include_edges and newly_active:
            combined = already_active | newly_active
            triples_to_rels: dict[tuple[str, str, str], list[Relationship]] = {}
            for sid in newly_active:
                for rel in (
                    *graph.outgoing_relationships(sid),
                    *graph.incoming_relationships(sid),
                ):
                    if rel.resolution_status == ResolutionStatus.UNRESOLVED:
                        continue
                    u = rel.source_symbol_id
                    w = rel.target_symbol_id
                    if u in combined and w in combined and (u in newly_active or w in newly_active):
                        triple = canonical_dedup_edge_key(rel)
                        triples_to_rels.setdefault(triple, []).append(rel)
            for triple in sorted(triples_to_rels):
                lines = sorted({render_edge_line(r) for r in triples_to_rels[triple]})
                delta += self.edge_line_tokens(lines[0])

        return delta

    def count_rendered(self, rendered_text: str) -> int:
        return self._tokenizer.count_rendered_context(rendered_text)
