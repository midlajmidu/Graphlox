"""Reproducible benchmark task, manifest, and 12-metric result schemas (Phase 1.12 & 1.14).

Strictly separates offline deterministic measurements (tokens, exact budget compliance,
retrieval precision/recall/F1, mandatory dependency completeness, latency) from live-LLM
metrics (resolve rate, test pass rate, cache-read tokens, billed USD), which remain
explicitly ``None`` unless measured against an actual model provider.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from graphlox.intelligence import TaskKind

BENCHMARK_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class BenchmarkTask:
    """Single reproducible repository context-selection benchmark task."""

    task_id: str
    repo_name: str
    repo_root: str
    split: str
    task_text: str
    task_kind: TaskKind = TaskKind.BUG_FIX
    explicit_constraints: tuple[str, ...] = ()
    gold_symbol_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.task_id.strip():
            raise ValueError("task_id must be non-empty")
        if self.split not in ("calibration", "test", "pilot"):
            raise ValueError(f"split must be calibration|test|pilot, got: {self.split!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "repo_name": self.repo_name,
            "repo_root": self.repo_root,
            "split": self.split,
            "task_text": self.task_text,
            "task_kind": self.task_kind.value,
            "explicit_constraints": list(self.explicit_constraints),
            "gold_symbol_names": list(self.gold_symbol_names),
        }


@dataclass(frozen=True, slots=True)
class ArmTaskResult:
    """Measured 12-metric result for one (task, budget, arm) evaluation point."""

    task_id: str
    repo_name: str
    split: str
    arm: str
    token_budget: int
    # Offline deterministic metrics (always measured)
    input_tokens: int
    budget_compliant: bool
    retrieval_latency_ms: float
    precision: float
    recall: float
    f1: float
    dependency_completeness: float
    missing_mandatory_deps: int
    explicit_requirements_resolved: bool
    selected_symbol_count: int
    tier3_count: int
    tier2_count: int
    tier1_count: int
    objective_value: float | None = None
    error: str | None = None
    # Live-LLM metrics (explicitly None in offline runs; never fabricated!)
    task_success: bool | None = None
    test_pass_rate: float | None = None
    cache_creation_tokens: int | None = None
    cache_read_tokens: int | None = None
    output_tokens: int | None = None
    billed_cost_usd: float | None = None
    agent_turns: int | None = None
    usage_drop: float | None = None
    live_llm_status: str = "not_run_offline"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "repo_name": self.repo_name,
            "split": self.split,
            "arm": self.arm,
            "token_budget": self.token_budget,
            "input_tokens": self.input_tokens,
            "budget_compliant": self.budget_compliant,
            "retrieval_latency_ms": round(self.retrieval_latency_ms, 3),
            "precision": round(self.precision, 6),
            "recall": round(self.recall, 6),
            "f1": round(self.f1, 6),
            "dependency_completeness": round(self.dependency_completeness, 6),
            "missing_mandatory_deps": self.missing_mandatory_deps,
            "explicit_requirements_resolved": self.explicit_requirements_resolved,
            "selected_symbol_count": self.selected_symbol_count,
            "tier3_count": self.tier3_count,
            "tier2_count": self.tier2_count,
            "tier1_count": self.tier1_count,
            "objective_value": (
                round(self.objective_value, 6) if self.objective_value is not None else None
            ),
            "error": self.error,
            "task_success": self.task_success,
            "test_pass_rate": self.test_pass_rate,
            "cache_creation_tokens": self.cache_creation_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "output_tokens": self.output_tokens,
            "billed_cost_usd": self.billed_cost_usd,
            "agent_turns": self.agent_turns,
            "usage_drop": self.usage_drop,
            "live_llm_status": self.live_llm_status,
        }


@dataclass(frozen=True, slots=True)
class ArmSummaryStats:
    """Aggregated summary statistics for one experimental arm across all tasks/budgets."""

    arm: str
    runs: int
    mean_tokens: float
    budget_compliance_rate: float
    mean_precision: float
    mean_recall: float
    mean_f1: float
    mean_dependency_completeness: float
    total_missing_mandatory_deps: int
    mean_latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "runs": self.runs,
            "mean_tokens": round(self.mean_tokens, 2),
            "budget_compliance_rate": round(self.budget_compliance_rate, 6),
            "mean_precision": round(self.mean_precision, 6),
            "mean_recall": round(self.mean_recall, 6),
            "mean_f1": round(self.mean_f1, 6),
            "mean_dependency_completeness": round(self.mean_dependency_completeness, 6),
            "total_missing_mandatory_deps": self.total_missing_mandatory_deps,
            "mean_latency_ms": round(self.mean_latency_ms, 3),
        }


@dataclass(frozen=True, slots=True)
class BenchmarkRunReport:
    """Complete reproducible offline benchmark report."""

    run_id: str
    seed: int
    tokenizer_id: str
    budgets: tuple[int, ...]
    arms: tuple[str, ...]
    repo_disjoint_verified: bool
    results: tuple[ArmTaskResult, ...]
    summaries: tuple[ArmSummaryStats, ...]
    notes: tuple[str, ...] = ()
    schema_version: str = BENCHMARK_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "seed": self.seed,
            "tokenizer_id": self.tokenizer_id,
            "budgets": list(self.budgets),
            "arms": list(self.arms),
            "repo_disjoint_verified": self.repo_disjoint_verified,
            "notes": list(self.notes),
            "summaries": [s.to_dict() for s in self.summaries],
            "results": [r.to_dict() for r in self.results],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2, ensure_ascii=False)

    def to_markdown(self) -> str:
        lines = [
            f"# GraphLox Offline Benchmark Report (`{self.run_id}`)",
            "",
            f"- **Tokenizer:** `{self.tokenizer_id}`",
            f"- **Budgets:** `{list(self.budgets)}`",
            f"- **Seed:** `{self.seed}`",
            f"- **Repo-disjoint splits verified:** `{self.repo_disjoint_verified}`",
            "- **Live-LLM metrics:** `not_run_offline` (no paid model API calls executed)",
            "",
            (
                "| Arm | Runs | Mean Tokens | Budget Compliance | Mean P | Mean R | Mean F1 | "
                "Dep. Completeness | Missing Mand. Deps | Mean Latency (ms) |"
            ),
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for s in self.summaries:
            lines.append(
                f"| `{s.arm}` | {s.runs} | {s.mean_tokens:.1f} | "
                f"{s.budget_compliance_rate * 100:.1f}% | {s.mean_precision:.3f} | "
                f"{s.mean_recall:.3f} | {s.mean_f1:.3f} | "
                f"{s.mean_dependency_completeness * 100:.1f}% | "
                f"{s.total_missing_mandatory_deps} | {s.mean_latency_ms:.2f} |"
            )
        if self.notes:
            lines.append("")
            lines.append("## Notes")
            for note in self.notes:
                lines.append(f"- {note}")
        return "\n".join(lines) + "\n"
