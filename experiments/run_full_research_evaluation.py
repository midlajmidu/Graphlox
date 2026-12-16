"""Reproducible GraphLox Research Evaluation Suite (18 Tasks x 4 Repos x 3 Budgets x 10 Arms).

Executes:
1. Experiment 1: 540-run controlled comparison of ADCO v1.1 against 9 baseline/ablation/oracle
   arms across 4 strictly repo-disjoint Python repositories (calibration vs. test splits).
2. Experiment 2: Multi-turn (3-turn) UDD-1 TWO_ZONE_APPEND_ONLY vs. FRESH_RENDER prefix
   preservation & stale-hash invalidation study across all 4 repositories.

Run with:
    uv run python experiments/run_full_research_evaluation.py
"""

from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import time
from pathlib import Path
from typing import Any

from graphlox.assembly import (
    AssemblyConfig,
    AssemblyMode,
    ContextAssembler,
    create_session_state,
)
from graphlox.benchmarks import (
    DEFAULT_OFFLINE_ARMS,
    BenchmarkTask,
    run_benchmark_suite,
    verify_repo_disjoint_splits,
    write_benchmark_artifacts,
)
from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository, scan_python_repository
from graphlox.intelligence import TaskKind, generate_candidates
from graphlox.optimization import ADCOOptimizer, TiktokenTokenizer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASETS_DIR = PROJECT_ROOT / "experiments" / "datasets"
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"


def _repo_snapshot_hash(repo_root: Path) -> dict[str, Any]:
    scan = scan_python_repository(repo_root)
    digest = hashlib.sha256(
        "\n".join(f"{sf.relative_path}:{sf.content_hash}" for sf in scan.files).encode("utf-8")
    ).hexdigest()
    return {
        "repo_id": scan.repository.repo_id,
        "root": str(repo_root.relative_to(PROJECT_ROOT)),
        "file_count": len(scan.files),
        "total_bytes": scan.total_bytes,
        "snapshot_sha256": digest,
    }


