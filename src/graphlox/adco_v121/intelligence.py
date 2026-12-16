"""ADCO v1.2.1 candidate intelligence, symbol partition, stub detection, PPR, and M_1_2 closure.

Implements Spec 28:
- §5: Exhaustive disjoint 9-type SymbolType partition.
- §6: Tier eligibility L_1_2(v) (including dynamic Tier-3 drop when Tier3FullCode.content is None).
- §7: Deterministic 3-state AST stub classification
      (CONFIRMED_STUB / CONFIRMED_CONCRETE / INDETERMINATE).
- §9: Refined UDD-2 deterministic requirement extraction (Tier A explicit user constraints,
      Tier B UNMATCHED_LOCAL_MENTION out-of-band vs UNRESOLVED_QUALIFIED_MENTION advisory,
      Tier C high-IDF keywords).
- §11: Role-aware container-damped fixed-seed symmetric PPR (gamma_mod=0.15, gamma_cls=0.35).
- §13.1: Contract-scoped 1-hop mandatory dependency closure M_1_2(v) = M_collab(v) U M_encl(v).
- §17.1: Closed candidate universe C_ext shared identically by strict greedy and MILP.
"""

from __future__ import annotations

import ast
import hashlib
import math
import re
import textwrap
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from graphlox.adco_v121.models import ADCOv121Config, StubStatus, SymbolRole
from graphlox.intelligence.candidates import CandidateFeatureRecord, CandidateIntelligenceResult
from graphlox.intelligence.expansion import (
    TaskKind,
    edge_weight_for_task,
    expand_dependencies,
)
from graphlox.intelligence.lexical import LexicalScoreBreakdown, score_lexical_relevance
from graphlox.intelligence.requirements import (
    _BACKTICK_RE,
    _CAMEL_OR_SNAKE_RE,
    _FILE_PATH_RE,
    _STACK_FRAME_RE,
    _STOPWORDS,
    _WORD_RE,
    RequirementKind,
    RequirementSet,
    RequirementUnit,
    _symbol_match_score,
)
from graphlox.models import (
    Candidate,
    CodeGraph,
    ContextTier,
    RelationshipType,
    ResolutionStatus,
    SelectionStatus,
    SymbolType,
)

_PROSE_LOCAL_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_PASCAL_OR_QUALIFIED_RE = re.compile(
    r"(?:^[A-Z][A-Za-z0-9_]*$)|(?:^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$)"
)


def classify_symbol_role(symbol_type: SymbolType) -> SymbolRole:
    """Map every canonical :class:`SymbolType` into its unique disjoint role (Spec 28 §5)."""
    mapping: dict[SymbolType, SymbolRole] = {
        SymbolType.FUNCTION: SymbolRole.CALLABLE,
        SymbolType.METHOD: SymbolRole.CALLABLE,
        SymbolType.TEST: SymbolRole.TEST,
        SymbolType.CLASS: SymbolRole.TYPE,
        SymbolType.MODULE: SymbolRole.MODULE,
        SymbolType.IMPORT: SymbolRole.IMPORT,
        SymbolType.VARIABLE: SymbolRole.VARIABLE,
        SymbolType.ATTRIBUTE: SymbolRole.ATTRIBUTE,
        SymbolType.UNKNOWN: SymbolRole.UNKNOWN,
    }
    return mapping[symbol_type]


def _decorator_matches(dec: ast.expr, names: frozenset[str]) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id in names
    if isinstance(target, ast.Attribute):
        return target.attr in names
    return False


def _is_trivial_stub_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    if (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is Ellipsis
    ):
        return True
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc
        if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
            return True
        if isinstance(exc, ast.Call):
            fn = exc.func
            if isinstance(fn, ast.Name) and fn.id == "NotImplementedError":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "NotImplementedError":
                return True
    return False


def _parse_dedented_snippet(src: str) -> ast.Module | None:
    """Parse a Tree-sitter sliced Python snippet whose first line lacks leading indentation."""
    dedented = textwrap.dedent(src)
    try:
        return ast.parse(dedented)
    except SyntaxError:
        pass
    lines = src.splitlines()
    if len(lines) < 2:
        return None
    rest_indents = [len(line) - len(line.lstrip(" \t")) for line in lines[1:] if line.strip()]
    if not rest_indents:
        return None
    pad = " " * min(rest_indents)
    try:
        return ast.parse(textwrap.dedent(pad + src))
    except SyntaxError:
        return None


