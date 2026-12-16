"""Comprehensive unit tests for the Phase 4 preregistered statistical analysis pipeline.

Covers Protocol 37 compliance and all B-01 through B-07 audit remediations with
hand-computed expected values and failure-path verification.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

from graphlox.benchmarks.v121_harness import DatasetSplit
from graphlox.cli import main as cli_main
from graphlox.live_eval import analysis as analysis_mod
from graphlox.live_eval.analysis import (
    JSONLValidationError,
    analyze_phase4_records,
    cliffs_delta,
    cochrans_q_test,
    exact_mcnemar_test,
    holm_bonferroni_adjust,
    paired_bootstrap_ci,
    wilcoxon_signed_rank_test,
    write_phase4_analysis_artifacts,
)
from graphlox.live_eval.orchestrator import _make_run_id
from graphlox.live_eval.schema import DockerExecutionStatus, FailureCategory, RunStatus


def _make_manifest(
    path: Path,
    n_tasks: int = 12,
    *,
    expected_symbols: list[str] | None = None,
) -> str:
    tasks = []
    for i in range(n_tasks):
        cat = "feature" if i < 4 else "bug_fix"
        tasks.append(
            {
                "task_id": f"synth__repo-{i:03d}",
                "repository_id": "org/unseen_repo",
                "repo_url": "https://example.invalid/org/unseen_repo.git",
                "base_commit": "a" * 40,
                "task_description": f"Synthetic task {i}",
                "task_category": cat,
                "validation_method": "swebench_docker",
                "test_command": "pytest -q",
                "fail_to_pass_tests": ["tests/test_x.py::test_a"],
                "pass_to_pass_count": 5,
                "difficulty_classification": "medium",
                "dataset_provenance": "synthetic_unit_test",
                "split_assignment": DatasetSplit.HELD_OUT_PRIMARY_TEST.value,
                "expected_files_evaluation_only": ["pkg/core.py", "pkg/helper.py"],
                "expected_symbols_evaluation_only": list(expected_symbols or ["foo", "bar"]),
            }
        )
    payload = {
        "schema_version": "4.1.0",
        "dataset_name": "synthetic_phase4_test",
        "dataset_provenance": "unit_test",
        "split_assignment": DatasetSplit.HELD_OUT_PRIMARY_TEST.value,
        "repositories": ["org/unseen_repo"],
        "tasks": tasks,
    }
    raw = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    path.write_text(raw, encoding="utf-8")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _make_record(
    *,
    task_id: str,
    arm: str,
    budget: int | None = 4000,
    passed: bool = True,
    infra_error: bool = False,
    failure_category: FailureCategory | None = None,
    run_status: RunStatus | None = None,
    tier2_ratio: float | None = 1.0,
    tier1_degraded: int | None = 0,
    omitted_deps: int | None = 0,
    budget_ok: bool | None = True,
    input_tokens: int | None = 1500,
    billed_cost: float | None = None,
    solver_regime: str | None = "strict",
    selected_files: list[str] | None = None,
    selected_symbol_names: list[str] | None = None,
    retrieval_is_none: bool = False,
    experiment_id: str = "synth_phase4",
    run_id: str | None = None,
    attempt_num: int = 1,
    attempt_id: str | None = None,
    timestamp_utc: str | None = "2026-12-16T10:00:00+00:00",
    agent_turns: int | None = 2,
    fs_read_tokens: int | None = 120,
    model_visible_tokens: int | None = 900,
) -> dict[str, Any]:
    eff_budget_for_id = budget if budget is not None else 4000
    eff_run_id = run_id or _make_run_id(experiment_id, task_id, arm, eff_budget_for_id)
    eff_attempt_id = attempt_id if attempt_id is not None else f"{eff_run_id}_att{attempt_num:03d}"

    if run_status is not None and failure_category is not None:
        status = run_status.value
        fail_cat = failure_category.value
        docker_st = (
            DockerExecutionStatus.PASSED.value
            if (run_status == RunStatus.COMPLETED and passed)
            else (
                DockerExecutionStatus.NOT_RUN.value
                if run_status == RunStatus.INFRASTRUCTURE_ERROR
                else DockerExecutionStatus.TEST_FAILED.value
            )
        )
        test_out: bool | None = (
            True
            if (run_status == RunStatus.COMPLETED and passed)
            else (None if run_status == RunStatus.INFRASTRUCTURE_ERROR else False)
        )
    elif infra_error:
        status = RunStatus.INFRASTRUCTURE_ERROR.value
        fail_cat = (failure_category or FailureCategory.PROVIDER_UNAVAILABLE).value
        docker_st = DockerExecutionStatus.NOT_RUN.value
        test_out = None
    elif passed:
        status = RunStatus.COMPLETED.value
        fail_cat = FailureCategory.NONE.value
        docker_st = DockerExecutionStatus.PASSED.value
        test_out = True
    else:
        status = RunStatus.COMPLETED.value
        fail_cat = (failure_category or FailureCategory.AGENT_TEST_FAILED).value
        docker_st = DockerExecutionStatus.TEST_FAILED.value
        test_out = False

    retrieval_obj: dict[str, Any] | None
    if retrieval_is_none:
        retrieval_obj = None
    else:
        retrieval_obj = {
            "token_budget": budget,
            "selected_nodes": ["sym_0123456789abcdef"],
            "selected_files": (
                selected_files if selected_files is not None else ["pkg/core.py", "pkg/helper.py"]
            ),
            "context_block_count": 2,
            "retrieval_latency_ms": 12.5,
            "retrieval_token_count": model_visible_tokens,
            "model_visible_context_tokens": model_visible_tokens,
            "tier2_complete_ratio": tier2_ratio,
            "tier1_degraded_count": tier1_degraded,
            "omitted_dependency_count": omitted_deps,
            "dependency_tier2_complete": (tier2_ratio == 1.0 if tier2_ratio is not None else None),
            "budget_compliant": budget_ok,
            "solver_regime": solver_regime,
            "enable_oop_resolution": arm == "adco_v1_2_1",
        }
        if selected_symbol_names is not None:
            retrieval_obj["selected_symbol_names"] = selected_symbol_names

    agent_obj: dict[str, Any] | None = (
        None
        if retrieval_is_none
        else {
            "agent_turns": agent_turns,
            "tool_calls": 1,
            "filesystem_read_files": ["pkg/extra.py"],
            "filesystem_read_tokens": fs_read_tokens,
            "model_visible_files": ["pkg/core.py"],
            "files_modified": ["pkg/core.py"] if passed else [],
            "patch_non_empty": passed,
            "patch_sha256": "b" * 64 if passed else None,
            "usage_drop": 0.25 if passed else None,
            "usage_drop_status": "computed" if passed else "unavailable",
            "execution_status": status,
            "inference_latency_ms": 250.0,
        }
    )

    val_obj: dict[str, Any] | None = (
        None
        if retrieval_is_none
        else {
            "docker_execution_status": docker_st,
            "container_image": "swebench/test:latest",
            "test_command": "pytest -q",
            "exit_code": 0 if passed else (None if infra_error else 1),
            "test_outcome": test_out,
            "test_duration_seconds": 1.0,
            "timed_out": False,
            "failure_classification": fail_cat,
        }
    )

    repro_obj: dict[str, Any] = {"manifest_sha256": "0" * 64}
    if timestamp_utc is not None:
        repro_obj["execution_timestamp_utc"] = timestamp_utc

    ident_obj: dict[str, Any] = {
        "experiment_id": experiment_id,
        "run_id": eff_run_id,
        "task_id": task_id,
        "repository_id": "org/unseen_repo",
        "experiment_arm": arm,
        "algorithm_version": "adco_v1_2_1" if arm == "adco_v1_2_1" else "baseline",
        "dataset_split": DatasetSplit.HELD_OUT_PRIMARY_TEST.value,
    }
    if eff_attempt_id != "__OMIT__":
        ident_obj["attempt_id"] = eff_attempt_id

    return {
        "schema_version": "4.4a.1",
        "identity": ident_obj,
        "run_status": status,
        "failure_category": fail_cat,
        "reproducibility": repro_obj,
        "retrieval": retrieval_obj,
        "agent": agent_obj,
        "usage": {
            "input_tokens": None if retrieval_is_none else input_tokens,
            "output_tokens": (None if (retrieval_is_none or input_tokens is None) else 200),
            "cache_read_tokens": None,
            "cache_creation_tokens": None,
            "billed_cost": None if retrieval_is_none else billed_cost,
            "cost_currency": "USD" if (not retrieval_is_none and billed_cost is not None) else None,
            "usage_metadata_source": "test_fixture",
        },
        "validation": val_obj,
    }


def _build_passing_core_records(n_tasks: int = 12, budget: int = 4000) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for i in range(n_tasks):
        tid = f"synth__repo-{i:03d}"
        records.append(
            _make_record(
                task_id=tid,
                arm="adco_v1_2_1",
                budget=budget,
                passed=(i < 11),
                tier2_ratio=1.0,
                billed_cost=None,
            )
        )
        records.append(
            _make_record(
                task_id=tid,
                arm="adco_v1_1",
                budget=budget,
                passed=(i < 2),
                infra_error=(i == n_tasks - 1),
                tier2_ratio=0.90,
                billed_cost=None,
            )
        )
        records.append(
            _make_record(
                task_id=tid,
                arm="bm25_flat",
                budget=budget,
                passed=(i < 10),
                tier2_ratio=0.45,
                billed_cost=None,
            )
        )
        records.append(
            _make_record(
                task_id=tid,
                arm="aider_repomap_style",
                budget=budget,
                passed=(i < 4),
                tier2_ratio=0.80,
                billed_cost=None,
            )
        )
    return records


# ---------------------------------------------------------------------------
# 1. Core Statistical Primitives, Wilcoxon Edge Cases & Cliff's Delta (B-07)
# ---------------------------------------------------------------------------


def test_statistical_primitives_exact_mcnemar_holm_cochran_and_bootstrap() -> None:
    # Exact McNemar: n10=12, n01=2 -> 2 * sum_{k=0..2} C(14,k) / 2^14 = 212/16384
    base = [1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1]
    cand = [0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]
    mcn = exact_mcnemar_test(base, cand)
    assert mcn["n10_cand_only_pass"] == 12
    assert mcn["n01_base_only_pass"] == 2
    assert mcn["n11_both_pass"] == 2
    assert mcn["n00_both_fail"] == 0
    assert mcn["p_value"] == pytest.approx(212 / 16384)
    assert exact_mcnemar_test([1, 0, 1], [1, 0, 1])["p_value"] == 1.0

    # Holm-Bonferroni step-down with None preservation
    adj = holm_bonferroni_adjust([0.04, 0.01, None, 0.03])
    assert adj[1] == pytest.approx(0.03)
    assert adj[3] == pytest.approx(0.06)
    assert adj[0] == pytest.approx(0.06)
    assert adj[2] is None

    # Hand-computed Cochran's Q over k=4 arms, n=8 tasks:
    # col_sums = [3, 1, 0, 7], mean = 2.75, sum(t - mean)^2 = 28.75
    # row_sums = [2, 1, 2, 1, 3, 1, 1, 0] -> sum(L)=11, sum(L^2)=21 -> denom = 4*11 - 21 = 23
    # Q = 4 * 3 * 28.75 / 23 = 345 / 23 = 15.0 exact!
    q_res = cochrans_q_test(
        {
            "bm25_flat": [1, 0, 1, 0, 1, 0, 0, 0],
            "aider_repomap_style": [0, 0, 0, 0, 1, 0, 0, 0],
            "adco_v1_1": [0, 0, 0, 0, 0, 0, 0, 0],
            "adco_v1_2_1": [1, 1, 1, 1, 1, 1, 1, 0],
        }
    )
    assert q_res["df"] == 3
    assert q_res["q_statistic"] == pytest.approx(15.0)
    assert q_res["p_value"] == pytest.approx(0.00181665, rel=1e-4)

    # Deterministic paired bootstrap CI
    ci1 = paired_bootstrap_ci([0.0, 0.0, 1.0, 0.0], [1.0, 1.0, 1.0, 0.0], n_resamples=1000, seed=42)
    ci2 = paired_bootstrap_ci([0.0, 0.0, 1.0, 0.0], [1.0, 1.0, 1.0, 0.0], n_resamples=1000, seed=42)
    assert ci1 == ci2
    assert ci1["ci_low"] <= ci1["mean_diff"] <= ci1["ci_high"]


def test_wilcoxon_zero_diffs_ties_pure_python_fallback_and_cliffs_delta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. All-zero differences
    w_zero = wilcoxon_signed_rank_test([0.5, 0.5, 0.5], [0.5, 0.5, 0.5])
    assert w_zero["n_nonzero"] == 0
    assert w_zero["ties"] == 3
    assert w_zero["wins"] == 0 and w_zero["losses"] == 0
    assert w_zero["statistic"] == 0.0
    assert w_zero["p_value"] == 1.0

    # 2. Mixed zero differences + untied positive differences:
    # 6 non-zero positive diffs (zero_method="wilcox" drops 2 zeros -> m=6, W=0, p=2/64)
    b_mix = [0.5, 0.5, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6]
    c_mix = [0.5, 0.5, 0.9, 0.95, 0.85, 0.8, 0.75, 0.7]
    w_scipy = wilcoxon_signed_rank_test(b_mix, c_mix)
    assert w_scipy["n_paired"] == 8
    assert w_scipy["n_nonzero"] == 6
    assert w_scipy["ties"] == 2
    assert w_scipy["wins"] == 6
    assert w_scipy["statistic"] == pytest.approx(0.0)
    assert w_scipy["p_value"] == pytest.approx(2 / 64)

    # 3. Magnitude ties with SciPy AND pure-Python fallback
    b_ties = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.5]
    c_ties = [1.0, 1.0, 1.0, 1.0, 2.0, 2.0, 0.0, 0.5]
    # diffs = [+1, +1, +1, +1, +2, +2, -1, 0] -> m=7 non-zero, 1 zero tie
    # |d|=1 appears 5 times -> ranks 1..5 -> avg rank 3.0; W_minus=3.0, W_plus=25.0
    # stat = 3.0; mean_W = 7*8/4 = 14.0; tie_term = 5*24 + 2*3 = 126
    # var_W = (7*8*15 - 0.5*126)/24 = (840 - 63)/24 = 777/24 = 32.375
    expected_z = abs(3.0 - 14.0) / math.sqrt(777.0 / 24.0)
    expected_p = math.erfc(expected_z / math.sqrt(2.0))

    real_import = importlib.import_module

    def _no_scipy(name: str, package: str | None = None) -> Any:
        if name == "scipy.stats":
            raise ImportError("simulated missing scipy")
        return real_import(name, package)

    monkeypatch.setattr(analysis_mod.importlib, "import_module", _no_scipy)

    w_fb_untied = wilcoxon_signed_rank_test(b_mix, c_mix)
    assert w_fb_untied["backend"] == "pure_python_fallback"
    assert w_fb_untied["statistic"] == pytest.approx(0.0)
    assert w_fb_untied["p_value"] == pytest.approx(2 / 64)

    w_fb_ties = wilcoxon_signed_rank_test(b_ties, c_ties)
    assert w_fb_ties["backend"] == "pure_python_fallback"
    assert w_fb_ties["n_nonzero"] == 7
    assert w_fb_ties["ties"] == 1
    assert w_fb_ties["statistic"] == pytest.approx(3.0)
    assert w_fb_ties["p_value"] == pytest.approx(expected_p, rel=1e-6)

    # 4. Positive, negative, zero, fractional, and empty Cliff's delta
    assert cliffs_delta([1.0, 2.0], [3.0, 4.0]) == pytest.approx(1.0)
    assert cliffs_delta([3.0, 4.0], [1.0, 2.0]) == pytest.approx(-1.0)
    assert cliffs_delta([1.0, 2.0], [1.0, 2.0]) == pytest.approx(0.0)
    # base=[1,2,3], cand=[2,3,4] -> 6 wins, 1 loss, 2 ties over 9 pairs -> +5/9
    assert cliffs_delta([1.0, 2.0, 3.0], [2.0, 3.0, 4.0]) == pytest.approx(5.0 / 9.0)
    assert cliffs_delta([2.0, 3.0, 4.0], [1.0, 2.0, 3.0]) == pytest.approx(-5.0 / 9.0)
    assert cliffs_delta([], [1.0]) is None


# ---------------------------------------------------------------------------
# 2. B-01: Pre-Retrieval Infrastructure Failures (retrieval=None, budget=None)
# ---------------------------------------------------------------------------


def test_b01_pre_retrieval_infrastructure_failures_recover_budget_and_preserve_nulls(
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=4)

    records = [
        # Task 0: normal completed pass at B=4000
        _make_record(task_id="synth__repo-000", arm="adco_v1_2_1", budget=4000, passed=True),
        # Task 1: pre-retrieval SNAPSHOT_INTEGRITY_ERROR with retrieval=None (hash run_id recovery)
        _make_record(
            task_id="synth__repo-001",
            arm="adco_v1_2_1",
            budget=4000,
            passed=False,
            infra_error=True,
            failure_category=FailureCategory.SNAPSHOT_INTEGRITY_ERROR,
            run_status=RunStatus.INFRASTRUCTURE_ERROR,
            retrieval_is_none=True,
        ),
        # Task 2: pre-retrieval context-extraction crash with retrieval=None (hash run_id recovery)
        _make_record(
            task_id="synth__repo-002",
            arm="adco_v1_2_1",
            budget=4000,
            passed=False,
            infra_error=True,
            failure_category=FailureCategory.INFRASTRUCTURE_ERROR,
            run_status=RunStatus.INFRASTRUCTURE_ERROR,
            retrieval_is_none=True,
        ),
        # Task 3: retrieval dict present but token_budget=None -> recovered safely via run_id
        _make_record(
            task_id="synth__repo-003",
            arm="adco_v1_2_1",
            budget=None,
            passed=False,
            infra_error=True,
            failure_category=FailureCategory.PROVIDER_UNAVAILABLE,
            run_status=RunStatus.INFRASTRUCTURE_ERROR,
            run_id=_make_run_id("synth_phase4", "synth__repo-003", "adco_v1_2_1", 4000),
            tier2_ratio=None,
            budget_ok=None,
        ),
    ]
    # Also add a completely unattributable budget record (unknown run_id + retrieval=None) for bm25
    records.append(
        _make_record(
            task_id="synth__repo-000",
            arm="bm25_flat",
            budget=4000,
            passed=False,
            infra_error=True,
            failure_category=FailureCategory.INFRASTRUCTURE_ERROR,
            run_status=RunStatus.INFRASTRUCTURE_ERROR,
            retrieval_is_none=True,
            run_id="opaque_unmatchable_id",
            attempt_id="opaque_att001",
        )
    )
    rec_path = tmp_path / "records.jsonl"
    rec_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    report = analyze_phase4_records(
        records_path=rec_path,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=100,
        seed=42,
    )
    # Never creates bogus budget 0
    assert report["budgets_observed"] == [4000]
    assert report["ingestion_diagnostics"]["unattributed_budget_record_count"] == 1
    assert (
        report["ingestion_diagnostics"]["budget_source_counts"]["recovered_from_run_id_hash"] == 3
    )

    ad_sum = next(s for s in report["arm_summaries"] if s["experiment_arm"] == "adco_v1_2_1")
    # All 4 tasks were recorded (0 missing!), 1 resolved, 3 recorded infra failures
    assert ad_sum["n_present_in_records"] == 4
    assert ad_sum["n_missing_from_records"] == 0
    assert ad_sum["n_recorded_infrastructure_failures"] == 3
    assert ad_sum["n_infrastructure_failures"] == 3
    assert ad_sum["n_resolved"] == 1
    assert ad_sum["resolve_rate_itt"] == pytest.approx(0.25)
    # Telemetry was NOT invented for retrieval=None or null-tier2 tasks (only task 0 has tier2)
    assert ad_sum["n_tier2_non_null"] == 1
    assert ad_sum["n_budget_evaluated"] == 1
    assert ad_sum["n_budget_missing_or_null"] == 3


# ---------------------------------------------------------------------------
# 3. B-02: Atomic CSV Output & Failure Protection
# ---------------------------------------------------------------------------


def test_b02_atomic_csv_persistence_and_crash_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=6)
    records = _build_passing_core_records(n_tasks=6, budget=4000)
    rec_path = tmp_path / "records.jsonl"
    rec_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    report = analyze_phase4_records(
        records_path=rec_path,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=100,
        seed=42,
    )

    # 1. Verify ALL THREE files (JSON, CSV, MD) route through _atomic_write_text
    out_dir = tmp_path / "atomic_out"
    called_targets: list[Path] = []
    real_atomic = analysis_mod._atomic_write_text

    def _spy_atomic(target: Path, content: str) -> None:
        called_targets.append(target)
        real_atomic(target, content)

    monkeypatch.setattr(analysis_mod, "_atomic_write_text", _spy_atomic)
    jp, cp, mp = write_phase4_analysis_artifacts(report, out_dir)
    assert called_targets == [jp, cp, mp]
    assert "mean_file_precision" in cp.read_text(encoding="utf-8")

    # 2. Simulate os.replace failure on CSV -> existing CSV stays intact & zero .tmp left
    sentinel = "PRESERVED_PREVIOUS_CSV\n"
    cp.write_text(sentinel, encoding="utf-8")
    real_replace = os.replace

    def _fail_csv_replace(src: Any, dst: Any) -> None:
        if Path(dst).name == "phase_4_summary_tables.csv":
            raise OSError("simulated disk full during atomic replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _fail_csv_replace)
    with pytest.raises(OSError, match="simulated disk full"):
        write_phase4_analysis_artifacts(report, out_dir)

    assert cp.read_text(encoding="utf-8") == sentinel
    leftover_tmps = list(out_dir.glob("*.tmp"))
    assert leftover_tmps == []


# ---------------------------------------------------------------------------
# 4. B-03 & B-07: All Five Falsification Gates + Incomplete Evidence Rules
# ---------------------------------------------------------------------------


def test_b03_and_b07_all_five_falsification_gates_pass_fail_missing_and_null(
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=12)

    def _run(recs: list[dict[str, Any]], tag: str) -> dict[str, Any]:
        p = tmp_path / f"recs_{tag}.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
        return analyze_phase4_records(
            records_path=p,
            manifest_path=manifest_path,
            expected_manifest_sha256=manifest_sha,
            n_bootstrap=150,
            seed=42,
        )

    # A. All 5 gates passing
    base_recs = _build_passing_core_records(n_tasks=12, budget=4000)
    r_ok = _run(base_recs, "all_pass")
    assert r_ok["falsification_gates"]["falsified"] is False
    assert r_ok["falsification_gates"]["all_five_gates_passed"] is True
    for gname, gval in r_ok["falsification_gates"]["gates"].items():
        assert gval is True, f"Expected {gname} PASS"

    # B. Gate 1: one observed failure -> False (falsified)
    recs_g1_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    recs_g1_fail[0]["retrieval"]["budget_compliant"] = False
    r_g1_fail = _run(recs_g1_fail, "g1_fail")
    assert r_g1_fail["falsification_gates"]["gates"]["gate1_budget_compliance_100pct"] is False
    assert r_g1_fail["falsification_gates"]["falsified"] is True

    # C. Gate 1 & Gate 2: one missing adco_v1_2_1 observation -> INCOMPLETE (None, NOT True!)
    recs_missing_one = [
        r
        for r in _build_passing_core_records(n_tasks=12, budget=4000)
        if not (
            r["identity"]["task_id"] == "synth__repo-011"
            and r["identity"]["experiment_arm"] == "adco_v1_2_1"
        )
    ]
    r_miss = _run(recs_missing_one, "g1_g2_missing_one")
    fg_miss = r_miss["falsification_gates"]
    assert fg_miss["gates"]["gate1_budget_compliance_100pct"] is None
    assert fg_miss["gate_details"]["gate1_budget_compliance_100pct"]["status"] == "INCOMPLETE"
    assert fg_miss["gates"]["gate2_strict_regime_tier2_complete_100pct"] is None
    assert (
        fg_miss["gate_details"]["gate2_strict_regime_tier2_complete_100pct"]["status"]
        == "INCOMPLETE"
    )
    assert fg_miss["all_five_gates_passed"] is False

    # D. Gate 1: one None budget_compliant -> INCOMPLETE (None, NOT True!)
    recs_g1_null = _build_passing_core_records(n_tasks=12, budget=4000)
    recs_g1_null[0]["retrieval"]["budget_compliant"] = None
    r_g1_null = _run(recs_g1_null, "g1_null")
    assert r_g1_null["falsification_gates"]["gates"]["gate1_budget_compliance_100pct"] is None
    assert (
        r_g1_null["falsification_gates"]["gate_details"]["gate1_budget_compliance_100pct"]["status"]
        == "INCOMPLETE"
    )
    assert r_g1_null["falsification_gates"]["all_five_gates_passed"] is False

    # E. Gate 2: one strict cell with tier2_complete_ratio < 1.0 -> False (falsified)
    recs_g2_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    recs_g2_fail[0]["retrieval"]["tier2_complete_ratio"] = 0.92
    r_g2_fail = _run(recs_g2_fail, "g2_fail")
    assert (
        r_g2_fail["falsification_gates"]["gates"]["gate2_strict_regime_tier2_complete_100pct"]
        is False
    )
    assert r_g2_fail["falsification_gates"]["falsified"] is True

    # F. Gate 2: one strict cell with tier2_complete_ratio=None -> INCOMPLETE (None, NOT True!)
    recs_g2_null = _build_passing_core_records(n_tasks=12, budget=4000)
    recs_g2_null[0]["retrieval"]["tier2_complete_ratio"] = None
    r_g2_null = _run(recs_g2_null, "g2_null")
    assert (
        r_g2_null["falsification_gates"]["gates"]["gate2_strict_regime_tier2_complete_100pct"]
        is None
    )
    assert (
        r_g2_null["falsification_gates"]["gate_details"][
            "gate2_strict_regime_tier2_complete_100pct"
        ]["status"]
        == "INCOMPLETE"
    )

    # G. Entirely missing required arm (adco_v1_2_1 absent) -> MISSING_ARM (None)
    recs_no_v121 = [
        r
        for r in _build_passing_core_records(n_tasks=12, budget=4000)
        if r["identity"]["experiment_arm"] != "adco_v1_2_1"
    ]
    r_no_arm = _run(recs_no_v121, "missing_v121_arm")
    assert r_no_arm["falsification_gates"]["gates"]["gate1_budget_compliance_100pct"] is None
    assert (
        r_no_arm["falsification_gates"]["gate_details"]["gate1_budget_compliance_100pct"]["status"]
        == "MISSING_ARM"
    )
    assert (
        r_no_arm["falsification_gates"]["gates"]["gate2_strict_regime_tier2_complete_100pct"]
        is None
    )
    assert r_no_arm["falsification_gates"]["all_five_gates_passed"] is False

    # H. Gate 3 fail: P1 not significantly better than adco_v1_1 (equal resolve rate)
    recs_g3_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    for r in recs_g3_fail:
        if r["identity"]["experiment_arm"] == "adco_v1_1":
            r["run_status"] = RunStatus.COMPLETED.value
            r["failure_category"] = FailureCategory.NONE.value
            r["validation"]["docker_execution_status"] = DockerExecutionStatus.PASSED.value
            r["validation"]["test_outcome"] = True
    r_g3_fail = _run(recs_g3_fail, "g3_fail")
    assert r_g3_fail["falsification_gates"]["gates"]["gate3_p1_holm_significant_recovery"] is False
    assert r_g3_fail["falsification_gates"]["falsified"] is True

    # I. Gate 4 fail: FEATURE regression (adco_v1_2_1 passes 1/4 feature tasks vs adco_v1_1 2/4)
    recs_g4_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    for r in recs_g4_fail:
        if r["identity"]["experiment_arm"] == "adco_v1_2_1" and r["identity"]["task_id"] in (
            "synth__repo-001",
            "synth__repo-002",
            "synth__repo-003",
        ):
            r["failure_category"] = FailureCategory.AGENT_TEST_FAILED.value
            r["validation"]["docker_execution_status"] = DockerExecutionStatus.TEST_FAILED.value
            r["validation"]["test_outcome"] = False
    r_g4_fail = _run(recs_g4_fail, "g4_fail")
    assert (
        r_g4_fail["falsification_gates"]["gates"]["gate4_no_feature_category_regression"] is False
    )
    assert r_g4_fail["falsification_gates"]["falsified"] is True

    # J. Gate 5 fail: B=4000 resolve rate below bm25_flat by >3pp OR tier2 not higher
    recs_g5_rate_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    for r in recs_g5_rate_fail:
        if r["identity"]["experiment_arm"] == "bm25_flat":
            r["validation"]["docker_execution_status"] = DockerExecutionStatus.PASSED.value
            r["validation"]["test_outcome"] = True
    # adco_v1_2_1 is 11/12 (91.7%), bm25_flat is 12/12 (100%) -> diff -8.3pp < -3pp
    r_g5_fail1 = _run(recs_g5_rate_fail, "g5_rate_fail")
    assert (
        r_g5_fail1["falsification_gates"]["gates"][
            "gate5_b4000_noninferior_vs_bm25_with_higher_tier2"
        ]
        is False
    )

    recs_g5_t2_fail = _build_passing_core_records(n_tasks=12, budget=4000)
    for r in recs_g5_t2_fail:
        if r["identity"]["experiment_arm"] == "bm25_flat":
            r["retrieval"]["tier2_complete_ratio"] = 1.0
    r_g5_fail2 = _run(recs_g5_t2_fail, "g5_t2_fail")
    assert (
        r_g5_fail2["falsification_gates"]["gates"][
            "gate5_b4000_noninferior_vs_bm25_with_higher_tier2"
        ]
        is False
    )


# ---------------------------------------------------------------------------
# 5. B-04: Malformed JSONL, Non-Object Records, Orphans & CLI Error Messages
# ---------------------------------------------------------------------------


def test_b04_robust_jsonl_ingestion_validation_orphans_and_cli_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=2)
    valid_rec = _make_record(task_id="synth__repo-000", arm="adco_v1_2_1", budget=4000, passed=True)
    orphan_rec = _make_record(
        task_id="unknown__outside_manifest-999", arm="adco_v1_2_1", budget=4000, passed=True
    )

    # 1. Malformed JSON on line 2 raises JSONLValidationError with exact line number & CLI exit 1
    bad_json_path = tmp_path / "bad_json.jsonl"
    bad_json_path.write_text(json.dumps(valid_rec) + "\n{broken json\n", encoding="utf-8")
    with pytest.raises(JSONLValidationError, match=r":2: malformed JSON"):
        analyze_phase4_records(
            records_path=bad_json_path,
            manifest_path=manifest_path,
            expected_manifest_sha256=manifest_sha,
        )
    rc = cli_main(
        [
            "eval",
            "analyze",
            "--records",
            str(bad_json_path),
            "--manifest",
            str(manifest_path),
            "--manifest-sha256",
            manifest_sha,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert ":2: malformed JSON" in captured.err

    # 2. Non-object JSON record rejected
    non_obj_path = tmp_path / "non_obj.jsonl"
    non_obj_path.write_text(json.dumps(valid_rec) + "\n[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(JSONLValidationError, match=r":2: expected JSON object"):
        analyze_phase4_records(records_path=non_obj_path, manifest_path=manifest_path)

    # 3. Missing required identity field rejected
    bad_ident_path = tmp_path / "bad_ident.jsonl"
    bad_ident_path.write_text(
        json.dumps({"identity": {"experiment_arm": "adco_v1_2_1"}}) + "\n", encoding="utf-8"
    )
    with pytest.raises(JSONLValidationError, match=r":1: missing or empty 'identity\.task_id'"):
        analyze_phase4_records(records_path=bad_ident_path, manifest_path=manifest_path)

    # 4. Invalid non-int token_budget rejected (whereas null is allowed & handled safely)
    bad_budget_path = tmp_path / "bad_budget.jsonl"
    bad_b_rec = _make_record(task_id="synth__repo-000", arm="adco_v1_2_1", budget=4000)
    bad_b_rec["retrieval"]["token_budget"] = "not_an_int"
    bad_budget_path.write_text(json.dumps(bad_b_rec) + "\n", encoding="utf-8")
    with pytest.raises(JSONLValidationError, match=r":1: invalid 'retrieval\.token_budget'"):
        analyze_phase4_records(records_path=bad_budget_path, manifest_path=manifest_path)

    # 5. Partial analysis with error_policy="skip_invalid" + orphan task reporting
    mixed_path = tmp_path / "mixed.jsonl"
    mixed_path.write_text(
        "\n".join(
            [
                json.dumps(valid_rec),
                "{malformed line 2",
                "[42]",
                json.dumps(orphan_rec),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    partial_rep = analyze_phase4_records(
        records_path=mixed_path,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=50,
        error_policy="skip_invalid",
    )
    diag = partial_rep["ingestion_diagnostics"]
    assert diag["invalid_record_count"] == 2
    assert [e["line_number"] for e in diag["invalid_records"]] == [2, 3]
    assert diag["orphan_record_count"] == 1
    assert diag["orphan_task_ids"] == ["unknown__outside_manifest-999"]
    # Valid task 0 preserved in manifest denominator N=2, orphan NOT added to N!
    ad_sum = partial_rep["arm_summaries"][0]
    assert ad_sum["n_manifest_tasks"] == 2
    assert ad_sum["n_present_in_records"] == 1
    assert ad_sum["n_resolved"] == 1


# ---------------------------------------------------------------------------
# 6. B-05: Protocol 37 Metrics, Cochran Core-Arm Completeness & Holm Separation
# ---------------------------------------------------------------------------


def test_b05_protocol_metrics_cochran_partial_arms_and_holm_family_separation(
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=10, expected_symbols=["foo", "bar"])

    records: list[dict[str, Any]] = []
    for i in range(10):
        tid = f"synth__repo-{i:03d}"
        # Only 3 of 4 live core arms (omit aider_repomap_style) + 2 secondary ablations
        # File PRF for adco_v1_2_1: selected=["pkg/core.py"] vs expected=["pkg/core.py", ...]
        # -> precision=1.0, recall=0.5, F1=2/3!
        records.append(
            _make_record(
                task_id=tid,
                arm="adco_v1_2_1",
                budget=4000,
                passed=(i < 9),
                tier2_ratio=1.0,
                tier1_degraded=1 if i == 0 else 0,
                omitted_deps=2 if i == 1 else 0,
                solver_regime="degraded_recovery" if i == 0 else "strict",
                selected_files=["pkg/core.py"],
                selected_symbol_names=["foo", "baz"],  # P=0.5, R=0.5, F1=0.5 vs ["foo", "bar"]
                billed_cost=0.0,  # Genuine local zero billing (NOT None!)
                agent_turns=3,
                fs_read_tokens=200,
                model_visible_tokens=1200,
            )
        )
        # adco_v1_1: no selected_symbol_names (hashed selected_nodes only -> symbol PRF stays None!)
        records.append(
            _make_record(
                task_id=tid,
                arm="adco_v1_1",
                budget=4000,
                passed=(i < 1),
                tier2_ratio=0.8,
                billed_cost=None,  # Unavailable cost stays None!
            )
        )
        records.append(
            _make_record(
                task_id=tid,
                arm="bm25_flat",
                budget=4000,
                passed=(i < 7),
                tier2_ratio=0.4,
            )
        )
        # Secondary/ablation arms: must NEVER alter primary 2-way Holm p-values!
        records.append(_make_record(task_id=tid, arm="A0_no_oop_res", budget=4000, passed=(i < 5)))
        records.append(
            _make_record(task_id=tid, arm="A1_v11_fidelity", budget=4000, passed=(i < 2))
        )

    rec_path = tmp_path / "records.jsonl"
    rec_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    report = analyze_phase4_records(
        records_path=rec_path,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=100,
        seed=42,
    )

    # 1. Spec 37 §5.1 telemetry & ContextBench file + symbol PRF + genuine 0.0 vs None
    ad = next(s for s in report["arm_summaries"] if s["experiment_arm"] == "adco_v1_2_1")
    v11 = next(s for s in report["arm_summaries"] if s["experiment_arm"] == "adco_v1_1")
    assert ad["mean_file_precision"] == pytest.approx(1.0)
    assert ad["mean_file_recall"] == pytest.approx(0.5)
    assert ad["mean_file_f1"] == pytest.approx(2.0 / 3.0, abs=1e-5)
    assert ad["mean_symbol_precision"] == pytest.approx(0.5)
    assert ad["mean_symbol_recall"] == pytest.approx(0.5)
    assert ad["mean_symbol_f1"] == pytest.approx(0.5)
    assert ad["mean_agent_turns"] == pytest.approx(3.0)
    assert ad["mean_model_visible_context_tokens"] == pytest.approx(1200.0)
    assert ad["mean_agent_filesystem_read_tokens"] == pytest.approx(200.0)
    assert ad["total_tier1_degraded_count"] == 1
    assert ad["total_omitted_dependency_count"] == 2
    assert ad["solver_regime_distribution"] == {"degraded_recovery": 1, "strict": 9}
    assert ad["mean_billed_cost_usd"] == pytest.approx(0.0)
    assert ad["n_billed_cost_non_null"] == 10
    # Unavailable cost & hashed-only symbol IDs remain strictly None!
    assert v11["mean_billed_cost_usd"] is None
    assert v11["mean_symbol_f1"] is None
    assert v11["symbol_prf_availability"]["unavailable_schema_records_hashed_symbol_ids_only"] == 10

    # 2. Cochran's Q explicitly tracks missing core arm (3/4 present)
    q = report["omnibus_cochrans_q"]["4000"]
    assert q["k"] == 3
    assert q["df"] == 2
    assert q["all_four_core_arms_present"] is False
    assert q["missing_core_arms"] == ["aider_repomap_style"]

    # 3. Primary 2-way Holm family is strictly isolated from the 2 secondary/ablation arms!
    p1 = next(ep for ep in report["primary_endpoints"] if ep["endpoint_id"] == "P1_B4000")
    p2 = next(ep for ep in report["primary_endpoints"] if ep["endpoint_id"] == "P2_B4000")
    p1_raw = p1["resolve_rate_mcnemar"]["p_value"]
    p2_raw = p2["resolve_rate_mcnemar"]["p_value"]
    assert p1_raw < p2_raw
    # Exact 2-way Holm: smallest * 2, larger * 1 (NOT * 4 despite 2 secondary arms!)
    assert p1["holm_adjusted_p_value_primary_family"] == pytest.approx(min(1.0, 2.0 * p1_raw))
    assert p2["holm_adjusted_p_value_primary_family"] == pytest.approx(
        max(min(1.0, 2.0 * p1_raw), p2_raw)
    )
    assert len(report["secondary_and_ablation_comparisons"]) == 2
    sec_raws = [
        sc["resolve_rate_mcnemar"]["p_value"] for sc in report["secondary_and_ablation_comparisons"]
    ]
    expected_sec_holm = holm_bonferroni_adjust(sec_raws)
    for sc, exp_h in zip(
        report["secondary_and_ablation_comparisons"], expected_sec_holm, strict=True
    ):
        assert sc["holm_adjusted_p_value_secondary_family"] == pytest.approx(exp_h)


# ---------------------------------------------------------------------------
# 7. B-06: Deterministic, Line-Order-Invariant Attempt Selection
# ---------------------------------------------------------------------------


def test_b06_deterministic_attempt_selection_reordering_older_completed_and_missing_metadata(
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=4)

    # Task 0: att001 infra error (10:00) -> att002 COMPLETED pass (10:05) => select att002 (pass)
    t0_a1 = _make_record(
        task_id="synth__repo-000",
        arm="adco_v1_2_1",
        budget=4000,
        passed=False,
        infra_error=True,
        attempt_num=1,
        timestamp_utc="2026-12-16T10:00:00+00:00",
    )
    t0_a2 = _make_record(
        task_id="synth__repo-000",
        arm="adco_v1_2_1",
        budget=4000,
        passed=True,
        attempt_num=2,
        timestamp_utc="2026-12-16T10:05:00+00:00",
    )

    # Task 1: older COMPLETED fail (10:00) + newer INFRA error (10:10) => select older COMPLETED
    t1_a1 = _make_record(
        task_id="synth__repo-001",
        arm="adco_v1_2_1",
        budget=4000,
        passed=False,
        attempt_num=1,
        timestamp_utc="2026-12-16T10:00:00+00:00",
    )
    t1_a2 = _make_record(
        task_id="synth__repo-001",
        arm="adco_v1_2_1",
        budget=4000,
        passed=False,
        infra_error=True,
        attempt_num=2,
        timestamp_utc="2026-12-16T10:10:00+00:00",
    )

    # Task 2: two COMPLETED attempts (earliest 10:00 failed, later 10:05 passed)
    # Per Spec 37 §4.2 single-pass protocol, earliest COMPLETED (att001) is authoritative!
    t2_a1 = _make_record(
        task_id="synth__repo-002",
        arm="adco_v1_2_1",
        budget=4000,
        passed=False,
        attempt_num=1,
        timestamp_utc="2026-12-16T10:00:00+00:00",
    )
    t2_a2 = _make_record(
        task_id="synth__repo-002",
        arm="adco_v1_2_1",
        budget=4000,
        passed=True,
        attempt_num=2,
        timestamp_utc="2026-12-16T10:05:00+00:00",
    )

    # Task 3: missing timestamps & duplicate attempt_id -> deterministic across reversed order
    t3_a1 = _make_record(
        task_id="synth__repo-003",
        arm="adco_v1_2_1",
        budget=4000,
        passed=True,
        attempt_id="dup_att_001",
        timestamp_utc=None,
    )
    t3_a2 = _make_record(
        task_id="synth__repo-003",
        arm="adco_v1_2_1",
        budget=4000,
        passed=False,
        infra_error=True,
        attempt_id="dup_att_001",
        timestamp_utc=None,
    )

    fwd = [t0_a1, t0_a2, t1_a1, t1_a2, t2_a1, t2_a2, t3_a1, t3_a2]
    rev = list(reversed(fwd))

    p_fwd = tmp_path / "fwd.jsonl"
    p_rev = tmp_path / "rev.jsonl"
    p_fwd.write_text("\n".join(json.dumps(r) for r in fwd) + "\n", encoding="utf-8")
    p_rev.write_text("\n".join(json.dumps(r) for r in rev) + "\n", encoding="utf-8")

    rep_fwd = analyze_phase4_records(
        records_path=p_fwd,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=50,
        seed=42,
    )
    rep_rev = analyze_phase4_records(
        records_path=p_rev,
        manifest_path=manifest_path,
        expected_manifest_sha256=manifest_sha,
        n_bootstrap=50,
        seed=42,
    )

    # Identical authoritative outcomes and audit trails regardless of JSONL line order
    assert rep_fwd["arm_summaries"] == rep_rev["arm_summaries"]
    assert (
        rep_fwd["attempt_audit_multi_attempt_cells"] == rep_rev["attempt_audit_multi_attempt_cells"]
    )

    ad = rep_fwd["arm_summaries"][0]
    # Task 0 passed (att002), Task 1 agent-failed (att001, NOT infra!), Task 2 failed (att001),
    # Task 3 passed (completed beats infra) -> 2 resolved, 2 agent failures, 0 infra failures
    assert ad["n_resolved"] == 2
    assert ad["n_agent_failures"] == 2
    assert ad["n_infrastructure_failures"] == 0

    # All attempts preserved in audit output & duplicate/missing metadata diagnosed
    audit_by_tid = {
        entry["task_id"]: entry for entry in rep_fwd["attempt_audit_multi_attempt_cells"]
    }
    assert len(audit_by_tid) == 4
    assert audit_by_tid["synth__repo-000"]["selected_attempt_id"].endswith("_att002")
    assert audit_by_tid["synth__repo-001"]["selected_attempt_id"].endswith("_att001")
    assert audit_by_tid["synth__repo-002"]["selected_attempt_id"].endswith("_att001")
    assert len(audit_by_tid["synth__repo-002"]["attempts"]) == 2
    assert rep_fwd["ingestion_diagnostics"]["duplicate_attempt_id_count"] == 1
    assert rep_fwd["ingestion_diagnostics"]["missing_timestamp_count"] == 2


# ---------------------------------------------------------------------------
# 8. CLI Smoke Test (`graphlox eval analyze`)
# ---------------------------------------------------------------------------


def test_cli_eval_analyze_end_to_end(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_sha = _make_manifest(manifest_path, n_tasks=6)
    records = _build_passing_core_records(n_tasks=6, budget=4000)
    rec_path = tmp_path / "records.jsonl"
    rec_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    cli_out = tmp_path / "cli_analysis_out"
    rc = cli_main(
        [
            "eval",
            "analyze",
            "--records",
            str(rec_path),
            "--manifest",
            str(manifest_path),
            "--manifest-sha256",
            manifest_sha,
            "--bootstrap-resamples",
            "100",
            "--export-output",
            str(cli_out),
            "--format",
            "text",
        ]
    )
    assert rc == 0
    assert (cli_out / "phase_4_statistical_report.json").is_file()
    assert (cli_out / "phase_4_summary_tables.csv").is_file()
    assert (cli_out / "phase_4_statistical_report.md").is_file()
