"""Statistical analysis and reproducible SVG chart generator for GraphLox experiments.

Computes exact paired Wilcoxon signed-rank tests (scipy.stats.wilcoxon), 95% bootstrap CIs,
win/tie/loss counts, held-out test-split breakdowns, ADCO-vs-MILP empirical optimality ratios,
multi-turn prefix preservation statistics, and pure zero-dependency SVG charts.
"""

from __future__ import annotations

import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from scipy import stats

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
ANALYSIS_DIR = PROJECT_ROOT / "experiments" / "analysis"
CHARTS_DIR = ANALYSIS_DIR / "charts"


def _bootstrap_ci_mean_diff(
    diffs: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> tuple[float, float]:
    if not diffs:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(n_boot))
    return (round(means[int(0.025 * n_boot)], 6), round(means[int(0.975 * n_boot)], 6))


def _paired_comparison(
    rows_by_key: dict[tuple[str, int, str], dict[str, Any]],
    keys: list[tuple[str, int]],
    arm_a: str,
    arm_b: str,
    metric: str,
) -> dict[str, Any]:
    vals_a: list[float] = []
    vals_b: list[float] = []
    diffs: list[float] = []
    wins = ties = losses = 0
    for tid, budget in keys:
        ra = rows_by_key.get((tid, budget, arm_a))
        rb = rows_by_key.get((tid, budget, arm_b))
        if ra is None or rb is None or ra.get("error") or rb.get("error"):
            continue
        va = float(ra[metric])
        vb = float(rb[metric])
        d = va - vb
        vals_a.append(va)
        vals_b.append(vb)
        diffs.append(d)
        if d > 1e-9:
            wins += 1
        elif d < -1e-9:
            losses += 1
        else:
            ties += 1

    nonzero = [d for d in diffs if abs(d) > 1e-9]
    if len(nonzero) >= 1:
        res = stats.wilcoxon(nonzero, zero_method="wilcox", alternative="two-sided")
        p_val: float | None = float(res.pvalue)
    else:
        p_val = None

    ci_lo, ci_hi = _bootstrap_ci_mean_diff(diffs)
    return {
        "arm_a": arm_a,
        "arm_b": arm_b,
        "metric": metric,
        "n_pairs": len(diffs),
        "mean_a": round(statistics.mean(vals_a), 6) if vals_a else 0.0,
        "mean_b": round(statistics.mean(vals_b), 6) if vals_b else 0.0,
        "mean_diff": round(statistics.mean(diffs), 6) if diffs else 0.0,
        "ci95_diff": [ci_lo, ci_hi],
        "wins_ties_losses": [wins, ties, losses],
        "wilcoxon_p_value": round(p_val, 8) if p_val is not None else None,
        "statistically_significant_0_05": (p_val is not None and p_val < 0.05),
    }


