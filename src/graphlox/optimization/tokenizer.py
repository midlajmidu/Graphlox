"""Deterministic local tokenization and memoized block token accounting (ADCO v1.1 §4.1)."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence

import tiktoken

from graphlox.interfaces import TokenizerInterface
from graphlox.models import (
    CodeGraph,
    ContextTier,
    OmittedDependency,
    Relationship,
    ResolutionStatus,
)
from graphlox.models.graph import relationship_identity_key

BLOCK_SEPARATOR = "\n---\n"


class TiktokenTokenizer:
    """Deterministic local BPE tokenizer conforming to :class:`TokenizerInterface`."""

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        self._encoding_name = encoding_name
        self._encoding = tiktoken.get_encoding(encoding_name)
        self._version = getattr(tiktoken, "__version__", "unknown")

    @property
    def tokenizer_id(self) -> str:
        return f"tiktoken:{self._version}:{self._encoding_name}"

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        return len(self._encoding.encode(text, disallowed_special=()))

    def count_rendered_context(self, rendered_text: str) -> int:
        return self.count_tokens(rendered_text)


def render_symbol_block(graph: CodeGraph, symbol_id: str, tier: ContextTier) -> str:
    """Render a canonical newline-isolated block for ``(symbol_id, tier)``."""
    if tier == ContextTier.EXCLUDED:
        return ""
    sym = graph.get_symbol(symbol_id)
    if sym is None:
        return ""
    sf = graph.get_source_file(sym.file_id)
    rel_path = sf.relative_path if sf is not None else sym.file_id

    if tier == ContextTier.TIER_1_SUMMARY:
        t1 = graph.get_tier1(symbol_id)
        if t1 is not None:
            return f"[T1] {t1.file_path} {t1.source_location} | {t1.summary_text or t1.name}"
        return f"[T1] {rel_path} | {sym.symbol_type.value} {sym.qualified_name or sym.name}"

    if tier == ContextTier.TIER_2_SIGNATURE:
        t2 = graph.get_tier2(symbol_id)
        if t2 is not None:
            header = f"[T2] {rel_path} | {sym.qualified_name or sym.name}"
            if t2.class_header and t2.class_header not in t2.signature_text:
                return f"{header}\n{t2.class_header}\n    {t2.signature_text}"
            return f"{header}\n{t2.signature_text}"
        return f"[T2] {rel_path} | {sym.signature or sym.name}"

    # Tier 3 full code
    t3 = graph.get_tier3(symbol_id)
    if t3 is not None and t3.content is not None:
        return (
            f"[T3] {rel_path} L{t3.span.start_line}-L{t3.span.end_line} | "
            f"{sym.qualified_name or sym.name}\n{t3.content}"
        )
    if t3 is not None and t3.source_ref is not None:
        return f"[T3] {rel_path} ref={t3.source_ref}"
    return f"[T3] {rel_path} | {sym.signature or sym.name}"


def render_edge_line(rel: Relationship) -> str:
    """Render a single canonical induced edge line."""
    loc = f" @{rel.source_location}" if rel.source_location else ""
    return (
        f"EDGE {rel.source_symbol_id} --{rel.relation_type.value}"
        f"[{rel.confidence_level.value}]--> {rel.target_symbol_id}{loc}"
    )


def induced_edges_for_state(
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
) -> list[Relationship]:
    """Return sorted resolved edges whose endpoints are both selected in *state*."""
    selected = {sid for sid, t in state.items() if t > ContextTier.EXCLUDED}
    if len(selected) < 2:
        return []
    seen_keys: set[tuple[str, str, str, str, str]] = set()
    out: list[Relationship] = []
    for sid in selected:
        for rel in graph.outgoing_relationships(sid):
            if (
                rel.resolution_status != ResolutionStatus.UNRESOLVED
                and rel.target_symbol_id in selected
            ):
                rkey = relationship_identity_key(rel)
                if rkey not in seen_keys:
                    seen_keys.add(rkey)
                    out.append(rel)
    return sorted(out, key=relationship_identity_key)


def render_complete_context(
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
    *,
    unresolved_explicit: Sequence[str] = (),
    omitted_dependencies: Sequence[OmittedDependency] = (),
    degraded_dependencies: Sequence[str] = (),
    downgraded_targets: Sequence[str] = (),
) -> str:
    """Render the complete deterministic prompt-facing context for final token verification."""
    sections: list[str] = ["# GraphLox Selected Context"]
    for req_text in unresolved_explicit:
        sections.append(f"[UNRESOLVED_EXPLICIT_REQUIREMENT: {req_text} (not found in graph)]")
    for target_id in downgraded_targets:
        sections.append(f"[PRIMARY_TARGET_DOWNGRADED: {target_id}]")
    for dep_id in degraded_dependencies:
        sections.append(f"[DEPENDENCY_DEGRADED: {dep_id}]")
    for omit in omitted_dependencies:
        msg = (
            f"[DEPENDENCY_OMITTED: {omit.source_symbol_id} -> "
            f"{omit.target_symbol_id} ({omit.reason})]"
        )
        sections.append(msg)

    selected_items = sorted(
        ((sid, tier) for sid, tier in state.items() if tier > ContextTier.EXCLUDED),
        key=lambda kv: (-int(kv[1]), kv[0]),
    )
    for sid, tier in selected_items:
        block = render_symbol_block(graph, sid, tier)
        if block:
            sections.append(block)

    edges = induced_edges_for_state(graph, state)
    if edges:
        edge_lines = "\n".join(render_edge_line(r) for r in edges)
        sections.append(f"# Preserved Dependencies\n{edge_lines}")

    return BLOCK_SEPARATOR.join(sections)


def compute_working_budget(
    total_budget: int,
    header_tokens: int,
    bpe_margin_ratio: float = 0.02,
) -> int:
    """Compute ADCO v1.1 §4.1 working budget ``B_work = B - c_header - ceil(0.02 * B)``."""
    margin = math.ceil(bpe_margin_ratio * total_budget)
    return max(0, total_budget - header_tokens - margin)


class MemoizedBlockTokenizer:
    """Memoizes exact block token counts keyed by ``(content_hash, tier)``."""

    def __init__(self, tokenizer: TokenizerInterface) -> None:
        self._tokenizer = tokenizer
        self._cache: dict[tuple[str, ContextTier], int] = {}
        self._edge_cache: dict[str, int] = {}
        self._hits = 0
        self._misses = 0
        self._sep_tokens = self._tokenizer.count_tokens(BLOCK_SEPARATOR)

    @property
    def tokenizer(self) -> TokenizerInterface:
        return self._tokenizer

    @property
    def cache_hits(self) -> int:
        return self._hits

    @property
    def cache_misses(self) -> int:
        return self._misses

    def block_tokens(self, graph: CodeGraph, symbol_id: str, tier: ContextTier) -> int:
        """Return memoized token count for ``(symbol_id, tier)`` including separator."""
        if tier == ContextTier.EXCLUDED:
            return 0
        block = render_symbol_block(graph, symbol_id, tier)
        content_hash = hashlib.sha256(block.encode("utf-8")).hexdigest()
        key = (content_hash, tier)
        cached = self._cache.get(key)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1
        tokens = self._tokenizer.count_tokens(block) + self._sep_tokens
        self._cache[key] = tokens
        return tokens

    def edge_tokens(self, rel: Relationship) -> int:
        line = render_edge_line(rel)
        cached = self._edge_cache.get(line)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1
        tokens = self._tokenizer.count_tokens(line + "\n")
        self._edge_cache[line] = tokens
        return tokens

    def incremental_bundle_cost(
        self,
        graph: CodeGraph,
        state: Mapping[str, ContextTier],
        bundle: Mapping[str, ContextTier],
    ) -> int:
        """Compute exact additive token delta ``Δc(B | S)`` for upgrading *state* by *bundle*."""
        delta = 0
        newly_selected: set[str] = set()
        already_selected = {sid for sid, t in state.items() if t > ContextTier.EXCLUDED}

        for sid, new_tier in bundle.items():
            old_tier = state.get(sid, ContextTier.EXCLUDED)
            if new_tier <= old_tier:
                continue
            delta += self.block_tokens(graph, sid, new_tier) - self.block_tokens(
                graph, sid, old_tier
            )
            if old_tier == ContextTier.EXCLUDED:
                newly_selected.add(sid)

        if newly_selected:
            combined = already_selected | newly_selected
            seen_rel_keys: set[tuple[str, str, str, str, str]] = set()
            for sid in newly_selected:
                for rel in (
                    *graph.outgoing_relationships(sid),
                    *graph.incoming_relationships(sid),
                ):
                    if rel.resolution_status == ResolutionStatus.UNRESOLVED:
                        continue
                    if rel.source_symbol_id in combined and rel.target_symbol_id in combined:
                        rkey = relationship_identity_key(rel)
                        if rkey not in seen_rel_keys:
                            seen_rel_keys.add(rkey)
                            delta += self.edge_tokens(rel)
        return delta

    def count_rendered(self, rendered_text: str) -> int:
        return self._tokenizer.count_rendered_context(rendered_text)
