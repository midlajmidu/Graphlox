"""Read-only GraphLox ADCO v1.2.1 context generation for Arm B of the pilot runner.

Delegates strictly to GraphLox's frozen ``adco_v121`` pipeline without altering
ADCO v1.1 defaults or frozen v1.2.1 behavior. Captures exact pre-injection
rendered context, exact BPE token count, selected nodes, selected tiers, and
exact source spans.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from graphlox.adco_v121 import (
    ADCOv121Assembler,
    ADCOv121Config,
    generate_candidates_v121,
)
from graphlox.assembly import AssemblyConfig, AssemblyMode, create_session_state
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization.tokenizer import TiktokenTokenizer
from graphlox.pilot.schema import (
    GraphLoxContextConfig,
    GraphLoxContextRecord,
    PilotTaskConfig,
    SelectedSpanRecord,
)


def _extract_selected_spans(
    graph: CodeGraph,
    selected_tiers: dict[str, ContextTier],
    provenance_map: dict[str, str],
) -> tuple[SelectedSpanRecord, ...]:
    spans: list[SelectedSpanRecord] = []
    for sid in sorted(selected_tiers):
        tier = selected_tiers[sid]
        if tier <= ContextTier.EXCLUDED:
            continue
        sym = graph.get_symbol(sid)
        if sym is None:
            continue
        sf = graph.get_source_file(sym.file_id)
        sp = graph.get_span(sid)
        spans.append(
            SelectedSpanRecord(
                symbol_id=sid,
                symbol_name=sym.name,
                qualified_name=sym.qualified_name or sym.name,
                symbol_type=sym.symbol_type.value,
                relative_path=sf.relative_path if sf is not None else sym.file_id,
                start_line=sp.start_line if sp is not None else None,
                end_line=sp.end_line if sp is not None else None,
                tier=int(tier),
                source_hash=sf.content_hash if sf is not None else None,
                selection_provenance=provenance_map.get(sid, "adco_v1_2_1"),
            )
        )
    spans.sort(key=lambda s: (s.relative_path, s.start_line or 0, s.symbol_id))
    return tuple(spans)


def generate_arm_b_context(
    *,
    workspace_path: Path,
    task: PilotTaskConfig,
    context_config: GraphLoxContextConfig,
    tokenizer: TokenizerInterface | None = None,
) -> GraphLoxContextRecord:
    """Run frozen ADCO v1.2.1 over *workspace_path* and return the exact pre-injection artifact."""
    if context_config.algorithm_version != "adco_v1_2_1":
        raise ValueError(
            f"Pilot Arm B requires algorithm_version='adco_v1_2_1', got "
            f"{context_config.algorithm_version!r}"
        )

    tok = tokenizer or TiktokenTokenizer()
    t0 = time.perf_counter()

    extracted = extract_python_repository(
        workspace_path,
        extra_excluded_dirs=(".graphlox", ".git", ".venv"),
        include_tier3_content=True,
    )
    cfg = ADCOv121Config()
    graph = build_code_graph(extracted, enable_oop_resolution=cfg.enable_oop_resolution)

    intel = generate_candidates_v121(
        graph,
        task.description,
        task_kind=task.task_kind,
        explicit_constraints=task.explicit_constraints,
        config=cfg,
    )
    mode = AssemblyMode(context_config.assembly_mode)
    session_state = (
        create_session_state(f"pilot_{task.task_id}", graph.repo_id)
        if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
        else None
    )
    assembler = ADCOv121Assembler(config=cfg, tokenizer=tok)
    turn_res = assembler.assemble_turn(
        graph=graph,
        task_text=task.description,
        assembly_config=AssemblyConfig(
            mode=mode,
            token_budget=context_config.token_budget,
            include_edges=context_config.include_edges,
            include_provenance_headers=context_config.include_provenance_headers,
        ),
        task_kind=task.task_kind,
        explicit_constraints=task.explicit_constraints,
        intelligence=intel,
        session_state=session_state,
        session_id=f"pilot_{task.task_id}" if session_state is not None else None,
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0

    final_state = dict(turn_res.adco_result.final_state)
    selected_nodes = tuple(
        sorted(sid for sid, tier in final_state.items() if tier > ContextTier.EXCLUDED)
    )
    selected_tiers_items = tuple((sid, int(final_state[sid])) for sid in selected_nodes)

    prov_lookup: dict[str, str] = {}
    for blk in (*turn_res.context.stable_zone.blocks, *turn_res.context.dynamic_zone.blocks):
        prov_lookup[blk.symbol_id] = blk.provenance.selection_provenance or "adco_v1_2_1"

    selected_spans = _extract_selected_spans(graph, final_state, prov_lookup)
    selected_files = tuple(sorted({s.relative_path for s in selected_spans}))
    rendered = turn_res.rendered_text
    rendered_sha = hashlib.sha256(rendered.encode("utf-8")).hexdigest()

    return GraphLoxContextRecord(
        algorithm_version="adco_v1_2_1",
        token_budget=context_config.token_budget,
        assembly_mode=mode.value,
        initial_context_tokens=turn_res.context.total_tokens,
        rendered_context=rendered,
        rendered_context_sha256=rendered_sha,
        selected_nodes=selected_nodes,
        selected_tiers=selected_tiers_items,
        selected_spans=selected_spans,
        selected_files=selected_files,
        retrieval_latency_ms=latency_ms,
        budget_compliant=turn_res.context.total_tokens <= context_config.token_budget,
        tier2_complete_ratio=turn_res.completeness.tier2_complete_ratio,
        omitted_dependency_count=turn_res.completeness.omitted_count,
        solver_regime=turn_res.solver_regime.value,
        tokenizer_id=turn_res.context.tokenizer_id,
    )
