"""Automated 15-step full-application E2E test (API + subprocess CLI + restart + benchmark)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from graphlox import (
    AgentContextBridge,
    AssemblyMode,
    DeliveryAcknowledgment,
    DeliveryStatus,
    GraphLoxConfig,
    GraphLoxWorkspace,
    TaskKind,
)
from graphlox.benchmarks import (
    DEFAULT_OFFLINE_ARMS,
    BenchmarkTask,
    run_benchmark_suite,
    write_benchmark_artifacts,
)
from graphlox.optimization import TiktokenTokenizer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BILLING_DEMO = PROJECT_ROOT / "examples" / "billing_demo"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "graphlox.cli", *args],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def test_complete_15_step_application_workflow_api_cli_restart_and_benchmark(
    tmp_path: Path,
) -> None:
    """Exercise all 15 final completion steps end-to-end on the billing_demo repository."""
    repo = tmp_path / "billing_demo"
    shutil.copytree(BILLING_DEMO, repo)
    tok = TiktokenTokenizer()

    # =========================================================================
    # PART A: Public Python API (Steps 1–12)
    # =========================================================================
    ws = GraphLoxWorkspace(repo, config=GraphLoxConfig(default_budget=600))
    state_dir = ws.init()
    assert (state_dir / "graphlox.db").exists()
    assert (state_dir / "config.json").exists()

    idx = ws.index()
    assert idx.persisted is True
    assert idx.full_rebuild_performed is True
    info = ws.inspect()
    assert info["source_file_count"] == 5
    assert info["symbol_count"] >= 10
    assert info["relationship_count"] >= 5

    task_t1 = (
        "Fix `InvoiceCalculator.calculate_total` in billing/invoice.py when applying "
        "`PercentageDiscount.apply` and calling `normalize_currency`"
    )

    # Steps 4–8: Requirements -> Candidates -> ADCO -> Fresh Context
    fresh = ws.build_context(
        task_t1,
        token_budget=500,
        mode=AssemblyMode.FRESH_RENDER,
        task_kind=TaskKind.BUG_FIX,
        explicit_constraints=("billing/invoice.py",),
    )
    assert len(fresh.intelligence.requirement_set.matchable_requirements) >= 2
    assert len(fresh.intelligence.candidates) >= 3
    assert fresh.adco_result.objective_value > 0.0
    assert fresh.context.assembly_mode == AssemblyMode.FRESH_RENDER
    assert fresh.context.stable_zone.blocks == ()
    assert len(fresh.context.dynamic_zone.blocks) > 0
    assert fresh.context.total_tokens == tok.count_rendered_context(fresh.rendered_markdown)
    assert fresh.context.total_tokens <= 500

    # Steps 9–11: Start & continue a Two-Zone session with explicit delivery acknowledgment
    bridge = AgentContextBridge(ws)
    env_t1 = bridge.prepare_context(
        task_t1,
        token_budget=450,
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        task_kind=TaskKind.BUG_FIX,
        session_id="api_sess",
    )
    assert env_t1.status == DeliveryStatus.PREPARED
    assert env_t1.total_tokens <= 450
    assert ws.load_session("api_sess") is None  # Preparation never implies model delivery!

    receipt = bridge.acknowledge_delivery(
        DeliveryAcknowledgment(
            delivery_id=env_t1.delivery_id,
            context_hash=env_t1.context_hash,
            session_id="api_sess",
            turn_index=env_t1.turn_index,
            agent_id="e2e_test_agent",
        )
    )
    assert receipt.status == DeliveryStatus.DELIVERED_ACKNOWLEDGED
    assert receipt.next_session_state is not None
    assert receipt.next_session_state.delivered_to_model is True

    # Turn 2 continues session using persisted Zone-1 prefix
    task_t2 = "Review `DiscountPolicy` and `round_cents` in billing/discounts.py"
    turn2 = ws.build_context(
        task_t2,
        token_budget=650,
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        task_kind=TaskKind.REFACTOR,
        session_id="api_sess",
    )
    assert turn2.context.turn_index == 2
    assert len(turn2.context.stable_zone.blocks) > 0
    assert turn2.context.total_tokens == tok.count_rendered_context(turn2.rendered_markdown)
    assert turn2.context.total_tokens <= 650

    # Step 11: Export JSON & Markdown
    md_file = ws.export_context(turn2, tmp_path / "exports" / "ctx.md", fmt="markdown")
    json_file = ws.export_context(turn2, tmp_path / "exports" / "ctx.json", fmt="json")
    graph_file = ws.export_graph_json(tmp_path / "exports" / "graph.json")
    assert md_file.read_text(encoding="utf-8").strip() == turn2.rendered_markdown.strip()
    exported_json = json.loads(json_file.read_text(encoding="utf-8"))
    assert exported_json["assembled_context"]["total_tokens"] == turn2.context.total_tokens
    assert json.loads(graph_file.read_text(encoding="utf-8"))["repo_id"] == ws.repo_id

    # =========================================================================
    # PART B: Real Subprocess CLI & Cross-Process Session Recovery (Steps 13–14)
    # =========================================================================
    cli_repo = tmp_path / "billing_cli_repo"
    shutil.copytree(BILLING_DEMO, cli_repo)

    # Process 1: init + index + inspect + validate
    p_init = _run_cli("init", "--root", str(cli_repo), "--format", "json")
    assert p_init.returncode == 0, p_init.stderr
    assert json.loads(p_init.stdout)["status"] == "initialized"

    p_idx = _run_cli("index", "--root", str(cli_repo), "--format", "json")
    assert p_idx.returncode == 0, p_idx.stderr
    assert json.loads(p_idx.stdout)["symbol_count"] >= 10

    p_val = _run_cli("validate", "--root", str(cli_repo))
    assert p_val.returncode == 0, p_val.stderr
    assert json.loads(p_val.stdout)["valid"] is True

    # Process 2: Turn 1 context + explicit --ack (persists session to disk)
    p_ctx1 = _run_cli(
        "context",
        "--root",
        str(cli_repo),
        "--task",
        task_t1,
        "--budget",
        "450",
        "--mode",
        "two_zone_append_only",
        "--session",
        "cli_restart_sess",
        "--ack",
        "--format",
        "json",
    )
    assert p_ctx1.returncode == 0, p_ctx1.stderr
    ctx1_data = json.loads(p_ctx1.stdout)
    assert ctx1_data["assembled_context"]["total_tokens"] <= 450
    assert ctx1_data["assembled_context"]["turn_index"] == 1

    # Process 3 (fresh OS process = full process restart!): inspect & continue session
    p_sess = _run_cli(
        "session",
        "inspect",
        "--root",
        str(cli_repo),
        "--session",
        "cli_restart_sess",
        "--format",
        "json",
    )
    assert p_sess.returncode == 0, p_sess.stderr
    restored_sess = json.loads(p_sess.stdout)
    assert restored_sess["delivered_to_model"] is True
    assert len(restored_sess["stable_prefix"]["blocks"]) > 0

    p_ctx2 = _run_cli(
        "context",
        "--root",
        str(cli_repo),
        "--task",
        task_t2,
        "--budget",
        "650",
        "--mode",
        "two_zone_append_only",
        "--session",
        "cli_restart_sess",
        "--format",
        "json",
    )
    assert p_ctx2.returncode == 0, p_ctx2.stderr
    ctx2_data = json.loads(p_ctx2.stdout)
    assert ctx2_data["assembled_context"]["turn_index"] == 2
    assert len(ctx2_data["assembled_context"]["stable_zone"]["blocks"]) == len(
        restored_sess["stable_prefix"]["blocks"]
    )
    assert ctx2_data["assembled_context"]["total_tokens"] <= 650

    # Process 4: CLI export (Markdown & JSON)
    cli_md = tmp_path / "cli_out.md"
    p_exp = _run_cli(
        "export",
        "--root",
        str(cli_repo),
        "--task",
        task_t1,
        "--budget",
        "500",
        "--output",
        str(cli_md),
        "--format",
        "markdown",
    )
    assert p_exp.returncode == 0, p_exp.stderr
    assert cli_md.exists() and "# GraphLox Selected Context" in cli_md.read_text(encoding="utf-8")

    # =========================================================================
    # PART C: Reproducible Offline Benchmark & Evaluation Pipeline (Step 15)
    # =========================================================================
    report = run_benchmark_suite(
        (
            BenchmarkTask(
                task_id="billing_e2e_01",
                repo_name="billing_demo",
                repo_root=str(repo),
                split="pilot",
                task_text=task_t1,
                task_kind=TaskKind.BUG_FIX,
                gold_symbol_names=(
                    "InvoiceCalculator.calculate_total",
                    "PercentageDiscount.apply",
                    "normalize_currency",
                ),
            ),
        ),
        budgets=(400,),
        arms=DEFAULT_OFFLINE_ARMS,
        include_milp_oracle=True,
        run_id="billing_demo_e2e",
    )
    assert len(report.summaries) >= len(DEFAULT_OFFLINE_ARMS)
    assert all(r.error is None for r in report.results)
    adco_rows = [r for r in report.results if r.arm in ("adco_v1_1_fresh", "adco_v1_1_two_zone")]
    assert all(r.budget_compliant and r.input_tokens <= 400 for r in adco_rows)

    j_p, c_p, m_p = write_benchmark_artifacts(report, tmp_path / "bench_out")
    assert j_p.exists() and c_p.exists() and m_p.exists()
