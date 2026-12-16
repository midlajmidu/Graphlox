"""Tests for Phase 1.12–1.15 offline benchmark harness, baselines, and metrics."""

from __future__ import annotations

from pathlib import Path

from graphlox.benchmarks import (
    DEFAULT_OFFLINE_ARMS,
    BenchmarkTask,
    build_default_offline_tasks,
    run_benchmark_suite,
    verify_repo_disjoint_splits,
    write_benchmark_artifacts,
)
from graphlox.intelligence import TaskKind

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_REPO = PROJECT_ROOT / "tests" / "fixtures" / "python_repositories" / "sample_repo"


def test_offline_benchmark_runner_baselines_metrics_and_artifact_export(tmp_path: Path) -> None:
    tasks = (
        BenchmarkTask(
            task_id="pilot_01",
            repo_name="sample_repo",
            repo_root=str(FIXTURE_REPO),
            split="pilot",
            task_text="Fix `AuthService.verify` in pkg/service.py when calling `normalize_token`",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("AuthService.verify", "normalize_token"),
        ),
    )
    report = run_benchmark_suite(
        tasks,
        budgets=(400,),
        arms=DEFAULT_OFFLINE_ARMS,
        include_milp_oracle=True,
        run_id="unit_pilot",
    )
    assert report.repo_disjoint_verified is True
    assert len(report.summaries) >= len(DEFAULT_OFFLINE_ARMS)
    # ADCO v1.1 Fresh & Two-Zone must achieve 100% strict budget compliance and zero errors.
    for row in report.results:
        assert row.error is None
        assert row.live_llm_status == "not_run_offline"
        assert row.task_success is None  # Never fabricated offline!
        if row.arm in ("adco_v1_1_fresh", "adco_v1_1_two_zone"):
            assert row.budget_compliant is True
            assert row.input_tokens <= 400

    json_p, csv_p, md_p = write_benchmark_artifacts(report, tmp_path / "results")
    assert json_p.exists() and csv_p.exists() and md_p.exists()
    assert "# GraphLox Offline Benchmark Report" in md_p.read_text(encoding="utf-8")

    # Built-in 10-task suite enforces strictly repo-disjoint calibration vs test splits.
    default_tasks = build_default_offline_tasks(PROJECT_ROOT)
    assert len(default_tasks) == 10
    assert verify_repo_disjoint_splits(default_tasks) is True


def test_historical_18task_manifest_portability_from_different_cwd(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Verify manifest_18task_4repo.json uses portable relative paths and resolves from any CWD."""
    import json

    import pytest

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    manifest_path = PROJECT_ROOT / "experiments" / "datasets" / "manifest_18task_4repo.json"
    raw_text = manifest_path.read_text(encoding="utf-8")
    assert "/Users/" not in raw_text
    raw = json.loads(raw_text)
    assert len(raw["tasks"]) == 18
    for item in raw["tasks"]:
        assert not Path(item["repo_root"]).is_absolute()

    # Load from a completely different working directory
    monkeypatch.chdir(tmp_path)
    from graphlox.benchmarks import load_benchmark_manifest

    tasks = load_benchmark_manifest(manifest_path)
    assert len(tasks) == 18
    assert verify_repo_disjoint_splits(tasks) is True
    for t in tasks:
        assert Path(t.repo_root).is_dir(), f"Missing resolved repo_root for {t.task_id}"

    # Verify both preserved benchmark repositories exist and contain expected Python files
    inv_repo = PROJECT_ROOT / "experiments" / "datasets" / "repos" / "inventory_repo"
    tf_repo = PROJECT_ROOT / "experiments" / "datasets" / "repos" / "taskflow_repo"
    assert len(list(inv_repo.rglob("*.py"))) == 8
    assert len(list(tf_repo.rglob("*.py"))) == 7