def _write_horizontal_bar_svg(
    output_path: Path,
    *,
    title: str,
    subtitle: str,
    items: list[tuple[str, float, str]],
    max_value: float,
    value_suffix: str = "%",
) -> None:
    width = 860
    bar_h = 28
    gap = 12
    top_margin = 74
    left_margin = 230
    right_margin = 95
    height = top_margin + len(items) * (bar_h + gap) + 32
    plot_w = width - left_margin - right_margin

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="20" y="30" font-family="system-ui, sans-serif" font-size="18" '
        f'font-weight="700" fill="#111827">{title}</text>',
        f'<text x="20" y="52" font-family="system-ui, sans-serif" font-size="12" '
        f'fill="#4b5563">{subtitle}</text>',
    ]
    for i, (label, val, color) in enumerate(items):
        y = top_margin + i * (bar_h + gap)
        bar_w = max(2.0, (val / max_value) * plot_w) if max_value > 0 else 0.0
        lines.append(
            f'<text x="{left_margin - 12}" y="{y + 19}" text-anchor="end" '
            f'font-family="ui-monospace, monospace" font-size="12" fill="#1f2937">{label}</text>'
        )
        lines.append(
            f'<rect x="{left_margin}" y="{y}" width="{plot_w}" height="{bar_h}" '
            f'rx="4" fill="#f3f4f6"/>'
        )
        lines.append(
            f'<rect x="{left_margin}" y="{y}" width="{bar_w:.1f}" height="{bar_h}" '
            f'rx="4" fill="{color}"/>'
        )
        lines.append(
            f'<text x="{left_margin + plot_w + 10}" y="{y + 19}" '
            f'font-family="system-ui, sans-serif" font-size="12" font-weight="600" '
            f'fill="#111827">{val:.1f}{value_suffix}</text>'
        )
    lines.append("</svg>\n")
    output_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    eval_data = json.loads((RESULTS_DIR / "research_eval_18task.json").read_text(encoding="utf-8"))
    mt_data = json.loads(
        (RESULTS_DIR / "two_zone_multiturn_study.json").read_text(encoding="utf-8")
    )

    results: list[dict[str, Any]] = eval_data["results"]
    rows_by_key: dict[tuple[str, int, str], dict[str, Any]] = {
        (r["task_id"], int(r["token_budget"]), r["arm"]): r for r in results
    }
    all_keys = sorted({(r["task_id"], int(r["token_budget"])) for r in results})
    test_keys = sorted(
        {(r["task_id"], int(r["token_budget"])) for r in results if r["split"] == "test"}
    )

    # Aggregate summaries overall, held-out test split, and per-budget.
    def _summarize(subset_keys: set[tuple[str, int]]) -> list[dict[str, Any]]:
        by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in results:
            if (r["task_id"], int(r["token_budget"])) in subset_keys and r["error"] is None:
                by_arm[r["arm"]].append(r)
        out: list[dict[str, Any]] = []
        for arm in eval_data["arms"]:
            rs = by_arm.get(arm, [])
            if not rs:
                continue
            tier3_runs = [r for r in rs if r["tier3_count"] > 0]
            out.append(
                {
                    "arm": arm,
                    "runs": len(rs),
                    "mean_tokens": round(statistics.mean(r["input_tokens"] for r in rs), 1),
                    "budget_compliance_pct": round(
                        100.0 * statistics.mean(1.0 if r["budget_compliant"] else 0.0 for r in rs),
                        2,
                    ),
                    "mean_precision": round(statistics.mean(r["precision"] for r in rs), 4),
                    "mean_recall": round(statistics.mean(r["recall"] for r in rs), 4),
                    "mean_f1": round(statistics.mean(r["f1"] for r in rs), 4),
                    "mean_tier3_count": round(statistics.mean(r["tier3_count"] for r in rs), 2),
                    "dep_completeness_all_pct": round(
                        100.0 * statistics.mean(r["dependency_completeness"] for r in rs), 2
                    ),
                    "dep_completeness_tier3_runs_pct": (
                        round(
                            100.0
                            * statistics.mean(r["dependency_completeness"] for r in tier3_runs),
                            2,
                        )
                        if tier3_runs
                        else None
                    ),
                    "total_missing_mand_deps": sum(r["missing_mandatory_deps"] for r in rs),
                    "mean_latency_ms": round(
                        statistics.mean(r["retrieval_latency_ms"] for r in rs), 2
                    ),
                }
            )
        return out

    overall_summary = _summarize(set(all_keys))
    test_split_summary = _summarize(set(test_keys))

    # Paired Wilcoxon tests on all N=54 and held-out test N=36.
    comparisons: list[dict[str, Any]] = []
    for baseline in (
        "naive_file_scan",
        "bm25_flat",
        "pacms_flat_submodular",
        "adco_ablation_no_bundling",
        "adco_ablation_no_ppr",
        "graphify_bfs_style",
        "aider_repomap_style",
    ):
        for metric in ("dependency_completeness", "f1", "recall", "budget_compliant"):
            comparisons.append(
                _paired_comparison(rows_by_key, all_keys, "adco_v1_1_fresh", baseline, metric)
            )
    for baseline in ("pacms_flat_submodular", "bm25_flat", "adco_ablation_no_ppr"):
        for metric in ("dependency_completeness", "f1"):
            c = _paired_comparison(rows_by_key, test_keys, "adco_v1_1_fresh", baseline, metric)
            c["split"] = "held_out_test_only"
            comparisons.append(c)

    # Empirical optimality ratio F(ADCO) / F(MILP) across all paired points.
    opt_ratios: list[float] = []
    for tid, budget in all_keys:
        ra = rows_by_key.get((tid, budget, "adco_v1_1_fresh"))
        rm = rows_by_key.get((tid, budget, "milp_oracle"))
        if (
            ra
            and rm
            and ra["objective_value"] is not None
            and rm["objective_value"] is not None
            and rm["objective_value"] > 0
        ):
            opt_ratios.append(ra["objective_value"] / rm["objective_value"])

    # Multi-turn prefix preservation summary (Turns 2 & 3).
    mt_rows: list[dict[str, Any]] = mt_data["rows"]
    mt_summary: dict[str, dict[str, Any]] = {}
    for mode in ("fresh_render", "two_zone_append_only"):
        sub = [r for r in mt_rows if r["mode"] == mode and r["turn_index"] > 1]
        mt_summary[mode] = {
            "turns_evaluated": len(sub),
            "mean_shared_prefix_tokens": round(
                statistics.mean(r["shared_prefix_tokens"] for r in sub), 1
            ),
            "mean_prefix_preservation_pct": round(
                100.0 * statistics.mean(r["prefix_preservation_ratio"] for r in sub), 2
            ),
            "mean_total_tokens": round(statistics.mean(r["total_tokens"] for r in sub), 1),
            "prefix_resets": sum(1 for r in sub if r["prefix_reset_occurred"]),
            "budget_compliance_pct": round(
                100.0 * statistics.mean(1.0 if r["budget_compliant"] else 0.0 for r in sub), 2
            ),
        }

    # Generate 4 reproducible SVG charts.
    color_map = {
        "adco_v1_1_fresh": "#2563eb",
        "adco_v1_1_two_zone": "#1d4ed8",
        "milp_oracle": "#059669",
        "adco_ablation_no_ppr": "#60a5fa",
        "adco_ablation_no_bundling": "#f59e0b",
        "pacms_flat_submodular": "#d97706",
        "bm25_flat": "#6b7280",
        "naive_file_scan": "#9ca3af",
        "aider_repomap_style": "#8b5cf6",
        "graphify_bfs_style": "#dc2626",
    }

    _write_horizontal_bar_svg(
        CHARTS_DIR / "dependency_completeness_by_arm.svg",
        title="Mandatory 1-Hop Dependency Completeness (Tier-3 Full-Code Runs, N=54)",
        subtitle=(
            "Tier-3 code-selecting arms "
            "(aider_repomap_style & graphify_bfs_style select 0 Tier-3 blocks)"
        ),
        items=[
            (
                s["arm"],
                s["dep_completeness_tier3_runs_pct"] or 0.0,
                color_map.get(s["arm"], "#374151"),
            )
            for s in overall_summary
            if s["dep_completeness_tier3_runs_pct"] is not None
        ],
        max_value=100.0,
        value_suffix="%",
    )

    _write_horizontal_bar_svg(
        CHARTS_DIR / "retrieval_f1_and_budget_compliance.svg",
        title="Exact Token-Budget Compliance Rate Across 54 Controlled Runs (B=400, 1000, 2000)",
        subtitle="Percentage of runs satisfying Tok(Render) <= B under tiktoken cl100k_base",
        items=[
            (s["arm"], s["budget_compliance_pct"], color_map.get(s["arm"], "#374151"))
            for s in overall_summary
        ],
        max_value=100.0,
        value_suffix="%",
    )

    _write_horizontal_bar_svg(
        CHARTS_DIR / "adco_vs_milp_objective_and_latency.svg",
        title="Mean Retrieval Recall Across 18 Repo-Disjoint Tasks (N=54 Runs per Arm)",
        subtitle=(
            "4 Python repos (calibration: sample_repo, billing_demo; "
            "test: taskflow_repo, graphlox_src)"
        ),
        items=[
            (s["arm"], s["mean_recall"] * 100.0, color_map.get(s["arm"], "#374151"))
            for s in overall_summary
        ],
        max_value=100.0,
        value_suffix="%",
    )

    _write_horizontal_bar_svg(
        CHARTS_DIR / "two_zone_prefix_preservation.svg",
        title="Multi-Turn Byte-0 Shared Prefix Preservation (Turns 2-3 Across 4 Repositories)",
        subtitle=(
            "Deterministic structural prefix stability "
            "(live provider KV-cache billed USD NOT measured offline)"
        ),
        items=[
            (
                "two_zone_append_only",
                mt_summary["two_zone_append_only"]["mean_prefix_preservation_pct"],
                "#1d4ed8",
            ),
            (
                "fresh_render",
                mt_summary["fresh_render"]["mean_prefix_preservation_pct"],
                "#9ca3af",
            ),
        ],
        max_value=100.0,
        value_suffix="%",
    )

    analysis_payload = {
        "overall_summary": overall_summary,
        "held_out_test_summary": test_split_summary,
        "adco_vs_milp_optimality": {
            "n_pairs": len(opt_ratios),
            "mean_ratio_adco_over_milp": round(statistics.mean(opt_ratios), 4)
            if opt_ratios
            else None,
            "median_ratio_adco_over_milp": round(statistics.median(opt_ratios), 4)
            if opt_ratios
            else None,
            "min_ratio": round(min(opt_ratios), 4) if opt_ratios else None,
            "max_ratio": round(max(opt_ratios), 4) if opt_ratios else None,
        },
        "multiturn_prefix_study": mt_summary,
        "paired_wilcoxon_tests": comparisons,
        "charts": sorted(p.name for p in CHARTS_DIR.glob("*.svg")),
    }
    (ANALYSIS_DIR / "statistical_analysis.json").write_text(
        json.dumps(analysis_payload, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(analysis_payload["adco_vs_milp_optimality"], indent=2))
    print(json.dumps(analysis_payload["multiturn_prefix_study"], indent=2))


if __name__ == "__main__":
    main()
