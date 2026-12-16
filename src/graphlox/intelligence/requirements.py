"""Deterministic, non-LLM task requirement extraction (ADCO v1.1 UDD-2)."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from graphlox.models import CodeGraph, Symbol

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "does",
        "for",
        "from",
        "get",
        "has",
        "have",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "not",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "this",
        "to",
        "use",
        "when",
        "where",
        "which",
        "with",
        "fix",
        "add",
        "update",
        "bug",
        "error",
        "issue",
        "code",
        "file",
        "function",
        "class",
        "method",
    }
)

_FILE_PATH_RE = re.compile(r"(?<![\w/.-])([\w.-]+(?:/[\w.-]+)*\.(?:py|pyi|ts|js|go|java|md|toml))")
_STACK_FRAME_RE = re.compile(r'File\s+"([^"]+)",\s+line\s+(\d+),\s+in\s+([A-Za-z_]\w*)')
_BACKTICK_RE = re.compile(r"`([^`\n]{1,120})`")
_CAMEL_OR_SNAKE_RE = re.compile(
    r"\b([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[a-z_][a-z0-9]*_[a-z0-9_]+|[A-Za-z_]\w*\.[A-Za-z_]\w*)\b"
)
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


class RequirementKind(StrEnum):
    """Origin category of an extracted task requirement unit."""

    EXPLICIT_CONSTRAINT = "explicit_constraint"
    FILE_PATH = "file_path"
    STACK_FRAME = "stack_frame"
    CODE_IDENTIFIER = "code_identifier"
    KEYWORD = "keyword"


@dataclass(frozen=True, slots=True)
class RequirementUnit:
    """Single normalized requirement unit with deterministic ID and ADCO v1.1 weight."""

    req_id: str
    text: str
    normalized_key: str
    kind: RequirementKind
    weight: float
    is_explicit: bool
    origin: str


@dataclass(frozen=True, slots=True)
class RequirementSet:
    """Partitioned task requirements preserving ADCO v1.1 matchable vs. total semantics."""

    requirements: tuple[RequirementUnit, ...]
    matchable_requirements: tuple[RequirementUnit, ...]
    unresolved_explicit_requirements: tuple[RequirementUnit, ...]
    unmatched_non_explicit_keywords: tuple[RequirementUnit, ...]
    symbol_matches: tuple[tuple[str, tuple[tuple[str, float], ...]], ...]

    def match_score(self, symbol_id: str, req_id: str) -> float:
        for sid, pairs in self.symbol_matches:
            if sid == symbol_id:
                for rid, score in pairs:
                    if rid == req_id:
                        return score
        return 0.0


def _make_req_id(normalized_key: str) -> str:
    return f"req_{hashlib.sha256(normalized_key.encode()).hexdigest()[:12]}"


def _symbol_match_score(sym: Symbol, file_path: str, req: RequirementUnit) -> float:
    """Deterministic match score in [0.0, 1.0] between *sym* and *req*."""
    key = req.normalized_key
    name_l = sym.name.lower()
    qname_l = (sym.qualified_name or sym.name).lower()
    sig_l = (sym.signature or "").lower()
    path_l = file_path.lower()

    if req.kind == RequirementKind.FILE_PATH:
        if path_l == key or path_l.endswith(f"/{key}"):
            return 1.0
        if key in path_l:
            return 0.7
        return 0.0

    if key == name_l or key == qname_l or qname_l.endswith(f".{key}"):
        return 1.0
    if req.kind in (
        RequirementKind.EXPLICIT_CONSTRAINT,
        RequirementKind.STACK_FRAME,
        RequirementKind.CODE_IDENTIFIER,
    ):
        if key in path_l:
            return 0.85
        if len(key) >= 3 and (key in qname_l or key in sig_l):
            return 0.65
        return 0.0

    # KEYWORD matching: token-level match in symbol name, qualified name, signature, or path.
    if key in name_l:
        return 0.9
    if key in qname_l or key in path_l:
        return 0.7
    if key in sig_l:
        return 0.5
    return 0.0


def extract_requirements(
    task_text: str,
    graph: CodeGraph,
    *,
    explicit_constraints: Sequence[str] = (),
    max_keywords: int = 8,
) -> RequirementSet:
    """Extract deterministic, weighted, deduplicated requirements from *task_text*.

    Follows ADCO v1.1 UDD-2 & Audit B:
    - Explicit constraints, file paths, stack frames, and code identifiers: ``weight = 1.0``.
    - High-IDF task keywords: ``weight = 0.5``.
    - Partitions into matchable, unresolved explicit (in-band), and unmatched non-explicit.
    """
    raw_units: list[tuple[str, str, RequirementKind, float, bool, str]] = []

    # 1. Explicit user-supplied constraints (e.g., --seed, target symbol/file/test).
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
        # 2. Stack-trace frames: File "...", line N, in func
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

        # 3. Repo-relative file paths
        for m in _FILE_PATH_RE.finditer(task_text):
            fp = m.group(1).strip()
            raw_units.append((fp, fp.lower(), RequirementKind.FILE_PATH, 1.0, True, "path_regex"))

        # 4. Backticked code spans (explicit code references)
        for m in _BACKTICK_RE.finditer(task_text):
            span = m.group(1).strip().rstrip("()")
            if span and " " not in span:
                raw_units.append(
                    (
                        span,
                        span.lower(),
                        RequirementKind.CODE_IDENTIFIER,
                        1.0,
                        True,
                        "backtick_span",
                    )
                )

        # 5. CamelCase, snake_case, or dotted identifiers
        known_symbol_names = {s.name.lower() for s in graph.symbols()} | {
            (s.qualified_name or "").lower() for s in graph.symbols()
        }
        for m in _CAMEL_OR_SNAKE_RE.finditer(task_text):
            ident = m.group(1).strip()
            ident_l = ident.lower()
            is_known = ident_l in known_symbol_names
            raw_units.append(
                (
                    ident,
                    ident_l,
                    RequirementKind.CODE_IDENTIFIER,
                    1.0,
                    is_known,
                    "identifier_regex",
                )
            )

        # 6. High-IDF task keywords (weight 0.5, non-explicit).
        # Per ADCO v1.1 UDD-2 §7: filter repository-IDF keywords to tokens appearing
        # in >= 1 node label/signature/path (df >= 1) so unmatched words (df == 0)
        # cannot crowd out matchable keywords; track df == 0 words out-of-band.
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

    # Deduplicate by normalized_key, retaining max(weight) and any(is_explicit).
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
            best_kind = existing.kind if existing.weight >= weight else kind
            best_text = existing.text if existing.weight >= weight else text
            merged[norm_key] = RequirementUnit(
                req_id=existing.req_id,
                text=best_text,
                normalized_key=norm_key,
                kind=best_kind,
                weight=best_weight,
                is_explicit=best_explicit,
                origin=existing.origin,
            )

    ordered_reqs = tuple(sorted(merged.values(), key=lambda r: (-r.weight, r.normalized_key)))

    # Match every requirement against all graph symbols.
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

    matchable = tuple(r for r in ordered_reqs if req_max_match[r.req_id] > 0.0)
    unresolved_explicit = tuple(
        r for r in ordered_reqs if req_max_match[r.req_id] == 0.0 and r.is_explicit
    )
    unmatched_non_explicit = tuple(
        r for r in ordered_reqs if req_max_match[r.req_id] == 0.0 and not r.is_explicit
    )

    frozen_matches = tuple(
        (sid, tuple(pairs)) for sid, pairs in sorted(sym_match_map.items(), key=lambda kv: kv[0])
    )
    return RequirementSet(
        requirements=ordered_reqs,
        matchable_requirements=matchable,
        unresolved_explicit_requirements=unresolved_explicit,
        unmatched_non_explicit_keywords=unmatched_non_explicit,
        symbol_matches=frozen_matches,
    )
