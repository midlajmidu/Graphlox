"""Provenance extraction, live freshness checks, and relationship records (Stage 1.7.2).

Constructs verified :class:`EvidenceProvenance` and :class:`EdgeRecord` objects strictly
from existing GraphLox graph, file, symbol, span, selection, and optional candidate
intelligence models. Performs zero direct filesystem reads (UDD-1.7-D).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from graphlox.assembly.models import (
    EdgeRecord,
    EvidenceProvenance,
    FreshnessStatus,
)
from graphlox.intelligence.candidates import (
    CandidateFeatureRecord,
    CandidateIntelligenceResult,
)
from graphlox.models import (
    CodeGraph,
    ContextSelection,
    ContextTier,
    Relationship,
    Repository,
    SelectedCandidate,
    SourceFile,
    Symbol,
    SymbolSpan,
    is_valid_sha256,
)
from graphlox.optimization.tokenizer import induced_edges_for_state, render_edge_line

if TYPE_CHECKING:
    from graphlox.interfaces.assembly import SourceHashProvider


class ProvenanceError(ValueError):
    """Raised when ``strict=True`` and invalid or missing evidence prevents provenance creation."""


@dataclass(frozen=True, slots=True)
class ProvenanceIssue:
    """Explicit diagnostic record for missing, corrupted, or unverifiable evidence."""

    symbol_id: str
    issue_kind: str
    message: str


@dataclass(frozen=True, slots=True)
class ProvenanceBuildResult:
    """Complete verified provenance map alongside non-fabricated diagnostic issues."""

    repo_id: str
    provenances: Mapping[str, EvidenceProvenance]
    source_hashes: Mapping[str, str | None]
    issues: tuple[ProvenanceIssue, ...] = ()
    stale_symbol_ids: tuple[str, ...] = ()
    missing_source_symbol_ids: tuple[str, ...] = ()
    verification_failed_symbol_ids: tuple[str, ...] = ()
    skipped_symbol_ids: tuple[str, ...] = ()


def _validate_span_for_symbol(
    sym: Symbol,
    sf: SourceFile,
    span: SymbolSpan | None,
) -> str | None:
    """Return an error description iff *span* conflicts with *sym* or *sf*."""
    if span is None:
        return None
    if span.symbol_id != sym.symbol_id:
        return f"span.symbol_id ({span.symbol_id!r}) != symbol.symbol_id ({sym.symbol_id!r})"
    if span.file_id != sym.file_id:
        return f"span.file_id ({span.file_id!r}) != symbol.file_id ({sym.file_id!r})"
    if sym.span_id is not None and span.span_id != sym.span_id:
        return f"span.span_id ({span.span_id!r}) != symbol.span_id ({sym.span_id!r})"
    if span.source_hash != sf.content_hash:
        return f"span.source_hash ({span.source_hash!r}) != file.content_hash ({sf.content_hash!r})"
    return None


def _evaluate_freshness(
    *,
    repo_id: str,
    relative_path: str,
    indexed_hash: str,
    symbol_id: str,
    hash_provider: SourceHashProvider | None,
    provider_cache: dict[tuple[str, str], tuple[str | None, str | None, str | None]],
) -> tuple[FreshnessStatus, ProvenanceIssue | None]:
    """Compare indexed hash against *hash_provider* without touching disk (UDD-1.7-D).

    ``SNAPSHOT_ONLY`` is reserved strictly for when *hash_provider* is ``None``.
    If a supplied provider fails or returns a malformed digest, this returns
    ``VERIFICATION_FAILED`` alongside an explicit :class:`ProvenanceIssue`.
    """
    if hash_provider is None:
        return FreshnessStatus.SNAPSHOT_ONLY, None

    cache_key = (repo_id, relative_path)
    if cache_key not in provider_cache:
        try:
            live_hash = hash_provider.get_source_hash(repo_id, relative_path)
        except Exception as exc:  # noqa: BLE001 - isolate untrusted provider failures cleanly
            provider_cache[cache_key] = (
                None,
                "hash_provider_error",
                f"hash provider failed: {exc}",
            )
        else:
            if live_hash is not None and not is_valid_sha256(live_hash):
                provider_cache[cache_key] = (
                    None,
                    "hash_provider_invalid_hash",
                    f"hash provider returned malformed SHA-256 digest: {live_hash!r}",
                )
            else:
                provider_cache[cache_key] = (live_hash, None, None)

    live_hash, err_kind, err_msg = provider_cache[cache_key]
    if err_kind is not None and err_msg is not None:
        return (
            FreshnessStatus.VERIFICATION_FAILED,
            ProvenanceIssue(symbol_id=symbol_id, issue_kind=err_kind, message=err_msg),
        )
    if live_hash is None:
        return (
            FreshnessStatus.MISSING_SOURCE,
            ProvenanceIssue(
                symbol_id=symbol_id,
                issue_kind="missing_live_source",
                message=f"Live source missing for {relative_path!r}",
            ),
        )
    if live_hash == indexed_hash:
        return FreshnessStatus.VERIFIED_FRESH, None
    return (
        FreshnessStatus.STALE,
        ProvenanceIssue(
            symbol_id=symbol_id,
            issue_kind="stale_source",
            message=(
                f"Source hash mismatch for {relative_path!r}: "
                f"indexed={indexed_hash[:12]}, live={live_hash[:12]}"
            ),
        ),
    )


def build_evidence_provenance(
    *,
    graph: CodeGraph,
    selected: SelectedCandidate,
    feature: CandidateFeatureRecord | None = None,
    repository: Repository | None = None,
    hash_provider: SourceHashProvider | None = None,
    provider_cache: dict[tuple[str, str], tuple[str | None, str | None, str | None]] | None = None,
    strict: bool = False,
) -> tuple[EvidenceProvenance | None, tuple[ProvenanceIssue, ...]]:
    """Build verified :class:`EvidenceProvenance` for one :class:`SelectedCandidate`.

    Never fabricates missing symbol or source-file identity. Returns ``None`` alongside
    explicit :class:`ProvenanceIssue` records when required graph metadata is missing or
    a Tier-3 selection relies on a corrupted source span (unless ``strict=True``, which
    raises :class:`ProvenanceError`).
    """
    repo_id = repository.repo_id if repository is not None else graph.repo_id
    if repo_id != graph.repo_id:
        raise ValueError(f"Repository repo_id {repo_id!r} != CodeGraph repo_id {graph.repo_id!r}")

    issues: list[ProvenanceIssue] = []
    sid = selected.symbol_id
    sym = graph.get_symbol(sid)
    if sym is None:
        issue = ProvenanceIssue(sid, "missing_symbol", f"Symbol {sid!r} not found in CodeGraph")
        if strict:
            raise ProvenanceError(issue.message)
        return None, (issue,)

    sf = graph.get_source_file(sym.file_id)
    if sf is None:
        issue = ProvenanceIssue(
            sid,
            "missing_source_file",
            f"SourceFile {sym.file_id!r} for symbol {sid!r} not found in CodeGraph",
        )
        if strict:
            raise ProvenanceError(issue.message)
        return None, (issue,)

    if sf.repo_id != repo_id:
        issue = ProvenanceIssue(
            sid,
            "repo_mismatch",
            f"SourceFile repo_id {sf.repo_id!r} != expected {repo_id!r}",
        )
        if strict:
            raise ProvenanceError(issue.message)
        return None, (issue,)

    span = graph.get_span(sid)
    span_err = _validate_span_for_symbol(sym, sf, span)
    start_line: int | None = None
    end_line: int | None = None
    indexed_hash = sf.content_hash

    if span_err is not None:
        issue = ProvenanceIssue(sid, "invalid_source_span", span_err)
        issues.append(issue)
        if strict:
            raise ProvenanceError(span_err)
        if selected.tier == ContextTier.TIER_3_FULL_CODE:
            return None, tuple(issues)
    elif span is not None:
        start_line = span.start_line
        end_line = span.end_line
        indexed_hash = span.source_hash

    # Verify Tier-3 full code integrity when Tier 3 is selected.
    if selected.tier == ContextTier.TIER_3_FULL_CODE:
        t3 = graph.get_tier3(sid)
        if t3 is not None:
            t3_err = _validate_span_for_symbol(sym, sf, t3.span)
            if t3.source_hash != sf.content_hash:
                t3_err = (
                    f"Tier3FullCode source_hash ({t3.source_hash!r}) != "
                    f"file.content_hash ({sf.content_hash!r})"
                )
            elif span is not None and t3.span != span:
                t3_err = f"Tier3FullCode span {t3.span.span_id!r} != graph span {span.span_id!r}"
            if t3_err is not None:
                issue = ProvenanceIssue(sid, "invalid_source_span", t3_err)
                issues.append(issue)
                if strict:
                    raise ProvenanceError(t3_err)
                return None, tuple(issues)

    cache = provider_cache if provider_cache is not None else {}
    freshness, prov_issue = _evaluate_freshness(
        repo_id=repo_id,
        relative_path=sf.relative_path,
        indexed_hash=indexed_hash,
        symbol_id=sid,
        hash_provider=hash_provider,
        provider_cache=cache,
    )
    if prov_issue is not None:
        issues.append(prov_issue)
        if strict and freshness == FreshnessStatus.VERIFICATION_FAILED:
            raise ProvenanceError(prov_issue.message)

    selection_provenance: str | None = feature.provenance if feature is not None else None
    matched_reqs: tuple[str, ...] = (
        tuple(sorted(rid for rid, score in feature.requirement_matches if score > 0.0))
        if feature is not None
        else ()
    )

    provenance = EvidenceProvenance(
        repo_id=repo_id,
        file_id=sf.file_id,
        relative_path=sf.relative_path,
        symbol_id=sym.symbol_id,
        symbol_name=sym.name,
        qualified_name=sym.qualified_name,
        symbol_type=sym.symbol_type,
        selected_tier=selected.tier,
        start_line=start_line,
        end_line=end_line,
        source_hash=indexed_hash,
        freshness_status=freshness,
        selection_provenance=selection_provenance,
        matched_requirement_ids=matched_reqs,
    )
    return provenance, tuple(issues)


def build_selection_provenance(
    *,
    graph: CodeGraph,
    selection: ContextSelection,
    intelligence: CandidateIntelligenceResult | None = None,
    repository: Repository | None = None,
    hash_provider: SourceHashProvider | None = None,
    strict: bool = False,
) -> ProvenanceBuildResult:
    """Extract verified :class:`EvidenceProvenance` for every item in *selection*."""
    repo_id = repository.repo_id if repository is not None else graph.repo_id
    feat_map: Mapping[str, CandidateFeatureRecord] = (
        {f.symbol_id: f for f in intelligence.features} if intelligence is not None else {}
    )
    provider_cache: dict[tuple[str, str], tuple[str | None, str | None, str | None]] = {}

    provenances: dict[str, EvidenceProvenance] = {}
    source_hashes: dict[str, str | None] = {}
    issues: list[ProvenanceIssue] = []
    stale_sids: list[str] = []
    missing_sids: list[str] = []
    failed_sids: list[str] = []
    skipped_sids: list[str] = []

    ordered_selected = sorted(selection.selected_candidates, key=lambda sc: sc.symbol_id)
    for sc in ordered_selected:
        prov, sym_issues = build_evidence_provenance(
            graph=graph,
            selected=sc,
            feature=feat_map.get(sc.symbol_id),
            repository=repository,
            hash_provider=hash_provider,
            provider_cache=provider_cache,
            strict=strict,
        )
        issues.extend(sym_issues)
        if prov is None:
            skipped_sids.append(sc.symbol_id)
            continue
        provenances[sc.symbol_id] = prov
        source_hashes[sc.symbol_id] = prov.source_hash
        if prov.freshness_status == FreshnessStatus.STALE:
            stale_sids.append(sc.symbol_id)
        elif prov.freshness_status == FreshnessStatus.MISSING_SOURCE:
            missing_sids.append(sc.symbol_id)
        elif prov.freshness_status == FreshnessStatus.VERIFICATION_FAILED:
            failed_sids.append(sc.symbol_id)

    return ProvenanceBuildResult(
        repo_id=repo_id,
        provenances=provenances,
        source_hashes=source_hashes,
        issues=tuple(issues),
        stale_symbol_ids=tuple(sorted(stale_sids)),
        missing_source_symbol_ids=tuple(sorted(missing_sids)),
        verification_failed_symbol_ids=tuple(sorted(failed_sids)),
        skipped_symbol_ids=tuple(sorted(skipped_sids)),
    )


def build_edge_records(
    graph: CodeGraph,
    state: Mapping[str, ContextTier],
) -> tuple[EdgeRecord, ...]:
    """Build deduplicated canonical :class:`EdgeRecord` items for the selected graph state.

    Reuses :func:`induced_edges_for_state` and :func:`render_edge_line` so that rendered
    edge lines and structured edge records are guaranteed to match with zero duplicates.
    """
    raw_edges: Sequence[Relationship] = induced_edges_for_state(graph, state)
    seen_rendered: set[str] = set()
    records: list[EdgeRecord] = []
    for rel in raw_edges:
        line = render_edge_line(rel)
        if line in seen_rendered:
            continue
        seen_rendered.add(line)
        records.append(
            EdgeRecord(
                source_symbol_id=rel.source_symbol_id,
                target_symbol_id=rel.target_symbol_id,
                relation_type=rel.relation_type,
                confidence_level=rel.confidence_level,
                resolution_status=rel.resolution_status,
                provenance=rel.provenance,
                source_location=rel.source_location,
            )
        )
    return tuple(
        sorted(
            records,
            key=lambda e: (
                e.source_symbol_id,
                e.relation_type.value,
                e.target_symbol_id,
                e.source_location or "",
            ),
        )
    )
