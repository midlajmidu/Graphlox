"""Side-by-side Arm A (Baseline) vs Arm B (GraphLox) pilot comparison reports.

Remediation guarantees (B5, B7, B8):
- Explicitly distinguishes local tokenizer estimates (``initial_context_tokenizer_id``)
  from provider-reported token usage across all turns.
- Excludes non-``COMPLETED`` attempts (``FAILED``, ``TIMED_OUT``, ``INFRASTRUCTURE_ERROR``)
  from ``tasks_completed`` counts while exposing ``tasks_attempted`` and failed/timed-out counts.
- Reports partial cache-token availability transparently without fabricating zeros.
- Separately displays ``initial_context_files``, ``reread_context_files``,
  ``additional_files_accessed_after_context``, and ``tool_accessed_files``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from graphlox.live_eval.schema import RunStatus
from graphlox.live_eval.store import _atomic_write_text
from graphlox.pilot.schema import PilotArm


def _fmt_int(val: int | None) -> str:
    return f"{val:,}" if val is not None else "unavailable (null)"


def _fmt_cache(val: int | None, calls_with: int, calls_total: int) -> str:
    if val is not None:
        return f"{val:,}"
    if calls_with > 0:
        return f"incomplete ({calls_with}/{calls_total} calls; null)"
    return "unavailable (null)"


def _fmt_cost(val: float | None) -> str:
    return f"${val:.6f}" if val is not None else "unavailable (null)"


def _fmt_pass(ev: dict[str, Any] | None) -> str:
    if ev is None:
        return "not_run (null)"
    passed = ev.get("passed")
    if passed is True:
        return "PASS"
    if passed is False:
        return "FAIL"
    return "unavailable (null)"


def _pct_delta(base: int | float | None, treat: int | float | None) -> float | None:
    if base is None or treat is None or base == 0:
        return None
    return ((treat - base) / base) * 100.0


def _latest_by_task_arm(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in records:
        key = (str(rec.get("task_id", "")), str(rec.get("arm", "")))
        latest[key] = rec
    return latest


def build_comparison_summary(
    *,
    experiment_id: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute structured per-task and aggregate Arm A vs Arm B comparisons."""
    latest = _latest_by_task_arm(records)
    task_ids = sorted({tid for tid, _ in latest})

    per_task: list[dict[str, Any]] = []
    for tid in task_ids:
        a = latest.get((tid, PilotArm.BASELINE.value))
        b = latest.get((tid, PilotArm.GRAPHLOX.value))

        a_usg = (a or {}).get("usage_totals") or {}
        b_usg = (b or {}).get("usage_totals") or {}
        a_in = a_usg.get("total_model_input_tokens")
        b_in = b_usg.get("total_model_input_tokens")
        a_out = a_usg.get("total_model_output_tokens")
        b_out = b_usg.get("total_model_output_tokens")
        a_cost = a_usg.get("total_cost_usd")
        b_cost = b_usg.get("total_cost_usd")

        in_delta = (b_in - a_in) if (a_in is not None and b_in is not None) else None
        in_pct = _pct_delta(a_in, b_in)

        per_task.append(
            {
                "task_id": tid,
                "task_title": (a or b or {}).get("task_title", tid),
                "arm_a_baseline": _summarize_single(a),
                "arm_b_graphlox": _summarize_single(b),
                "paired_deltas": {
                    "input_tokens_delta_b_minus_a": in_delta,
                    "input_tokens_pct_change": (round(in_pct, 2) if in_pct is not None else None),
                    "output_tokens_delta_b_minus_a": (
                        (b_out - a_out) if (a_out is not None and b_out is not None) else None
                    ),
                    "cost_usd_delta_b_minus_a": (
                        round(b_cost - a_cost, 8)
                        if (a_cost is not None and b_cost is not None)
                        else None
                    ),
                },
            }
        )

    def _agg_arm(arm_key: str) -> dict[str, Any]:
        arm_recs = [latest[(tid, arm_key)] for tid in task_ids if (tid, arm_key) in latest]
        completed_recs = [r for r in arm_recs if r.get("status") == RunStatus.COMPLETED.value]
        failed_or_incomplete = len(arm_recs) - len(completed_recs)

        n_comp = len(completed_recs)
        evals: list[dict[str, Any]] = [
            ev for r in completed_recs if isinstance((ev := r.get("evaluation")), dict)
        ]
        passed_n = sum(1 for e in evals if e.get("passed") is True)
        in_vals = [
            r["usage_totals"]["total_model_input_tokens"]
            for r in completed_recs
            if r.get("usage_totals", {}).get("total_model_input_tokens") is not None
        ]
        out_vals = [
            r["usage_totals"]["total_model_output_tokens"]
            for r in completed_recs
            if r.get("usage_totals", {}).get("total_model_output_tokens") is not None
        ]
        ctx_vals = [
            r["usage_totals"]["initial_graphlox_context_tokens"]
            for r in completed_recs
            if r.get("usage_totals", {}).get("initial_graphlox_context_tokens") is not None
        ]
        tok_ids = sorted(
            {
                str(r["usage_totals"]["initial_context_tokenizer_id"])
                for r in completed_recs
                if r.get("usage_totals", {}).get("initial_context_tokenizer_id")
            }
        )
        cost_vals = [
            r["usage_totals"]["total_cost_usd"]
            for r in completed_recs
            if r.get("usage_totals", {}).get("total_cost_usd") is not None
        ]
        turns = [int(r.get("agent_turns", 0)) for r in completed_recs]
        tools = [int(r.get("total_tool_calls", 0)) for r in completed_recs]
        secs = [float(r.get("total_execution_seconds", 0.0)) for r in completed_recs]

        return {
            "tasks_attempted": len(arm_recs),
            "tasks_completed": n_comp,
            "tasks_failed_or_incomplete": failed_or_incomplete,
            "tasks_evaluated": len(evals),
            "tasks_passed": passed_n if evals else None,
            "initial_context_tokenizer_ids": tok_ids,
            "total_initial_graphlox_context_tokens": (
                sum(ctx_vals) if n_comp > 0 and len(ctx_vals) == n_comp else None
            ),
            "total_model_input_tokens": (
                sum(in_vals) if n_comp > 0 and len(in_vals) == n_comp else None
            ),
            "total_model_output_tokens": (
                sum(out_vals) if n_comp > 0 and len(out_vals) == n_comp else None
            ),
            "total_cost_usd": (
                round(sum(cost_vals), 8) if n_comp > 0 and len(cost_vals) == n_comp else None
            ),
            "total_agent_turns": sum(turns) if n_comp > 0 else None,
            "total_tool_calls": sum(tools) if n_comp > 0 else None,
            "total_execution_seconds": round(sum(secs), 3) if n_comp > 0 else None,
            "tasks_with_input_usage": len(in_vals),
            "tasks_with_cost": len(cost_vals),
        }

    agg_a = _agg_arm(PilotArm.BASELINE.value)
    agg_b = _agg_arm(PilotArm.GRAPHLOX.value)
    agg_in_pct = _pct_delta(
        agg_a.get("total_model_input_tokens"), agg_b.get("total_model_input_tokens")
    )

    return {
        "experiment_id": experiment_id,
        "scope_notice": (
            "Development pilot comparison only — NOT the formal Phase 4 held-out evaluation. "
            "Small-sample pilot results must not be interpreted as scientific proof."
        ),
        "total_records_persisted": len(records),
        "task_count": len(task_ids),
        "aggregate": {
            "arm_a_baseline": agg_a,
            "arm_b_graphlox": agg_b,
            "input_tokens_pct_change_b_vs_a": (
                round(agg_in_pct, 2) if agg_in_pct is not None else None
            ),
        },
        "tasks": per_task,
    }