def build_18_task_4_repo_suite() -> tuple[BenchmarkTask, ...]:
    """Construct strictly repo-disjoint 18-task corpus across 4 distinct Python repositories."""
    sample_repo = str(PROJECT_ROOT / "tests" / "fixtures" / "python_repositories" / "sample_repo")
    billing_repo = str(PROJECT_ROOT / "examples" / "billing_demo")
    taskflow_repo = str(DATASETS_DIR / "repos" / "taskflow_repo")
    graphlox_src = str(PROJECT_ROOT / "src")

    return (
        # ---------------- CALIBRATION SPLIT (2 repos: sample_repo, billing_demo) ----------------
        BenchmarkTask(
            task_id="cal_01_auth_verify",
            repo_name="sample_repo",
            repo_root=sample_repo,
            split="calibration",
            task_text="Fix `AuthService.verify` in pkg/service.py when calling `normalize_token`",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("AuthService.verify", "normalize_token"),
        ),
        BenchmarkTask(
            task_id="cal_02_base_service",
            repo_name="sample_repo",
            repo_root=sample_repo,
            split="calibration",
            task_text=(
                "Refactor `BaseService` inheritance contract in pkg/base.py and `AuthService`"
            ),
            task_kind=TaskKind.REFACTOR,
            gold_symbol_names=("BaseService", "AuthService"),
        ),
        BenchmarkTask(
            task_id="cal_03_token_helper",
            repo_name="sample_repo",
            repo_root=sample_repo,
            split="calibration",
            task_text="Add edge-case tests for `normalize_token` in pkg/helpers.py",
            task_kind=TaskKind.TEST,
            gold_symbol_names=("normalize_token", "test_verify_flow"),
        ),
        BenchmarkTask(
            task_id="cal_04_invoice_total",
            repo_name="billing_demo",
            repo_root=billing_repo,
            split="calibration",
            task_text=(
                "Fix `InvoiceCalculator.calculate_total` in billing/invoice.py when applying "
                "`PercentageDiscount.apply` and calling `normalize_currency`"
            ),
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=(
                "InvoiceCalculator.calculate_total",
                "PercentageDiscount.apply",
                "normalize_currency",
            ),
        ),
        BenchmarkTask(
            task_id="cal_05_discount_hierarchy",
            repo_name="billing_demo",
            repo_root=billing_repo,
            split="calibration",
            task_text=(
                "Extend `DiscountPolicy` and `PercentageDiscount` in billing/discounts.py "
                "using `round_cents`"
            ),
            task_kind=TaskKind.FEATURE,
            gold_symbol_names=("DiscountPolicy", "PercentageDiscount", "round_cents"),
        ),
        BenchmarkTask(
            task_id="cal_06_invoice_tests",
            repo_name="billing_demo",
            repo_root=billing_repo,
            split="calibration",
            task_text=(
                "Expand `test_invoice_calculator_applies_percentage_discount` for `InvoiceSummary`"
            ),
            task_kind=TaskKind.TEST,
            gold_symbol_names=(
                "test_invoice_calculator_applies_percentage_discount",
                "InvoiceSummary",
            ),
        ),
        # ---------------- HELD-OUT TEST SPLIT (2 disjoint repos: taskflow_repo, graphlox_src) ---
        BenchmarkTask(
            task_id="test_01_dag_cycle",
            repo_name="taskflow_repo",
            repo_root=taskflow_repo,
            split="test",
            task_text=(
                "Fix `WorkflowDAG.topological_order` cycle detection raising `CycleDetectedError` "
                "in taskflow/dag.py"
            ),
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("WorkflowDAG.topological_order", "CycleDetectedError"),
        ),
        BenchmarkTask(
            task_id="test_02_retry_backoff",
            repo_name="taskflow_repo",
            repo_root=taskflow_repo,
            split="test",
            task_text=(
                "Update `ExponentialBackoffPolicy.compute_delay` inheriting from `RetryPolicy` "
                "in taskflow/retry.py"
            ),
            task_kind=TaskKind.FEATURE,
            gold_symbol_names=("ExponentialBackoffPolicy.compute_delay", "RetryPolicy"),
        ),
        BenchmarkTask(
            task_id="test_03_runner_retry",
            repo_name="taskflow_repo",
            repo_root=taskflow_repo,
            split="test",
            task_text=(
                "Fix `WorkflowRunner.run_task_with_retry` raising `RetryExhaustedError` and "
                "recording `RunRecord` in `ExecutionLedger`"
            ),
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=(
                "WorkflowRunner.run_task_with_retry",
                "RetryExhaustedError",
                "ExecutionLedger.record",
            ),
        ),
        BenchmarkTask(
            task_id="test_04_ledger_rate",
            repo_name="taskflow_repo",
            repo_root=taskflow_repo,
            split="test",
            task_text=(
                "Refactor `ExecutionLedger.success_rate` and `history_for` in taskflow/ledger.py"
            ),
            task_kind=TaskKind.REFACTOR,
            gold_symbol_names=("ExecutionLedger.success_rate", "ExecutionLedger.history_for"),
        ),
        BenchmarkTask(
            task_id="test_05_workflow_exec",
            repo_name="taskflow_repo",
            repo_root=taskflow_repo,
            split="test",
            task_text=(
                "Explain `WorkflowRunner.execute_workflow` calling `topological_order` "
                "tested by `test_workflow_runner_executes_dag_in_order`"
            ),
            task_kind=TaskKind.EXPLAIN,
            gold_symbol_names=(
                "WorkflowRunner.execute_workflow",
                "WorkflowDAG.topological_order",
                "test_workflow_runner_executes_dag_in_order",
            ),
        ),
        BenchmarkTask(
            task_id="test_06_ppr_dangling",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Fix `compute_fixed_seed_ppr` dangling node handling in intelligence/ppr.py",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("compute_fixed_seed_ppr",),
        ),
        BenchmarkTask(
            task_id="test_07_candidate_gen",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Update `generate_candidates` and `expand_dependencies` priority damping",
            task_kind=TaskKind.FEATURE,
            gold_symbol_names=("generate_candidates", "expand_dependencies"),
        ),
        BenchmarkTask(
            task_id="test_08_adco_objective",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text=(
                "Verify `ADCOObjectiveEvaluator.marginal_gain` and `apply_bundle` monotonicity"
            ),
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("ADCOObjectiveEvaluator.marginal_gain", "apply_bundle"),
        ),
        BenchmarkTask(
            task_id="test_09_mandatory_bundles",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text=(
                "Inspect `build_and_degrade_bundle` and `mandatory_dependencies_for` 1-hop rules"
            ),
            task_kind=TaskKind.EXPLAIN,
            gold_symbol_names=("build_and_degrade_bundle", "mandatory_dependencies_for"),
        ),
        BenchmarkTask(
            task_id="test_10_sqlite_store",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Audit `SQLiteGraphStore.save_graph` and `load_graph` transaction safety",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("SQLiteGraphStore.save_graph", "SQLiteGraphStore.load_graph"),
        ),
        BenchmarkTask(
            task_id="test_11_provenance_freshness",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text=(
                "Fix `build_evidence_provenance` freshness verification with `SourceHashProvider`"
            ),
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("build_evidence_provenance", "build_selection_provenance"),
        ),
        BenchmarkTask(
            task_id="test_12_two_zone_session",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Explain `reconcile_two_zone_turn` and `acknowledge_delivery` in session.py",
            task_kind=TaskKind.EXPLAIN,
            gold_symbol_names=("reconcile_two_zone_turn", "acknowledge_delivery"),
        ),
    )


