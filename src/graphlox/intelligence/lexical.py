"""Deterministic BM25 and trigram lexical relevance scoring over symbol metadata.

Indexes symbol name, qualified name, file path, Tier 1 summary, and Tier 2
signature only (never Tier 3 full source code).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from graphlox.intelligence.requirements import RequirementSet
from graphlox.models import CodeGraph, Symbol

_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


@dataclass(frozen=True, slots=True)
class LexicalScoreBreakdown:
    """Decomposed lexical relevance signals for a single graph symbol."""

    symbol_id: str
    bm25_raw: float
    bm25_norm: float
    trigram_score: float
    exact_match_score: float
    combined_score: float


def tokenize_identifier_aware(text: str) -> list[str]:
    """Unicode-safe tokenizer splitting snake_case, CamelCase, and punctuation."""
    if not text:
        return []
    expanded = _CAMEL_SPLIT_RE.sub(" ", text)
    return [tok.lower() for tok in _TOKEN_RE.findall(expanded) if tok]


def char_trigrams(text: str) -> set[str]:
    """Compute character 3-grams over lowercased normalized text."""
    clean = re.sub(r"\s+", " ", text.strip().lower())
    if not clean:
        return set()
    if len(clean) < 3:
        return {clean}
    return {clean[i : i + 3] for i in range(len(clean) - 2)}


def _symbol_metadata_text(graph: CodeGraph, sym: Symbol, file_path: str) -> str:
    t1 = graph.get_tier1(sym.symbol_id)
    t2 = graph.get_tier2(sym.symbol_id)
    parts = [
        sym.name,
        sym.qualified_name or "",
        file_path,
        sym.signature or "",
        (t1.summary_text or "") if t1 is not None else "",
        t2.signature_text if t2 is not None else "",
    ]
    return " ".join(p for p in parts if p)


def score_lexical_relevance(
    graph: CodeGraph,
    task_text: str,
    requirements: RequirementSet,
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> dict[str, LexicalScoreBreakdown]:
    """Compute deterministic BM25, trigram, and exact-match scores in [0.0, 1.0]."""
    symbols = graph.symbols()
    if not symbols:
        return {}

    query_tokens = tokenize_identifier_aware(task_text)
    for req in requirements.requirements:
        query_tokens.extend(tokenize_identifier_aware(req.text))
    unique_query_tokens = sorted(set(query_tokens))
    query_trigrams = char_trigrams(
        " ".join([task_text, *(r.text for r in requirements.requirements)])
    )
    req_keys = {r.normalized_key for r in requirements.requirements}

    file_paths = {sf.file_id: sf.relative_path for sf in graph.source_files()}

    # Build per-symbol metadata token counts and corpus document frequencies.
    doc_tf: dict[str, Counter[str]] = {}
    doc_len: dict[str, int] = {}
    doc_text: dict[str, str] = {}
    df: Counter[str] = Counter()

    for sym in symbols:
        fpath = file_paths.get(sym.file_id, "")
        text = _symbol_metadata_text(graph, sym, fpath)
        tokens = tokenize_identifier_aware(text)
        tf = Counter(tokens)
        doc_tf[sym.symbol_id] = tf
        doc_len[sym.symbol_id] = len(tokens)
        doc_text[sym.symbol_id] = text
        df.update(tf.keys())

    n_docs = len(symbols)
    avgdl = sum(doc_len.values()) / n_docs if n_docs > 0 else 1.0
    if avgdl <= 0.0:
        avgdl = 1.0

    # Raw BM25 scores.
    raw_bm25: dict[str, float] = {}
    for sym in symbols:
        sid = sym.symbol_id
        tf = doc_tf[sid]
        dl = doc_len[sid]
        score = 0.0
        for tok in unique_query_tokens:
            freq = tf.get(tok, 0)
            if freq == 0:
                continue
            term_df = df.get(tok, 0)
            idf = math.log(1.0 + (n_docs - term_df + 0.5) / (term_df + 0.5))
            denom = freq + k1 * (1.0 - b + b * (dl / avgdl))
            score += idf * (freq * (k1 + 1.0)) / denom
        raw_bm25[sid] = score

    max_bm25 = max(raw_bm25.values(), default=0.0)

    out: dict[str, LexicalScoreBreakdown] = {}
    for sym in symbols:
        sid = sym.symbol_id
        bm25_r = raw_bm25[sid]
        bm25_n = (bm25_r / max_bm25) if max_bm25 > 0.0 else 0.0

        # Trigram overlap (containment of query trigrams in symbol metadata, bounded [0, 1]).
        sym_tri = char_trigrams(doc_text[sid])
        if query_trigrams and sym_tri:
            inter = len(query_trigrams & sym_tri)
            union = len(query_trigrams | sym_tri)
            tri_score = inter / union if union > 0 else 0.0
        else:
            tri_score = 0.0

        # Exact match signal against requirement keys.
        name_l = sym.name.lower()
        qname_l = (sym.qualified_name or sym.name).lower()
        fpath_l = file_paths.get(sym.file_id, "").lower()
        exact = 0.0
        if name_l in req_keys or qname_l in req_keys or fpath_l in req_keys:
            exact = 1.0
        elif any(qname_l.endswith(f".{k}") or fpath_l.endswith(f"/{k}") for k in req_keys):
            exact = 0.85

        combined = min(1.0, 0.5 * bm25_n + 0.2 * tri_score + 0.3 * exact)
        out[sid] = LexicalScoreBreakdown(
            symbol_id=sid,
            bm25_raw=bm25_r,
            bm25_norm=bm25_n,
            trigram_score=tri_score,
            exact_match_score=exact,
            combined_score=combined,
        )
    return out