def detect_stub_status(graph: CodeGraph, symbol_id: str) -> StubStatus:
    """Deterministic 3-state AST stub classification for callables and tests (Spec 28 §7)."""
    sym = graph.get_symbol(symbol_id)
    if sym is None or sym.symbol_type not in (
        SymbolType.FUNCTION,
        SymbolType.METHOD,
        SymbolType.TEST,
    ):
        return StubStatus.INDETERMINATE

    t3 = graph.get_tier3(symbol_id)
    if t3 is None or t3.content is None or not t3.content.strip():
        return StubStatus.INDETERMINATE

    tree = _parse_dedented_snippet(t3.content)
    if tree is None:
        return StubStatus.INDETERMINATE

    fn_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_node = node
            break
    if fn_node is None:
        return StubStatus.INDETERMINATE

    # Strip optional leading docstring.
    body = fn_node.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        stmts = body[1:]
    else:
        stmts = body

    # Rule S1: @overload / @typing.overload
    if any(_decorator_matches(d, frozenset({"overload"})) for d in fn_node.decorator_list):
        return StubStatus.CONFIRMED_STUB

    all_trivial = (not stmts) or all(_is_trivial_stub_stmt(s) for s in stmts)

    # Rule S2: @abstractmethod / @abc.abstractmethod
    if any(_decorator_matches(d, frozenset({"abstractmethod"})) for d in fn_node.decorator_list):
        return StubStatus.CONFIRMED_STUB if all_trivial else StubStatus.CONFIRMED_CONCRETE

    # Rule S3: Trivial / docstring-only / placeholder body
    if all_trivial:
        return StubStatus.CONFIRMED_STUB

    return StubStatus.CONFIRMED_CONCRETE


def eligible_tiers_v121(
    graph: CodeGraph,
    symbol_id: str,
    *,
    config: ADCOv121Config | None = None,
    stub_status_cache: Mapping[str, StubStatus] | None = None,
) -> tuple[ContextTier, ...]:
    """Return positive eligible tiers ``L_1_2^+(v)`` for *symbol_id* (Spec 28 §6)."""
    cfg = config or ADCOv121Config()
    sym = graph.get_symbol(symbol_id)
    if sym is None:
        return ()

    role = classify_symbol_role(sym.symbol_type)
    t3 = graph.get_tier3(symbol_id)
    has_t3_content = t3 is not None and t3.content is not None and bool(t3.content.strip())

    t3_eligible = False
    if role in (SymbolRole.CALLABLE, SymbolRole.TEST):
        st = (
            stub_status_cache[symbol_id]
            if stub_status_cache is not None and symbol_id in stub_status_cache
            else detect_stub_status(graph, symbol_id)
        )
        if st == StubStatus.CONFIRMED_STUB:
            t3_eligible = cfg.allow_stub_tier3 and has_t3_content
        elif st == StubStatus.CONFIRMED_CONCRETE:
            t3_eligible = has_t3_content
        else:
            # INDETERMINATE (e.g. missing Tier3 content or unparseable)
            t3_eligible = False
    elif role in (SymbolRole.TYPE, SymbolRole.VARIABLE):
        t3_eligible = has_t3_content
    elif role == SymbolRole.IMPORT:
        t3_eligible = cfg.allow_import_tier3 and has_t3_content
    elif role in (SymbolRole.MODULE, SymbolRole.ATTRIBUTE, SymbolRole.UNKNOWN):
        t3_eligible = False

    tiers: list[ContextTier] = [ContextTier.TIER_1_SUMMARY, ContextTier.TIER_2_SIGNATURE]
    if t3_eligible:
        tiers.append(ContextTier.TIER_3_FULL_CODE)
    return tuple(tiers)


def mandatory_collaborators_v121(graph: CodeGraph, symbol_id: str) -> tuple[str, ...]:
    """Return sorted project-local collaborator contracts ``M_collab(v)`` (Spec 28 §13.1)."""
    deps: set[str] = set()
    for rel in graph.outgoing_relationships(symbol_id):
        if rel.resolution_status != ResolutionStatus.RESOLVED:
            continue
        if rel.relation_type not in (RelationshipType.CALLS, RelationshipType.INHERITS):
            continue
        tgt = rel.target_symbol_id
        if tgt == symbol_id or not graph.has_symbol(tgt):
            continue
        tgt_sym = graph.get_symbol(tgt)
        if tgt_sym is None or tgt_sym.symbol_type == SymbolType.MODULE:
            continue
        deps.add(tgt)
    return tuple(sorted(deps))


