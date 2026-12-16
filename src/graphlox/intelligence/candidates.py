"""Candidate pool generation and feature assembly for ADCO v1.1 (Phase 1.5)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass

from graphlox.intelligence.expansion import (
    ExpandedNeighbor,
    TaskKind,
    expand_dependencies,
)
from graphlox.intelligence.lexical import LexicalScoreBreakdown, score_lexical_relevance
from graphlox.intelligence.ppr import compute_fixed_seed_ppr
from graphlox.intelligence.requirements import RequirementSet, extract_requirements
from graphlox.models import Candidate, CodeGraph, ContextTier, SelectionStatus


@dataclass(frozen=True, slots=True)
class CandidateFeatureRecord:
    """Rich candidate provenance and scoring features prepared for ADCO v1.1 (Phase 1.6)."""

    candidate_id: str
    symbol_id: str
    file_id: str
    span_id: str | None
    is_seed: bool
    expansion_hop: int
    provenance: str
    lexical: LexicalScoreBreakdown
    ppr_score: float
    requirement_matches: tuple[tuple[str, float], ...]
    available_tiers: tuple[ContextTier, ...]


@dataclass(frozen=True, slots=True)
class CandidateIntelligenceResult:
    """Complete deterministic output of the Phase 1.5 candidate intelligence pipeline."""

    task_text: str
    task_kind: TaskKind
    requirement_set: RequirementSet
    seed_symbol_ids: tuple[str, ...]
    candidates: tuple[Candidate, ...]
    features: tuple[CandidateFeatureRecord, ...]
    expanded_neighbors: tuple[ExpandedNeighbor, ...]
    ppr_scores: dict[str, float]
    elapsed_seconds: float


def _make_candidate_id(symbol_id: str) -> str:
    return f"cand_{hashlib.sha256(symbol_id.encode()).hexdigest()[:12]}"


def _available_tiers_for(graph: CodeGraph, symbol_id: str) -> tuple[ContextTier, ...]:
    tiers: list[ContextTier] = []
    if graph.get_tier1(symbol_id) is not None:
        tiers.append(ContextTier.TIER_1_SUMMARY)
    if graph.get_tier2(symbol_id) is not None:
        tiers.append(ContextTier.TIER_2_SIGNATURE)
    if graph.get_tier3(symbol_id) is not None:
        tiers.append(ContextTier.TIER_3_FULL_CODE)
    return tuple(tiers) if tiers else (ContextTier.TIER_1_SUMMARY,)


def generate_candidates(
    graph: CodeGraph,
    task_text: str,
    *,
    task_kind: TaskKind = TaskKind.BUG_FIX,
    explicit_constraints: Sequence[str] = (),
    top_k_seeds: int = 10,
    max_expansion_hops: int = 2,
    max_neighbors_per_node: int = 15,
    max_candidates: int = 100,
) -> CandidateIntelligenceResult:
    """Run the complete deterministic Phase 1.5 candidate intelligence pipeline.

    Pipeline:
        Task text → Deterministic Requirement Extraction → BM25/Trigram Lexical Scoring
        → Seed Selection C_0 → Soft-Damped Dependency Expansion → Fixed-Seed PPR
        → Canonical ``Candidate`` & ``CandidateFeatureRecord`` assembly.
    """
    t0 = time.perf_counter()
    req_set = extract_requirements(
        task_text,
        graph,
        explicit_constraints=explicit_constraints,
    )
    lex_scores = score_lexical_relevance(graph, task_text, req_set)
    req_match_map = dict(req_set.symbol_matches)

    # Select initial seed symbols C_0 deterministically.
    ranked_for_seeds: list[tuple[float, float, str]] = []
    for sym in graph.symbols():
        sid = sym.symbol_id
        lex = lex_scores.get(sid)
        lex_val = lex.combined_score if lex is not None else 0.0
        req_pairs = req_match_map.get(sid, ())
        max_req_val = max((sc for _, sc in req_pairs), default=0.0)
        if lex_val > 0.0 or max_req_val > 0.0:
            ranked_for_seeds.append((max_req_val, lex_val, sid))

    ranked_for_seeds.sort(key=lambda t: (-t[0], -t[1], t[2]))
    seeds = tuple(sid for _, _, sid in ranked_for_seeds[:top_k_seeds])

    # Soft-damped dependency expansion from C_0.
    expanded = expand_dependencies(
        graph,
        seeds,
        task_kind=task_kind,
        max_hops=max_expansion_hops,
        max_neighbors_per_node=max_neighbors_per_node,
    )
    expansion_by_sid: dict[str, ExpandedNeighbor] = {en.symbol_id: en for en in expanded}

    # Fixed-seed Personalized PageRank anchored strictly on C_0.
    seed_weights = {
        sid: max(0.1, lex_scores[sid].combined_score if sid in lex_scores else 0.1) for sid in seeds
    }
    ppr_scores = compute_fixed_seed_ppr(
        graph,
        seeds,
        seed_weights=seed_weights,
        task_kind=task_kind,
    )

    # Assemble candidate pool: seeds + expanded neighbors (all referencing real graph symbols).
    pool_sids = list(dict.fromkeys([*seeds, *(en.symbol_id for en in expanded)]))
    seed_set = set(seeds)

    candidate_pairs: list[tuple[Candidate, CandidateFeatureRecord]] = []
    for sid in pool_sids:
        pool_sym = graph.get_symbol(sid)
        if pool_sym is None:
            continue
        lex = lex_scores.get(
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
        avail_tiers = _available_tiers_for(graph, sid)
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

    # Deterministic candidate ordering: seeds first, then combined lexical+PPR, then symbol_id.
    candidate_pairs.sort(
        key=lambda pair: (
            0 if pair[1].is_seed else 1,
            -(pair[0].relevance_score + pair[0].dependency_score),
            pair[0].symbol_id,
        )
    )
    candidate_pairs = candidate_pairs[:max_candidates]

    return CandidateIntelligenceResult(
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
