"""Runnable end-to-end GraphLox Python API demonstration on examples/billing_demo.

Run with:
    uv run python examples/end_to_end_demo.py
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from graphlox import (
    AgentContextBridge,
    AssemblyMode,
    DeliveryAcknowledgment,
    GraphLoxConfig,
    GraphLoxWorkspace,
    TaskKind,
)
from graphlox.benchmarks import DEFAULT_OFFLINE_ARMS, BenchmarkTask, run_benchmark_suite
from graphlox.optimization import TiktokenTokenizer


def main() -> None:
    demo_src = Path(__file__).resolve().parent / "billing_demo"
    with tempfile.TemporaryDirectory(prefix="graphlox_demo_") as tmp:
        tmp_path = Path(tmp)
        repo_dir = tmp_path / "billing_demo"
        shutil.copytree(demo_src, repo_dir)

        # 1–3. Initialize, index, build & persist knowledge graph
        ws = GraphLoxWorkspace(repo_dir, config=GraphLoxConfig(default_budget=600))
        ws.init()
        idx = ws.index()
        info = ws.inspect()
        print(
            f"[1-3] Indexed repo={ws.repo_id}: {info['source_file_count']} files, "
            f"{info['symbol_count']} symbols, {info['relationship_count']} edges "
            f"(persisted={idx.persisted})"
        )

        # 4–8. Submit realistic coding task -> requirements -> candidates -> ADCO -> FRESH_RENDER
        task1 = (
            "Fix `InvoiceCalculator.calculate_total` in billing/invoice.py when applying "
            "`PercentageDiscount.apply` and calling `normalize_currency`"
        )
        fresh = ws.build_context(
            task1,
            token_budget=500,
            mode=AssemblyMode.FRESH_RENDER,
            task_kind=TaskKind.BUG_FIX,
        )
        tok = TiktokenTokenizer()
        assert fresh.context.total_tokens == tok.count_rendered_context(fresh.rendered_markdown)
        assert fresh.context.total_tokens <= 500
        print(
            f"[4-8] FRESH_RENDER: reqs={len(fresh.intelligence.requirement_set.requirements)}, "
            f"cands={len(fresh.intelligence.candidates)}, "
            f"adco_obj={fresh.adco_result.objective_value:.4f}, "
            f"tokens={fresh.context.total_tokens}/500"
        )

        # 9–11. Two-zone session with explicit delivery ack + JSON & Markdown exports
        bridge = AgentContextBridge(ws)
        env1 = bridge.prepare_context(
            task1,
            token_budget=450,
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
            session_id="billing_sess",
        )
        receipt = bridge.acknowledge_delivery(
            DeliveryAcknowledgment(
                delivery_id=env1.delivery_id,
                context_hash=env1.context_hash,
                session_id="billing_sess",
                turn_index=env1.turn_index,
                agent_id="demo_agent",
            )
        )
        assert receipt.status.value == "delivered_acknowledged"

        # Turn 2 after simulated workspace restart (brand-new GraphLoxWorkspace instance)
        ws_restarted = GraphLoxWorkspace(repo_dir)
        task2 = "Add validation tests for `PercentageDiscount` and `round_cents`"
        turn2 = ws_restarted.build_context(
            task2,
            token_budget=650,
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
            task_kind=TaskKind.TEST,
            session_id="billing_sess",
        )
        assert len(turn2.context.stable_zone.blocks) > 0
        assert turn2.context.total_tokens <= 650
        md_out = ws_restarted.export_context(turn2, tmp_path / "turn2.md", fmt="markdown")
        json_out = ws_restarted.export_context(turn2, tmp_path / "turn2.json", fmt="json")
        print(
            f"[9-14] Two-Zone Turn 2 after restart: "
            f"zone1_blocks={len(turn2.context.stable_zone.blocks)}, "
            f"zone2_blocks={len(turn2.context.dynamic_zone.blocks)}, "
            f"tokens={turn2.context.total_tokens}/650, exported=({md_out.name}, {json_out.name})"
        )

        # 15. Offline benchmark evaluation on billing_demo
        report = run_benchmark_suite(
            (
                BenchmarkTask(
                    task_id="billing_01",
                    repo_name="billing_demo",
                    repo_root=str(repo_dir),
                    split="pilot",
                    task_text=task1,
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
            run_id="billing_demo_pilot",
        )
        print(f"[15] Benchmark complete: {len(report.summaries)} arms evaluated.")


if __name__ == "__main__":
    main()
