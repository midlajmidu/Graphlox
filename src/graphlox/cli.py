"""Deterministic, zero-extra-dependency CLI for GraphLox (Phase 1.9).

Entry point: ``graphlox = "graphlox.cli:main"``.
Provides ``init``, ``index``, ``inspect``, ``context``, ``export``, ``session``,
``validate``, and ``benchmark`` subcommands with JSON and Markdown output modes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from graphlox.api import GraphLoxConfig, GraphLoxError, GraphLoxWorkspace
from graphlox.assembly import AssemblyMode
from graphlox.benchmarks import (
    DEFAULT_OFFLINE_ARMS,
    build_default_offline_tasks,
    run_benchmark_suite,
    write_benchmark_artifacts,
)
from graphlox.benchmarks.v121_harness import DatasetSplit
from graphlox.intelligence import TaskKind
from graphlox.live_eval import (
    LIVE_CORE_ARMS,
    LIVE_CORE_BUDGETS,
    DatasetIntegrityError,
    ExecutionConfig,
    HeldOutConfirmationError,
    LiveEvalOrchestrator,
    LiveEvalResultStore,
    PreflightFailureError,
    SubprocessDockerRunner,
    analyze_phase4_records,
    collect_live_dev_snapshot_hashes,
    create_provider,
    load_and_validate_manifest,
    verify_task_snapshot,
    write_phase4_analysis_artifacts,
)
from graphlox.pilot import (
    PilotArm,
    PilotConfigError,
    PilotExperimentRunner,
    PilotResultStore,
    load_pilot_config,
    write_comparison_reports,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="graphlox",
        description="GraphLox: Agent-Agnostic Knowledge Graph Context Optimization (ADCO v1.1)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Initialize a .graphlox workspace in a repository")
    p_init.add_argument("--root", default=".", help="Repository root directory (default: .)")
    p_init.add_argument("--budget", type=int, default=4096, help="Default token budget")
    p_init.add_argument(
        "--algorithm",
        choices=("adco_v1_1", "adco_v1_2_1"),
        default="adco_v1_1",
        help="Default ADCO optimization algorithm version (default: adco_v1_1)",
    )
    p_init.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # index
    p_idx = sub.add_parser("index", help="Index or incrementally re-index Python repository")
    p_idx.add_argument("--root", default=".", help="Repository root directory")
    p_idx.add_argument("--full", action="store_true", help="Force clean full rebuild")
    p_idx.add_argument("--revision", default=None, help="Optional snapshot revision tag")
    p_idx.add_argument(
        "--algorithm",
        choices=("adco_v1_1", "adco_v1_2_1"),
        default="adco_v1_1",
        help="Algorithm profile for graph indexing (adco_v1_2_1 enables OOP resolution)",
    )
    p_idx.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # inspect
    p_ins = sub.add_parser("inspect", help="Inspect indexed graph statistics and sessions")
    p_ins.add_argument("--root", default=".", help="Repository root directory")
    p_ins.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # context
    p_ctx = sub.add_parser("context", help="Generate budget-compliant context for a coding task")
    p_ctx.add_argument("--root", default=".", help="Repository root directory")
    p_ctx.add_argument("--task", required=True, help="Coding task description")
    p_ctx.add_argument("--budget", type=int, default=4096, help="Strict token budget")
    p_ctx.add_argument(
        "--mode",
        choices=("two_zone_append_only", "fresh_render"),
        default="two_zone_append_only",
        help="Context assembly mode",
    )
    p_ctx.add_argument(
        "--task-kind",
        choices=("bug_fix", "feature", "refactor", "test", "explain"),
        default="bug_fix",
    )
    p_ctx.add_argument("--session", default=None, help="Session ID for multi-turn UDD-1 mode")
    p_ctx.add_argument(
        "--constraint",
        action="append",
        default=[],
        help="Explicit requirement constraint (repeatable)",
    )
    p_ctx.add_argument(
        "--ack",
        action="store_true",
        help="Explicitly acknowledge delivery to model and advance session Zone 1",
    )
    p_ctx.add_argument(
        "--snapshot-only",
        action="store_true",
        help="Disable live filesystem hash verification (mark SNAPSHOT_ONLY)",
    )
    p_ctx.add_argument(
        "--algorithm",
        choices=("adco_v1_1", "adco_v1_2_1"),
        default="adco_v1_1",
        help="Optimization algorithm version (default: adco_v1_1)",
    )
    p_ctx.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # export
    p_exp = sub.add_parser("export", help="Export optimized context or canonical graph snapshot")
    p_exp.add_argument("--root", default=".", help="Repository root directory")
    p_exp.add_argument("--output", required=True, help="Destination file path")
    p_exp.add_argument("--task", default=None, help="Coding task (omit with --graph-only)")
    p_exp.add_argument("--budget", type=int, default=4096, help="Strict token budget")
    p_exp.add_argument(
        "--mode",
        choices=("two_zone_append_only", "fresh_render"),
        default="fresh_render",
    )
    p_exp.add_argument(
        "--algorithm",
        choices=("adco_v1_1", "adco_v1_2_1"),
        default="adco_v1_1",
        help="Optimization algorithm version (default: adco_v1_1)",
    )
    p_exp.add_argument("--graph-only", action="store_true", help="Export CodeGraph JSON snapshot")
    p_exp.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # session
    p_sess = sub.add_parser("session", help="List, inspect, or reset UDD-1 assembly sessions")
    p_sess.add_argument("action", choices=("list", "inspect", "reset"))
    p_sess.add_argument("--root", default=".", help="Repository root directory")
    p_sess.add_argument("--session", default=None, help="Target session ID (inspect/reset)")
    p_sess.add_argument("--reason", default="cli_reset", help="Reason logged on reset")
    p_sess.add_argument("--format", choices=("markdown", "json"), default="json")

    # validate
    p_val = sub.add_parser("validate", help="Validate workspace configuration and persisted graph")
    p_val.add_argument("--root", default=".", help="Repository root directory")
    p_val.add_argument("--format", choices=("markdown", "json"), default="json")

    # benchmark
    p_ben = sub.add_parser("benchmark", help="Run reproducible offline GraphLox benchmark suite")
    p_ben.add_argument("--root", default=".", help="GraphLox project root directory")
    p_ben.add_argument("--budgets", default="400,1000", help="Comma-separated token budgets")
    p_ben.add_argument(
        "--arms", default=",".join(DEFAULT_OFFLINE_ARMS), help="Comma-separated arms"
    )
    p_ben.add_argument("--include-milp", action="store_true", help="Include optional HiGHS oracle")
    p_ben.add_argument("--run-id", default="graphlox_offline_eval", help="Benchmark run identifier")
    p_ben.add_argument("--output-dir", default=None, help="Directory to persist JSON/CSV/MD files")
    p_ben.add_argument("--format", choices=("markdown", "json"), default="markdown")

    # eval (Phase 4.4A live evaluation runner commands)
    p_eval = sub.add_parser(
        "eval",
        help="Phase 4 live evaluation preflight, validation, dry-run, execution, and export",
    )
    p_eval.add_argument(
        "action",
        choices=(
            "preflight",
            "validate-manifest",
            "verify-snapshots",
            "check-provider",
            "check-docker",
            "plan",
            "dry-run",
            "run",
            "resume",
            "export-summary",
            "analyze",
        ),
    )
    p_eval.add_argument("--root", default=".", help="GraphLox project root directory")
    p_eval.add_argument(
        "--manifest",
        default="research/datasets/phase_4_dataset_manifest.json",
        help="Path to Phase 4 dataset manifest JSON",
    )
    p_eval.add_argument("--manifest-sha256", default=None, help="Expected manifest SHA-256")
    p_eval.add_argument(
        "--snapshots-dir",
        default=None,
        help="Base directory containing checked-out task snapshots (<dir>/<task_id>)",
    )
    p_eval.add_argument(
        "--provider",
        choices=("anthropic", "openai", "ollama"),
        default="anthropic",
        help="Model provider (reads credentials from environment variables only)",
    )
    p_eval.add_argument("--model", default=None, help="Model identifier for selected provider")
    p_eval.add_argument(
        "--arms",
        default=",".join(LIVE_CORE_ARMS),
        help="Comma-separated preregistered experiment arms",
    )
    p_eval.add_argument(
        "--budgets",
        default=",".join(str(b) for b in LIVE_CORE_BUDGETS),
        help="Comma-separated token budgets",
    )
    p_eval.add_argument("--experiment-id", default="phase4_live_eval", help="Experiment ID")
    p_eval.add_argument(
        "--output-dir",
        default="experiments/results/live_eval",
        help="Directory for atomic JSONL records and raw artifacts",
    )
    p_eval.add_argument("--export-output", default=None, help="Destination file for export-summary")
    p_eval.add_argument(
        "--records",
        default=None,
        help="Path to LiveRunRecord JSONL for 'analyze' (default: store records.jsonl)",
    )
    p_eval.add_argument(
        "--bootstrap-resamples",
        type=int,
        default=10_000,
        help="Paired bootstrap resample count for 'analyze' (default: 10000)",
    )
    p_eval.add_argument("--concurrency", type=int, default=1, help="Max concurrent workers")
    p_eval.add_argument("--seed", type=int, default=42, help="Deterministic permutation seed")
    p_eval.add_argument(
        "--confirm-held-out",
        action="store_true",
        help="Explicit authorization flag required to execute held-out live runs",
    )
    p_eval.add_argument("--format", choices=("text", "json", "csv"), default="text")

    # pilot (Standalone controlled Arm A vs Arm B coding experiment runner)
    p_pilot = sub.add_parser(
        "pilot",
        help="Controlled Arm A (Baseline) vs Arm B (GraphLox ADCO v1.2.1) coding pilot runner",
    )
    p_pilot.add_argument(
        "action",
        choices=("validate-config", "preflight", "run", "report"),
    )
    p_pilot.add_argument(
        "--config",
        default="experiments/pilot/pilot_config.example.json",
        help="Path to pilot JSON experiment configuration file",
    )
    p_pilot.add_argument(
        "--output-dir",
        default=None,
        help="Override output directory for pilot artifacts and reports",
    )
    p_pilot.add_argument(
        "--experiment-id",
        default=None,
        help="Experiment ID (used by 'report' when --config is omitted)",
    )
    p_pilot.add_argument(
        "--task",
        action="append",
        default=[],
        help="Optional task ID filter (repeatable)",
    )
    p_pilot.add_argument(
        "--arm",
        choices=("arm_a_baseline", "arm_b_graphlox"),
        action="append",
        default=[],
        help="Optional arm filter (repeatable; defaults to both arms)",
    )
    p_pilot.add_argument(
        "--no-resume",
        action="store_true",
        help="Re-execute completed (task_id, arm) runs as new attempts instead of resuming",
    )
    p_pilot.add_argument("--format", choices=("text", "json"), default="text")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the GraphLox CLI and return an integer process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            ws = GraphLoxWorkspace(
                args.root,
                config=GraphLoxConfig(
                    default_budget=args.budget,
                    algorithm_version=args.algorithm,
                ),
            )
            state_dir = ws.init()
            payload = {
                "status": "initialized",
                "repo_id": ws.repo_id,
                "state_dir": str(state_dir),
                "default_budget": args.budget,
                "algorithm_version": args.algorithm,
            }
            if args.format == "json":
                print(json.dumps(payload, sort_keys=True, indent=2))
            else:
                print(f"Initialized GraphLox workspace `{ws.repo_id}` at `{state_dir}`.")
            return 0

        if args.command == "index":
            ws = GraphLoxWorkspace(
                args.root,
                config=GraphLoxConfig(algorithm_version=args.algorithm),
            )
            res = ws.index(
                incremental=not args.full,
                force_full_rebuild=bool(args.full),
                revision=args.revision,
            )
            payload = {
                "repo_id": res.graph.repo_id,
                "full_rebuild": res.full_rebuild_performed,
                "files_reparsed": res.files_reparsed,
                "files_reused_from_cache": res.files_reused_from_cache,
                "symbol_count": len(res.graph.symbols()),
                "relationship_count": len(res.graph.relationships()),
                "elapsed_seconds": round(res.elapsed_seconds, 4),
            }
            if args.format == "json":
                print(json.dumps(payload, sort_keys=True, indent=2))
            else:
                print(
                    f"Indexed `{res.graph.repo_id}`: {len(res.graph.source_files())} files, "
                    f"{len(res.graph.symbols())} symbols, {len(res.graph.relationships())} edges "
                    f"(reparsed={res.files_reparsed}, cached={res.files_reused_from_cache})."
                )
            return 0

        if args.command == "inspect":
            ws = GraphLoxWorkspace(args.root)
            info = ws.inspect()
            if args.format == "json":
                print(json.dumps(info, sort_keys=True, indent=2))
            else:
                print(f"# GraphLox Workspace `{info['repo_id']}`")
                print(f"- Root: `{info['root_path']}`")
                print(f"- Files: {info['source_file_count']}")
                print(f"- Symbols: {info['symbol_count']}")
                print(f"- Relationships: {info['relationship_count']}")
                print(f"- Sessions: {info['sessions']}")
            return 0

        if args.command == "context":
            ws = GraphLoxWorkspace(
                args.root,
                config=GraphLoxConfig(algorithm_version=args.algorithm),
            )
            bundle = ws.build_context(
                args.task,
                token_budget=args.budget,
                mode=AssemblyMode(args.mode),
                task_kind=TaskKind(args.task_kind),
                explicit_constraints=tuple(args.constraint),
                session_id=args.session,
                verify_live_hashes=not args.snapshot_only,
                algorithm_version=args.algorithm,
            )
            if args.ack and args.session:
                ws.acknowledge_delivery(args.session, bundle.context)
            if args.format == "json":
                print(bundle.to_json())
            else:
                print(bundle.rendered_markdown)
            return 0

        if args.command == "export":
            ws = GraphLoxWorkspace(args.root)
            if args.graph_only:
                out_path = ws.export_graph_json(args.output)
                print(f"Exported CodeGraph JSON to `{out_path}`.")
                return 0
            if not args.task:
                print("Error: --task is required unless --graph-only is set.", file=sys.stderr)
                return 2
            bundle = ws.build_context(
                args.task,
                token_budget=args.budget,
                mode=AssemblyMode(args.mode),
                algorithm_version=args.algorithm,
            )
            out_path = ws.export_context(bundle, args.output, fmt=args.format)
            print(
                f"Exported {args.format} context ({bundle.context.total_tokens} tokens) "
                f"to `{out_path}`."
            )
            return 0

        if args.command == "session":
            ws = GraphLoxWorkspace(args.root)
            if args.action == "list":
                sessions = ws.list_sessions()
                print(json.dumps({"sessions": sessions}, sort_keys=True, indent=2))
                return 0
            if not args.session:
                print("Error: --session is required for inspect/reset.", file=sys.stderr)
                return 2
            if args.action == "inspect":
                state = ws.load_session(args.session)
                if state is None:
                    print(f"Error: session {args.session!r} not found.", file=sys.stderr)
                    return 1
                print(
                    state.to_json()
                    if args.format == "json"
                    else json.dumps(state.to_dict(), indent=2)
                )
                return 0
            reset_state = ws.reset_session(args.session, reason=args.reason)
            print(reset_state.to_json())
            return 0

        if args.command == "validate":
            ws = GraphLoxWorkspace(args.root)
            info = ws.inspect()
            valid_payload = {
                "valid": True,
                "repo_id": info["repo_id"],
                "symbols": info["symbol_count"],
            }
            print(json.dumps(valid_payload, sort_keys=True, indent=2))
            return 0

        if args.command == "benchmark":
            budgets = tuple(int(b.strip()) for b in args.budgets.split(",") if b.strip())
            arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
            tasks = build_default_offline_tasks(Path(args.root))
            report = run_benchmark_suite(
                tasks,
                budgets=budgets,
                arms=arms,
                include_milp_oracle=bool(args.include_milp),
                run_id=args.run_id,
            )
            if args.output_dir:
                write_benchmark_artifacts(report, args.output_dir)
            print(report.to_json() if args.format == "json" else report.to_markdown())
            return 0

        if args.command == "eval":
            return _handle_eval_command(args)

        if args.command == "pilot":
            return _handle_pilot_command(args)

    except (
        GraphLoxError,
        ValueError,
        FileNotFoundError,
        DatasetIntegrityError,
        HeldOutConfirmationError,
        PreflightFailureError,
        PilotConfigError,
        RuntimeError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


def _handle_eval_command(args: argparse.Namespace) -> int:
    """Execute Phase 4.4A live evaluation CLI commands."""
    action = str(args.action)
    if action == "check-provider":
        prov = create_provider(args.provider, args.model)
        prov_res = prov.verify_auth()
        payload = {
            "provider": prov_res.provider_name,
            "model": prov_res.model_identifier,
            "ready": prov_res.ready,
            "detail": prov_res.detail,
        }
        if args.format == "json":
            print(json.dumps(payload, sort_keys=True, indent=2))
        else:
            print(
                f"Provider {prov_res.provider_name}/{prov_res.model_identifier}: "
                f"ready={prov_res.ready} ({prov_res.detail})"
            )
        return 0 if prov_res.ready else 1

    if action == "check-docker":
        docker = SubprocessDockerRunner()
        dock_res = docker.check_docker()
        payload = {"available": dock_res.available, "detail": dock_res.detail}
        if args.format == "json":
            print(json.dumps(payload, sort_keys=True, indent=2))
        else:
            print(f"Docker available={dock_res.available}: {dock_res.detail}")
        return 0 if dock_res.available else 1

    if action == "export-summary":
        store = LiveEvalResultStore(args.output_dir, args.experiment_id)
        fmt = "csv" if args.format == "csv" else "json"
        dest = (
            Path(args.export_output)
            if args.export_output
            else store.experiment_dir / f"summary.{fmt}"
        )
        out_p = store.export_summary(dest, fmt=fmt)
        print(f"Exported summary ({fmt}) to `{out_p}`.")
        return 0

    if action == "analyze":
        store = LiveEvalResultStore(args.output_dir, args.experiment_id)
        rec_path = Path(args.records) if args.records else store.records_path
        report = analyze_phase4_records(
            records_path=rec_path,
            manifest_path=args.manifest,
            expected_manifest_sha256=args.manifest_sha256,
            n_bootstrap=args.bootstrap_resamples,
            seed=args.seed,
        )
        out_dir = Path(args.export_output) if args.export_output else store.experiment_dir
        json_p, csv_p, md_p = write_phase4_analysis_artifacts(report, out_dir)
        if args.format == "json":
            print(json.dumps(report, sort_keys=True, indent=2))
        else:
            print(f"Wrote Phase 4 analysis artifacts:\n  - {md_p}\n  - {csv_p}\n  - {json_p}")
        return 0

    manifest = load_and_validate_manifest(
        args.manifest,
        expected_manifest_sha256=args.manifest_sha256,
        required_split=DatasetSplit.HELD_OUT_PRIMARY_TEST,
    )

    if action == "validate-manifest":
        payload = {
            "valid": True,
            "manifest_path": manifest.manifest_path,
            "manifest_sha256": manifest.manifest_sha256,
            "split": manifest.split_assignment.value,
            "task_count": len(manifest.tasks),
            "repository_count": len(manifest.repositories),
        }
        print(json.dumps(payload, sort_keys=True, indent=2))
        return 0

    snapshots_map: dict[str, Path] = {}
    if args.snapshots_dir:
        base = Path(args.snapshots_dir)
        for t in manifest.tasks:
            snapshots_map[t.task_id] = base / t.task_id

    if action == "verify-snapshots":
        blocked = collect_live_dev_snapshot_hashes(args.root)
        verified_n = 0
        errors: list[str] = []
        for t in manifest.tasks:
            sp = snapshots_map.get(t.task_id)
            if sp is None:
                errors.append(f"{t.task_id}: --snapshots-dir not provided")
                continue
            try:
                verify_task_snapshot(
                    t,
                    sp,
                    manifest_sha256=manifest.manifest_sha256,
                    blocked_dev_hashes=blocked,
                )
                verified_n += 1
            except DatasetIntegrityError as exc:
                errors.append(f"{t.task_id}: {exc}")
        payload = {
            "verified": verified_n,
            "total": len(manifest.tasks),
            "errors": errors[:20],
            "all_verified": len(errors) == 0,
        }
        print(json.dumps(payload, sort_keys=True, indent=2))
        return 0 if not errors else 1

    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
    budgets = tuple(int(b.strip()) for b in args.budgets.split(",") if b.strip())
    prov = create_provider(args.provider, args.model)
    store = LiveEvalResultStore(args.output_dir, args.experiment_id)
    cfg = ExecutionConfig(
        experiment_id=args.experiment_id,
        arms=arms,
        budgets=budgets,
        seed=args.seed,
        max_concurrency=args.concurrency,
        dry_run=(action == "dry-run"),
        confirm_held_out=bool(args.confirm_held_out),
        resume=(action in ("resume", "run", "preflight", "dry-run", "plan")),
    )
    orch = LiveEvalOrchestrator(
        project_root=args.root,
        manifest=manifest,
        snapshot_paths=snapshots_map,
        provider=prov,
        store=store,
        config=cfg,
    )

    if action == "preflight":
        pf = orch.preflight()
        print(
            json.dumps(pf.to_dict(), sort_keys=True, indent=2)
            if args.format == "json"
            else pf.to_text()
        )
        return 0 if pf.ready_for_live_execution else 1

    if action == "plan":
        plan = orch.build_plan()
        payload = {
            "manifest_sha256": manifest.manifest_sha256,
            "total_planned_runs": len(plan),
            "arms": list(arms),
            "budgets": list(budgets),
            "seed": args.seed,
            "sample_first_10": [
                {
                    "order": p.order_index,
                    "task_id": p.task_id,
                    "arm": p.experiment_arm,
                    "budget": p.token_budget,
                }
                for p in plan[:10]
            ],
        }
        print(json.dumps(payload, sort_keys=True, indent=2))
        return 0

    summary = orch.execute()
    if args.format == "json":
        print(
            json.dumps(
                {
                    "experiment_id": summary.experiment_id,
                    "dry_run": summary.dry_run,
                    "planned_runs": len(summary.planned_items),
                    "skipped_completed": summary.skipped_completed,
                    "attempted": len(summary.attempted_records),
                    "preflight": summary.preflight.to_dict(),
                },
                sort_keys=True,
                indent=2,
            )
        )
    else:
        print(summary.preflight.to_text())
        print(
            f"\nExecution finished: dry_run={summary.dry_run}, "
            f"skipped={summary.skipped_completed}, attempted={len(summary.attempted_records)}"
        )
    return 0


def _handle_pilot_command(args: argparse.Namespace) -> int:
    """Execute standalone controlled coding pilot runner commands."""
    action = str(args.action)

    if action == "report":
        if args.experiment_id and args.output_dir:
            out_dir = Path(args.output_dir)
            exp_id = str(args.experiment_id)
        else:
            cfg = load_pilot_config(args.config)
            out_dir = Path(args.output_dir) if args.output_dir else Path(cfg.output_dir)
            exp_id = str(args.experiment_id) if args.experiment_id else cfg.experiment_id
        store = PilotResultStore(out_dir, exp_id)
        records = store.load_records()
        json_p, md_p, summary = write_comparison_reports(
            experiment_dir=store.experiment_dir,
            experiment_id=exp_id,
            records=records,
        )
        if args.format == "json":
            print(json.dumps(summary, sort_keys=True, indent=2))
        else:
            print(f"Wrote comparison reports:\n  - {md_p}\n  - {json_p}")
        return 0

    cfg = load_pilot_config(args.config)
    if args.output_dir:
        from dataclasses import replace

        cfg = replace(cfg, output_dir=str(args.output_dir))

    if action == "validate-config":
        payload = {
            "valid": True,
            "experiment_id": cfg.experiment_id,
            "repo_id": cfg.repo.repo_id,
            "task_count": len(cfg.tasks),
            "task_ids": [t.task_id for t in cfg.tasks],
            "model": cfg.model.model,
            "graphlox_algorithm": cfg.graphlox.algorithm_version,
            "graphlox_budget": cfg.graphlox.token_budget,
            "langfuse_enabled": cfg.observability.langfuse_enabled,
        }
        print(json.dumps(payload, sort_keys=True, indent=2))
        return 0

    runner = PilotExperimentRunner(cfg)
    if action == "preflight":
        pf = runner.preflight()
        print(
            json.dumps(pf.to_dict(), sort_keys=True, indent=2)
            if args.format == "json"
            else pf.to_text()
        )
        return 0 if pf.ready else 1

    task_filter = list(args.task) if args.task else None
    arm_filter = [PilotArm(a) for a in args.arm] if args.arm else None
    res = runner.run(resume=not bool(args.no_resume), task_ids=task_filter, arms=arm_filter)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "experiment_id": res.experiment_id,
                    "experiment_dir": str(res.experiment_dir),
                    "executed_runs": len(res.executed_records),
                    "skipped_completed": res.skipped_completed,
                    "comparison_json_path": str(res.comparison_json_path),
                    "comparison_md_path": str(res.comparison_md_path),
                },
                sort_keys=True,
                indent=2,
            )
        )
    else:
        print(
            f"Pilot '{res.experiment_id}' complete: executed={len(res.executed_records)}, "
            f"skipped={res.skipped_completed}\n"
            f"Comparison report: {res.comparison_md_path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