def enclosing_class_for_v121(graph: CodeGraph, symbol_id: str) -> str | None:
    """Return unique immediate enclosing ``CLASS`` parent ``M_encl(v)`` (Spec 28 §13.1)."""
    class_parents: list[str] = []
    for rel in graph.incoming_relationships(symbol_id):
        if (
            rel.relation_type == RelationshipType.CONTAINS
            and rel.resolution_status == ResolutionStatus.RESOLVED
            and rel.source_symbol_id != symbol_id
            and graph.has_symbol(rel.source_symbol_id)
        ):
            parent = graph.get_symbol(rel.source_symbol_id)
            if parent is not None and parent.symbol_type == SymbolType.CLASS:
                class_parents.append(rel.source_symbol_id)
    if not class_parents:
        return None
    return sorted(set(class_parents))[0]


def mandatory_dependencies_v121(
    graph: CodeGraph,
    symbol_id: str,
    *,
    include_module_closure: bool = False,
) -> tuple[str, ...]:
    """Return sorted 1-hop mandatory dependencies ``M_1_2(v) = M_collab(v) U M_encl(v)``.

    Excludes ``MODULE`` containers and nested-function parents by specification (§13.1),
    unless ``include_module_closure=True`` (single-factor ablation ``A2a_restore_mod``).
    """
    deps: set[str] = set(mandatory_collaborators_v121(graph, symbol_id))
    encl = enclosing_class_for_v121(graph, symbol_id)
    if encl is not None:
        deps.add(encl)

    if include_module_closure:
        for rel in graph.incoming_relationships(symbol_id):
            if (
                rel.relation_type == RelationshipType.CONTAINS
                and rel.resolution_status == ResolutionStatus.RESOLVED
                and rel.source_symbol_id != symbol_id
                and graph.has_symbol(rel.source_symbol_id)
            ):
                parent = graph.get_symbol(rel.source_symbol_id)
                if parent is not None and parent.symbol_type == SymbolType.MODULE:
                    deps.add(rel.source_symbol_id)

    deps.discard(symbol_id)
    return tuple(sorted(deps))


@dataclass(frozen=True, slots=True)
class RefinedRequirementResult:
    """Refined UDD-2 requirement partition (Spec 28 §9 & §26)."""

    requirement_set: RequirementSet
    unresolved_explicit_user: tuple[RequirementUnit, ...]
    unresolved_qualified_mentions: tuple[RequirementUnit, ...]
    unmatched_local_mentions: tuple[RequirementUnit, ...]
    unmatched_keywords: tuple[RequirementUnit, ...]


def _make_req_id(normalized_key: str) -> str:
    return f"req_{hashlib.sha256(normalized_key.encode()).hexdigest()[:12]}"


def _is_prose_local_mention(text: str) -> bool:
    if text.startswith("self."):
        return True
    if "." not in text and _PROSE_LOCAL_RE.match(text):
        return True
    return False


def _is_qualified_or_pascal_mention(text: str) -> bool:
    if text.startswith("self."):
        return False
    return bool(_PASCAL_OR_QUALIFIED_RE.match(text))


