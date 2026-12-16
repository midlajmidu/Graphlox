"""Comprehensive Phase 1.7.3–1.7.6 tests for UDD-1 Two-Zone assembly, budgets, and hardening."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from graphlox.assembly import (
    BUDGET_TOO_SMALL_MARKER,
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    ContextAssembler,
    DeltaEventKind,
    SessionAssemblyState,
    SessionStateError,
    acknowledge_delivery,
    create_session_state,
    render_any_assembled_context,
    restore_or_reset_session_state,
    restore_session_state,
)
from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import TaskKind, generate_candidates
from graphlox.interfaces import ContextAssemblerInterface
from graphlox.models import (
    CodeGraph,
    ContextSelection,
    ContextTier,
    Relationship,
    RelationshipType,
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


def _make_graph(
    *,
    repo_id: str = "repo_tz",
    body_a: str = "def fn_a(x: int) -> int:\n    return fn_b(x) + 1\n",
    body_b: str = "def fn_b(y: int) -> int:\n    return y * 2\n",
    include_c: bool = True,
    body_c: str = "def fn_c(z: str) -> str:\n    return f'héllo-{z}'\r\n",
) -> tuple[CodeGraph, str, str, str | None, str, str]:
    ha = hashlib.sha256(body_a.encode("utf-8")).hexdigest()
    hb = hashlib.sha256(body_b.encode("utf-8")).hexdigest()
    g = CodeGraph(repo_id=repo_id)
    sfa = SourceFile.create(repo_id, "pkg/a.py", "python", ha, size_bytes=len(body_a))
    sfb = SourceFile.create(repo_id, "pkg/b.py", "python", hb, size_bytes=len(body_b))
    g.add_source_file(sfa)
    g.add_source_file(sfb)

    sa = Symbol.create(
        "fn_a", SymbolType.FUNCTION, sfa.file_id, "python", qualified_name="pkg.a.fn_a"
    )
    sb = Symbol.create(
        "fn_b", SymbolType.FUNCTION, sfb.file_id, "python", qualified_name="pkg.b.fn_b"
    )
    g.add_symbol(sa)
    g.add_symbol(sb)

    spa = SymbolSpan(
        f"sp_{sa.symbol_id}", sa.symbol_id, sfa.file_id, 1, 2, 0, len(body_a), ha, "python"
    )
    spb = SymbolSpan(
        f"sp_{sb.symbol_id}", sb.symbol_id, sfb.file_id, 1, 2, 0, len(body_b), hb, "python"
    )
    g.add_span(spa)
    g.add_span(spb)

    g.add_tier1(
        Tier1Summary(sa.symbol_id, SymbolType.FUNCTION, "fn_a", "pkg/a.py", "L1-L2", "fn_a")
    )
    g.add_tier2(Tier2Signature(sa.symbol_id, spa.span_id, "def fn_a(x: int) -> int: ..."))
    g.add_tier3(Tier3FullCode(sa.symbol_id, spa, ha, content=body_a))

    g.add_tier1(
        Tier1Summary(sb.symbol_id, SymbolType.FUNCTION, "fn_b", "pkg/b.py", "L1-L2", "fn_b")
    )
    g.add_tier2(Tier2Signature(sb.symbol_id, spb.span_id, "def fn_b(y: int) -> int: ..."))
    g.add_tier3(Tier3FullCode(sb.symbol_id, spb, hb, content=body_b))

    g.add_relationship(Relationship(sa.symbol_id, sb.symbol_id, RelationshipType.CALLS, "ast"))

    sc_id: str | None = None
    if include_c:
        hc = hashlib.sha256(body_c.encode("utf-8")).hexdigest()
        sfc = SourceFile.create(
            repo_id, "pkg\\c_uni.py", "python", hc, size_bytes=len(body_c.encode())
        )
        g.add_source_file(sfc)
        sc = Symbol.create(
            "fn_c", SymbolType.FUNCTION, sfc.file_id, "python", qualified_name="pkg.c_uni.fn_c"
        )
        g.add_symbol(sc)
        spc = SymbolSpan(
            f"sp_{sc.symbol_id}",
            sc.symbol_id,
            sfc.file_id,
            1,
            2,
            0,
            len(body_c.encode()),
            hc,
            "python",
        )
        g.add_span(spc)
        g.add_tier1(
            Tier1Summary(sc.symbol_id, SymbolType.FUNCTION, "fn_c", "pkg/c_uni.py", "L1-L2", "fn_c")
        )
        g.add_tier2(Tier2Signature(sc.symbol_id, spc.span_id, "def fn_c(z: str) -> str: ..."))
        g.add_tier3(Tier3FullCode(sc.symbol_id, spc, hc, content=body_c))
        sc_id = sc.symbol_id

    return g, sa.symbol_id, sb.symbol_id, sc_id, ha, hb


def test_two_zone_delivery_ack_prefix_stability_and_append_only_tier_upgrade() -> None:
    """Verify UDD-1 delivery ack, byte-identical Zone 1 prefix, and UDD-1.7-A tier upgrade."""
    g, sa, sb, sc, _, _ = _make_graph()
    assert sc is not None
    tok = TiktokenTokenizer()
    asm = ContextAssembler(tokenizer=tok)
    assert isinstance(asm, ContextAssemblerInterface)

    cfg = AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=600)
    sess0 = create_session_state("sess_multi", g.repo_id)

    sel1 = ContextSelection(
        token_budget=600,
        estimated_token_cost=60,
        selected_candidates=(
            SelectedCandidate("c_a", sa, ContextTier.TIER_2_SIGNATURE, 20),
            SelectedCandidate("c_b", sb, ContextTier.TIER_1_SUMMARY, 10),
        ),
        matchable_coverage=0.6,
        total_coverage=0.6,
    )

    # Turn 1: No prior delivery -> Zone 1 empty, both blocks in Zone 2.
    t1 = asm.assemble_turn(g, sel1, cfg, session_state=sess0)
    assert t1.context.stable_zone.blocks == ()
    assert len(t1.context.dynamic_zone.blocks) == 2
    assert t1.context.total_tokens == tok.count_rendered_context(t1.rendered_text)

    # Without explicit acknowledge_delivery, Turn 2 STILL sees empty Zone 1!
    t1_unacked = asm.assemble_turn(g, sel1, cfg, session_state=t1.session_state)
    assert t1_unacked.context.stable_zone.blocks == ()

    # Explicit delivery acknowledgment promotes Turn 1 blocks to Zone 1!
    assert t1.session_state is not None
    sess1 = asm.acknowledge_delivery(t1.session_state, t1.context)
    assert sess1.delivered_to_model is True
    assert len(sess1.stable_prefix.blocks) == 2
    assert restore_session_state(sess1.to_json()) == sess1

    # Turn 2: Same selection + add fn_c + UPGRADE fn_a (Tier 2 -> Tier 3) [UDD-1.7-A]!
    sel2 = ContextSelection(
        token_budget=600,
        estimated_token_cost=120,
        selected_candidates=(
            SelectedCandidate("c_a", sa, ContextTier.TIER_3_FULL_CODE, 40),
            SelectedCandidate("c_b", sb, ContextTier.TIER_1_SUMMARY, 10),
            SelectedCandidate("c_c", sc, ContextTier.TIER_2_SIGNATURE, 20),
        ),
        matchable_coverage=0.9,
        total_coverage=0.9,
        unresolved_explicit_requirements=("missing_constraint_z",),
    )
    t2 = asm.assemble_turn(g, sel2, cfg, session_state=sess1)
    assert t2.context.turn_index == 2
    assert t2.context.context_epoch == 1
    # Zone 1 retains exact Turn 1 blocks untouched (fn_a@T2, fn_b@T1)!
    assert t2.context.stable_zone.content_hash == sess1.stable_prefix.content_hash
    # Zone 2 has upgraded fn_a@T3 (superseding) + added fn_c@T2; fn_b is NOT duplicated.
    z2_by_sid = {b.symbol_id: b for b in t2.context.dynamic_zone.blocks}
    assert set(z2_by_sid) == {sa, sc}
    assert z2_by_sid[sa].is_superseding
    assert z2_by_sid[sa].supersedes_tier == ContextTier.TIER_2_SIGNATURE
    assert "[SUPERSEDES:" in t2.rendered_text
    assert any(ev.event_kind == DeltaEventKind.TIER_UPGRADED for ev in t2.context.delta_events)
    assert any(ev.event_kind == DeltaEventKind.ADDED for ev in t2.context.delta_events)

    # UDD-1.7-B ordering check: Banner -> Zone 1 -> Notices -> Zone 2 -> Edges.
    txt = t2.rendered_text
    assert (
        txt.index("# GraphLox Selected Context")
        < txt.index("# Zone 1: Stable Context Prefix")
        < txt.index("[UNRESOLVED_EXPLICIT_REQUIREMENT: missing_constraint_z")
        < txt.index("# Zone 2: Turn 2 Context Delta")
        < txt.index("# Preserved Dependencies")
    )
    assert t2.context.total_tokens == tok.count_rendered_context(t2.rendered_text)

    # Round-trip JSON + re-render reproduces byte-identical two-zone text!
    assert (
        render_any_assembled_context(AssembledContext.from_json(t2.context.to_json()), g)
        == t2.rendered_text
    )


def test_two_zone_stale_invalidation_deletion_prefix_reset_and_corrupt_recovery() -> None:
    """Verify stale invalidation, deletion, UDD-1.7-C PREFIX_RESET, and corrupt state recovery."""
    g1, sa, sb, sc, _, _ = _make_graph()
    assert sc is not None
    tok = TiktokenTokenizer()
    asm = ContextAssembler(tokenizer=tok)
    cfg = AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=600)

    sel1 = ContextSelection(
        token_budget=600,
        estimated_token_cost=100,
        selected_candidates=(
            SelectedCandidate("c_a", sa, ContextTier.TIER_3_FULL_CODE, 40),
            SelectedCandidate("c_b", sb, ContextTier.TIER_2_SIGNATURE, 20),
            SelectedCandidate("c_c", sc, ContextTier.TIER_2_SIGNATURE, 20),
        ),
        matchable_coverage=0.9,
        total_coverage=0.9,
    )
    sess0 = create_session_state("sess_inc", g1.repo_id)
    t1 = asm.assemble_turn(g1, sel1, cfg, session_state=sess0)
    assert t1.session_state is not None
    sess1 = acknowledge_delivery(t1.session_state, t1.context)

    # Turn 2: Source file a.py edited (new body_a) AND c_uni.py deleted (include_c=False)!
    g2, sa2, sb2, _, _, _ = _make_graph(
        body_a="def fn_a(x: int) -> int:\n    return fn_b(x) + 999\n",
        include_c=False,
    )
    assert sa2 == sa and sb2 == sb
    sel2 = ContextSelection(
        token_budget=600,
        estimated_token_cost=80,
        selected_candidates=(
            SelectedCandidate("c_a", sa2, ContextTier.TIER_3_FULL_CODE, 40),
            SelectedCandidate("c_b", sb2, ContextTier.TIER_2_SIGNATURE, 20),
        ),
        matchable_coverage=0.9,
        total_coverage=0.9,
    )
    t2 = asm.assemble_turn(g2, sel2, cfg, session_state=sess1)
    ev_kinds = {ev.event_kind for ev in t2.context.delta_events}
    assert DeltaEventKind.STALE_INVALIDATED in ev_kinds
    assert DeltaEventKind.UPDATED in ev_kinds
    assert DeltaEventKind.REMOVED in ev_kinds
    # Old body_a (+ 1) must NOT remain anywhere; new body_a (+ 999) MUST appear in Zone 2!
    assert "+ 1" not in t2.rendered_text
    assert "+ 999" in t2.rendered_text
    assert f"[EVIDENCE_REMOVED: {sc}" in t2.rendered_text
    assert [b.symbol_id for b in t2.context.stable_zone.blocks] == [sb2]

    # Acknowledge Turn 2, then shrink budget dramatically to force UDD-1.7-C PREFIX_RESET!
    assert t2.session_state is not None
    sess2 = acknowledge_delivery(t2.session_state, t2.context)
    tight_cfg = AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=65)
    t3 = asm.assemble_turn(g2, sel2, tight_cfg, session_state=sess2)
    assert t3.prefix_reset_occurred is True
    assert t3.context.context_epoch == sess2.context_epoch + 1
    assert t3.context.stable_zone.blocks == ()
    assert any(ev.event_kind == DeltaEventKind.PREFIX_RESET for ev in t3.context.delta_events)
    assert t3.context.total_tokens == tok.count_rendered_context(t3.rendered_text)
    assert t3.context.total_tokens <= 65

    # Extreme budget (B=10) hits [BUDGET_TOO_SMALL] cleanly without exceeding B.
    t_tiny = asm.assemble_turn(
        g2,
        sel2,
        AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=10),
        session_state=sess2,
    )
    assert t_tiny.rendered_text == BUDGET_TOO_SMALL_MARKER
    assert t_tiny.context.total_tokens <= 10

    # Corrupt session state recovery & strict error check.
    with pytest.raises(SessionStateError):
        restore_session_state("{corrupt json")
    recovered, rec_ev = restore_or_reset_session_state(
        '{"schema_version":"9.9"}', fallback_session_id="sess_rec", repo_id=g2.repo_id
    )
    assert recovered.session_id == "sess_rec"
    assert rec_ev is not None and rec_ev.event_kind == DeltaEventKind.PREFIX_RESET


def test_end_to_end_fresh_vs_two_zone_control_comparison_on_sample_repo() -> None:
    """Compare FRESH_RENDER vs TWO_ZONE_APPEND_ONLY on identical sample_repo tasks & budgets."""
    graph = build_code_graph(
        extract_python_repository(FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True)
    )
    intel1 = generate_candidates(
        graph, "Fix `AuthService.verify` in pkg/service.py", task_kind=TaskKind.BUG_FIX
    )
    opt = ADCOOptimizer()
    adco1 = opt.optimize(graph, intel1, token_budget=400)
    asm = ContextAssembler()

    # Mode 1: FRESH_RENDER
    fresh1 = asm.assemble_turn(
        graph,
        adco1.selection,
        AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=400),
        intelligence=intel1,
    )
    assert fresh1.context.assembly_mode == AssemblyMode.FRESH_RENDER
    assert fresh1.context.total_tokens <= 400

    # Mode 2: TWO_ZONE_APPEND_ONLY across 2 turns
    tz_cfg = AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=450)
    sess = create_session_state("sess_sample", graph.repo_id)
    tz1 = asm.assemble_turn(graph, adco1.selection, tz_cfg, intelligence=intel1, session_state=sess)
    assert tz1.context.total_tokens <= 450
    sess = asm.acknowledge_delivery(sess, tz1.context)

    intel2 = generate_candidates(
        graph,
        "Fix `AuthService.verify` and check `normalize_token`",
        task_kind=TaskKind.BUG_FIX,
    )
    adco2 = opt.optimize(graph, intel2, token_budget=450)
    tz2 = asm.assemble_turn(graph, adco2.selection, tz_cfg, intelligence=intel2, session_state=sess)
    assert tz2.context.total_tokens <= 450
    assert SessionAssemblyState.from_json(sess.to_json()) == sess
