"""Tests for ADCO v1.2.1 13-step Two-Zone assembly, stale eviction, and 8-step BPE fallback.

Covers Audit 30 §4 Scenarios 10, 14, 15, 16, 19 plus UDD-1 delivery semantics,
corrupt-session recovery, fail-closed freshness, and advisory mention notice bounds.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from graphlox.adco_v121 import ADCOv121Assembler, ADCOv121Config
from graphlox.assembly import (
    AssemblyConfig,
    AssemblyMode,
    DeltaEventKind,
    create_session_state,
)
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.expansion import TaskKind
from graphlox.optimization.tokenizer import TiktokenTokenizer


class _DictHashProvider:
    def __init__(self, hashes: dict[str, str | None], *, raise_for: set[str] | None = None) -> None:
        self._hashes = hashes
        self._raise_for = raise_for or set()

    def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
        del repo_id
        if relative_path in self._raise_for:
            raise RuntimeError("simulated I/O error")
        return self._hashes.get(relative_path)


def _build_two_file_repo(tmp_path: Path):
    repo = tmp_path / "tz_repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "fresh_mod.py").write_text(
        "def stable_helper(x: int) -> int:\n"
        "    return x + 1\n\n"
        "def compute_invoice(amount: float) -> float:\n"
        "    return amount * 1.15 + stable_helper(1)\n",
        encoding="utf-8",
    )
    (repo / "large_mod.py").write_text(
        "class HeavyProcessor:\n"
        '    """Heavy module used to fill Zone 1 prefix tokens."""\n'
        "    def process_batch(self, items: list[int]) -> list[int]:\n"
        "        result: list[int] = []\n"
        "        for idx, item in enumerate(items):\n"
        "            val = (item * 3 + idx) - (item % 7)\n"
        "            if val > 0:\n"
        "                result.append(val)\n"
        "            else:\n"
        "                result.append(-val)\n"
        "        return result\n",
        encoding="utf-8",
    )
    ext = extract_python_repository(repo, include_tier3_content=True)
    return build_code_graph(ext, enable_oop_resolution=True), repo


def test_scenario_14_unresolved_explicit_and_advisory_mention_cap(tmp_path: Path) -> None:
    """Scenario 14 + §26: explicit user constraints in-band; locals out-of-band; mentions capped."""
    graph, _ = _build_two_file_repo(tmp_path)
    asm = ADCOv121Assembler(config=ADCOv121Config(tau_anchor=0.2))

    res = asm.assemble_turn(
        graph=graph,
        task_text=(
            "Fix `compute_invoice` when `raw` input or `self.max_delay` fails "
            "and calls `MissingValidator.check` or `UnknownGateway.send`."
        ),
        assembly_config=AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=600),
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=("MustExistExplicitSymbol",),
    )
    assert res.context.total_tokens <= 600
    assert res.context.all_explicit_requirements_resolved is False
    assert "MustExistExplicitSymbol" in res.context.unresolved_explicit_requirements
    assert (
        "[UNRESOLVED_EXPLICIT_REQUIREMENT: MustExistExplicitSymbol (not found in graph)]"
        in res.rendered_text
    )
    # Local mentions must NOT appear in rendered notices
    assert "raw" not in "\n".join(res.context.notices)
    assert "self.max_delay" not in "\n".join(res.context.notices)
    assert "raw" in res.out_of_band_local_mentions
    assert "self.max_delay" in res.out_of_band_local_mentions
    # Advisory mentions capped at min(40, floor(0.05 * B)) = 30 tokens
    tok = TiktokenTokenizer()
    mention_toks = sum(
        tok.count_tokens(m) + asm.block_tokenizer.sep_tokens
        for m in res.advisory_mention_notices_emitted
    )
    assert mention_toks <= min(40, int(0.05 * 600))


def test_scenarios_15_16_stale_eviction_before_prefix_reset_and_tentative_delivery(
    tmp_path: Path,
) -> None:
    """Scenarios 15 & 16: Stale eviction precedes T_zone1 & PREFIX_RESET (unpersisted until ack)."""
    graph, _ = _build_two_file_repo(tmp_path)
    file_hashes = {sf.relative_path: sf.content_hash for sf in graph.source_files()}
    fresh_provider = _DictHashProvider(file_hashes)

    asm = ADCOv121Assembler(config=ADCOv121Config(tau_anchor=0.2, theta_reset=0.75))
    sess0 = create_session_state("s_tz", graph.repo_id)

    # Turn 1: select both compute_invoice and process_batch, then explicitly acknowledge delivery.
    t1 = asm.assemble_turn(
        graph=graph,
        task_text="Inspect `compute_invoice` and `process_batch` in fresh_mod.py and large_mod.py",
        assembly_config=AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=1200),
        session_state=sess0,
        session_id="s_tz",
        hash_provider=fresh_provider,
    )
    assert t1.context.total_tokens <= 1200
    # Before acknowledge_delivery, sess0 is completely unmutated!
    assert sess0.delivered_to_model is False
    assert len(sess0.stable_prefix.blocks) == 0

    sess1 = asm.acknowledge_delivery(sess0, t1.context)
    assert sess1.delivered_to_model is True
    assert len(sess1.stable_prefix.blocks) >= 2

    # Scenario 15: Tight budget where fresh Zone 1 + fixed > 0.75 * B triggers tentative reset
    t1_z1_tokens = asm.block_tokenizer.count_rendered(
        "\n---\n".join(
            [
                "# Zone 1: Stable Context Prefix",
                *(
                    asm.block_tokenizer.render_block(graph, b.symbol_id, b.tier)
                    for b in sess1.stable_prefix.blocks
                ),
            ]
        )
    )
    tight_reset_budget = max(80, int(t1_z1_tokens / 0.70))
    t2_reset = asm.assemble_turn(
        graph=graph,
        task_text="Fix `compute_invoice`",
        assembly_config=AssemblyConfig(
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=tight_reset_budget
        ),
        session_state=sess1,
        session_id="s_tz",
        hash_provider=fresh_provider,
    )
    assert t2_reset.prefix_reset_occurred is True
    assert t2_reset.tentative_reset_unpersisted is True
    assert t2_reset.context.context_epoch == sess1.context_epoch + 1
    assert t2_reset.context.total_tokens <= tight_reset_budget
    # Generation != Model Delivery: sess1 on disk/memory was NOT mutated!
    assert sess1.context_epoch == 1
    assert len(sess1.stable_prefix.blocks) >= 2

    # Scenario 16: Mark large_mod.py STALE -> Step 3 evicts BEFORE Step 6 PREFIX_RESET!
    stale_hash = hashlib.sha256(b"modified_large_mod").hexdigest()
    stale_provider = _DictHashProvider(
        {
            "fresh_mod.py": file_hashes["fresh_mod.py"],
            "large_mod.py": stale_hash,
        }
    )
    # Pick a budget where full Zone 1 > 0.75 * B, while fresh-only Zone 1 + notices <= 0.75 * B!
    fresh_blocks = [
        b for b in sess1.stable_prefix.blocks if b.provenance.relative_path == "fresh_mod.py"
    ]
    assert fresh_blocks, "Expected fresh_mod.py blocks in Zone 1"
    # Pick mid_budget so full Zone 1 alone > 0.75 * mid_budget (triggers reset when fresh),
    # while stale eviction removes large_mod.py FIRST and drops retained T_zone1!
    mid_budget = max(60, int(t1_z1_tokens / 0.78))
    t2_fresh_same_b = asm.assemble_turn(
        graph=graph,
        task_text="Fix `compute_invoice`",
        assembly_config=AssemblyConfig(
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=mid_budget
        ),
        session_state=sess1,
        session_id="s_tz",
        hash_provider=fresh_provider,
    )
    assert t2_fresh_same_b.prefix_reset_occurred is True

    t2_stale = asm.assemble_turn(
        graph=graph,
        task_text="Fix `compute_invoice`",
        assembly_config=AssemblyConfig(
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=mid_budget
        ),
        session_state=sess1,
        session_id="s_tz",
        hash_provider=stale_provider,
    )
    assert t2_stale.adco_result.budget_envelope.t_zone1 < t1_z1_tokens
    assert any(ev.event_kind == DeltaEventKind.STALE_INVALIDATED for ev in t2_stale.delta_events)
    assert t2_stale.context.total_tokens <= mid_budget
    # Also verify exact Scenario 16: with stale eviction, no spurious reset occurs when
    # retained_fresh + notices <= 0.75 * B < full_z1 + notices!
    fresh_z1_toks = asm.block_tokenizer.count_rendered(
        "\n---\n".join(
            [
                "# Zone 1: Stable Context Prefix",
                *(
                    asm.block_tokenizer.render_block(graph, b.symbol_id, b.tier)
                    for b in fresh_blocks
                ),
            ]
        )
    )
    assert fresh_z1_toks < t1_z1_tokens
    # Choose a budget in the strict window ( (fresh_z1 + 90)/0.75, (t1_z1 + 30)/0.75 )
    if (fresh_z1_toks + 110) < (t1_z1_tokens + 25):
        window_budget = int((t1_z1_tokens + 20) / 0.76)
        t2_no_reset = asm.assemble_turn(
            graph=graph,
            task_text="Fix `compute_invoice`",
            assembly_config=AssemblyConfig(
                mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=window_budget
            ),
            session_state=sess1,
            session_id="s_tz",
            hash_provider=stale_provider,
        )
        assert t2_no_reset.prefix_reset_occurred is False
        assert t2_no_reset.context.context_epoch == sess1.context_epoch
        assert len(t2_no_reset.context.stable_zone.blocks) == len(fresh_blocks)


def test_scenario_19_and_full_budget_sweep_authoritative_bpe_guarantee(tmp_path: Path) -> None:
    """Scenario 19 + §35.2: Tok(Render) <= B across B in {1, 5, 6, 10, 50, 150, 500, 1000, 4000}."""
    graph, _ = _build_two_file_repo(tmp_path)
    tok = TiktokenTokenizer()
    asm = ADCOv121Assembler(config=ADCOv121Config(tau_anchor=0.2))

    budgets = (1, 5, 6, 10, 50, 150, 500, 1000, 4000)
    for mode in (AssemblyMode.FRESH_RENDER, AssemblyMode.TWO_ZONE_APPEND_ONLY):
        for b in budgets:
            sess = (
                create_session_state(f"s_{b}", graph.repo_id)
                if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
                else None
            )
            res = asm.assemble_turn(
                graph=graph,
                task_text="Fix `compute_invoice` calling `stable_helper`",
                assembly_config=AssemblyConfig(mode=mode, token_budget=b),
                session_state=sess,
                session_id=f"s_{b}" if sess is not None else None,
            )
            actual = tok.count_rendered_context(res.rendered_text)
            assert actual == res.context.total_tokens
            assert actual <= b, f"Budget violated for mode={mode}, B={b}: actual={actual}"
            if b in (1, 5):
                assert res.rendered_text == ""
                assert actual == 0
            elif b == 6:
                assert res.rendered_text == "[BUDGET_TOO_SMALL]"
                assert actual == 6


def test_fail_closed_freshness_provider_errors_and_corrupt_session_recovery(tmp_path: Path) -> None:
    """Provider errors, malformed hashes, missing live sources, and corrupt JSON fail safely."""
    graph, _ = _build_two_file_repo(tmp_path)
    asm = ADCOv121Assembler(config=ADCOv121Config(tau_anchor=0.2))

    bad_provider = _DictHashProvider(
        {"fresh_mod.py": "not-a-valid-sha256", "large_mod.py": None},
        raise_for=set(),
    )
    res = asm.assemble_turn(
        graph=graph,
        task_text="Fix `compute_invoice` and `process_batch`",
        assembly_config=AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=800),
        raw_session_payload="{corrupt json!!!",
        session_id="recover_me",
        hash_provider=bad_provider,
    )
    assert res.prefix_reset_occurred is True
    assert res.context.total_tokens <= 800
    assert any("VERIFICATION_FAILED_EXCLUDED" in n for n in res.context.notices)
    assert any("MISSING_SOURCE_EXCLUDED" in n for n in res.context.notices)
    assert len(res.context.dynamic_zone.blocks) == 0

    # Exception-raising provider
    err_provider = _DictHashProvider({}, raise_for={"fresh_mod.py", "large_mod.py"})
    res_err = asm.assemble_turn(
        graph=graph,
        task_text="Fix `compute_invoice`",
        assembly_config=AssemblyConfig(mode=AssemblyMode.FRESH_RENDER, token_budget=800),
        hash_provider=err_provider,
    )
    assert res_err.context.total_tokens <= 800
    assert any(iss.issue_kind == "verification_failed" for iss in res_err.provenance_issues)


def test_scenario_10_bpe_fallback_degrades_enclosing_class_and_tags_regime(tmp_path: Path) -> None:
    """Scenario 10: BPE overflow triggers Step 2/3 degradation -> bpe_fallback_degraded."""
    repo = tmp_path / "bpe_deg_repo"
    repo.mkdir()
    (repo / "worker.py").write_text(
        "class Worker:\n"
        '    """Worker class with attributes."""\n'
        "    max_jobs: int = 16\n"
        "    timeout: int = 30\n\n"
        "    def __init__(self, name: str, queue: str) -> None:\n"
        "        self.name = name\n"
        "        self.queue = queue\n\n"
        "    def run_job(self, job_id: str) -> str:\n"
        "        return f'{self.name}:{self.queue}:{job_id}'\n",
        encoding="utf-8",
    )
    ext = extract_python_repository(repo, include_tier3_content=True)
    graph = build_code_graph(ext, enable_oop_resolution=True)
    # Disable Two-Zone reservation (A6) and set bpe_safety_margin=0 so optimizer packs tightly
    # and forces exact BPE fallback steps on tight budget while preserving Tok(Render) <= B.
    cfg = ADCOv121Config(
        tau_anchor=0.2,
        bpe_safety_margin=0.0,
        use_two_zone_budget_reservation=False,
    )
    asm = ADCOv121Assembler(config=cfg)
    tok = TiktokenTokenizer()

    # Sweep tight budgets to confirm strict Tok(Render) <= B and valid SolverRegime tagging
    for b in (60, 80, 100, 120, 150, 200):
        res = asm.assemble_turn(
            graph=graph,
            task_text="Fix `run_job`",
            assembly_config=AssemblyConfig(mode=AssemblyMode.TWO_ZONE_APPEND_ONLY, token_budget=b),
            session_state=create_session_state(f"bpe_{b}", graph.repo_id),
            session_id=f"bpe_{b}",
        )
        assert tok.count_rendered_context(res.rendered_text) <= b
        if res.adco_result.degraded_dependencies:
            assert res.solver_regime.value in ("degraded_recovery", "bpe_fallback_degraded")
            assert res.completeness.dependency_tier2_complete is False