def extract_requirements_v121(
    task_text: str,
    graph: CodeGraph,
    *,
    explicit_constraints: Sequence[str] = (),
    max_keywords: int = 8,
) -> RefinedRequirementResult:
    """Deterministic zero-LLM refined UDD-2 requirement extractor (Spec 28 §9)."""
    # Raw tuple: (text, norm_key, kind, weight, is_tier_a_explicit, origin)
    raw_units: list[tuple[str, str, RequirementKind, float, bool, str]] = []

    # Tier A: Explicit user constraints, stack frames, and repo-relative file paths.
    for item in explicit_constraints:
        cleaned = item.strip()
        if cleaned:
            raw_units.append(
                (
                    cleaned,
                    cleaned.lower(),
                    RequirementKind.EXPLICIT_CONSTRAINT,
                    1.0,
                    True,
                    "explicit_arg",
                )
            )

    if task_text and task_text.strip():
        for m in _STACK_FRAME_RE.finditer(task_text):
            fpath, _, func_name = m.group(1).strip(), m.group(2), m.group(3).strip()
            if fpath:
                raw_units.append(
                    (fpath, fpath.lower(), RequirementKind.FILE_PATH, 1.0, True, "stack_frame")
                )
            if func_name:
                raw_units.append(
                    (
                        func_name,
                        func_name.lower(),
                        RequirementKind.STACK_FRAME,
                        1.0,
                        True,
                        "stack_frame",
                    )
                )

        for m in _FILE_PATH_RE.finditer(task_text):
            fp = m.group(1).strip()
            raw_units.append((fp, fp.lower(), RequirementKind.FILE_PATH, 1.0, True, "path_regex"))

        # Tier B: Prompt-extracted code mentions (backticked spans, CamelCase, snake_case, dotted).
        # Note: Tier B items do NOT set is_explicit=True unless also present in Tier A!
        for m in _BACKTICK_RE.finditer(task_text):
            span = m.group(1).strip().rstrip("()")
            if span and " " not in span:
                raw_units.append(
                    (
                        span,
                        span.lower(),
                        RequirementKind.CODE_IDENTIFIER,
                        1.0,
                        False,
                        "backtick_span",
                    )
                )

        for m in _CAMEL_OR_SNAKE_RE.finditer(task_text):
            ident = m.group(1).strip()
            raw_units.append(
                (
                    ident,
                    ident.lower(),
                    RequirementKind.CODE_IDENTIFIER,
                    1.0,
                    False,
                    "identifier_regex",
                )
            )

        # Tier C: High-IDF repository keywords (weight=0.5, non-explicit).
        all_syms = graph.symbols()
        n_docs = max(1, len(all_syms))
        doc_freq: Counter[str] = Counter()
        for sym in all_syms:
            sf = graph.get_source_file(sym.file_id)
            blob = " ".join(
                filter(
                    None,
                    [sym.name, sym.qualified_name, sym.signature, sf.relative_path if sf else ""],
                )
            ).lower()
            doc_freq.update(set(_WORD_RE.findall(blob)))

        candidate_words = [
            w.lower()
            for w in _WORD_RE.findall(task_text)
            if w.lower() not in _STOPWORDS and len(w) >= 3
        ]
        matched_kw: list[tuple[float, str]] = []
        unmatched_kw_tokens: list[str] = []
        for w in sorted(set(candidate_words)):
            df = doc_freq.get(w, 0)
            if df >= 1:
                idf = math.log((n_docs + 1.0) / (df + 1.0)) + 1.0
                matched_kw.append((idf, w))
            else:
                unmatched_kw_tokens.append(w)
        matched_kw.sort(key=lambda pair: (-pair[0], pair[1]))
        for _, kw in matched_kw[:max_keywords]:
            raw_units.append((kw, kw, RequirementKind.KEYWORD, 0.5, False, "idf_keyword"))
        for kw in unmatched_kw_tokens:
            raw_units.append((kw, kw, RequirementKind.KEYWORD, 0.5, False, "unmatched_keyword"))

    # Deduplicate by normalized_key, retaining max(weight) and promoting is_explicit if Tier A.
    merged: dict[str, RequirementUnit] = {}
    for text, norm_key, kind, weight, is_explicit, origin in raw_units:
        existing = merged.get(norm_key)
        if existing is None:
            merged[norm_key] = RequirementUnit(
                req_id=_make_req_id(norm_key),
                text=text,
                normalized_key=norm_key,
                kind=kind,
                weight=weight,
                is_explicit=is_explicit,
                origin=origin,
            )
        else:
            best_weight = max(existing.weight, weight)
            best_explicit = existing.is_explicit or is_explicit
            # Prefer Tier A kind/text if either is explicit, else higher weight.
            if is_explicit and not existing.is_explicit:
                best_kind, best_text, best_origin = kind, text, origin
            elif existing.is_explicit and not is_explicit:
                best_kind, best_text, best_origin = existing.kind, existing.text, existing.origin
            elif weight > existing.weight:
                best_kind, best_text, best_origin = kind, text, origin
            else:
                best_kind, best_text, best_origin = existing.kind, existing.text, existing.origin
            merged[norm_key] = RequirementUnit(
                req_id=existing.req_id,
                text=best_text,
                normalized_key=norm_key,
                kind=best_kind,
                weight=best_weight,
                is_explicit=best_explicit,
                origin=best_origin,
            )

    ordered_reqs = tuple(sorted(merged.values(), key=lambda r: (-r.weight, r.normalized_key)))

    file_paths = {sf.file_id: sf.relative_path for sf in graph.source_files()}
    sym_match_map: dict[str, list[tuple[str, float]]] = {}
    req_max_match: dict[str, float] = {r.req_id: 0.0 for r in ordered_reqs}

    for sym in graph.symbols():
        fpath = file_paths.get(sym.file_id, "")
        matches_for_sym: list[tuple[str, float]] = []
        for req in ordered_reqs:
            score = _symbol_match_score(sym, fpath, req)
            if score > 0.0:
                matches_for_sym.append((req.req_id, score))
                if score > req_max_match[req.req_id]:
                    req_max_match[req.req_id] = score
        if matches_for_sym:
            sym_match_map[sym.symbol_id] = sorted(matches_for_sym, key=lambda kv: kv[0])

    matchable: list[RequirementUnit] = []
    unresolved_explicit_user: list[RequirementUnit] = []
    unresolved_qualified_mentions: list[RequirementUnit] = []
    unmatched_local_mentions: list[RequirementUnit] = []
    unmatched_keywords: list[RequirementUnit] = []

    for req in ordered_reqs:
        if req_max_match[req.req_id] > 0.0:
            matchable.append(req)
        elif req.is_explicit:
            # Tier A unmatched: mandatory in-band, sets all_explicit_requirements_resolved=False.
            unresolved_explicit_user.append(req)
        elif req.kind == RequirementKind.CODE_IDENTIFIER:
            # Tier B unmatched: partition prose local vars vs qualified/PascalCase mentions.
            if _is_prose_local_mention(req.text):
                unmatched_local_mentions.append(req)
            elif _is_qualified_or_pascal_mention(req.text):
                unresolved_qualified_mentions.append(req)
            else:
                unmatched_local_mentions.append(req)
        else:
            unmatched_keywords.append(req)

    # Note: RequirementSet.requirements for Cov_total denominator excludes prose local mentions
    # that aren't explicit user constraints or matched requirements, while keeping keywords and
    # explicit user constraints consistent with Spec 28 §26.
    non_explicit_unmatched = tuple(
        [*unmatched_local_mentions, *unresolved_qualified_mentions, *unmatched_keywords]
    )
    frozen_matches = tuple(
        (sid, tuple(pairs)) for sid, pairs in sorted(sym_match_map.items(), key=lambda kv: kv[0])
    )
    req_set = RequirementSet(
        requirements=tuple([*matchable, *unresolved_explicit_user, *unmatched_keywords]),
        matchable_requirements=tuple(matchable),
        unresolved_explicit_requirements=tuple(unresolved_explicit_user),
        unmatched_non_explicit_keywords=non_explicit_unmatched,
        symbol_matches=frozen_matches,
    )
    return RefinedRequirementResult(
        requirement_set=req_set,
        unresolved_explicit_user=tuple(unresolved_explicit_user),
        unresolved_qualified_mentions=tuple(unresolved_qualified_mentions),
        unmatched_local_mentions=tuple(unmatched_local_mentions),
        unmatched_keywords=tuple(unmatched_keywords),
    )


