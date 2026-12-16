"""Consistent arm context extraction and agent execution runner (Stage 4.4A.4 & R4-04).

Delegates read-only to GraphLox's frozen retrieval/optimization arms without modifying
ADCO v1.1, ADCO v1.2.1, or baseline behavior. Guarantees:
- Identical task instructions, system prompt, and inference config across every arm.
- Strict separation of:
    1. ``selected_files`` (chosen by retrieval),
    2. ``filesystem_read_files`` (read by optional agent tools; never counted as
       model-visible context unless delivered to the model),
    3. ``model_visible_files`` (actually delivered inside the model prompt),
    4. ``files_modified`` (touched in the generated unified diff).
- Zero token double-counting and honest ``usage_drop`` calculation (``None`` when
  unavailable or undefined).
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from graphlox.adco_v121 import (
    ADCOv121Assembler,
    generate_candidates_v121,
    mandatory_dependencies_v121,
)
from graphlox.adco_v121.objective import compute_completeness_metrics
from graphlox.assembly import AssemblyConfig, AssemblyMode, create_session_state
from graphlox.benchmarks.baselines import run_arm as run_baseline_arm
from graphlox.benchmarks.v121_harness import V121_ALL_OFFLINE_ARMS, ablation_config_for_arm
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.live_eval.dataset import LiveEvalTask
from graphlox.live_eval.providers import (
    FrozenInferenceConfig,
    ModelProviderInterface,
    ModelRequest,
    ModelResponse,
)
from graphlox.live_eval.schema import AgentTelemetry, ProviderUsage, RetrievalTelemetry, RunStatus
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization.tokenizer import TiktokenTokenizer

_V121_ARM_SET: frozenset[str] = frozenset(
    {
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
)

_DIFF_FENCE_RE = re.compile(r"```(?:diff|patch)\s*\n(.*?)```", flags=re.S | re.I)
_MODIFIED_FILE_RE = re.compile(r"^(?:\+\+\+\s+b/|diff --git a/.*? b/)(.+)$", flags=re.M)


def extract_unified_diff(raw_output: str) -> str:
    """Extract a unified diff from fenced markdown output or raw diff text."""
    if not raw_output or not raw_output.strip():
        return ""
    m = _DIFF_FENCE_RE.search(raw_output)
    if m:
        return m.group(1).strip() + "\n"
    if "diff --git " in raw_output or ("\n--- " in raw_output and "\n+++ " in raw_output):
        return raw_output.strip() + "\n"
    return ""


def extract_modified_files_from_patch(patch_text: str) -> tuple[str, ...]:
    """Deterministically list normalized relative file paths modified by *patch_text*."""
    if not patch_text:
        return ()
    files: set[str] = set()
    for match in _MODIFIED_FILE_RE.finditer(patch_text):
        p = match.group(1).strip()
        if p and p != "/dev/null":
            files.add(p.removeprefix("b/").removeprefix("./"))
    return tuple(sorted(files))


def compute_usage_drop(
    *,
    model_visible_files: tuple[str, ...],
    files_modified: tuple[str, ...],
    raw_model_output: str,
) -> tuple[float | None, str]:
    """Compute honest ContextBench-style ``usage_drop`` in ``[0.0, 1.0]`` (R4-04).

    Measures the fraction of model-visible retrieved files that were neither modified by
    the generated patch nor explicitly referenced in the model's output. Returns
    ``(None, reason)`` whenever ``model_visible_files`` is empty or output is empty.
    """
    if not model_visible_files:
        return None, "unavailable_no_visible_files"
    if not raw_model_output.strip():
        return None, "unavailable_empty_model_output"

    used = 0
    mod_set = set(files_modified)
    lower_out = raw_model_output.lower()
    for rel_path in model_visible_files:
        stem = Path(rel_path).name.lower()
        if rel_path in mod_set or rel_path.lower() in lower_out or stem in lower_out:
            used += 1
    drop = 1.0 - (used / len(model_visible_files))
    return max(0.0, min(1.0, drop)), "computed_from_patch_and_output"


@dataclass(frozen=True, slots=True)
class ExtractedArmContext:
    """Exact read-only context output produced by one experiment arm for a task."""

    arm_name: str
    algorithm_version: str
    rendered_context: str
    selected_tiers: Mapping[str, ContextTier]
    retrieval: RetrievalTelemetry


@dataclass(frozen=True, slots=True)
class AgentExecutionOutput:
    """Structured single-attempt agent execution result before Docker validation."""

    delivered_prompt: str
    raw_model_output: str
    extracted_patch: str
    model_version: str | None
    request_ids: tuple[str, ...]
    usage: ProviderUsage
    agent: AgentTelemetry


def _files_for_selected_nodes(graph: CodeGraph, selected_nodes: Iterable_str) -> tuple[str, ...]:
    files: set[str] = set()
    for sid in selected_nodes:
        sym = graph.get_symbol(sid)
        if sym is None:
            continue
        sf = graph.get_source_file(sym.file_id)
        if sf is not None:
            files.add(sf.relative_path)
    return tuple(sorted(files))


Iterable_str = tuple[str, ...] | list[str] | set[str]


class ArmContextExtractor:
    """Runs any of the 18 preregistered arms read-only over a verified repository checkout."""

    def __init__(self, *, tokenizer: TokenizerInterface | None = None) -> None:
        self._tokenizer = tokenizer or TiktokenTokenizer()
        self._graph_cache: dict[tuple[str, bool], CodeGraph] = {}

    def _get_graph(self, checkout_path: Path, *, enable_oop: bool) -> CodeGraph:
        key = (str(checkout_path.resolve()), enable_oop)
        cached = self._graph_cache.get(key)
        if cached is not None:
            return cached
        ext = extract_python_repository(
            checkout_path,
            extra_excluded_dirs=(".graphlox",),
            include_tier3_content=True,
        )
        g = build_code_graph(ext, enable_oop_resolution=enable_oop)
        self._graph_cache[key] = g
        return g

    def extract(
        self,
        *,
        arm_name: str,
        task: LiveEvalTask,
        checkout_path: Path,
        token_budget: int,
        assembly_mode: AssemblyMode = AssemblyMode.FRESH_RENDER,
    ) -> ExtractedArmContext:
        """Execute *arm_name* strictly on ``task.task_description`` (NEVER using gold hints)."""
        if arm_name not in V121_ALL_OFFLINE_ARMS:
            raise ValueError(f"Unregistered experiment arm: {arm_name!r}")

        t0 = time.perf_counter()
        if arm_name in _V121_ARM_SET:
            cfg = ablation_config_for_arm(arm_name)
            graph = self._get_graph(checkout_path, enable_oop=cfg.enable_oop_resolution)
            intel = generate_candidates_v121(
                graph,
                task.task_description,
                task_kind=task.task_category,
                explicit_constraints=(),
                config=cfg,
            )
            asm = ADCOv121Assembler(config=cfg, tokenizer=self._tokenizer)
            eff_mode = (
                AssemblyMode.TWO_ZONE_APPEND_ONLY
                if arm_name in ("A6_no_tz_reserve", "A7_turn1_direct_zone1")
                else assembly_mode
            )
            sess = (
                create_session_state(f"live_{task.task_id}", graph.repo_id)
                if eff_mode == AssemblyMode.TWO_ZONE_APPEND_ONLY
                else None
            )
            turn_res = asm.assemble_turn(
                graph=graph,
                task_text=task.task_description,
                assembly_config=AssemblyConfig(mode=eff_mode, token_budget=token_budget),
                task_kind=task.task_category,
                explicit_constraints=(),
                intelligence=intel,
                session_state=sess,
                session_id=f"live_{task.task_id}" if sess is not None else None,
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            selected = dict(turn_res.adco_result.final_state)
            sel_nodes = tuple(sorted(s for s, t in selected.items() if t > ContextTier.EXCLUDED))
            sel_files = _files_for_selected_nodes(graph, sel_nodes)
            exact_toks = turn_res.context.total_tokens
            block_cnt = len(turn_res.context.stable_zone.blocks) + len(
                turn_res.context.dynamic_zone.blocks
            )
            retrieval = RetrievalTelemetry(
                token_budget=token_budget,
                selected_nodes=sel_nodes,
                selected_files=sel_files,
                context_block_count=block_cnt,
                retrieval_latency_ms=latency_ms,
                retrieval_token_count=exact_toks,
                model_visible_context_tokens=exact_toks,
                tier2_complete_ratio=turn_res.completeness.tier2_complete_ratio,
                tier1_degraded_count=turn_res.completeness.tier1_degraded_count,
                omitted_dependency_count=turn_res.completeness.omitted_count,
                dependency_tier2_complete=turn_res.completeness.dependency_tier2_complete,
                budget_compliant=exact_toks <= token_budget,
                solver_regime=turn_res.solver_regime.value,
                enable_oop_resolution=cfg.enable_oop_resolution,
            )
            return ExtractedArmContext(
                arm_name=arm_name,
                algorithm_version="adco_v1_2_1",
                rendered_context=turn_res.rendered_text,
                selected_tiers=selected,
                retrieval=retrieval,
            )

        # Frozen ADCO v1.1 or baseline arm
        use_oop = arm_name == "adco_v1_1_oop"
        graph = self._get_graph(checkout_path, enable_oop=use_oop)
        base_arm = "adco_v1_1_fresh" if arm_name in ("adco_v1_1", "adco_v1_1_oop") else arm_name
        out = run_baseline_arm(
            base_arm,
            graph,
            task.task_description,
            task_kind=task.task_category,
            token_budget=token_budget,
            tokenizer=self._tokenizer,
            explicit_constraints=(),
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        sel_nodes = tuple(
            sorted(s for s, t in out.selected_tiers.items() if t > ContextTier.EXCLUDED)
        )
        sel_files = _files_for_selected_nodes(graph, sel_nodes)
        mand_map = {
            sid: mandatory_dependencies_v121(graph, sid)
            for sid, t in out.selected_tiers.items()
            if t == ContextTier.TIER_3_FULL_CODE
        }
        comp = compute_completeness_metrics(out.selected_tiers, mand_map)
        algo_ver = "adco_v1_1" if arm_name in ("adco_v1_1", "adco_v1_1_oop") else "baseline"
        retrieval = RetrievalTelemetry(
            token_budget=token_budget,
            selected_nodes=sel_nodes,
            selected_files=sel_files,
            context_block_count=len(sel_nodes),
            retrieval_latency_ms=latency_ms,
            retrieval_token_count=out.exact_tokens,
            model_visible_context_tokens=out.exact_tokens,
            tier2_complete_ratio=comp.tier2_complete_ratio,
            tier1_degraded_count=comp.tier1_degraded_count,
            omitted_dependency_count=comp.omitted_count,
            dependency_tier2_complete=comp.dependency_tier2_complete,
            budget_compliant=out.exact_tokens <= token_budget,
            solver_regime=algo_ver,
            enable_oop_resolution=use_oop,
        )
        return ExtractedArmContext(
            arm_name=arm_name,
            algorithm_version=algo_ver,
            rendered_context=out.rendered_text,
            selected_tiers=dict(out.selected_tiers),
            retrieval=retrieval,
        )


def build_frozen_user_prompt(task: LiveEvalTask, rendered_context: str) -> str:
    """Build identical prompt template across EVERY arm (zero arm-specific prompt tuning)."""
    return (
        f"# Repository: {task.repository_id}\n"
        f"# Task ID: {task.task_id}\n\n"
        f"## Issue Description\n{task.task_description.strip()}\n\n"
        f"## Repository Context\n{rendered_context}\n\n"
        "## Instructions\n"
        "Provide a minimal unified diff resolving the issue inside a single ```diff block."
    )


class AgentRunner:
    """Executes the frozen single-turn coding-agent prompt identically for all arms."""

    def __init__(
        self,
        provider: ModelProviderInterface,
        inference: FrozenInferenceConfig | None = None,
        *,
        tokenizer: TokenizerInterface | None = None,
    ) -> None:
        self._provider = provider
        self._inference = inference or FrozenInferenceConfig()
        self._tokenizer = tokenizer or TiktokenTokenizer()

    def execute_task(
        self,
        *,
        task: LiveEvalTask,
        extracted: ExtractedArmContext,
        extra_filesystem_read_files: tuple[str, ...] = (),
        extra_filesystem_read_tokens: int = 0,
    ) -> AgentExecutionOutput:
        """Deliver *extracted* context to the model and capture patch + usage telemetry."""
        user_prompt = build_frozen_user_prompt(task, extracted.rendered_context)
        req = ModelRequest(
            system_prompt=self._inference.system_prompt,
            user_prompt=user_prompt,
            inference=self._inference,
        )
        resp: ModelResponse = self._provider.generate(req)
        patch = extract_unified_diff(resp.text)
        modified_files = extract_modified_files_from_patch(patch)
        patch_hash = hashlib.sha256(patch.encode("utf-8")).hexdigest() if patch else None

        # Files actually supplied to the model equal retrieved selected_files (no hidden reads).
        model_visible_files = extracted.retrieval.selected_files
        usage_drop, usage_drop_status = compute_usage_drop(
            model_visible_files=model_visible_files,
            files_modified=modified_files,
            raw_model_output=resp.text,
        )
        req_ids = (resp.request_id,) if resp.request_id else ()
        agent_telemetry = AgentTelemetry(
            agent_turns=1,
            tool_calls=0,
            filesystem_read_files=tuple(sorted(set(extra_filesystem_read_files))),
            filesystem_read_tokens=extra_filesystem_read_tokens,
            model_visible_files=model_visible_files,
            files_modified=modified_files,
            patch_non_empty=bool(patch.strip()),
            patch_sha256=patch_hash,
            usage_drop=usage_drop,
            usage_drop_status=usage_drop_status,
            execution_status=RunStatus.COMPLETED,
            inference_latency_ms=resp.latency_ms,
        )
        return AgentExecutionOutput(
            delivered_prompt=user_prompt,
            raw_model_output=resp.text,
            extracted_patch=patch,
            model_version=resp.model_version,
            request_ids=req_ids,
            usage=resp.usage,
            agent=agent_telemetry,
        )
