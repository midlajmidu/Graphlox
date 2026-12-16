"""Forensic root-cause diagnosis of all 5 original live acceptance tasks.

Does NOT modify ADCO v1.1 or overwrite original results.
Inspects candidate ranking, Tier 1/2/3 token costs, mandatory dependency
composition & cost, utility/density tradeoffs, best-of-two anchor choice,
and exact selected tiers for BM25 vs frozen ADCO v1.1 on all 5 tasks.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from experiments.run_live_agent_acceptance import _build_live_tasks, _copy_sandbox
from graphlox import GraphLoxConfig, GraphLoxWorkspace, TaskKind
from graphlox.benchmarks.baselines import run_arm
from graphlox.intelligence import generate_candidates
from graphlox.models import ContextTier
from graphlox.optimization import (
    ADCOConfig,
    ADCOObjectiveEvaluator,
    ADCOOptimizer,
    MemoizedBlockTokenizer,
    TiktokenTokenizer,
    build_and_degrade_bundle,
    mandatory_dependencies_for,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = PROJECT_ROOT / "experiments" / "results" / "post_acceptance_forensic_5tasks.json"


def _find_target_symbol_id(graph: Any, target_file: str, target_symbol: str) -> str | None:
    short = target_symbol.split(".")[-1]
    file_map = {sf.file_id: sf.relative_path for sf in graph.source_files()}
    matches: list[str] = []
    for sym in graph.symbols():
        rel = file_map.get(sym.file_id, "")
        if rel == target_file and (
            sym.qualified_name == target_symbol
            or sym.qualified_name.endswith(f".{target_symbol}")
            or sym.name == short
        ):
            matches.append(sym.symbol_id)
    if not matches:
        return None
    # Prefer exact method/function match over module/class
    for sid in matches:
        sym = graph.get_symbol(sid)
        if sym.name == short and sym.symbol_type.value in ("function", "method"):
            return sid
    return matches[0]


def diagnose_all_five() -> dict[str, Any]:
    tok = TiktokenTokenizer()
    cfg = ADCOConfig()
    orig_live = json.loads(
        (PROJECT_ROOT / "experiments" / "results" / "live_agent_acceptance.json").read_text(
            encoding="utf-8"
        )
    )
    orig_by_key = {(r["task_id"], r["arm"]): r for r in orig_live["part_b_records"]}

    diagnostics: list[dict[str, Any]] = []
    for spec in _build_live_tasks():
        with tempfile.TemporaryDirectory(prefix=f"forensic_{spec.task_id}_") as td:
            repo_dir = _copy_sandbox(spec, Path(td))
            ws = GraphLoxWorkspace(repo_dir, config=GraphLoxConfig(default_budget=spec.budget))
            ws.init()
            ws.index()
            graph = ws.load_graph()
            file_map = {sf.file_id: sf.relative_path for sf in graph.source_files()}

            intel = generate_candidates(graph, spec.task_prompt, task_kind=TaskKind.BUG_FIX)
            memo = MemoizedBlockTokenizer(tok)
            ev = ADCOObjectiveEvaluator(
                candidates={c.symbol_id: c for c in intel.candidates},
                features={f.symbol_id: f for f in intel.features},
                requirements=intel.requirement_set,
                task_kind=TaskKind.BUG_FIX,
                config=cfg,
            )

            adco_res = ADCOOptimizer(tokenizer=tok).optimize(graph, intel, token_budget=spec.budget)
            bm25_res = run_arm(
                "bm25_flat",
                graph,
                spec.task_prompt,
                task_kind=TaskKind.BUG_FIX,
                token_budget=spec.budget,
                tokenizer=tok,
                intelligence=intel,
            )

            target_sid = _find_target_symbol_id(graph, spec.target_file, spec.target_symbol)
            assert target_sid is not None, f"Could not locate {spec.target_symbol}"

            cand_ids = [c.symbol_id for c in intel.candidates]
            feat_by_sid = {f.symbol_id: f for f in intel.features}
            cand_by_sid = {c.symbol_id: c for c in intel.candidates}

            adco_tiers = {sc.symbol_id: sc.tier for sc in adco_res.selection.selected_candidates}
            bm25_tiers = dict(bm25_res.selected_tiers)

            # Inspect target symbol economics from empty state S = {}
            t1_cost = memo.incremental_bundle_cost(
                graph, {}, {target_sid: ContextTier.TIER_1_SUMMARY}
            )
            t2_cost = memo.incremental_bundle_cost(
                graph, {}, {target_sid: ContextTier.TIER_2_SIGNATURE}
            )
            t3_standalone_cost = memo.incremental_bundle_cost(
                graph, {}, {target_sid: ContextTier.TIER_3_FULL_CODE}
            )
            mand_deps = mandatory_dependencies_for(graph, target_sid)
            mand_dep_details: list[dict[str, Any]] = []
            full_bundle: dict[str, ContextTier] = {target_sid: ContextTier.TIER_3_FULL_CODE}
            for dep_id in mand_deps:
                dep_sym = graph.get_symbol(dep_id)
                full_bundle[dep_id] = ContextTier.TIER_2_SIGNATURE
                dep_t2_cost = memo.incremental_bundle_cost(
                    graph, {}, {dep_id: ContextTier.TIER_2_SIGNATURE}
                )
                mand_dep_details.append(
                    {
                        "symbol_id": dep_id,
                        "name": dep_sym.qualified_name,
                        "symbol_type": dep_sym.symbol_type.value,
                        "file": file_map.get(dep_sym.file_id, ""),
                        "tier2_tokens": dep_t2_cost,
                        "in_candidates": dep_id in cand_by_sid,
                        "node_util_t2": round(
                            ev.node_utility(dep_id, ContextTier.TIER_2_SIGNATURE), 5
                        ),
                    }
                )
            t3_bundle_cost = memo.incremental_bundle_cost(graph, {}, full_bundle)
            t2_to_t3_bundle_delta_cost = memo.incremental_bundle_cost(
                graph, {target_sid: ContextTier.TIER_2_SIGNATURE}, full_bundle
            )

            # Marginal gains and densities
            df_t1 = ev.marginal_gain({}, {target_sid: ContextTier.TIER_1_SUMMARY})
            df_t2 = ev.marginal_gain({}, {target_sid: ContextTier.TIER_2_SIGNATURE})
            df_t3_standalone = ev.marginal_gain({}, {target_sid: ContextTier.TIER_3_FULL_CODE})
            df_t3_bundle = ev.marginal_gain({}, full_bundle)
            df_t2_to_t3_bundle = ev.marginal_gain(
                {target_sid: ContextTier.TIER_2_SIGNATURE}, full_bundle
            )

            # Check actual degraded bundle under remaining working budget
            seed_ids = {f.symbol_id for f in intel.features if f.is_seed}
            dep_scores = {c.symbol_id: c.dependency_score for c in intel.candidates}
            working_b = int(spec.budget * 0.96)
            bundle_res = build_and_degrade_bundle(
                graph=graph,
                symbol_id=target_sid,
                target_tier=ContextTier.TIER_3_FULL_CODE,
                state={},
                remaining_budget=working_b,
                seed_set=seed_ids,
                dep_scores=dep_scores,
                tokenizer=memo,
            )

            # Top-10 highest density Tier-2/Tier-3 options from empty state across candidates
            competing_ops: list[dict[str, Any]] = []
            for c in intel.candidates:
                sid = c.symbol_id
                sym = graph.get_symbol(sid)
                for tier in (ContextTier.TIER_1_SUMMARY, ContextTier.TIER_2_SIGNATURE):
                    b_cost = memo.incremental_bundle_cost(graph, {}, {sid: tier})
                    if b_cost > 0:
                        gain = ev.marginal_gain({}, {sid: tier})
                        competing_ops.append(
                            {
                                "symbol": sym.qualified_name,
                                "symbol_type": sym.symbol_type.value,
                                "file": file_map.get(sym.file_id, ""),
                                "tier": tier.value,
                                "gain": round(gain, 5),
                                "cost": b_cost,
                                "density": round(gain / b_cost, 6),
                                "is_target": sid == target_sid,
                            }
                        )
                b3 = build_and_degrade_bundle(
                    graph=graph,
                    symbol_id=sid,
                    target_tier=ContextTier.TIER_3_FULL_CODE,
                    state={},
                    remaining_budget=working_b,
                    seed_set=seed_ids,
                    dep_scores=dep_scores,
                    tokenizer=memo,
                )
                if b3.bundle is not None and b3.cost > 0:
                    gain3 = ev.marginal_gain({}, b3.bundle)
                    competing_ops.append(
                        {
                            "symbol": sym.qualified_name,
                            "symbol_type": sym.symbol_type.value,
                            "file": file_map.get(sym.file_id, ""),
                            "tier": 3,
                            "gain": round(gain3, 5),
                            "cost": b3.cost,
                            "density": round(gain3 / b3.cost, 6),
                            "bundle_size": len(b3.bundle),
                            "is_target": sid == target_sid,
                        }
                    )
            competing_ops.sort(key=lambda x: (-x["density"], x["symbol"]))

            # What did ADCO actually select?
            adco_selected_summary: list[dict[str, Any]] = []
            for sc in adco_res.selection.selected_candidates:
                sym = graph.get_symbol(sc.symbol_id)
                adco_selected_summary.append(
                    {
                        "symbol": sym.qualified_name,
                        "symbol_type": sym.symbol_type.value,
                        "file": file_map.get(sym.file_id, ""),
                        "tier": sc.tier.value,
                        "tokens": sc.token_cost,
                        "is_target": sc.symbol_id == target_sid,
                    }
                )

            # What did BM25 actually select?
            bm25_selected_summary: list[dict[str, Any]] = []
            for sid, tier in bm25_tiers.items():
                sym = graph.get_symbol(sid)
                bm25_selected_summary.append(
                    {
                        "symbol": sym.qualified_name,
                        "symbol_type": sym.symbol_type.value,
                        "file": file_map.get(sym.file_id, ""),
                        "tier": tier.value,
                        "is_target": sid == target_sid,
                    }
                )

            # Check seed anchor choice (best-of-two)
            seed_candidates = [
                (
                    graph.get_symbol(f.symbol_id).qualified_name,
                    graph.get_symbol(f.symbol_id).symbol_type.value,
                    round(ev.node_utility(f.symbol_id, ContextTier.TIER_3_FULL_CODE), 5),
                    round(cand_by_sid[f.symbol_id].relevance_score, 4),
                    round(cand_by_sid[f.symbol_id].dependency_score, 4),
                    f.symbol_id == target_sid,
                )
                for f in intel.features
                if f.is_seed
            ]
            seed_candidates.sort(key=lambda x: -x[2])

            target_feat = feat_by_sid.get(target_sid)
            target_cand = cand_by_sid.get(target_sid)

            diag = {
                "task_id": spec.task_id,
                "repo_name": spec.repo_name,
                "budget": spec.budget,
                "working_budget": working_b,
                "target_symbol": spec.target_symbol,
                "target_file": spec.target_file,
                "live_outcomes": {
                    "bm25_flat_pass": orig_by_key[(spec.task_id, "bm25_flat")]["task_success"],
                    "adco_fresh_pass": orig_by_key[(spec.task_id, "graphlox_adco_fresh")][
                        "task_success"
                    ],
                    "adco_two_zone_pass": orig_by_key[(spec.task_id, "graphlox_adco_two_zone")][
                        "task_success"
                    ],
                    "naive_pass": orig_by_key[(spec.task_id, "no_graphlox_naive")]["task_success"],
                },
                "candidate_intelligence": {
                    "total_requirements": len(intel.requirement_set.requirements),
                    "total_candidates": len(intel.candidates),
                    "target_in_candidates": target_sid in cand_by_sid,
                    "target_candidate_rank": (
                        cand_ids.index(target_sid) + 1 if target_sid in cand_by_sid else None
                    ),
                    "target_is_seed": target_feat.is_seed if target_feat else False,
                    "target_lexical_rel": (
                        round(target_cand.relevance_score, 4) if target_cand else None
                    ),
                    "target_ppr_dep": (
                        round(target_cand.dependency_score, 4) if target_cand else None
                    ),
                    "target_req_matches": (
                        len(target_feat.requirement_matches) if target_feat else 0
                    ),
                    "top_5_seeds_by_u_t3": seed_candidates[:5],
                },
                "selected_target_tier": {
                    "adco_v1_1": adco_tiers.get(target_sid, ContextTier.EXCLUDED).value,
                    "bm25_flat": bm25_tiers.get(target_sid, ContextTier.EXCLUDED).value,
                    "adco_selected_tier3_symbols": [
                        x["symbol"] for x in adco_selected_summary if x["tier"] == 3
                    ],
                    "adco_tier_counts": {
                        "T1": sum(1 for x in adco_selected_summary if x["tier"] == 1),
                        "T2": sum(1 for x in adco_selected_summary if x["tier"] == 2),
                        "T3": sum(1 for x in adco_selected_summary if x["tier"] == 3),
                    },
                    "bm25_tier_counts": {
                        "T1": sum(1 for x in bm25_selected_summary if x["tier"] == 1),
                        "T2": sum(1 for x in bm25_selected_summary if x["tier"] == 2),
                        "T3": sum(1 for x in bm25_selected_summary if x["tier"] == 3),
                    },
                },
                "target_economics": {
                    "t1_tokens": t1_cost,
                    "t2_tokens": t2_cost,
                    "t3_standalone_tokens": t3_standalone_cost,
                    "t3_full_bundle_tokens": t3_bundle_cost,
                    "mandatory_dep_overhead_tokens": t3_bundle_cost - t3_standalone_cost,
                    "t2_to_t3_bundle_delta_tokens": t2_to_t3_bundle_delta_cost,
                    "mandatory_dep_count": len(mand_deps),
                    "mandatory_deps": mand_dep_details,
                    "degraded_bundle_feasible": bundle_res.bundle is not None,
                    "degraded_bundle_degraded": bundle_res.degraded,
                    "degraded_bundle_tokens": bundle_res.cost,
                    "gain_t1": round(df_t1, 5),
                    "gain_t2": round(df_t2, 5),
                    "gain_t3_standalone": round(df_t3_standalone, 5),
                    "gain_t3_bundle": round(df_t3_bundle, 5),
                    "gain_t2_to_t3_bundle": round(df_t2_to_t3_bundle, 5),
                    "density_t1": round(df_t1 / max(1, t1_cost), 6),
                    "density_t2": round(df_t2 / max(1, t2_cost), 6),
                    "density_t3_standalone": round(
                        df_t3_standalone / max(1, t3_standalone_cost), 6
                    ),
                    "density_t3_bundle": round(df_t3_bundle / max(1, t3_bundle_cost), 6),
                    "density_t2_to_t3_bundle": round(
                        df_t2_to_t3_bundle / max(1, t2_to_t3_bundle_delta_cost), 6
                    ),
                },
                "adco_optimizer_meta": {
                    "objective_value": round(adco_res.objective_value, 5),
                    "selected_count": len(adco_res.selection.selected_candidates),
                    "omitted_dependency_count": len(adco_res.selection.omitted_dependencies),
                    "stopping_reason": adco_res.stopping_reason,
                },
                "top_10_competing_ops_from_empty": competing_ops[:10],
            }
            diagnostics.append(diag)

            print(f"\n=== {spec.task_id} (B={spec.budget}) ===")
            print(
                f"  Live pass: BM25={diag['live_outcomes']['bm25_flat_pass']}, "
                f"ADCO_fresh={diag['live_outcomes']['adco_fresh_pass']}, "
                f"ADCO_tz={diag['live_outcomes']['adco_two_zone_pass']}"
            )
            print(
                f"  Target tier: ADCO=T{diag['selected_target_tier']['adco_v1_1']} "
                f"(counts={diag['selected_target_tier']['adco_tier_counts']}), "
                f"BM25=T{diag['selected_target_tier']['bm25_flat']} "
                f"(counts={diag['selected_target_tier']['bm25_tier_counts']})"
            )
            print(
                f"  Target rank={diag['candidate_intelligence']['target_candidate_rank']}/"
                f"{diag['candidate_intelligence']['total_candidates']} "
                f"(seed={diag['candidate_intelligence']['target_is_seed']}, "
                f"rel={diag['candidate_intelligence']['target_lexical_rel']}, "
                f"ppr={diag['candidate_intelligence']['target_ppr_dep']})"
            )
            econ = diag["target_economics"]
            print(
                f"  Costs: T1={econ['t1_tokens']} | T2={econ['t2_tokens']} | "
                f"T3_solo={econ['t3_standalone_tokens']} | "
                f"T3_bundle={econ['t3_full_bundle_tokens']} "
                f"(+{econ['mandatory_dep_overhead_tokens']} from "
                f"{econ['mandatory_dep_count']} mand deps)"
            )
            print(
                f"  Densities: T1={econ['density_t1']:.5f} | T2={econ['density_t2']:.5f} | "
                f"T3_solo={econ['density_t3_standalone']:.5f} | "
                f"T3_bundle={econ['density_t3_bundle']:.5f} | "
                f"T2->T3_bundle={econ['density_t2_to_t3_bundle']:.5f}"
            )
            t3_syms = diag["selected_target_tier"]["adco_selected_tier3_symbols"]
            print(f"  ADCO Tier-3 selected: {t3_syms}")
            dep_brief = [(d["name"], d["symbol_type"], d["tier2_tokens"]) for d in mand_dep_details]
            print(f"  Mandatory deps of target: {dep_brief}")
            print(f"  Top-3 seeds by u(v,T3): {seed_candidates[:3]}")

    OUT_PATH.write_text(json.dumps({"tasks": diagnostics}, indent=2), encoding="utf-8")
    print(f"\nSaved forensic diagnosis to {OUT_PATH}")
    return {"tasks": diagnostics}


if __name__ == "__main__":
    diagnose_all_five()