def _gamma_role(
    rel_type: RelationshipType,
    dest_type: SymbolType,
    *,
    gamma_mod: float,
    gamma_cls: float,
) -> float:
    if rel_type == RelationshipType.CONTAINS:
        if dest_type == SymbolType.MODULE:
            return gamma_mod
        if dest_type == SymbolType.CLASS:
            return gamma_cls
    return 1.0


def compute_role_damped_ppr(
    graph: CodeGraph,
    seed_symbol_ids: Sequence[str],
    *,
    seed_weights: Mapping[str, float] | None = None,
    task_kind: TaskKind = TaskKind.BUG_FIX,
    gamma_mod: float = 0.15,
    gamma_cls: float = 0.35,
    damping: float = 0.85,
    max_iter: int = 100,
    tol: float = 1e-8,
) -> dict[str, float]:
    """Role-aware container-damped fixed-seed PPR (Spec 28 §11.2).

    Exact alignment with ``ppr.py`` symmetric transitions:
    ``w_fwd(u -> v) = w_task(e, kappa) * gamma_role(tau_E(e), tau_V(v))``
    ``w_rev(v -> u) = w_task(e, kappa) * gamma_role(tau_E(e), tau_V(u))``
    Setting ``gamma_mod = gamma_cls = 1.0`` recovers frozen ADCO v1.1 PPR identically.
    """
    if not (0.0 < damping < 1.0):
        raise ValueError(f"damping must be in (0, 1), got: {damping}")
    if max_iter < 1:
        raise ValueError(f"max_iter must be >= 1, got: {max_iter}")

    symbols_by_id = {s.symbol_id: s for s in graph.symbols()}
    nodes = sorted(symbols_by_id)
    if not nodes:
        return {}

    node_set = set(nodes)
    valid_seeds = sorted({sid for sid in seed_symbol_ids if sid in node_set})
    if not valid_seeds:
        return {sid: 0.0 for sid in nodes}

    raw_p: dict[str, float] = {}
    for sid in valid_seeds:
        w = float(seed_weights.get(sid, 1.0)) if seed_weights is not None else 1.0
        raw_p[sid] = max(w, 0.0)
    total_p = sum(raw_p.values())
    if total_p <= 0.0:
        personalization = {sid: 1.0 / len(valid_seeds) for sid in valid_seeds}
    else:
        personalization = {sid: w / total_p for sid, w in raw_p.items()}

    adj: dict[str, dict[str, float]] = {sid: {} for sid in nodes}
    for rel in graph.relationships():
        if rel.resolution_status == ResolutionStatus.UNRESOLVED:
            continue
        u = rel.source_symbol_id
        v = rel.target_symbol_id
        if u not in node_set or v not in node_set or u == v:
            continue
        w_task = edge_weight_for_task(rel, task_kind)
        if w_task <= 0.0:
            continue
        g_fwd = _gamma_role(
            rel.relation_type,
            symbols_by_id[v].symbol_type,
            gamma_mod=gamma_mod,
            gamma_cls=gamma_cls,
        )
        g_rev = _gamma_role(
            rel.relation_type,
            symbols_by_id[u].symbol_type,
            gamma_mod=gamma_mod,
            gamma_cls=gamma_cls,
        )
        w_fwd = w_task * g_fwd
        w_rev = w_task * g_rev
        if w_fwd > 0.0:
            adj[u][v] = adj[u].get(v, 0.0) + w_fwd
        if w_rev > 0.0:
            adj[v][u] = adj[v].get(u, 0.0) + w_rev

    out_weight_sum: dict[str, float] = {u: sum(nbrs.values()) for u, nbrs in adj.items()}
    dangling_nodes = [u for u in nodes if out_weight_sum[u] == 0.0]

    rank: dict[str, float] = {u: personalization.get(u, 0.0) for u in nodes}
    for _ in range(max_iter):
        next_rank: dict[str, float] = {u: 0.0 for u in nodes}
        dangling_mass = damping * sum(rank[u] for u in dangling_nodes)

        for sid, p_val in personalization.items():
            next_rank[sid] += (1.0 - damping) * p_val + dangling_mass * p_val

        for u in nodes:
            w_sum = out_weight_sum[u]
            if w_sum == 0.0:
                continue
            r_u = rank[u]
            if r_u == 0.0:
                continue
            factor = damping * r_u / w_sum
            for v in sorted(adj[u]):
                next_rank[v] += factor * adj[u][v]

        l1_diff = sum(abs(next_rank[u] - rank[u]) for u in nodes)
        rank = next_rank
        if l1_diff < tol:
            break

    max_score = max(rank.values(), default=0.0)
    if max_score <= 0.0:
        return {u: 0.0 for u in nodes}
    return {u: rank[u] / max_score for u in nodes}


