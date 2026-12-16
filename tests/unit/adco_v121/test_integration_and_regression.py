"""Integration tests for versioned API, CLI, OOP toggle, offline harness, and v1.1 invariance."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from graphlox import (
    ADCOv121Config,
    AlgorithmVersion,
    AssemblyMode,
    GraphLoxConfig,
    GraphLoxWorkspace,
    SolverRegime,
    TaskKind,
)
from graphlox.benchmarks.models import BenchmarkTask
from graphlox.benchmarks.v121_harness import (
    V121_ALL_OFFLINE_ARMS,
    DatasetSplit,
    run_v121_offline_harness,
    validate_dataset_split,
    write_v121_harness_artifacts,
)
from graphlox.cli import main as cli_main
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.candidates import generate_candidates
from graphlox.models import ContextTier, RelationshipType, ResolutionStatus
from graphlox.optimization import ADCOOptimizer


def _create_oop_demo_repo(tmp_path: Path, name: str = "oop_demo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "warehouse.py").write_text(
        "class Warehouse:\n"
        "    def reserve_stock(self, sku: str, qty: int) -> bool:\n"
        "        return qty > 0 and bool(sku)\n",
        encoding="utf-8",
    )
    (repo / "orders.py").write_text(
        "from warehouse import Warehouse\n\n"
        "class OrderService:\n"
        "    _warehouse: Warehouse\n\n"
        "    def __init__(self, warehouse: Warehouse) -> None:\n"
        "        self._warehouse = warehouse\n\n"
        "    def place_order(self, sku: str, qty: int) -> bool:\n"
        "        if qty <= 0:\n"
        "            return False\n"
        "        return self._warehouse.reserve_stock(sku, qty)\n",
        encoding="utf-8",
    )
    return repo


def test_versioned_api_default_v11_preserved_and_v121_opt_in_with_oop(tmp_path: Path) -> None:
    repo = _create_oop_demo_repo(tmp_path)

    # 1. Default workspace MUST remain adco_v1_1 with enable_oop_resolution=False
    ws_default = GraphLoxWorkspace(repo)
    assert ws_default.config.algorithm_version == AlgorithmVersion.ADCO_V1_1
    idx_v11 = ws_default.index(force_full_rebuild=True)
    bundle_v11 = ws_default.build_context(
        "Fix `place_order` stock reservation bug",
        token_budget=1000,
        mode=AssemblyMode.FRESH_RENDER,
        task_kind=TaskKind.BUG_FIX,
    )
    assert bundle_v11.algorithm_version == AlgorithmVersion.ADCO_V1_1
    assert bundle_v11.adco_result is not None
    assert bundle_v11.adco_v121_result is None
    assert bundle_v11.context.total_tokens <= 1000

    # Bit-for-bit check against direct frozen ADCOOptimizer call
    direct_intel = generate_candidates(
        idx_v11.graph, "Fix `place_order` stock reservation bug", task_kind=TaskKind.BUG_FIX
    )
    direct_v11 = ADCOOptimizer().optimize(idx_v11.graph, direct_intel, token_budget=1000)
    assert bundle_v11.adco_result.objective_value == direct_v11.objective_value
    assert bundle_v11.adco_result.rendered_text == direct_v11.rendered_text

    # 2. Explicit adco_v1_2_1 workspace enables OOP resolution and preserves collaborator contract!
    ws_v121 = GraphLoxWorkspace(
        repo,
        config=GraphLoxConfig(
            algorithm_version=AlgorithmVersion.ADCO_V1_2_1,
            adco_v121_config=ADCOv121Config(tau_anchor=0.2),
        ),
    )
    idx_v121 = ws_v121.index(force_full_rebuild=True)
    place_sym = next(s for s in idx_v121.graph.symbols() if s.name == "place_order")
    reserve_sym = next(s for s in idx_v121.graph.symbols() if s.name == "reserve_stock")

    # OOP edge place_order -> reserve_stock exists in v1.2.1 graph, absent in v1.1 default graph
    v121_calls = {
        r.target_symbol_id
        for r in idx_v121.graph.outgoing_relationships(place_sym.symbol_id)
        if r.relation_type == RelationshipType.CALLS
    }
    assert reserve_sym.symbol_id in v121_calls

    bundle_v121 = ws_v121.build_context(
        "Fix `place_order` stock reservation bug",
        token_budget=1000,
        mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
        task_kind=TaskKind.BUG_FIX,
        session_id="sess_v121",
    )
    assert bundle_v121.algorithm_version == AlgorithmVersion.ADCO_V1_2_1
    assert bundle_v121.adco_result is None
    assert bundle_v121.adco_v121_result is not None
    assert bundle_v121.adco_v121_result.solver_regime == SolverRegime.STRICT
    assert (
        bundle_v121.adco_v121_result.final_state[place_sym.symbol_id]
        == ContextTier.TIER_3_FULL_CODE
    )
    assert (
        bundle_v121.adco_v121_result.final_state[reserve_sym.symbol_id]
        >= ContextTier.TIER_2_SIGNATURE
    )
    assert bundle_v121.context.total_tokens <= 1000
    payload = json.loads(bundle_v121.to_json())
    assert payload["algorithm_version"] == "adco_v1_2_1"
    assert payload["adco"]["solver_regime"] == "strict"

    # Explicit delivery acknowledgement persists Zone-1 state cleanly
    acked = ws_v121.acknowledge_delivery("sess_v121", bundle_v121.context)
    assert acked.delivered_to_model is True
    assert len(acked.stable_prefix.blocks) >= 2


def test_cli_algorithm_version_selection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _create_oop_demo_repo(tmp_path, name="cli_demo")
    assert cli_main(["index", "--root", str(repo), "--algorithm", "adco_v1_2_1", "--full"]) == 0
    capsys.readouterr()

    rc = cli_main(
        [
            "context",
            "--root",
            str(repo),
            "--task",
            "Fix place_order",
            "--budget",
            "800",
            "--algorithm",
            "adco_v1_2_1",
            "--format",
            "json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["algorithm_version"] == "adco_v1_2_1"
    assert out["assembled_context"]["total_tokens"] <= 800

    # Default CLI without --algorithm stays adco_v1_1
    rc_def = cli_main(
        [
            "context",
            "--root",
            str(repo),
            "--task",
            "Fix place_order",
            "--budget",
            "800",
            "--format",
            "json",
        ]
    )
    assert rc_def == 0
    out_def = json.loads(capsys.readouterr().out)
    assert out_def["algorithm_version"] == "adco_v1_1"


def test_offline_harness_all_arms_ablations_milp_and_leak_guard(tmp_path: Path) -> None:
    repo = _create_oop_demo_repo(tmp_path, name="unseen_synthetic_repo")
    task = BenchmarkTask(
        task_id="t_oop_1",
        repo_name="unseen_synthetic_repo",
        repo_root=str(repo),
        task_text="Fix `place_order` when `qty` is negative",
        task_kind=TaskKind.BUG_FIX,
        split="calibration",
        gold_symbol_names=("place_order", "reserve_stock"),
    )

    report = run_v121_offline_harness(
        [task],
        dataset_split=DatasetSplit.DEVELOPMENT_AND_CALIBRATION,
        budgets=(500, 1000),
        arms=V121_ALL_OFFLINE_ARMS,
        include_milp_oracle=True,
        run_id="smoke_test",
    )
    assert len(report.records) == 2 * len(V121_ALL_OFFLINE_ARMS)
    assert all(r.budget_compliant for r in report.records)
    v121_recs = [r for r in report.records if r.arm_name == "adco_v1_2_1"]
    assert len(v121_recs) == 2
    for rec in v121_recs:
        assert rec.enable_oop_resolution is True
        assert rec.tier2_complete_ratio == 1.0
        assert rec.milp_free_optimality_ratio is not None
        assert 0.0 <= rec.milp_free_optimality_ratio <= 1.0 + 1e-6

    json_p, csv_p = write_v121_harness_artifacts(report, tmp_path / "artifacts")
    assert json_p.exists() and csv_p.exists()
    parsed = json.loads(json_p.read_text(encoding="utf-8"))
    assert parsed["dataset_split"] == "DEVELOPMENT_AND_CALIBRATION"

    # Leak-free split guard MUST reject known development repos under HELD_OUT_PRIMARY_TEST!
    dev_repo = tmp_path / "billing_demo"
    dev_repo.mkdir()
    dev_task = BenchmarkTask(
        task_id="leak_test",
        repo_name="billing_demo",
        repo_root=str(dev_repo),
        task_text="Fix billing",
        task_kind=TaskKind.BUG_FIX,
        split="test",
        gold_symbol_names=("foo",),
    )
    with pytest.raises(ValueError, match="Data-leakage guard violated"):
        validate_dataset_split(DatasetSplit.HELD_OUT_PRIMARY_TEST, [dev_task])


def test_oop_disabled_vs_enabled_graph_control(tmp_path: Path) -> None:
    repo = _create_oop_demo_repo(tmp_path, name="oop_ctrl")
    ext = extract_python_repository(repo, include_tier3_content=True)
    g_off = build_code_graph(ext, enable_oop_resolution=False)
    g_on = build_code_graph(ext, enable_oop_resolution=True)
    resolved_off = sum(
        1
        for r in g_off.relationships()
        if r.relation_type == RelationshipType.CALLS
        and r.resolution_status == ResolutionStatus.RESOLVED
    )
    resolved_on = sum(
        1
        for r in g_on.relationships()
        if r.relation_type == RelationshipType.CALLS
        and r.resolution_status == ResolutionStatus.RESOLVED
    )
    assert resolved_on > resolved_off


def test_a1_v11_fidelity_matches_frozen_v11_default_tier_fidelities() -> None:
    """Regression: A1_v11_fidelity derives all 5 TaskKinds directly from frozen v1.1 config."""
    from graphlox.benchmarks.v121_harness import ablation_config_for_arm
    from graphlox.models import ContextTier
    from graphlox.optimization.config import DEFAULT_TIER_FIDELITIES, ADCOConfig

    a1_cfg = ablation_config_for_arm("A1_v11_fidelity")
    v11_cfg = ADCOConfig()

    for kind in TaskKind:
        eta_tuple = a1_cfg.eta_for_task(kind)
        for idx, tier in enumerate(
            (
                ContextTier.EXCLUDED,
                ContextTier.TIER_1_SUMMARY,
                ContextTier.TIER_2_SIGNATURE,
                ContextTier.TIER_3_FULL_CODE,
            )
        ):
            expected = DEFAULT_TIER_FIDELITIES[kind][tier]
            assert eta_tuple[idx] == expected
            assert eta_tuple[idx] == v11_cfg.eta(tier, kind)