def _shared_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


def run_two_zone_multiturn_study() -> list[dict[str, Any]]:
    """Controlled 3-turn study measuring shared byte-0 prefix tokens: TWO_ZONE vs FRESH_RENDER."""
    tok = TiktokenTokenizer()
    opt = ADCOOptimizer(tokenizer=tok)
    asm = ContextAssembler(tokenizer=tok)

    trajectories: list[tuple[str, Path, tuple[str, str, str], int, int]] = [
        (
            "traj_sample_repo",
            PROJECT_ROOT / "tests" / "fixtures" / "python_repositories" / "sample_repo",
            (
                "Fix `AuthService.verify` in pkg/service.py",
                "Check `AuthService.verify` calling `normalize_token` and `BaseService`",
                "Update `test_verify_flow` after editing `AuthService.verify`",
            ),
            400,
            650,
        ),
        (
            "traj_billing_demo",
            PROJECT_ROOT / "examples" / "billing_demo",
            (
                "Fix `InvoiceCalculator.calculate_total` in billing/invoice.py",
                "Review `PercentageDiscount.apply` and `normalize_currency`",
                "Add validation test in `test_invoice_calculator_applies_percentage_discount`",
            ),
            400,
            650,
        ),
        (
            "traj_taskflow_repo",
            DATASETS_DIR / "repos" / "taskflow_repo",
            (
                "Fix `WorkflowRunner.run_task_with_retry` in taskflow/runner.py",
                "Inspect `WorkflowDAG.topological_order` and `ExponentialBackoffPolicy`",
                "Verify `ExecutionLedger.record` and `RetryExhaustedError` handling",
            ),
            450,
            750,
        ),
        (
            "traj_graphlox_src",
            PROJECT_ROOT / "src",
            (
                "Fix `compute_fixed_seed_ppr` dangling node handling in intelligence/ppr.py",
                "Inspect `generate_candidates` and `expand_dependencies` priority damping",
                "Check `ADCOObjectiveEvaluator.marginal_gain` integration with PPR scores",
            ),
            500,
            900,
        ),
    ]

    rows: list[dict[str, Any]] = []
    for traj_id, repo_path, turn_tasks, t1_budget, t23_budget in trajectories:
        graph = build_code_graph(extract_python_repository(repo_path, include_tier3_content=True))
        for mode in (AssemblyMode.FRESH_RENDER, AssemblyMode.TWO_ZONE_APPEND_ONLY):
            sess = (
                create_session_state(f"{traj_id}_{mode.value}", graph.repo_id)
                if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
                else None
            )
            prev_text = ""
            for turn_idx, task_text in enumerate(turn_tasks, start=1):
                budget = t1_budget if turn_idx == 1 else t23_budget
                intel = generate_candidates(graph, task_text, task_kind=TaskKind.BUG_FIX)
                adco = opt.optimize(graph, intel, token_budget=budget)
                res = asm.assemble_turn(
                    graph,
                    adco.selection,
                    AssemblyConfig(mode=mode, token_budget=budget),
                    intelligence=intel,
                    session_state=sess,
                    turn_index=turn_idx,
                )
                shared_chars = _shared_prefix_len(prev_text, res.rendered_text) if prev_text else 0
                shared_tokens = (
                    tok.count_tokens(res.rendered_text[:shared_chars]) if shared_chars else 0
                )
                ratio = (
                    shared_tokens / res.context.total_tokens
                    if (turn_idx > 1 and res.context.total_tokens > 0)
                    else 0.0
                )
                rows.append(
                    {
                        "trajectory_id": traj_id,
                        "repo_name": repo_path.name,
                        "mode": mode.value,
                        "turn_index": turn_idx,
                        "token_budget": budget,
                        "total_tokens": res.context.total_tokens,
                        "budget_compliant": res.context.total_tokens <= budget,
                        "stable_zone_tokens": res.context.stable_zone_tokens,
                        "dynamic_zone_tokens": res.context.dynamic_zone_tokens,
                        "shared_prefix_chars": shared_chars,
                        "shared_prefix_tokens": shared_tokens,
                        "prefix_preservation_ratio": round(ratio, 6),
                        "prefix_reset_occurred": res.prefix_reset_occurred,
                        "context_epoch": res.context.context_epoch,
                        "live_provider_cache_read_tokens": None,
                    }
                )
                prev_text = res.rendered_text
                if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY and sess is not None:
                    sess = asm.acknowledge_delivery(sess, res.context)
    return rows


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    tasks = build_18_task_4_repo_suite()
    assert verify_repo_disjoint_splits(tasks), "Calibration and test splits MUST be repo-disjoint!"

    # Save pinned dataset & repo snapshot manifest.
    repo_roots = {
        "sample_repo": PROJECT_ROOT / "tests" / "fixtures" / "python_repositories" / "sample_repo",
        "billing_demo": PROJECT_ROOT / "examples" / "billing_demo",
        "taskflow_repo": DATASETS_DIR / "repos" / "taskflow_repo",
        "graphlox_src": PROJECT_ROOT / "src",
    }

    def _portable_task_dict(task: BenchmarkTask) -> dict[str, Any]:
        d = task.to_dict()
        d["repo_root"] = Path(task.repo_root).resolve().relative_to(PROJECT_ROOT).as_posix()
        return d

    manifest = {
        "schema_version": "1.0",
        "repo_disjoint_verified": True,
        "repositories": {name: _repo_snapshot_hash(p) for name, p in repo_roots.items()},
        "tasks": [_portable_task_dict(t) for t in tasks],
    }
    (DATASETS_DIR / "manifest_18task_4repo.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )

    # Experiment 1: 18 tasks x 3 budgets x 10 arms = 540 controlled runs.
    budgets = (400, 1000, 2000)
    print(
        f"Running Experiment 1: {len(tasks)} tasks x {len(budgets)} budgets x 10 arms = 540 runs..."
    )
    report = run_benchmark_suite(
        tasks,
        budgets=budgets,
        arms=DEFAULT_OFFLINE_ARMS,
        include_milp_oracle=True,
        seed=42,
        run_id="research_eval_18task",
    )
    j_p, c_p, m_p = write_benchmark_artifacts(report, RESULTS_DIR)
    print(f"Saved Experiment 1 artifacts: {j_p.name}, {c_p.name}, {m_p.name}")

    # Experiment 2: Multi-turn UDD-1 prefix preservation study.
    print("Running Experiment 2: Multi-turn TWO_ZONE_APPEND_ONLY vs FRESH_RENDER study...")
    mt_rows = run_two_zone_multiturn_study()
    (RESULTS_DIR / "two_zone_multiturn_study.json").write_text(
        json.dumps(
            {
                "note": (
                    "Measures deterministic byte-0 shared prefix tokens offline. "
                    "Actual provider cache-read tokens and billed USD are NOT measured offline."
                ),
                "rows": mt_rows,
            },
            sort_keys=True,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    with (RESULTS_DIR / "two_zone_multiturn_study.csv").open(
        "w", encoding="utf-8", newline=""
    ) as fh:
        writer = csv.DictWriter(fh, fieldnames=list(mt_rows[0].keys()))
        writer.writeheader()
        writer.writerows(mt_rows)

    # Record reproducible environment metadata & execution log.
    git_head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    env_meta = {
        "git_head": git_head,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "packages": {
            pkg: importlib.metadata.version(pkg)
            for pkg in (
                "tiktoken",
                "networkx",
                "tree-sitter",
                "tree-sitter-python",
                "scipy",
                "numpy",
            )
        },
        "total_runs_exp1": len(report.results),
        "total_turns_exp2": len(mt_rows),
        "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        "live_llm_evaluation_status": "not_run_offline_no_external_credentials",
    }
    (RESULTS_DIR / "research_eval_metadata.json").write_text(
        json.dumps(env_meta, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Done in {env_meta['elapsed_seconds']}s!")


if __name__ == "__main__":
    main()
