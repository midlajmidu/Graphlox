"""Statistical analysis and SVG chart generator for the post-acceptance investigation.

Reads:
- experiments/results/post_acceptance_forensic_5tasks.json
- experiments/results/post_acceptance_12task_benchmark.json

Writes:
- experiments/analysis/post_acceptance_analysis.json
- experiments/analysis/charts/post_acceptance_task_categories.svg
- experiments/analysis/charts/post_acceptance_target_body_vs_deps.svg
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from scipy.stats import binomtest, wilcoxon

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
ANALYSIS_DIR = PROJECT_ROOT / "experiments" / "analysis"
CHARTS_DIR = ANALYSIS_DIR / "charts"

ARMS = [
    "bm25_flat",
    "adco_v1_1",
    "adco_h1_edit_fidelity",
    "adco_h2_callable_anchor",
    "adco_h3_v1_2_candidate",
]
CATEGORIES = ["bug_fix", "feature", "refactor", "dependency_tracing"]


def _exact_mcnemar(a_pass: list[bool], b_pass: list[bool]) -> dict[str, Any]:
    """Two-sided exact McNemar test on paired binary outcomes (b=A only, c=B only)."""
    both_pass = sum(1 for x, y in zip(a_pass, b_pass, strict=True) if x and y)
    a_only = sum(1 for x, y in zip(a_pass, b_pass, strict=True) if x and not y)
    b_only = sum(1 for x, y in zip(a_pass, b_pass, strict=True) if (not x) and y)
    both_fail = sum(1 for x, y in zip(a_pass, b_pass, strict=True) if (not x) and (not y))
    discordant = a_only + b_only
    p_val = float(binomtest(a_only, discordant, 0.5).pvalue) if discordant > 0 else 1.0
    return {
        "both_pass": both_pass,
        "a_only_wins": a_only,
        "b_only_wins": b_only,
        "both_fail": both_fail,
        "discordant": discordant,
        "mcnemar_exact_p": round(p_val, 5),
    }


def _safe_wilcoxon(x: list[float], y: list[float]) -> float | None:
    diffs = [a - b for a, b in zip(x, y, strict=True)]
    if all(abs(d) < 1e-12 for d in diffs):
        return 1.0
    try:
        res = wilcoxon(diffs, zero_method="wilcox")
        val = float(res.pvalue)
        return None if math.isnan(val) else round(val, 5)
    except ValueError:
        return None


def _generate_charts(
    by_arm: dict[str, dict[str, Any]],
    by_cat_arm: dict[str, dict[str, dict[str, Any]]],
) -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    arm_labels = {
        "bm25_flat": "BM25 Flat",
        "adco_v1_1": "ADCO v1.1\n(Frozen)",
        "adco_h1_edit_fidelity": "H1: Edit\nFidelity",
        "adco_h2_callable_anchor": "H2: Callable\nAnchor",
        "adco_h3_v1_2_candidate": "H3: v1.2\nCandidate",
    }
    arm_colors = {
        "bm25_flat": "#f59e0b",
        "adco_v1_1": "#ef4444",
        "adco_h1_edit_fidelity": "#3b82f6",
        "adco_h2_callable_anchor": "#8b5cf6",
        "adco_h3_v1_2_candidate": "#059669",
    }

    # Chart 1: Pass rate by category and overall
    w, h = 960, 400
    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="480" y="28" text-anchor="middle" font-family="sans-serif" font-size="16" '
        'font-weight="bold" fill="#0f172a">'
        "Post-Acceptance Benchmark: Task Success Rate by Category (12 Tasks x 5 Arms, qwen3:1.7b)"
        "</text>",
        '<line x1="65" y1="290" x2="920" y2="290" stroke="#64748b" stroke-width="1.5"/>',
        '<line x1="65" y1="75" x2="65" y2="290" stroke="#64748b" stroke-width="1.5"/>',
    ]
    for tick in (0, 25, 50, 75, 100):
        y = 290 - tick * 2.0
        svg.append(
            f'<line x1="60" y1="{y}" x2="920" y2="{y}" stroke="#e2e8f0" stroke-width="1"/>'
            f'<text x="55" y="{y + 4}" text-anchor="end" font-family="sans-serif" '
            f'font-size="10" fill="#475569">{tick}%</text>'
        )

    groups = [*CATEGORIES, "overall"]
    group_labels = {
        "bug_fix": "Bug Fix (n=3)",
        "feature": "Feature (n=3)",
        "refactor": "Refactor (n=3)",
        "dependency_tracing": "Dep Trace (n=3)",
        "overall": "ALL TASKS (n=12)",
    }
    for gi, grp in enumerate(groups):
        gx = 85 + gi * 165
        for ai, arm in enumerate(ARMS):
            pct = (
                by_arm[arm]["pass_rate"] * 100.0
                if grp == "overall"
                else by_cat_arm[grp][arm]["pass_rate"] * 100.0
            )
            bh = pct * 2.0
            bx = gx + ai * 26
            svg.append(
                f'<rect x="{bx}" y="{290 - bh:.1f}" width="22" height="{bh:.1f}" '
                f'fill="{arm_colors[arm]}"/>'
                f'<text x="{bx + 11}" y="{285 - bh:.1f}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="8.5" fill="#0f172a">{pct:.0f}</text>'
            )
        svg.append(
            f'<text x="{gx + 63}" y="310" text-anchor="middle" font-family="sans-serif" '
            f'font-size="10.5" font-weight="bold" fill="#1e293b">{group_labels[grp]}</text>'
        )

    # Legend
    for ai, arm in enumerate(ARMS):
        lx = 90 + ai * 170
        lbl = arm_labels[arm].replace("\n", " ")
        svg.append(
            f'<rect x="{lx}" y="345" width="12" height="12" fill="{arm_colors[arm]}"/>'
            f'<text x="{lx + 18}" y="355" font-family="sans-serif" font-size="10.5" '
            f'fill="#334155">{lbl}</text>'
        )
    svg.append("</svg>")
    (CHARTS_DIR / "post_acceptance_task_categories.svg").write_text(
        "\n".join(svg) + "\n", encoding="utf-8"
    )

    # Chart 2: Target Body Inclusion vs Dependency Completeness vs Code Pass Rate (9 Code Tasks)
    w2, h2 = 900, 390
    svg2: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w2}" height="{h2}" '
        f'viewBox="0 0 {w2} {h2}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="450" y="28" text-anchor="middle" font-family="sans-serif" font-size="15.5" '
        'font-weight="bold" fill="#0f172a">'
        "Mechanism Tradeoff on 9 Executable Code Tasks: Target T3 Body vs Dep Completeness vs Pass"
        "</text>",
        '<line x1="65" y1="285" x2="860" y2="285" stroke="#64748b" stroke-width="1.5"/>',
        '<line x1="65" y1="75" x2="65" y2="285" stroke="#64748b" stroke-width="1.5"/>',
    ]
    for tick in (0, 25, 50, 75, 100):
        y = 285 - tick * 2.0
        svg2.append(
            f'<line x1="60" y1="{y}" x2="860" y2="{y}" stroke="#e2e8f0" stroke-width="1"/>'
            f'<text x="55" y="{y + 4}" text-anchor="end" font-family="sans-serif" '
            f'font-size="10" fill="#475569">{tick}%</text>'
        )

    for ai, arm in enumerate(ARMS):
        gx = 95 + ai * 150
        vals = [
            (by_arm[arm]["code_pass_rate"] * 100.0, "#059669"),
            (by_arm[arm]["existing_target_t3_rate"] * 100.0, "#2563eb"),
            (by_arm[arm]["mean_dep_v1_1"] * 100.0, "#f59e0b"),
            (by_arm[arm]["mean_dep_callable"] * 100.0, "#8b5cf6"),
        ]
        for vi, (val, col) in enumerate(vals):
            bh = val * 2.0
            bx = gx + vi * 26
            svg2.append(
                f'<rect x="{bx}" y="{285 - bh:.1f}" width="22" height="{bh:.1f}" fill="{col}"/>'
                f'<text x="{bx + 11}" y="{280 - bh:.1f}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="8.5" fill="#0f172a">{val:.0f}</text>'
            )
        for li, ln in enumerate(arm_labels[arm].split("\n")):
            svg2.append(
                f'<text x="{gx + 50}" y="{305 + li * 13}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="10.5" fill="#1e293b">{ln}</text>'
            )

    legend2 = [
        ("Code Pass Rate (n=9)", "#059669"),
        ("Existing Target at T3 (n=7)", "#2563eb"),
        ("Dep Completeness v1.1 (n=12)", "#f59e0b"),
        ("Callable Dep Completeness (n=12)", "#8b5cf6"),
    ]
    for li, (lbl, col) in enumerate(legend2):
        lx = 85 + li * 200
        svg2.append(
            f'<rect x="{lx}" y="352" width="12" height="12" fill="{col}"/>'
            f'<text x="{lx + 18}" y="362" font-family="sans-serif" font-size="10" '
            f'fill="#334155">{lbl}</text>'
        )
    svg2.append("</svg>")
    (CHARTS_DIR / "post_acceptance_target_body_vs_deps.svg").write_text(
        "\n".join(svg2) + "\n", encoding="utf-8"
    )


def main() -> None:
    raw = json.loads(
        (RESULTS_DIR / "post_acceptance_12task_benchmark.json").read_text(encoding="utf-8")
    )
    recs: list[dict[str, Any]] = raw["records"]

    # Existing-symbol code tasks (excludes new-method insertions feat_01, feat_02 where T0 applies)
    new_method_tasks = {"feat_01_billing_tax_total", "feat_02_taskflow_failed_ids"}

    by_arm: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        sub = [r for r in recs if r["arm"] == arm]
        code_sub = [r for r in sub if r["category"] != "dependency_tracing"]
        existing_code_sub = [r for r in code_sub if r["task_id"] not in new_method_tasks]
        trace_sub = [r for r in sub if r["category"] == "dependency_tracing"]
        by_arm[arm] = {
            "runs": len(sub),
            "pass_count": sum(1 for r in sub if r["task_success"]),
            "pass_rate": round(sum(1 for r in sub if r["task_success"]) / len(sub), 4),
            "code_pass_count": sum(1 for r in code_sub if r["task_success"]),
            "code_pass_rate": round(
                sum(1 for r in code_sub if r["task_success"]) / len(code_sub), 4
            ),
            "trace_pass_count": sum(1 for r in trace_sub if r["task_success"]),
            "mean_trace_recall": round(
                sum(r["trace_recall"] or 0.0 for r in trace_sub) / len(trace_sub), 4
            ),
            "existing_target_t3_count": sum(
                1 for r in existing_code_sub if r["target_body_included"]
            ),
            "existing_target_t3_rate": round(
                sum(1 for r in existing_code_sub if r["target_body_included"])
                / len(existing_code_sub),
                4,
            ),
            "budget_compliance": round(sum(1 for r in sub if r["within_budget"]) / len(sub), 4),
            "mean_context_tokens": round(sum(r["context_tokens"] for r in sub) / len(sub), 1),
            "mean_reduction_pct": round(
                sum(r["context_size_reduction_pct"] for r in sub) / len(sub), 2
            ),
            "mean_gold_recall": round(sum(r["gold_recall"] for r in sub) / len(sub), 4),
            "mean_gold_f1": round(sum(r["gold_f1"] for r in sub) / len(sub), 4),
            "mean_dep_v1_1": round(sum(r["dep_completeness_v1_1"] for r in sub) / len(sub), 4),
            "mean_dep_callable": round(
                sum(r["dep_completeness_callable"] for r in sub) / len(sub), 4
            ),
            "mean_retrieval_ms": round(sum(r["retrieval_latency_ms"] for r in sub) / len(sub), 2),
            "mean_llm_ms": round(sum(r["llm_total_ms"] for r in sub) / len(sub), 1),
            "mean_input_tokens": round(sum(r["input_tokens"] for r in sub) / len(sub), 1),
            "mean_output_tokens": round(sum(r["output_tokens"] for r in sub) / len(sub), 1),
            "total_api_cost_usd": 0.0,
        }

    by_cat_arm: dict[str, dict[str, dict[str, Any]]] = {}
    for cat in CATEGORIES:
        by_cat_arm[cat] = {}
        for arm in ARMS:
            sub = [r for r in recs if r["category"] == cat and r["arm"] == arm]
            by_cat_arm[cat][arm] = {
                "n": len(sub),
                "pass_count": sum(1 for r in sub if r["task_success"]),
                "pass_rate": round(sum(1 for r in sub if r["task_success"]) / len(sub), 4),
                "mean_gold_recall": round(sum(r["gold_recall"] for r in sub) / len(sub), 4),
                "mean_dep_v1_1": round(sum(r["dep_completeness_v1_1"] for r in sub) / len(sub), 4),
                "mean_dep_callable": round(
                    sum(r["dep_completeness_callable"] for r in sub) / len(sub), 4
                ),
            }

    # Paired statistical tests across all 12 tasks (and 9 code tasks)
    task_ids = sorted({r["task_id"] for r in recs})
    code_task_ids = sorted({r["task_id"] for r in recs if r["category"] != "dependency_tracing"})
    idx = {(r["task_id"], r["arm"]): r for r in recs}

    comparisons: dict[str, Any] = {}
    pairs = [
        ("adco_h3_v1_2_candidate", "adco_v1_1"),
        ("adco_h1_edit_fidelity", "adco_v1_1"),
        ("adco_h2_callable_anchor", "adco_v1_1"),
        ("adco_h3_v1_2_candidate", "bm25_flat"),
        ("bm25_flat", "adco_v1_1"),
    ]
    for a, b in pairs:
        comparisons[f"{a}_vs_{b}"] = {
            "all12_pass_mcnemar": _exact_mcnemar(
                [idx[(t, a)]["task_success"] for t in task_ids],
                [idx[(t, b)]["task_success"] for t in task_ids],
            ),
            "code9_pass_mcnemar": _exact_mcnemar(
                [idx[(t, a)]["task_success"] for t in code_task_ids],
                [idx[(t, b)]["task_success"] for t in code_task_ids],
            ),
            "all12_dep_v1_1_wilcoxon_p": _safe_wilcoxon(
                [idx[(t, a)]["dep_completeness_v1_1"] for t in task_ids],
                [idx[(t, b)]["dep_completeness_v1_1"] for t in task_ids],
            ),
            "all12_dep_callable_wilcoxon_p": _safe_wilcoxon(
                [idx[(t, a)]["dep_completeness_callable"] for t in task_ids],
                [idx[(t, b)]["dep_completeness_callable"] for t in task_ids],
            ),
            "all12_gold_recall_wilcoxon_p": _safe_wilcoxon(
                [idx[(t, a)]["gold_recall"] for t in task_ids],
                [idx[(t, b)]["gold_recall"] for t in task_ids],
            ),
        }

    # Per-task matrix
    per_task: list[dict[str, Any]] = []
    for tid in task_ids:
        row: dict[str, Any] = {
            "task_id": tid,
            "category": idx[(tid, "bm25_flat")]["category"],
            "repo": idx[(tid, "bm25_flat")]["repo_name"],
            "budget": idx[(tid, "bm25_flat")]["token_budget"],
        }
        for arm in ARMS:
            r = idx[(tid, arm)]
            row[arm] = {
                "pass": r["task_success"],
                "tgt_tier": r["target_tier_selected"],
                "gold_r": r["gold_recall"],
                "dep11": r["dep_completeness_v1_1"],
                "depC": r["dep_completeness_callable"],
                "trace_r": r["trace_recall"],
                "note": r["note"],
            }
        per_task.append(row)

    out = {
        "by_arm": by_arm,
        "by_category_and_arm": by_cat_arm,
        "paired_comparisons": comparisons,
        "per_task_matrix": per_task,
    }
    out_path = ANALYSIS_DIR / "post_acceptance_analysis.json"
    out_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    _generate_charts(by_arm, by_cat_arm)

    print("=== SUMMARY BY ARM (12 Tasks / 9 Code Tasks) ===")
    for arm, m in by_arm.items():
        print(
            f"{arm:<24} | all={m['pass_count']:>2}/12 ({m['pass_rate'] * 100:>5.1f}%) | "
            f"code={m['code_pass_count']}/9 ({m['code_pass_rate'] * 100:>5.1f}%) | "
            f"trace={m['trace_pass_count']}/3 (r={m['mean_trace_recall']:.2f}) | "
            f"tgtT3={m['existing_target_t3_count']}/7 | "
            f"goldR={m['mean_gold_recall']:.2f} | "
            f"dep11={m['mean_dep_v1_1']:.2f} depC={m['mean_dep_callable']:.2f} | "
            f"ret={m['mean_retrieval_ms']:>6.1f}ms"
        )
    print("\n=== BY CATEGORY ===")
    for cat in CATEGORIES:
        line = f"{cat:<20} | " + " | ".join(
            f"{a}:{by_cat_arm[cat][a]['pass_count']}/3" for a in ARMS
        )
        print(line)
    print("\n=== PAIRED MCNEMAR & WILCOXON ===")
    for k, v in comparisons.items():
        m12 = v["all12_pass_mcnemar"]
        m9 = v["code9_pass_mcnemar"]
        print(
            f"{k:<42} | all12_p={m12['mcnemar_exact_p']} "
            f"(+{m12['a_only_wins']}/-{m12['b_only_wins']}) | "
            f"code9_p={m9['mcnemar_exact_p']} "
            f"(+{m9['a_only_wins']}/-{m9['b_only_wins']}) | "
            f"dep11_p={v['all12_dep_v1_1_wilcoxon_p']} | "
            f"goldR_p={v['all12_gold_recall_wilcoxon_p']}"
        )


if __name__ == "__main__":
    main()
