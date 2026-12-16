"""Unit tests for Phase 1.7 Stage 1.7.2 provenance builder and FRESH_RENDER renderer."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from graphlox.assembly import (
    BUDGET_TOO_SMALL_MARKER,
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    FreshContextAssembler,
    FreshnessStatus,
    ProvenanceError,
    assemble_fresh_context,
    build_edge_records,
    build_selection_provenance,
    render_assembled_context,
)
from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import TaskKind, generate_candidates
from graphlox.interfaces import ContextAssemblerInterface, SourceHashProvider
from graphlox.models import (
    CodeGraph,
    ContextSelection,
    ContextTier,
    OmittedDependency,
    Relationship,
    RelationshipType,
    Repository,
    ResolutionStatus,
    SelectedCandidate,
    SourceFile,
    Symbol,
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)
from graphlox.optimization import ADCOOptimizer, TiktokenTokenizer

FIXTURE_REPO = (
    Path(__file__).resolve().parents[2] / "fixtures" / "python_repositories" / "sample_repo"
)
HASH_A = hashlib.sha256(b"file-a").hexdigest()
HASH_B = hashlib.sha256(b"file-b").hexdigest()
HASH_OTHER = hashlib.sha256(b"modified-file-a").hexdigest()


def _build_two_file_graph() -> tuple[CodeGraph, Symbol, Symbol, Symbol, Symbol]:
    """Create deterministic graph across b_util.py and a_main.py with edges and spans."""
    g = CodeGraph(repo_id="repo_stage2")
    sf_a = SourceFile.create("repo_stage2", "pkg\\a_main.py", "python", HASH_A, size_bytes=300)
    sf_b = SourceFile.create("repo_stage2", "pkg/b_util.py", "python", HASH_B, size_bytes=200)
    g.add_source_file(sf_a)
    g.add_source_file(sf_b)

    sym_main = Symbol.create(
        "run_main",
        SymbolType.FUNCTION,
        sf_a.file_id,
        "python",
        qualified_name="pkg.a_main.run_main",
    )
    sym_top = Symbol.create(
        "top_helper",
        SymbolType.FUNCTION,
        sf_a.file_id,
        "python",
        qualified_name="pkg.a_main.top_helper",
    )
    sym_util = Symbol.create(
        "format_value",
        SymbolType.FUNCTION,
        sf_b.file_id,
        "python",
        qualified_name="pkg.b_util.format_value",
    )
    sym_unselected = Symbol.create(
        "secret_unselected",
        SymbolType.FUNCTION,
        sf_b.file_id,
        "python",
        qualified_name="pkg.b_util.secret_unselected",
    )

    for s in (sym_main, sym_top, sym_util, sym_unselected):
        g.add_symbol(s)

    sp_top = SymbolSpan(
        f"sp_{sym_top.symbol_id}", sym_top.symbol_id, sf_a.file_id, 1, 4, 0, 40, HASH_A, "python"
    )
    sp_main = SymbolSpan(
        f"sp_{sym_main.symbol_id}",
        sym_main.symbol_id,
        sf_a.file_id,
        6,
        12,
        42,
        120,
        HASH_A,
        "python",
    )
    sp_util = SymbolSpan(
        f"sp_{sym_util.symbol_id}", sym_util.symbol_id, sf_b.file_id, 1, 5, 0, 50, HASH_B, "python"
    )
    sp_unsel = SymbolSpan(
        f"sp_{sym_unselected.symbol_id}",
        sym_unselected.symbol_id,
        sf_b.file_id,
        7,
        10,
        52,
        95,
        HASH_B,
        "python",
    )
    for sp in (sp_top, sp_main, sp_util, sp_unsel):
        g.add_span(sp)

    g.add_tier1(
        Tier1Summary(
            sym_top.symbol_id,
            SymbolType.FUNCTION,
            "top_helper",
            "pkg/a_main.py",
            "L1-L4",
            "SUMMARY_TOP",
        )
    )
    g.add_tier2(
        Tier2Signature(sym_top.symbol_id, sp_top.span_id, "def top_helper(v: str) -> str: ...")
    )
    g.add_tier3(
        Tier3FullCode(
            sym_top.symbol_id,
            sp_top,
            HASH_A,
            content="def top_helper(v: str) -> str:\n    return v.strip()\n",
        )
    )

    g.add_tier1(
        Tier1Summary(
            sym_main.symbol_id,
            SymbolType.FUNCTION,
            "run_main",
            "pkg/a_main.py",
            "L6-L12",
            "SUMMARY_MAIN",
        )
    )
    g.add_tier2(
        Tier2Signature(sym_main.symbol_id, sp_main.span_id, "def run_main(x: str) -> str: ...")
    )
    g.add_tier3(
        Tier3FullCode(
            sym_main.symbol_id,
            sp_main,
            HASH_A,
            content=(
                "def run_main(x: str) -> str:\n"
                "    BODY_MARKER_MAIN = format_value(x)\n"
                "    return BODY_MARKER_MAIN\n"
            ),
        )
    )

    g.add_tier1(
        Tier1Summary(
            sym_util.symbol_id,
            SymbolType.FUNCTION,
            "format_value",
            "pkg/b_util.py",
            "L1-L5",
            "SUMMARY_UTIL",
        )
    )
    g.add_tier2(
        Tier2Signature(sym_util.symbol_id, sp_util.span_id, "def format_value(s: str) -> str: ...")
    )
    g.add_tier3(
        Tier3FullCode(
            sym_util.symbol_id,
            sp_util,
            HASH_B,
            content=(
                "def format_value(s: str) -> str:\n"
                "    BODY_MARKER_UTIL = s.upper()\n"
                "    return BODY_MARKER_UTIL\n"
            ),
        )
    )

    g.add_tier3(
        Tier3FullCode(
            sym_unselected.symbol_id,
            sp_unsel,
            HASH_B,
            content=(
                "def secret_unselected():\n"
                "    UNSELECTED_SECRET_MARKER = 999\n"
                "    return UNSELECTED_SECRET_MARKER\n"
            ),
        )
    )

    # Same call rendered identically via distinct evidence -> build_edge_records must deduplicate!
    g.add_relationship(
        Relationship(
            sym_main.symbol_id,
            sym_util.symbol_id,
            RelationshipType.CALLS,
            "ast",
            evidence="format_value(x)",
            source_location="pkg/a_main.py:7",
        )
    )
    g.add_relationship(
        Relationship(
            sym_main.symbol_id,
            sym_util.symbol_id,
            RelationshipType.CALLS,
            "ast",
            evidence="format_value(y)",
            source_location="pkg/a_main.py:7",
        )
    )
    # Unresolved edge & edge to unselected node must NOT appear.
    g.add_relationship(
        Relationship(
            sym_main.symbol_id,
            "unresolved::external.fn",
            RelationshipType.CALLS,
            "ast",
            resolution_status=ResolutionStatus.UNRESOLVED,
        )
    )
    g.add_relationship(
        Relationship(
            sym_main.symbol_id,
            sym_unselected.symbol_id,
            RelationshipType.CALLS,
            "ast",
            source_location="pkg/a_main.py:9",
        )
    )
    return g, sym_main, sym_top, sym_util, sym_unselected


def test_provenance_freshness_variants_and_error_handling() -> None:
    g, sym_main, sym_top, sym_util, _ = _build_two_file_graph()
    repo = Repository(repo_id="repo_stage2", root_path="/tmp/repo_stage2")
    sel = ContextSelection(
        token_budget=800,
        estimated_token_cost=100,
        selected_candidates=(
            SelectedCandidate("c1", sym_main.symbol_id, ContextTier.TIER_3_FULL_CODE, 40),
            SelectedCandidate("c2", sym_util.symbol_id, ContextTier.TIER_2_SIGNATURE, 20),
            SelectedCandidate("c3", sym_top.symbol_id, ContextTier.TIER_1_SUMMARY, 10),
        ),
        matchable_coverage=0.8,
        total_coverage=0.8,
    )

    # 1. No SourceHashProvider -> SNAPSHOT_ONLY everywhere, path normalized to POSIX.
    snap = build_selection_provenance(graph=g, selection=sel, repository=repo)
    assert snap.issues == ()
    p_main = snap.provenances[sym_main.symbol_id]
    assert p_main.repo_id == "repo_stage2"
    assert p_main.relative_path == "pkg/a_main.py"
    assert p_main.qualified_name == "pkg.a_main.run_main"
    assert p_main.start_line == 6 and p_main.end_line == 12
    assert p_main.source_hash == HASH_A
    assert p_main.freshness_status == FreshnessStatus.SNAPSHOT_ONLY
    assert p_main.selection_provenance is None
    assert p_main.matched_requirement_ids == ()

    # Repository repo_id mismatch raises ValueError immediately.
    with pytest.raises(ValueError, match="repo_id"):
        build_selection_provenance(
            graph=g,
            selection=sel,
            repository=Repository(repo_id="wrong_repo", root_path="/tmp/wrong"),
        )

    # 2. Live provider: VERIFIED_FRESH for b_util.py, STALE for a_main.py.
    class _MixedHashProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id
            if relative_path == "pkg/a_main.py":
                return HASH_OTHER
            if relative_path == "pkg/b_util.py":
                return HASH_B
            return None

    provider_mixed = _MixedHashProvider()
    assert isinstance(provider_mixed, SourceHashProvider)
    res_mixed = build_selection_provenance(graph=g, selection=sel, hash_provider=provider_mixed)
    assert (
        res_mixed.provenances[sym_util.symbol_id].freshness_status == FreshnessStatus.VERIFIED_FRESH
    )
    assert res_mixed.provenances[sym_main.symbol_id].freshness_status == FreshnessStatus.STALE
    assert set(res_mixed.stale_symbol_ids) == {sym_main.symbol_id, sym_top.symbol_id}

    # 3. Missing live file (None) -> MISSING_SOURCE.
    class _NoneProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id, relative_path
            return None

    res_missing_live = build_selection_provenance(
        graph=g, selection=sel, hash_provider=_NoneProvider()
    )
    assert (
        res_missing_live.provenances[sym_main.symbol_id].freshness_status
        == FreshnessStatus.MISSING_SOURCE
    )
    assert sym_main.symbol_id in res_missing_live.missing_source_symbol_ids

    # 4. Failing / malformed hash provider produces VERIFICATION_FAILED (never SNAPSHOT_ONLY).
    class _BrokenProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            if relative_path == "pkg/a_main.py":
                raise RuntimeError("disk offline")
            return "not-a-valid-sha256"

    res_err = build_selection_provenance(graph=g, selection=sel, hash_provider=_BrokenProvider())
    assert (
        res_err.provenances[sym_main.symbol_id].freshness_status
        == FreshnessStatus.VERIFICATION_FAILED
    )
    assert (
        res_err.provenances[sym_util.symbol_id].freshness_status
        == FreshnessStatus.VERIFICATION_FAILED
    )
    assert set(res_err.verification_failed_symbol_ids) == {
        sym_main.symbol_id,
        sym_top.symbol_id,
        sym_util.symbol_id,
    }
    issue_kinds = {i.symbol_id: i.issue_kind for i in res_err.issues}
    assert issue_kinds[sym_main.symbol_id] == "hash_provider_error"
    assert issue_kinds[sym_util.symbol_id] == "hash_provider_invalid_hash"
    with pytest.raises(ProvenanceError, match="hash provider"):
        build_selection_provenance(
            graph=g, selection=sel, hash_provider=_BrokenProvider(), strict=True
        )


def test_provenance_rejects_missing_symbol_missing_file_and_invalid_spans() -> None:
    g, sym_main, sym_top, _, _ = _build_two_file_graph()
    # Add symbol whose file_id does not exist in graph.
    orphan = Symbol.create("orphan_fn", SymbolType.FUNCTION, "file_nonexistent", "python")
    g.add_symbol(orphan)

    # Corrupt span for sym_top: file_id points to sf_b (different from sym_top.file_id).
    other_file_id = g.source_files()[1].file_id
    bad_span = SymbolSpan(
        "sp_corrupt", sym_top.symbol_id, other_file_id, 1, 2, 0, 10, HASH_B, "python"
    )
    g.add_span(bad_span)

    sel = ContextSelection(
        token_budget=500,
        estimated_token_cost=50,
        selected_candidates=(
            SelectedCandidate("c_miss", "sym_does_not_exist", ContextTier.TIER_1_SUMMARY, 5),
            SelectedCandidate("c_orphan", orphan.symbol_id, ContextTier.TIER_1_SUMMARY, 5),
            SelectedCandidate("c_bad_t3", sym_top.symbol_id, ContextTier.TIER_3_FULL_CODE, 20),
            SelectedCandidate("c_ok", sym_main.symbol_id, ContextTier.TIER_1_SUMMARY, 10),
        ),
        matchable_coverage=0.5,
        total_coverage=0.5,
    )

    res = build_selection_provenance(graph=g, selection=sel, strict=False)
    kinds = {i.symbol_id: i.issue_kind for i in res.issues}
    assert kinds["sym_does_not_exist"] == "missing_symbol"
    assert kinds[orphan.symbol_id] == "missing_source_file"
    assert kinds[sym_top.symbol_id] == "invalid_source_span"
    # Never fabricates provenance for skipped invalid entries; valid entry survives.
    assert set(res.skipped_symbol_ids) == {
        "sym_does_not_exist",
        orphan.symbol_id,
        sym_top.symbol_id,
    }
    assert set(res.provenances) == {sym_main.symbol_id}

    with pytest.raises(ProvenanceError):
        build_selection_provenance(graph=g, selection=sel, strict=True)


def test_fresh_render_tiers_ordering_edges_notices_and_determinism() -> None:
    g, sym_main, sym_top, sym_util, _ = _build_two_file_graph()
    sel_a = ContextSelection(
        token_budget=800,
        estimated_token_cost=120,
        selected_candidates=(
            SelectedCandidate("c_util", sym_util.symbol_id, ContextTier.TIER_2_SIGNATURE, 20),
            SelectedCandidate("c_main", sym_main.symbol_id, ContextTier.TIER_3_FULL_CODE, 50),
            SelectedCandidate("c_top", sym_top.symbol_id, ContextTier.TIER_1_SUMMARY, 10),
        ),
        matchable_coverage=0.85,
        total_coverage=0.70,
        unresolved_explicit_requirements=("missing_req_b", "missing_req_a"),
        omitted_dependencies=(OmittedDependency(sym_main.symbol_id, "ext_dep", "budget"),),
    )
    # Reversed candidate order & unresolved list order -> byte-identical output!
    sel_b = ContextSelection(
        token_budget=800,
        estimated_token_cost=120,
        selected_candidates=tuple(reversed(sel_a.selected_candidates)),
        matchable_coverage=0.85,
        total_coverage=0.70,
        unresolved_explicit_requirements=("missing_req_a", "missing_req_b"),
        omitted_dependencies=sel_a.omitted_dependencies,
    )

    cfg = AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=800)
    r1 = assemble_fresh_context(g, sel_a, cfg)
    r2 = assemble_fresh_context(g, sel_b, cfg)
    assert r1.rendered_text == r2.rendered_text
    assert r1.context.to_json() == r2.context.to_json()

    # Strict tier fidelity:
    # - sym_top at Tier 1 -> summary only, NO signature/body
    assert "SUMMARY_TOP" in r1.rendered_text
    assert "def top_helper" not in r1.rendered_text
    # - sym_util at Tier 2 -> signature only, NO body
    assert "def format_value(s: str) -> str: ..." in r1.rendered_text
    assert "BODY_MARKER_UTIL" not in r1.rendered_text
    # - sym_main at Tier 3 -> full code included
    assert "BODY_MARKER_MAIN" in r1.rendered_text
    # - unselected symbol body NEVER leaked
    assert "UNSELECTED_SECRET_MARKER" not in r1.rendered_text

    # Canonical order: banner -> notices -> a_main -> b_util -> Preserved Dependencies
    txt = r1.rendered_text
    idx_banner = txt.index("# GraphLox Selected Context | repo=repo_stage2")
    idx_notice = txt.index("[UNRESOLVED_EXPLICIT_REQUIREMENT: missing_req_a")
    idx_top = txt.index("SUMMARY_TOP")
    idx_main = txt.index("BODY_MARKER_MAIN")
    idx_util = txt.index("def format_value(s: str) -> str: ...")
    idx_edges = txt.index("# Preserved Dependencies")
    assert idx_banner < idx_notice < idx_top < idx_main < idx_util < idx_edges

    # Out-of-band rejected omissions remain metadata-only, NOT injected into rendered text.
    assert "[DEPENDENCY_OMITTED:" not in txt
    assert r1.context.out_of_band_omitted_dependencies == sel_a.omitted_dependencies

    # Induced edges deduplicated cleanly, unresolved & unselected targets excluded.
    assert len(r1.context.edges) == 1
    assert txt.count(f"EDGE {sym_main.symbol_id} --calls") == 1
    assert "unresolved::external.fn" not in txt
    assert len(build_edge_records(g, {sym_main.symbol_id: ContextTier.TIER_3_FULL_CODE})) == 0

    # Round-trip JSON + re-render produces byte-identical text!
    rehydrated = AssembledContext.from_json(r1.context.to_json())
    assert rehydrated == r1.context
    assert render_assembled_context(rehydrated, g) == r1.rendered_text

    # Exact token accounting matches authoritative tokenizer.
    tok = TiktokenTokenizer()
    assert r1.context.total_tokens == tok.count_rendered_context(r1.rendered_text)
    assert r1.context.total_tokens <= 800


def test_fresh_render_budget_fallback_extreme_tight_and_mode_rejection() -> None:
    g, sym_main, sym_top, sym_util, _ = _build_two_file_graph()
    # sym_main calls sym_util -> sym_util is a mandatory 1-hop dep of sym_main at Tier 3.
    sel = ContextSelection(
        token_budget=500,
        estimated_token_cost=120,
        selected_candidates=(
            SelectedCandidate("c_main", sym_main.symbol_id, ContextTier.TIER_3_FULL_CODE, 60),
            SelectedCandidate("c_util", sym_util.symbol_id, ContextTier.TIER_2_SIGNATURE, 25),
            SelectedCandidate("c_top", sym_top.symbol_id, ContextTier.TIER_1_SUMMARY, 10),
        ),
        matchable_coverage=0.9,
        total_coverage=0.9,
    )

    tok = TiktokenTokenizer()
    # Tight budget triggers fallback while obeying exact Tok(Render) <= token_budget.
    for tight_budget in (100, 75, 45, 10, 2):
        res = assemble_fresh_context(
            g,
            sel,
            AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=tight_budget),
            seed_ids={sym_main.symbol_id},
            tokenizer=tok,
        )
        assert res.context.total_tokens == tok.count_rendered_context(res.rendered_text)
        assert res.context.total_tokens <= tight_budget
        # If sym_main kept Tier 3 without sym_util, in-band OmittedDependency must be recorded.
        if any(
            b.symbol_id == sym_main.symbol_id and b.tier == ContextTier.TIER_3_FULL_CODE
            for b in res.context.dynamic_zone.blocks
        ) and not any(b.symbol_id == sym_util.symbol_id for b in res.context.dynamic_zone.blocks):
            assert len(res.context.in_band_omitted_dependencies) == 1
            assert "[DEPENDENCY_OMITTED:" in res.rendered_text

    # Budget=10 fits [BUDGET_TOO_SMALL] marker; Budget=2 fits only empty string.
    res_10 = assemble_fresh_context(
        g, sel, AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=10), tokenizer=tok
    )
    assert res_10.rendered_text == BUDGET_TOO_SMALL_MARKER
    res_2 = assemble_fresh_context(
        g, sel, AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=2), tokenizer=tok
    )
    assert res_2.rendered_text == "" and res_2.context.total_tokens == 0

    # ContextAssemblerInterface conformance & explicit rejection of TWO_ZONE_APPEND_ONLY.
    assembler = FreshContextAssembler(tokenizer=tok)
    assert isinstance(assembler, ContextAssemblerInterface)
    assembled_ctx = assembler.assemble(
        g, sel, AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=500)
    )
    assert assembled_ctx.assembly_mode == AssemblyMode.FRESH_RENDER

    with pytest.raises(NotImplementedError, match="TWO_ZONE_APPEND_ONLY"):
        assembler.assemble(
            g,
            sel,
            AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=500),
        )


def test_end_to_end_stage_1_7_2_with_sample_repo_pipeline() -> None:
    graph = build_code_graph(
        extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True)
    )
    intel = generate_candidates(
        graph,
        "Fix `AuthService.verify` in pkg/service.py when calling `normalize_token`",
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=["missing_constraint_abc"],
    )
    adco_res = ADCOOptimizer().optimize(graph, intel, token_budget=400)
    fresh = assemble_fresh_context(
        graph,
        adco_res.selection,
        AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=400),
        intelligence=intel,
    )
    assert fresh.context.within_budget
    assert fresh.context.total_tokens <= 400
    assert not fresh.context.all_explicit_requirements_resolved
    assert fresh.context.total_coverage < 1.0
    assert "[UNRESOLVED_EXPLICIT_REQUIREMENT: missing_constraint_abc" in fresh.rendered_text
    # Enriched candidate provenance + requirement match IDs preserved on non-dependency blocks.
    assert any(
        b.provenance.selection_provenance is not None and b.provenance.matched_requirement_ids
        for b in fresh.context.dynamic_zone.blocks
    )
    assert render_assembled_context(AssembledContext.from_json(fresh.context.to_json()), graph) == (
        fresh.rendered_text
    )


def test_stale_missing_and_verification_failed_evidence_never_silently_rendered() -> None:
    """STALE, MISSING_SOURCE, and VERIFICATION_FAILED are excluded across all tiers."""
    g, sym_main, sym_top, sym_util, _ = _build_two_file_graph()
    tok = TiktokenTokenizer()
    sel = ContextSelection(
        token_budget=800,
        estimated_token_cost=100,
        selected_candidates=(
            SelectedCandidate("c_main", sym_main.symbol_id, ContextTier.TIER_3_FULL_CODE, 50),
            SelectedCandidate("c_top", sym_top.symbol_id, ContextTier.TIER_1_SUMMARY, 10),
            SelectedCandidate("c_util", sym_util.symbol_id, ContextTier.TIER_2_SIGNATURE, 20),
        ),
        matchable_coverage=0.9,
        total_coverage=0.9,
    )
    cfg = AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=800)

    # 1. Stale a_main.py (T3 sym_main + T1 sym_top) vs fresh b_util.py (T2 sym_util):
    #    Both T3 and T1 stale blocks are excluded; fresh T2 sym_util renders cleanly.
    class _StaleMainProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id
            return HASH_OTHER if relative_path == "pkg/a_main.py" else HASH_B

    res_stale = assemble_fresh_context(
        g, sel, cfg, hash_provider=_StaleMainProvider(), tokenizer=tok
    )
    assert "BODY_MARKER_MAIN" not in res_stale.rendered_text
    assert "SUMMARY_TOP" not in res_stale.rendered_text
    assert "def format_value(s: str) -> str: ..." in res_stale.rendered_text
    assert [b.symbol_id for b in res_stale.context.dynamic_zone.blocks] == [sym_util.symbol_id]
    assert set(res_stale.excluded_symbol_ids) == {sym_main.symbol_id, sym_top.symbol_id}
    assert (
        f"[STALE_EVIDENCE_EXCLUDED: pkg/a_main.py ({sym_main.symbol_id})]"
        in res_stale.rendered_text
    )
    assert (
        f"[STALE_EVIDENCE_EXCLUDED: pkg/a_main.py ({sym_top.symbol_id})]" in res_stale.rendered_text
    )
    assert res_stale.context.total_tokens == tok.count_rendered_context(res_stale.rendered_text)

    # 2. Stale mandatory dependency (b_util.py stale while a_main.py is fresh T3):
    #    T2 sym_util is excluded AND explicit OmittedDependency(sym_main -> sym_util, stale_source)
    #    is emitted in-band and in structured metadata!
    class _StaleUtilProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id
            return HASH_A if relative_path == "pkg/a_main.py" else HASH_OTHER

    res_dep = assemble_fresh_context(g, sel, cfg, hash_provider=_StaleUtilProvider(), tokenizer=tok)
    assert "def format_value(s: str) -> str: ..." not in res_dep.rendered_text
    assert "BODY_MARKER_MAIN" in res_dep.rendered_text
    assert res_dep.excluded_symbol_ids == (sym_util.symbol_id,)
    assert res_dep.context.in_band_omitted_dependencies == (
        OmittedDependency(sym_main.symbol_id, sym_util.symbol_id, "stale_source"),
    )
    assert f"[DEPENDENCY_OMITTED: {sym_main.symbol_id} -> {sym_util.symbol_id} (stale_source)]" in (
        res_dep.rendered_text
    )
    assert res_dep.context.total_tokens == tok.count_rendered_context(res_dep.rendered_text)

    # 3. Missing live source (None) excludes affected blocks + reports mandatory dep omission.
    class _MissingUtilProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id
            return HASH_A if relative_path == "pkg/a_main.py" else None

    res_miss = assemble_fresh_context(
        g, sel, cfg, hash_provider=_MissingUtilProvider(), tokenizer=tok
    )
    assert "def format_value" not in res_miss.rendered_text
    assert res_miss.excluded_symbol_ids == (sym_util.symbol_id,)
    assert (
        f"[MISSING_SOURCE_EXCLUDED: pkg/b_util.py ({sym_util.symbol_id})]" in res_miss.rendered_text
    )
    assert res_miss.context.in_band_omitted_dependencies == (
        OmittedDependency(sym_main.symbol_id, sym_util.symbol_id, "missing_live_source"),
    )
    assert res_miss.context.total_tokens == tok.count_rendered_context(res_miss.rendered_text)

    # 4. Provider exception & malformed digest produce VERIFICATION_FAILED and exclude blocks
    #    (never confused with SNAPSHOT_ONLY when hash_provider is None!).
    class _FailingProvider:
        def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
            del repo_id
            if relative_path == "pkg/a_main.py":
                raise OSError("io failure")
            return "bad-hash-123"

    res_fail = assemble_fresh_context(g, sel, cfg, hash_provider=_FailingProvider(), tokenizer=tok)
    assert res_fail.context.dynamic_zone.blocks == ()
    assert set(res_fail.excluded_symbol_ids) == {
        sym_main.symbol_id,
        sym_top.symbol_id,
        sym_util.symbol_id,
    }
    assert f"[VERIFICATION_FAILED_EXCLUDED: pkg/a_main.py ({sym_main.symbol_id})]" in (
        res_fail.rendered_text
    )
    assert f"[VERIFICATION_FAILED_EXCLUDED: pkg/b_util.py ({sym_util.symbol_id})]" in (
        res_fail.rendered_text
    )
    assert res_fail.context.total_tokens == tok.count_rendered_context(res_fail.rendered_text)

    # 5. No provider supplied -> SNAPSHOT_ONLY remains eligible and clearly marked SNAPSHOT_ONLY.
    res_snap = assemble_fresh_context(g, sel, cfg, hash_provider=None, tokenizer=tok)
    assert len(res_snap.context.dynamic_zone.blocks) == 3
    assert all(
        b.provenance.freshness_status == FreshnessStatus.SNAPSHOT_ONLY
        for b in res_snap.context.dynamic_zone.blocks
    )
    assert res_snap.excluded_symbol_ids == ()
    assert res_snap.context.total_tokens == tok.count_rendered_context(res_snap.rendered_text)
