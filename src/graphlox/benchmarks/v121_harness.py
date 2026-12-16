"""Offline deterministic evaluation harness for ADCO v1.2.1 (Spec 28 §27–§32).

Supports:
- Baselines: ``naive_file_scan``, ``bm25_flat``, ``aider_repomap_style``,
  ``pacms_flat_submodular``, ``graphify_bfs_style``.
- Frozen ADCO v1.1 arms: ``adco_v1_1`` (``oop=False``) and ``adco_v1_1_oop`` (``oop=True``).
- Reference ADCO v1.2.1: ``adco_v1_2_1`` (``oop=True``).
- All 9 single-factor ablations (``A0_no_oop_res``, ``A1_v11_fidelity``, ``A2a_restore_mod``,
  ``A2b_full_cls_t2``, ``A3_no_ppr_damp``, ``A4a_allow_imp_t3``, ``A4b_allow_stub_t3``,
  ``A5_no_anchor_regret``, ``A6_no_tz_reserve``) plus ``A7_turn1_direct_zone1``.
- Optional paired HiGHS MILP oracle evaluation on strict instances.
- Strict leak-free split guard rejecting previously seen development repositories from
  ``DatasetSplit.HELD_OUT_PRIMARY_TEST``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from graphlox.adco_v121 import (
    ADCOv121Assembler,
    ADCOv121Config,
    SolverRegime,
    generate_candidates_v121,
    mandatory_dependencies_v121,
    solve_adco_v121_paired_milp,
)
from graphlox.adco_v121.objective import compute_completeness_metrics
from graphlox.assembly import AssemblyConfig, AssemblyMode, create_session_state
from graphlox.benchmarks.baselines import run_arm as run_baseline_arm
from graphlox.benchmarks.models import BenchmarkTask
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.expansion import TaskKind
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization.config import DEFAULT_TIER_FIDELITIES
from graphlox.optimization.tokenizer import TiktokenTokenizer

V121_DEFAULT_BUDGETS: tuple[int, ...] = (500, 1000, 2000, 4000, 8000)

V121_ALL_OFFLINE_ARMS: tuple[str, ...] = (
    "naive_file_scan",
    "bm25_flat",
    "aider_repomap_style",
    "pacms_flat_submodular",
    "graphify_bfs_style",
    "adco_v1_1",
    "adco_v1_1_oop",
    "adco_v1_2_1",
    "A0_no_oop_res",
    "A1_v11_fidelity",
    "A2a_restore_mod",
    "A2b_full_cls_t2",
    "A3_no_ppr_damp",
    "A4a_allow_imp_t3",
    "A4b_allow_stub_t3",
    "A5_no_anchor_regret",
    "A6_no_tz_reserve",
    "A7_turn1_direct_zone1",
)

# Spec 28 §27: All previously inspected repos belong strictly to DEVELOPMENT_AND_CALIBRATION.
KNOWN_DEVELOPMENT_REPO_NAMES: frozenset[str] = frozenset(
    {
        "sample_repo",
        "billing_demo",
        "taskflow_repo",
        "graphlox_repo",
        "inventory_repo",
        "graphlox",
    }
)


class DatasetSplit(StrEnum):
    """Strict leak-free evaluation dataset split classification (Spec 28 §27)."""

    DEVELOPMENT_AND_CALIBRATION = "DEVELOPMENT_AND_CALIBRATION"
    HELD_OUT_PRIMARY_TEST = "HELD_OUT_PRIMARY_TEST"


def validate_dataset_split(split: DatasetSplit, tasks: Sequence[BenchmarkTask]) -> None:
    """Reject previously seen development repositories if labeled ``HELD_OUT_PRIMARY_TEST``."""
    if split != DatasetSplit.HELD_OUT_PRIMARY_TEST:
        return
    for task in tasks:
        repo_name = Path(task.repo_root).resolve().name.lower()
        if repo_name in KNOWN_DEVELOPMENT_REPO_NAMES:
            raise ValueError(
                f"Data-leakage guard violated: repository {repo_name!r} (task {task.task_id!r}) "
                f"belongs to DEVELOPMENT_AND_CALIBRATION and cannot be evaluated under "
                f"HELD_OUT_PRIMARY_TEST (Spec 28 §27)."
            )


def compute_repo_snapshot_sha256(repo_root: Path | str) -> str:
    """Compute a deterministic SHA-256 tree hash over all Python files in *repo_root*."""
    root = Path(repo_root).resolve()
    hasher = hashlib.sha256()
    py_files = sorted(
        p
        for p in root.rglob("*.py")
        if not any(
            part.startswith(".") or part == "__pycache__" for part in p.relative_to(root).parts
        )
    )
    for path in py_files:
        rel = path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def _v11_eta_tuple(kind: TaskKind) -> tuple[float, float, float, float]:
    """Derive frozen ADCO v1.1 tier fidelities directly from ``DEFAULT_TIER_FIDELITIES``."""
    table = DEFAULT_TIER_FIDELITIES[kind]
    return (
        table[ContextTier.EXCLUDED],
        table[ContextTier.TIER_1_SUMMARY],
        table[ContextTier.TIER_2_SIGNATURE],
        table[ContextTier.TIER_3_FULL_CODE],
    )


def ablation_config_for_arm(arm_name: str) -> ADCOv121Config:
    """Return the exact single-factor :class:`ADCOv121Config` for *arm_name* (Spec 28 §28)."""
    if arm_name == "adco_v1_2_1":
        return ADCOv121Config()
    if arm_name == "A0_no_oop_res":
        return ADCOv121Config(enable_oop_resolution=False)
    if arm_name == "A1_v11_fidelity":
        # Derive directly from frozen ADCO v1.1 DEFAULT_TIER_FIDELITIES (zero duplicated constants)
        return ADCOv121Config(
            eta_bug_fix=_v11_eta_tuple(TaskKind.BUG_FIX),
            eta_refactor=_v11_eta_tuple(TaskKind.REFACTOR),
            eta_test=_v11_eta_tuple(TaskKind.TEST),
            eta_feature=_v11_eta_tuple(TaskKind.FEATURE),
            eta_explain=_v11_eta_tuple(TaskKind.EXPLAIN),
        )
    if arm_name == "A2a_restore_mod":
        return ADCOv121Config(include_module_in_mandatory=True)
    if arm_name == "A2b_full_cls_t2":
        return ADCOv121Config(use_compact_class_tier2=False)
    if arm_name == "A3_no_ppr_damp":
        return ADCOv121Config(gamma_mod=1.0, gamma_cls=1.0)
    if arm_name == "A4a_allow_imp_t3":
        return ADCOv121Config(allow_import_tier3=True)
    if arm_name == "A4b_allow_stub_t3":
        return ADCOv121Config(allow_stub_tier3=True)
    if arm_name == "A5_no_anchor_regret":
        return ADCOv121Config(lambda_anchor=1.0)
    if arm_name == "A6_no_tz_reserve":
        return ADCOv121Config(use_two_zone_budget_reservation=False)
    if arm_name == "A7_turn1_direct_zone1":
        return ADCOv121Config(turn1_direct_zone1=True)
    raise ValueError(f"Not an ADCO v1.2.1 arm: {arm_name!r}")


@dataclass(frozen=True, slots=True)
class V121OfflineRecord:
    """Single deterministic offline evaluation record (Spec 28 §30.1)."""

    run_id: str
    dataset_split: str
    task_id: str
    repo_name: str
    repo_snapshot_sha256: str
    task_kind: str
    arm_name: str
    algorithm_version: str
    enable_oop_resolution: bool
    token_budget: int
    exact_tokens: int
    budget_compliant: bool
    gold_recall: float
    gold_precision: float
    gold_f1: float
    tier3_target_included: bool
    tier2_complete_ratio: float
    tier1_degraded_count: int
    omitted_count: int
    dependency_tier2_complete: bool
    solver_regime: str
    chosen_branch: str
    anchor_kind: str
    anchor_satisfied: bool
    objective_value: float | None
    milp_free_optimality_ratio: float | None
    milp_anchored_optimality_ratio: float | None
    milp_decision_aligned: bool | None
    retrieval_latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "dataset_split": self.dataset_split,
            "task_id": self.task_id,
            "repo_name": self.repo_name,
            "repo_snapshot_sha256": self.repo_snapshot_sha256,
            "task_kind": self.task_kind,
            "arm_name": self.arm_name,
            "algorithm_version": self.algorithm_version,
            "enable_oop_resolution": self.enable_oop_resolution,
            "token_budget": self.token_budget,
            "exact_tokens": self.exact_tokens,
            "budget_compliant": self.budget_compliant,
            "gold_recall": round(self.gold_recall, 6),
            "gold_precision": round(self.gold_precision, 6),
            "gold_f1": round(self.gold_f1, 6),
            "tier3_target_included": self.tier3_target_included,
            "tier2_complete_ratio": round(self.tier2_complete_ratio, 6),
            "tier1_degraded_count": self.tier1_degraded_count,
            "omitted_count": self.omitted_count,
            "dependency_tier2_complete": self.dependency_tier2_complete,
            "solver_regime": self.solver_regime,
            "chosen_branch": self.chosen_branch,
            "anchor_kind": self.anchor_kind,
            "anchor_satisfied": self.anchor_satisfied,
            "objective_value": (
                round(self.objective_value, 9) if self.objective_value is not None else None
            ),
            "milp_free_optimality_ratio": (
                round(self.milp_free_optimality_ratio, 6)
                if self.milp_free_optimality_ratio is not None
                else None
            ),
            "milp_anchored_optimality_ratio": (
                round(self.milp_anchored_optimality_ratio, 6)
                if self.milp_anchored_optimality_ratio is not None
                else None
            ),
            "milp_decision_aligned": self.milp_decision_aligned,
            "retrieval_latency_ms": round(self.retrieval_latency_ms, 3),
        }


@dataclass(frozen=True, slots=True)
class V121OfflineReport:
    """Complete deterministic offline evaluation suite report with reproducibility manifest."""

    run_id: str
    dataset_split: DatasetSplit
    budgets: tuple[int, ...]
    arms: tuple[str, ...]
    tokenizer_id: str
    python_version: str
    records: tuple[V121OfflineRecord, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "dataset_split": self.dataset_split.value,
            "budgets": list(self.budgets),
            "arms": list(self.arms),
            "tokenizer_id": self.tokenizer_id,
            "python_version": self.python_version,
            "record_count": len(self.records),
            "records": [r.to_dict() for r in self.records],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2, ensure_ascii=False)


def _match_gold_symbols(
    graph: CodeGraph,
    selected_tiers: dict[str, ContextTier],
    gold_patterns: tuple[str, ...],
) -> tuple[float, float, float, bool]:
    if not gold_patterns:
        return 1.0, 1.0, 1.0, False

    gold_sids: set[str] = set()
    for sym in graph.symbols():
        qname = (sym.qualified_name or sym.name).lower()
        name = sym.name.lower()
        for pat in gold_patterns:
            p = pat.lower()
            if p == name or p == qname or qname.endswith(f".{p}"):
                gold_sids.add(sym.symbol_id)
                break

    if not gold_sids:
        return 0.0, 0.0, 0.0, False

    selected_set = {sid for sid, t in selected_tiers.items() if t > ContextTier.EXCLUDED}
    hits = selected_set & gold_sids
    recall = len(hits) / len(gold_sids)
    precision = (len(hits) / len(selected_set)) if selected_set else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    t3_hit = any(
        selected_tiers.get(sid, ContextTier.EXCLUDED) == ContextTier.TIER_3_FULL_CODE
        for sid in gold_sids
    )
    return recall, precision, f1, t3_hit


def _compute_baseline_completeness(
    graph: CodeGraph,
    selected_tiers: dict[str, ContextTier],
) -> tuple[float, int, int, bool]:
    mand_map = {
        sid: mandatory_dependencies_v121(graph, sid)
        for sid, t in selected_tiers.items()
        if t == ContextTier.TIER_3_FULL_CODE
    }
    comp = compute_completeness_metrics(selected_tiers, mand_map)
    return (
        comp.tier2_complete_ratio,
        comp.tier1_degraded_count,
        comp.omitted_count,
        comp.dependency_tier2_complete,
    )


def run_v121_offline_harness(
    tasks: Sequence[BenchmarkTask],
    *,
    dataset_split: DatasetSplit = DatasetSplit.DEVELOPMENT_AND_CALIBRATION,
    budgets: Sequence[int] = V121_DEFAULT_BUDGETS,
    arms: Sequence[str] = V121_ALL_OFFLINE_ARMS,
    include_milp_oracle: bool = False,
    mode: AssemblyMode = AssemblyMode.FRESH_RENDER,
    run_id: str = "adco_v1_2_1_offline_eval",
    tokenizer: TokenizerInterface | None = None,
) -> V121OfflineReport:
    """Execute the deterministic ADCO v1.2.1 offline benchmark matrix (Spec 28 §30.1)."""
    validate_dataset_split(dataset_split, tasks)
    tok = tokenizer or TiktokenTokenizer()

    # Build both oop=False and oop=True graphs once per repository deterministically.
    graphs_no_oop: dict[str, CodeGraph] = {}
    graphs_oop: dict[str, CodeGraph] = {}
    repo_hashes: dict[str, str] = {}

    for task in tasks:
        r_key = str(Path(task.repo_root).resolve())
        if r_key not in graphs_no_oop:
            ext = extract_python_repository(
                r_key,
                extra_excluded_dirs=(".graphlox",),
                include_tier3_content=True,
            )
            graphs_no_oop[r_key] = build_code_graph(ext, enable_oop_resolution=False)
            graphs_oop[r_key] = build_code_graph(ext, enable_oop_resolution=True)
            repo_hashes[r_key] = compute_repo_snapshot_sha256(r_key)

    v121_arm_set = {
        "adco_v1_2_1",
        "A0_no_oop_res",
        "A1_v11_fidelity",
        "A2a_restore_mod",
        "A2b_full_cls_t2",
        "A3_no_ppr_damp",
        "A4a_allow_imp_t3",
        "A4b_allow_stub_t3",
        "A5_no_anchor_regret",
        "A6_no_tz_reserve",
        "A7_turn1_direct_zone1",
    }

    records: list[V121OfflineRecord] = []

    for task in tasks:
        r_key = str(Path(task.repo_root).resolve())
        repo_name = Path(r_key).name
        snap_hash = repo_hashes[r_key]

        for budget in budgets:
            for arm in arms:
                t0 = time.perf_counter()
                if arm in v121_arm_set:
                    cfg = ablation_config_for_arm(arm)
                    graph = graphs_oop[r_key] if cfg.enable_oop_resolution else graphs_no_oop[r_key]
                    intel = generate_candidates_v121(
                        graph,
                        task.task_text,
                        task_kind=task.task_kind,
                        explicit_constraints=task.explicit_constraints,
                        config=cfg,
                    )
                    asm = ADCOv121Assembler(config=cfg, tokenizer=tok)
                    eff_mode = (
                        AssemblyMode.TWO_ZONE_APPEND_ONLY
                        if arm in ("A6_no_tz_reserve", "A7_turn1_direct_zone1")
                        else mode
                    )
                    sess = (
                        create_session_state(f"h_{task.task_id}", graph.repo_id)
                        if eff_mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
                        else None
                    )
                    turn_res = asm.assemble_turn(
                        graph=graph,
                        task_text=task.task_text,
                        assembly_config=AssemblyConfig(mode=eff_mode, token_budget=budget),
                        task_kind=task.task_kind,
                        explicit_constraints=task.explicit_constraints,
                        intelligence=intel,
                        session_state=sess,
                        session_id=f"h_{task.task_id}" if sess is not None else None,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    selected = dict(turn_res.adco_result.final_state)
                    recall, prec, f1, t3_hit = _match_gold_symbols(
                        graph, selected, task.gold_symbol_names
                    )

                    free_ratio: float | None = None
                    anc_ratio: float | None = None
                    aligned: bool | None = None
                    if (
                        include_milp_oracle
                        and arm == "adco_v1_2_1"
                        and turn_res.solver_regime == SolverRegime.STRICT
                        and len(intel.closed_universe_ids) <= 150
                    ):
                        oracle = solve_adco_v121_paired_milp(
                            graph=graph,
                            intel=intel,
                            working_budget=turn_res.adco_result.budget_envelope.working_budget,
                            config=cfg,
                            tokenizer=tok,
                            anchor_spec=turn_res.adco_result.anchor_spec,
                            greedy_result=turn_res.adco_result,
                        )
                        free_ratio = oracle.free_optimality_ratio
                        anc_ratio = oracle.anchored_optimality_ratio
                        aligned = oracle.decision_aligned_with_greedy

                    records.append(
                        V121OfflineRecord(
                            run_id=run_id,
                            dataset_split=dataset_split.value,
                            task_id=task.task_id,
                            repo_name=repo_name,
                            repo_snapshot_sha256=snap_hash,
                            task_kind=task.task_kind.value,
                            arm_name=arm,
                            algorithm_version="adco_v1_2_1",
                            enable_oop_resolution=cfg.enable_oop_resolution,
                            token_budget=budget,
                            exact_tokens=turn_res.context.total_tokens,
                            budget_compliant=turn_res.context.total_tokens <= budget,
                            gold_recall=recall,
                            gold_precision=prec,
                            gold_f1=f1,
                            tier3_target_included=t3_hit,
                            tier2_complete_ratio=turn_res.completeness.tier2_complete_ratio,
                            tier1_degraded_count=turn_res.completeness.tier1_degraded_count,
                            omitted_count=turn_res.completeness.omitted_count,
                            dependency_tier2_complete=turn_res.completeness.dependency_tier2_complete,
                            solver_regime=turn_res.solver_regime.value,
                            chosen_branch=turn_res.adco_result.chosen_branch,
                            anchor_kind=turn_res.adco_result.anchor_spec.kind.value,
                            anchor_satisfied=turn_res.adco_result.anchor_satisfied,
                            objective_value=turn_res.adco_result.objective_value,
                            milp_free_optimality_ratio=free_ratio,
                            milp_anchored_optimality_ratio=anc_ratio,
                            milp_decision_aligned=aligned,
                            retrieval_latency_ms=elapsed_ms,
                        )
                    )
                else:
                    use_oop = arm == "adco_v1_1_oop"
                    graph = graphs_oop[r_key] if use_oop else graphs_no_oop[r_key]
                    base_arm = "adco_v1_1_fresh" if arm in ("adco_v1_1", "adco_v1_1_oop") else arm
                    out = run_baseline_arm(
                        base_arm,
                        graph,
                        task.task_text,
                        task_kind=task.task_kind,
                        token_budget=budget,
                        tokenizer=tok,
                        explicit_constraints=task.explicit_constraints,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    recall, prec, f1, t3_hit = _match_gold_symbols(
                        graph, out.selected_tiers, task.gold_symbol_names
                    )
                    t2_ratio, t1_deg, om_cnt, dep_comp = _compute_baseline_completeness(
                        graph, out.selected_tiers
                    )
                    records.append(
                        V121OfflineRecord(
                            run_id=run_id,
                            dataset_split=dataset_split.value,
                            task_id=task.task_id,
                            repo_name=repo_name,
                            repo_snapshot_sha256=snap_hash,
                            task_kind=task.task_kind.value,
                            arm_name=arm,
                            algorithm_version=(
                                "adco_v1_1" if arm in ("adco_v1_1", "adco_v1_1_oop") else "baseline"
                            ),
                            enable_oop_resolution=use_oop,
                            token_budget=budget,
                            exact_tokens=out.exact_tokens,
                            budget_compliant=out.exact_tokens <= budget,
                            gold_recall=recall,
                            gold_precision=prec,
                            gold_f1=f1,
                            tier3_target_included=t3_hit,
                            tier2_complete_ratio=t2_ratio,
                            tier1_degraded_count=t1_deg,
                            omitted_count=om_cnt,
                            dependency_tier2_complete=dep_comp,
                            solver_regime="baseline",
                            chosen_branch="baseline",
                            anchor_kind="N/A",
                            anchor_satisfied=False,
                            objective_value=out.objective_value,
                            milp_free_optimality_ratio=None,
                            milp_anchored_optimality_ratio=None,
                            milp_decision_aligned=None,
                            retrieval_latency_ms=elapsed_ms,
                        )
                    )

    return V121OfflineReport(
        run_id=run_id,
        dataset_split=dataset_split,
        budgets=tuple(budgets),
        arms=tuple(arms),
        tokenizer_id=tok.tokenizer_id,
        python_version=sys.version.split()[0],
        records=tuple(records),
    )


def write_v121_harness_artifacts(
    report: V121OfflineReport,
    output_dir: Path | str,
    *,
    prefix: str = "adco_v1_2_1_offline",
) -> tuple[Path, Path]:
    """Persist versioned JSON and CSV artifacts without overwriting historical results."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{prefix}_{report.run_id}.json"
    csv_path = out_dir / f"{prefix}_{report.run_id}.csv"
    json_path.write_text(report.to_json() + "\n", encoding="utf-8")

    rows = [r.to_dict() for r in report.records]
    if rows:
        fieldnames = list(rows[0].keys())
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    else:
        csv_path.write_text("", encoding="utf-8")
    return json_path, csv_path