@dataclass(frozen=True, slots=True)
class ADCOv121IntelligenceResult:
    """Complete candidate intelligence + closed universe C_ext for ADCO v1.2.1."""

    base_intelligence: CandidateIntelligenceResult
    refined_requirements: RefinedRequirementResult
    candidate_ids_c: tuple[str, ...]
    closed_universe_ids: tuple[str, ...]  # C_ext = C U union_{v in C cap V_T3-elig} M_1_2(v)
    dependency_only_ids: frozenset[str]  # C_ext \ C (u_1_2 = 0, match = 0)
    stub_statuses: dict[str, StubStatus]
    symbol_roles: dict[str, SymbolRole]
    eligible_tiers: dict[str, tuple[ContextTier, ...]]
    mandatory_deps_map: dict[str, tuple[str, ...]]
    enclosing_class_map: dict[str, str | None]
    lexical_scores: dict[str, float]
    ppr_scores: dict[str, float]


def _make_candidate_id(symbol_id: str) -> str:
    return f"cand_{hashlib.sha256(symbol_id.encode()).hexdigest()[:12]}"


def generate_candidates_v121(
    graph: CodeGraph,
    task_text: str,
    *,
    task_kind: TaskKind = TaskKind.BUG_FIX,
    explicit_constraints: Sequence[str] = (),
    config: ADCOv121Config | None = None,
) -> ADCOv121IntelligenceResult:
    """Run the complete deterministic ADCO v1.2.1 candidate intelligence pipeline."""
    cfg = config or ADCOv121Config()
    t0 = time.perf_counter()

    refined = extract_requirements_v121(
        task_text,
        graph,
        explicit_constraints=explicit_constraints,
    )
    req_set = refined.requirement_set
    lex_map = score_lexical_relevance(graph, task_text, req_set)
    req_match_map = dict(req_set.symbol_matches)

    # Fixed initial seed set C_0 (Spec 28 §11.1): ordered by (-s_rel(v, Q), symbol_id).
    ranked_seeds: list[tuple[float, str]] = []
    for sym in graph.symbols():
        sid = sym.symbol_id
        lex = lex_map.get(sid)
        lex_val = lex.combined_score if lex is not None else 0.0
        if lex_val > 0.0:
            ranked_seeds.append((lex_val, sid))
    ranked_seeds.sort(key=lambda item: (-item[0], item[1]))
    seeds = tuple(sid for _, sid in ranked_seeds[: cfg.top_k_seeds])

    # Soft-damped expansion (Spec 28 §11.3, unchanged from v1.1).
    expanded = expand_dependencies(
        graph,
        seeds,
        task_kind=task_kind,
        max_hops=cfg.max_expansion_hops,
        max_neighbors_per_node=cfg.max_neighbors_per_node,
    )
    expansion_by_sid = {en.symbol_id: en for en in expanded}

    # Role-aware container-damped fixed-seed PPR (Spec 28 §11.2).
    seed_weights = {
        sid: max(0.1, lex_map[sid].combined_score if sid in lex_map else 0.1) for sid in seeds
    }
    ppr_scores = compute_role_damped_ppr(
        graph,
        seeds,
        seed_weights=seed_weights,
        task_kind=task_kind,
        gamma_mod=cfg.gamma_mod,
        gamma_cls=cfg.gamma_cls,
        damping=cfg.ppr_damping,
        max_iter=cfg.ppr_max_iter,
        tol=cfg.ppr_tol,
    )

    pool_sids = list(dict.fromkeys([*seeds, *(en.symbol_id for en in expanded)]))
    seed_set = set(seeds)

    stub_statuses: dict[str, StubStatus] = {}
    symbol_roles: dict[str, SymbolRole] = {}
    elig_map: dict[str, tuple[ContextTier, ...]] = {}

    def _ensure_symbol_metadata(sid: str) -> None:
        if sid in symbol_roles:
            return
        s_obj = graph.get_symbol(sid)
        if s_obj is None:
            return
        symbol_roles[sid] = classify_symbol_role(s_obj.symbol_type)
        stub_statuses[sid] = detect_stub_status(graph, sid)
        elig_map[sid] = eligible_tiers_v121(graph, sid, config=cfg, stub_status_cache=stub_statuses)

    candidate_pairs: list[tuple[Candidate, CandidateFeatureRecord]] = []
    for sid in pool_sids:
        pool_sym = graph.get_symbol(sid)
        if pool_sym is None:
            continue
        _ensure_symbol_metadata(sid)
        lex = lex_map.get(
            sid,
            LexicalScoreBreakdown(
                symbol_id=sid,
                bm25_raw=0.0,
                bm25_norm=0.0,
                trigram_score=0.0,
                exact_match_score=0.0,
                combined_score=0.0,
            ),
        )
        ppr_val = ppr_scores.get(sid, 0.0)
        avail_tiers = elig_map.get(sid, (ContextTier.TIER_1_SUMMARY, ContextTier.TIER_2_SIGNATURE))
        cid = _make_candidate_id(sid)
        is_seed = sid in seed_set
        en_rec = expansion_by_sid.get(sid)
        hop = 0 if is_seed else (en_rec.hop if en_rec is not None else 0)
        prov = "seed" if is_seed else f"expanded:{en_rec.relation_type.value}" if en_rec else "seed"

        cand = Candidate(
            candidate_id=cid,
            symbol_id=sid,
            available_tiers=avail_tiers,
            relevance_score=lex.combined_score,
            dependency_score=ppr_val,
            freshness_score=1.0,
            confidence_score=1.0,
            selection_status=SelectionStatus.UNSELECTED,
        )
        feat = CandidateFeatureRecord(
            candidate_id=cid,
            symbol_id=sid,
            file_id=pool_sym.file_id,
            span_id=pool_sym.span_id,
            is_seed=is_seed,
            expansion_hop=hop,
            provenance=prov,
            lexical=lex,
            ppr_score=ppr_val,
            requirement_matches=req_match_map.get(sid, ()),
            available_tiers=avail_tiers,
        )
        candidate_pairs.append((cand, feat))

    candidate_pairs.sort(
        key=lambda pair: (
            0 if pair[1].is_seed else 1,
            -(pair[0].relevance_score + pair[0].dependency_score),
            pair[0].symbol_id,
        )
    )
    candidate_pairs = candidate_pairs[: cfg.max_candidates]
    c_ids = tuple(c.symbol_id for c, _ in candidate_pairs)
    c_set = set(c_ids)

    # Closed 1-hop mandatory dependency universe C_ext (Spec 28 §17.1).
    mandatory_deps_map: dict[str, tuple[str, ...]] = {}
    enclosing_class_map: dict[str, str | None] = {}
    ext_set: set[str] = set(c_set)

    for sid in sorted(c_set):
        _ensure_symbol_metadata(sid)
        enclosing_class_map[sid] = enclosing_class_for_v121(graph, sid)
        if ContextTier.TIER_3_FULL_CODE in elig_map.get(sid, ()):
            m_deps = mandatory_dependencies_v121(
                graph, sid, include_module_closure=cfg.include_module_in_mandatory
            )
            mandatory_deps_map[sid] = m_deps
            for dep_id in m_deps:
                ext_set.add(dep_id)
        else:
            mandatory_deps_map[sid] = ()

    # Ensure metadata for dependency-only nodes in C_ext \ C (no recursive 2-hop expansion!).
    dep_only = frozenset(ext_set - c_set)
    for dep_id in sorted(dep_only):
        _ensure_symbol_metadata(dep_id)
        enclosing_class_map[dep_id] = enclosing_class_for_v121(graph, dep_id)
        mandatory_deps_map[dep_id] = ()

    base_intel = CandidateIntelligenceResult(
        task_text=task_text,
        task_kind=task_kind,
        requirement_set=req_set,
        seed_symbol_ids=seeds,
        candidates=tuple(c for c, _ in candidate_pairs),
        features=tuple(f for _, f in candidate_pairs),
        expanded_neighbors=expanded,
        ppr_scores=ppr_scores,
        elapsed_seconds=time.perf_counter() - t0,
    )

    lex_floats = {sid: lb.combined_score for sid, lb in lex_map.items()}
    return ADCOv121IntelligenceResult(
        base_intelligence=base_intel,
        refined_requirements=refined,
        candidate_ids_c=c_ids,
        closed_universe_ids=tuple(sorted(ext_set)),
        dependency_only_ids=dep_only,
        stub_statuses=stub_statuses,
        symbol_roles=symbol_roles,
        eligible_tiers=elig_map,
        mandatory_deps_map=mandatory_deps_map,
        enclosing_class_map=enclosing_class_map,
        lexical_scores=lex_floats,
        ppr_scores=ppr_scores,
    )