def _summarize_single(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    if rec is None:
        return None
    usg = rec.get("usage_totals") or {}
    ev = rec.get("evaluation")
    return {
        "attempt_id": rec.get("attempt_id"),
        "status": rec.get("status"),
        "termination_reason": rec.get("termination_reason", "unknown"),
        "passed": ev.get("passed") if isinstance(ev, dict) else None,
        "test_exit_code": ev.get("exit_code") if isinstance(ev, dict) else None,
        "initial_graphlox_context_tokens": usg.get("initial_graphlox_context_tokens"),
        "initial_context_tokenizer_id": usg.get("initial_context_tokenizer_id"),
        "total_model_input_tokens": usg.get("total_model_input_tokens"),
        "total_model_output_tokens": usg.get("total_model_output_tokens"),
        "total_cache_read_tokens": usg.get("total_cache_read_tokens"),
        "total_cache_creation_tokens": usg.get("total_cache_creation_tokens"),
        "calls_total": usg.get("calls_total", 0),
        "calls_with_cache_read": usg.get("calls_with_cache_read", 0),
        "calls_with_cache_creation": usg.get("calls_with_cache_creation", 0),
        "total_cost_usd": usg.get("total_cost_usd"),
        "agent_turns": rec.get("agent_turns"),
        "total_tool_calls": rec.get("total_tool_calls"),
        "execution_seconds": rec.get("total_execution_seconds"),
        "initial_context_files": rec.get("initial_context_files", []),
        "tool_accessed_files": rec.get("tool_accessed_files", []),
        "reread_context_files": rec.get("reread_context_files", []),
        "additional_files_accessed": rec.get("additional_files_accessed", []),
        "changed_files": rec.get("changed_files", []),
        "final_patch_sha256": rec.get("final_patch_sha256"),
        "commit_sha": (rec.get("workspace") or {}).get("commit_sha"),
    }


def render_comparison_markdown(summary: dict[str, Any]) -> str:
    """Render a side-by-side Markdown comparison report distinguishing local vs provider metrics."""
    agg = summary["aggregate"]
    agg_a = agg["arm_a_baseline"]
    agg_b = agg["arm_b_graphlox"]
    pct = agg.get("input_tokens_pct_change_b_vs_a")
    pct_str = f"{pct:+.2f}%" if pct is not None else "unavailable (null)"
    tok_label = ", ".join(agg_b.get("initial_context_tokenizer_ids") or []) or "local_tokenizer"

    a_passed = (
        f"{agg_a['tasks_passed']} / {agg_a['tasks_evaluated']}"
        if agg_a["tasks_passed"] is not None
        else f"unavailable (null) / {agg_a['tasks_evaluated']}"
    )
    b_passed = (
        f"{agg_b['tasks_passed']} / {agg_b['tasks_evaluated']}"
        if agg_b["tasks_passed"] is not None
        else f"unavailable (null) / {agg_b['tasks_evaluated']}"
    )
    a_sec = (
        str(agg_a["total_execution_seconds"])
        if agg_a["total_execution_seconds"] is not None
        else "unavailable (null)"
    )
    b_sec = (
        str(agg_b["total_execution_seconds"])
        if agg_b["total_execution_seconds"] is not None
        else "unavailable (null)"
    )

    lines: list[str] = [
        f"# GraphLox Pilot Comparison Report — `{summary['experiment_id']}`",
        "",
        f"> **Notice:** {summary['scope_notice']}",
        "",
        "## 1. Aggregate Comparison (Completed Runs Only: Arm A Baseline vs. Arm B GraphLox)",
        "",
        "| Metric | Arm A (Baseline) | Arm B (GraphLox) | Notes |",
        "|---|---:|---:|---|",
        (
            f"| Tasks Attempted / Completed | {agg_a['tasks_attempted']} / "
            f"{agg_a['tasks_completed']} | {agg_b['tasks_attempted']} / "
            f"{agg_b['tasks_completed']} | Failed/timed-out runs excluded from completed |"
        ),
        f"| Tasks Passed (Completed Runs) | {a_passed} | {b_passed} | Identical test suite |",
        (
            "| Initial GraphLox Context Tokens (Local Estimate) | N/A (not injected) "
            f"| {_fmt_int(agg_b['total_initial_graphlox_context_tokens'])} "
            f"| Local tokenizer `{tok_label}` (NOT provider-reported) |"
        ),
        (
            "| Total Model Input Tokens (Provider-Reported, All Turns) "
            f"| {_fmt_int(agg_a['total_model_input_tokens'])} "
            f"| {_fmt_int(agg_b['total_model_input_tokens'])} | Delta B vs A: {pct_str} |"
        ),
        (
            "| Total Model Output Tokens (Provider-Reported, All Turns) "
            f"| {_fmt_int(agg_a['total_model_output_tokens'])} "
            f"| {_fmt_int(agg_b['total_model_output_tokens'])} | Provider-reported only |"
        ),
        (
            f"| Total Cost (USD) | {_fmt_cost(agg_a['total_cost_usd'])} "
            f"| {_fmt_cost(agg_b['total_cost_usd'])} | `null` whenever unexposed |"
        ),
        (
            f"| Total Agent Turns | {_fmt_int(agg_a['total_agent_turns'])} "
            f"| {_fmt_int(agg_b['total_agent_turns'])} | Identical turn limit |"
        ),
        (
            f"| Total Tool Calls | {_fmt_int(agg_a['total_tool_calls'])} "
            f"| {_fmt_int(agg_b['total_tool_calls'])} | Executed tool calls |"
        ),
        f"| Total Execution Time (s) | {a_sec} | {b_sec} | Wall-clock agent + test |",
        "",
        "## 2. Per-Task Side-by-Side Results",
        "",
        (
            "| Task ID | Arm A Status/Pass | Arm B Status/Pass | Arm B Init Ctx (Local) "
            "| Arm A Prov In Toks | Arm B Prov In Toks | In Tok Δ% "
            "| Arm A Turns/Tools | Arm B Turns/Tools | Arm A Cost | Arm B Cost |"
        ),
        "|---|---|---|---:|---:|---:|---:|---|---|---:|---:|",
    ]

    for row in summary["tasks"]:
        tid = row["task_id"]
        a = row["arm_a_baseline"]
        b = row["arm_b_graphlox"]
        d = row["paired_deltas"]
        d_pct = (
            f"{d['input_tokens_pct_change']:+.2f}%"
            if d["input_tokens_pct_change"] is not None
            else "null"
        )
        a_sp = f"{a['status']} / {_fmt_pass({'passed': a['passed']})}" if a else "missing"
        b_sp = f"{b['status']} / {_fmt_pass({'passed': b['passed']})}" if b else "missing"
        a_tt = f"{a['agent_turns']}/{a['total_tool_calls']}" if a else "missing"
        b_tt = f"{b['agent_turns']}/{b['total_tool_calls']}" if b else "missing"
        lines.append(
            f"| `{tid}` | {a_sp} | {b_sp} | "
            f"{_fmt_int(b['initial_graphlox_context_tokens']) if b else 'missing'} | "
            f"{_fmt_int(a['total_model_input_tokens']) if a else 'missing'} | "
            f"{_fmt_int(b['total_model_input_tokens']) if b else 'missing'} | "
            f"{d_pct} | {a_tt} | {b_tt} | "
            f"{_fmt_cost(a['total_cost_usd']) if a else 'missing'} | "
            f"{_fmt_cost(b['total_cost_usd']) if b else 'missing'} |"
        )

    lines.extend(["", "## 3. File Access, Re-Reads & Cache Telemetry Breakdown", ""])
    for row in summary["tasks"]:
        tid = row["task_id"]
        a = row["arm_a_baseline"]
        b = row["arm_b_graphlox"]
        lines.append(f"### `{tid}` — {row['task_title']}")
        if a:
            a_cr = _fmt_cache(
                a["total_cache_read_tokens"], a["calls_with_cache_read"], a["calls_total"]
            )
            a_cc = _fmt_cache(
                a["total_cache_creation_tokens"],
                a["calls_with_cache_creation"],
                a["calls_total"],
            )
            lines.append(
                f"- **Arm A (Baseline):** tool_accessed={a['tool_accessed_files'] or '[]'}, "
                f"changed={a['changed_files'] or '[]'}, "
                f"cache_read={a_cr}, cache_create={a_cc}"
            )
        if b:
            b_cr = _fmt_cache(
                b["total_cache_read_tokens"], b["calls_with_cache_read"], b["calls_total"]
            )
            b_cc = _fmt_cache(
                b["total_cache_creation_tokens"],
                b["calls_with_cache_creation"],
                b["calls_total"],
            )
            init_f = b["initial_context_files"] or "[]"
            reread_f = b["reread_context_files"] or "[]"
            add_f = b["additional_files_accessed"] or "[]"
            lines.append(
                f"- **Arm B (GraphLox):** initial_context_files={init_f}, "
                f"reread_context_files={reread_f}, "
                f"additional_files_accessed_after_context={add_f}, "
                f"tool_accessed={b['tool_accessed_files'] or '[]'}, "
                f"changed={b['changed_files'] or '[]'}, "
                f"cache_read={b_cr}, cache_create={b_cc}"
            )
        lines.append("")

    return "\n".join(lines)


def write_comparison_reports(
    *,
    experiment_dir: Path,
    experiment_id: str,
    records: list[dict[str, Any]],
) -> tuple[Path, Path, dict[str, Any]]:
    """Persist both JSON and Markdown comparison reports atomically."""
    summary = build_comparison_summary(experiment_id=experiment_id, records=records)
    json_path = experiment_dir / "comparison_report.json"
    md_path = experiment_dir / "comparison_report.md"
    _atomic_write_text(
        json_path, json.dumps(summary, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    )
    _atomic_write_text(md_path, render_comparison_markdown(summary))
    return json_path, md_path, summary
