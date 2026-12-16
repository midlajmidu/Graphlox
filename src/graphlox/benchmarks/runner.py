"""Offline reproducible benchmark runner, metrics evaluator, and reporter (Phases 1.12–1.15)."""

from __future__ import annotations

import csv
import importlib.util
import json
import statistics
import time
from collections.abc import Sequence
from pathlib import Path

from graphlox.benchmarks.baselines import DEFAULT_OFFLINE_ARMS, run_arm
from graphlox.benchmarks.models import (
    ArmSummaryStats,
    ArmTaskResult,
    BenchmarkRunReport,
    BenchmarkTask,
)
from graphlox.graph import build_code_graph
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import TaskKind, generate_candidates
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization import TiktokenTokenizer, mandatory_dependencies_for


def _compute_dependency_completeness(
    graph: CodeGraph,
    selected_tiers: dict[str, ContextTier],
) -> tuple[float, int]:
    """Return ``(completeness_ratio, missing_mandatory_count)`` for selected Tier-3 nodes."""
    total_mand = 0
    missing = 0
    for sid, tier in selected_tiers.items():
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        for dep_id in mandatory_dependencies_for(graph, sid):
            total_mand += 1
            if selected_tiers.get(dep_id, ContextTier.EXCLUDED) < ContextTier.TIER_2_SIGNATURE:
                missing += 1
    if total_mand == 0:
        return 1.0, 0
    return (total_mand - missing) / total_mand, missing


def _compute_retrieval_prf(
    graph: CodeGraph,
    selected_tiers: dict[str, ContextTier],
    gold_names: Sequence[str],
) -> tuple[float, float, float]:
    """Compute precision, recall, and F1 over symbol names/qualified names."""
    if not gold_names:
        return 1.0, 1.0, 1.0
    gold_set = {g.strip().lower() for g in gold_names if g.strip()}
    if not selected_tiers:
        return 0.0, 0.0, 0.0

    matched_gold: set[str] = set()
    relevant_selected = 0
    for sid in selected_tiers:
        sym = graph.get_symbol(sid)
        if sym is None:
            continue
        names = {sym.name.lower()}
        if sym.qualified_name:
            names.add(sym.qualified_name.lower())
        hits = {g for g in gold_set if any(g == n or n.endswith(f".{g}") for n in names)}
        if hits:
            relevant_selected += 1
            matched_gold.update(hits)

    precision = relevant_selected / len(selected_tiers)
    recall = len(matched_gold) / len(gold_set)
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0.0 else 0.0
    return precision, recall, f1


def verify_repo_disjoint_splits(tasks: Sequence[BenchmarkTask]) -> bool:
    """Return True iff calibration and test splits share zero repositories."""
    cal_repos = {t.repo_name for t in tasks if t.split == "calibration"}
    test_repos = {t.repo_name for t in tasks if t.split == "test"}
    return len(cal_repos & test_repos) == 0


def run_benchmark_suite(
    tasks: Sequence[BenchmarkTask],
    *,
    budgets: Sequence[int] = (400, 1000),
    arms: Sequence[str] = DEFAULT_OFFLINE_ARMS,
    include_milp_oracle: bool = False,
    seed: int = 42,
    run_id: str = "graphlox_offline_eval",
    tokenizer: TokenizerInterface | None = None,
) -> BenchmarkRunReport:
    """Execute all configured arms across *tasks* and *budgets* under identical controls."""
    tok = tokenizer or TiktokenTokenizer()
    active_arms = list(arms)
    notes: list[str] = [
        "Offline deterministic evaluation: live LLM metrics (resolve rate, test pass rate, "
        "provider cache-read tokens, billed USD) are recorded as None/not_run_offline.",
        "graphify_bfs_style is a clean-room BFS + char_budget simulation; no upstream Graphify "
        "source code is copied or imported.",
    ]
    if include_milp_oracle:
        if importlib.util.find_spec("scipy") is not None:
            if "milp_oracle" not in active_arms:
                active_arms.append("milp_oracle")
        else:
            notes.append("milp_oracle skipped because optional `scipy` extra is not installed.")

    # Cache extracted graphs per repo_root so every arm sees the exact same graph snapshot.
    graph_cache: dict[str, CodeGraph] = {}
    results: list[ArmTaskResult] = []

    for task in tasks:
        if task.repo_root not in graph_cache:
            extraction = extract_python_repository(task.repo_root, include_tier3_content=True)
            graph_cache[task.repo_root] = build_code_graph(extraction)
        graph = graph_cache[task.repo_root]

        # Precompute deterministic candidate intelligence once per task.
        intel = generate_candidates(
            graph,
            task.task_text,
            task_kind=task.task_kind,
            explicit_constraints=task.explicit_constraints,
        )

        for budget in budgets:
            for arm in active_arms:
                t0 = time.perf_counter()
                try:
                    out = run_arm(
                        arm,
                        graph,
                        task.task_text,
                        task_kind=task.task_kind,
                        token_budget=budget,
                        tokenizer=tok,
                        explicit_constraints=task.explicit_constraints,
                        intelligence=intel,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    prec, rec, f1 = _compute_retrieval_prf(
                        graph, out.selected_tiers, task.gold_symbol_names
                    )
                    dep_comp, missing_deps = _compute_dependency_completeness(
                        graph, out.selected_tiers
                    )
                    t3 = sum(
                        1 for t in out.selected_tiers.values() if t == ContextTier.TIER_3_FULL_CODE
                    )
                    t2 = sum(
                        1 for t in out.selected_tiers.values() if t == ContextTier.TIER_2_SIGNATURE
                    )
                    t1 = sum(
                        1 for t in out.selected_tiers.values() if t == ContextTier.TIER_1_SUMMARY
                    )
                    results.append(
                        ArmTaskResult(
                            task_id=task.task_id,
                            repo_name=task.repo_name,
                            split=task.split,
                            arm=arm,
                            token_budget=budget,
                            input_tokens=out.exact_tokens,
                            budget_compliant=out.exact_tokens <= budget,
                            retrieval_latency_ms=elapsed_ms,
                            precision=prec,
                            recall=rec,
                            f1=f1,
                            dependency_completeness=dep_comp,
                            missing_mandatory_deps=missing_deps,
                            explicit_requirements_resolved=out.explicit_requirements_resolved,
                            selected_symbol_count=len(out.selected_tiers),
                            tier3_count=t3,
                            tier2_count=t2,
                            tier1_count=t1,
                            objective_value=out.objective_value,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    results.append(
                        ArmTaskResult(
                            task_id=task.task_id,
                            repo_name=task.repo_name,
                            split=task.split,
                            arm=arm,
                            token_budget=budget,
                            input_tokens=0,
                            budget_compliant=False,
                            retrieval_latency_ms=elapsed_ms,
                            precision=0.0,
                            recall=0.0,
                            f1=0.0,
                            dependency_completeness=0.0,
                            missing_mandatory_deps=0,
                            explicit_requirements_resolved=False,
                            selected_symbol_count=0,
                            tier3_count=0,
                            tier2_count=0,
                            tier1_count=0,
                            error=str(exc),
                        )
                    )

    summaries: list[ArmSummaryStats] = []
    for arm in active_arms:
        arm_rows = [r for r in results if r.arm == arm and r.error is None]
        if not arm_rows:
            continue
        summaries.append(
            ArmSummaryStats(
                arm=arm,
                runs=len(arm_rows),
                mean_tokens=statistics.mean(r.input_tokens for r in arm_rows),
                budget_compliance_rate=statistics.mean(
                    1.0 if r.budget_compliant else 0.0 for r in arm_rows
                ),
                mean_precision=statistics.mean(r.precision for r in arm_rows),
                mean_recall=statistics.mean(r.recall for r in arm_rows),
                mean_f1=statistics.mean(r.f1 for r in arm_rows),
                mean_dependency_completeness=statistics.mean(
                    r.dependency_completeness for r in arm_rows
                ),
                total_missing_mandatory_deps=sum(r.missing_mandatory_deps for r in arm_rows),
                mean_latency_ms=statistics.mean(r.retrieval_latency_ms for r in arm_rows),
            )
        )

    return BenchmarkRunReport(
        run_id=run_id,
        seed=seed,
        tokenizer_id=tok.tokenizer_id,
        budgets=tuple(budgets),
        arms=tuple(active_arms),
        repo_disjoint_verified=verify_repo_disjoint_splits(tasks),
        results=tuple(results),
        summaries=tuple(summaries),
        notes=tuple(notes),
    )


def write_benchmark_artifacts(
    report: BenchmarkRunReport,
    output_dir: Path | str,
) -> tuple[Path, Path, Path]:
    """Persist JSON report, CSV per-run table, and Markdown summary reproducibly."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{report.run_id}.json"
    csv_path = out / f"{report.run_id}.csv"
    md_path = out / f"{report.run_id}.md"

    json_path.write_text(report.to_json() + "\n", encoding="utf-8")
    md_path.write_text(report.to_markdown(), encoding="utf-8")

    fieldnames = list(report.results[0].to_dict().keys()) if report.results else ["task_id"]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in report.results:
            writer.writerow(row.to_dict())

    return json_path, csv_path, md_path


def build_default_offline_tasks(project_root: Path | str) -> tuple[BenchmarkTask, ...]:
    """Construct a repo-disjoint 10-task offline suite using local fixture + GraphLox repos."""
    root = Path(project_root).resolve()
    sample_repo = str(root / "tests" / "fixtures" / "python_repositories" / "sample_repo")
    graphlox_src = str(root / "src")
    return (
        # Calibration split (sample_repo — strictly disjoint from test split!)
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
        # Test split (graphlox_src — strictly disjoint repository!)
        BenchmarkTask(
            task_id="test_01_ppr_dangling",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Fix `compute_fixed_seed_ppr` dangling node handling in intelligence/ppr.py",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("compute_fixed_seed_ppr",),
        ),
        BenchmarkTask(
            task_id="test_02_candidate_gen",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Update `generate_candidates` and `expand_dependencies` priority damping",
            task_kind=TaskKind.FEATURE,
            gold_symbol_names=("generate_candidates", "expand_dependencies"),
        ),
        BenchmarkTask(
            task_id="test_03_adco_objective",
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
            task_id="test_04_mandatory_bundles",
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
            task_id="test_05_sqlite_store",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text="Audit `SQLiteGraphStore.save_graph` and `load_graph` transaction safety",
            task_kind=TaskKind.BUG_FIX,
            gold_symbol_names=("SQLiteGraphStore.save_graph", "SQLiteGraphStore.load_graph"),
        ),
        BenchmarkTask(
            task_id="test_06_provenance_freshness",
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
            task_id="test_07_two_zone_session",
            repo_name="graphlox_src",
            repo_root=graphlox_src,
            split="test",
            task_text=(
                "Explain `reconcile_two_zone_turn` and `acknowledge_delivery` in session.py"
            ),
            task_kind=TaskKind.EXPLAIN,
            gold_symbol_names=("reconcile_two_zone_turn", "acknowledge_delivery"),
        ),
    )


def load_benchmark_manifest(
    manifest_path: Path | str,
    *,
    project_root: Path | str | None = None,
) -> tuple[BenchmarkTask, ...]:
    """Load a benchmark manifest JSON resolving relative ``repo_root`` paths portably.

    When ``project_root`` is omitted, resolves relative paths against the GraphLox
    repository root (inferred from ``manifest_path`` if nested under
    ``experiments/datasets/``, else from this package's repository root) so loading
    works identically from any current working directory.
    """
    mpath = Path(manifest_path).resolve()
    if project_root is not None:
        base_root = Path(project_root).resolve()
    elif (
        len(mpath.parents) >= 3
        and mpath.parent.name == "datasets"
        and mpath.parent.parent.name == "experiments"
    ):
        base_root = mpath.parents[2]
    else:
        base_root = Path(__file__).resolve().parents[3]

    raw = json.loads(mpath.read_text(encoding="utf-8"))
    tasks: list[BenchmarkTask] = []
    for item in raw.get("tasks", []):
        raw_root = Path(str(item["repo_root"]))
        resolved_root = raw_root if raw_root.is_absolute() else (base_root / raw_root).resolve()
        tasks.append(
            BenchmarkTask(
                task_id=str(item["task_id"]),
                repo_name=str(item["repo_name"]),
                repo_root=str(resolved_root),
                split=str(item["split"]),
                task_text=str(item["task_text"]),
                task_kind=TaskKind(str(item["task_kind"])),
                gold_symbol_names=tuple(str(x) for x in item.get("gold_symbol_names", ())),
                explicit_constraints=tuple(str(x) for x in item.get("explicit_constraints", ())),
            )
        )
    return tuple(tasks)
