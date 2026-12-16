"""Unit tests for ADCO v1.2.1 models, symbol partition, stub detection, UDD-2, PPR, and M_1_2."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from graphlox.adco_v121 import (
    ADCOv121Config,
    AlgorithmVersion,
    AnchorKind,
    AnchorSpec,
    StubStatus,
    SymbolRole,
    classify_symbol_role,
    compute_role_damped_ppr,
    detect_stub_status,
    eligible_tiers_v121,
    enclosing_class_for_v121,
    extract_requirements_v121,
    generate_candidates_v121,
    mandatory_dependencies_v121,
)
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.expansion import TaskKind
from graphlox.intelligence.ppr import compute_fixed_seed_ppr
from graphlox.models import ContextTier, SymbolType


def _build_graph_from_files(tmp_path: Path, files: dict[str, str], *, enable_oop: bool = True):
    repo = tmp_path / "mini_repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    ext = extract_python_repository(repo, include_tier3_content=True)
    return build_code_graph(ext, enable_oop_resolution=enable_oop)


def test_models_validation_and_deterministic_serialization() -> None:
    cfg = ADCOv121Config()
    assert cfg.algorithm_version == AlgorithmVersion.ADCO_V1_2_1
    assert cfg.eta_for_task(TaskKind.BUG_FIX) == (0.0, 0.15, 0.30, 1.00)
    assert cfg.eta_for_task(TaskKind.FEATURE) == (0.0, 0.15, 0.40, 1.00)
    assert cfg.eta_for_task(TaskKind.EXPLAIN) == (0.0, 0.20, 0.45, 1.00)
    assert json.dumps(cfg.to_dict(), sort_keys=True) == json.dumps(
        ADCOv121Config().to_dict(), sort_keys=True
    )

    with pytest.raises(ValueError):
        ADCOv121Config(gamma_mod=1.5)
    with pytest.raises(ValueError):
        ADCOv121Config(lambda_anchor=-0.1)
    with pytest.raises(ValueError):
        ADCOv121Config(eta_bug_fix=(0.1, 0.2, 0.3, 1.0))

    with pytest.raises(ValueError):
        AnchorSpec(kind=AnchorKind.ANCHOR_TIER3, target_symbol_id=None)
    with pytest.raises(ValueError):
        AnchorSpec(kind=AnchorKind.ANCHOR_FEATURE, feature_bundle=())
    with pytest.raises(ValueError):
        AnchorSpec(kind=AnchorKind.ANCHOR_NONE, target_symbol_id="sym_x")


def test_symbol_partition_covers_all_nine_symbol_types() -> None:
    assert len(SymbolType) == 9
    roles = {st: classify_symbol_role(st) for st in SymbolType}
    assert roles[SymbolType.FUNCTION] == SymbolRole.CALLABLE
    assert roles[SymbolType.METHOD] == SymbolRole.CALLABLE
    assert roles[SymbolType.TEST] == SymbolRole.TEST
    assert roles[SymbolType.CLASS] == SymbolRole.TYPE
    assert roles[SymbolType.MODULE] == SymbolRole.MODULE
    assert roles[SymbolType.IMPORT] == SymbolRole.IMPORT
    assert roles[SymbolType.VARIABLE] == SymbolRole.VARIABLE
    assert roles[SymbolType.ATTRIBUTE] == SymbolRole.ATTRIBUTE
    assert roles[SymbolType.UNKNOWN] == SymbolRole.UNKNOWN


def test_deterministic_3state_stub_detection_and_tier_eligibility(tmp_path: Path) -> None:
    src = '''
from abc import ABC, abstractmethod
from typing import overload

CONST_MAP: dict[str, int] = {"a": 1}

@overload
def overloaded_fn(x: int) -> int: ...

def pass_stub(x: int) -> int:
    """Docstring."""
    pass

def ellipsis_stub(x: int) -> int:
    ...

def not_impl_stub(x: int) -> int:
    raise NotImplementedError("todo")

def doc_only_stub(x: int) -> int:
    """Only docstring."""

def concrete_oneliner(x: float) -> float:
    return round(x, 2)

class BaseService(ABC):
    default_timeout: int = 30

    @abstractmethod
    def pure_abstract(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def mixed_abstract(self, x: int) -> int:
        return x + 1
'''
    graph = _build_graph_from_files(tmp_path, {"service.py": src})
    by_name = {s.name: s for s in graph.symbols()}

    assert (
        detect_stub_status(graph, by_name["overloaded_fn"].symbol_id) == StubStatus.CONFIRMED_STUB
    )
    assert detect_stub_status(graph, by_name["pass_stub"].symbol_id) == StubStatus.CONFIRMED_STUB
    assert (
        detect_stub_status(graph, by_name["ellipsis_stub"].symbol_id) == StubStatus.CONFIRMED_STUB
    )
    assert (
        detect_stub_status(graph, by_name["not_impl_stub"].symbol_id) == StubStatus.CONFIRMED_STUB
    )
    assert (
        detect_stub_status(graph, by_name["doc_only_stub"].symbol_id) == StubStatus.CONFIRMED_STUB
    )
    assert (
        detect_stub_status(graph, by_name["concrete_oneliner"].symbol_id)
        == StubStatus.CONFIRMED_CONCRETE
    )
    assert (
        detect_stub_status(graph, by_name["pure_abstract"].symbol_id) == StubStatus.CONFIRMED_STUB
    )
    assert (
        detect_stub_status(graph, by_name["mixed_abstract"].symbol_id)
        == StubStatus.CONFIRMED_CONCRETE
    )

    # Tier eligibility checks (Spec 28 §6)
    assert ContextTier.TIER_3_FULL_CODE not in eligible_tiers_v121(
        graph, by_name["pass_stub"].symbol_id
    )
    assert ContextTier.TIER_3_FULL_CODE in eligible_tiers_v121(
        graph, by_name["pass_stub"].symbol_id, config=ADCOv121Config(allow_stub_tier3=True)
    )
    assert ContextTier.TIER_3_FULL_CODE in eligible_tiers_v121(
        graph, by_name["concrete_oneliner"].symbol_id
    )
    assert ContextTier.TIER_3_FULL_CODE in eligible_tiers_v121(
        graph, by_name["CONST_MAP"].symbol_id
    )

    # MODULE, IMPORT, ATTRIBUTE capped at Tier 2
    mod_syms = [s for s in graph.symbols() if s.symbol_type == SymbolType.MODULE]
    imp_syms = [s for s in graph.symbols() if s.symbol_type == SymbolType.IMPORT]
    attr_syms = [s for s in graph.symbols() if s.symbol_type == SymbolType.ATTRIBUTE]
    assert mod_syms and ContextTier.TIER_3_FULL_CODE not in eligible_tiers_v121(
        graph, mod_syms[0].symbol_id
    )
    assert imp_syms and ContextTier.TIER_3_FULL_CODE not in eligible_tiers_v121(
        graph, imp_syms[0].symbol_id
    )
    assert imp_syms and ContextTier.TIER_3_FULL_CODE in eligible_tiers_v121(
        graph, imp_syms[0].symbol_id, config=ADCOv121Config(allow_import_tier3=True)
    )
    assert attr_syms and ContextTier.TIER_3_FULL_CODE not in eligible_tiers_v121(
        graph, attr_syms[0].symbol_id
    )

    # Missing Tier3FullCode.content yields INDETERMINATE & removes Tier 3 dynamically
    ext_no_t3 = extract_python_repository(tmp_path / "mini_repo", include_tier3_content=False)
    graph_no_t3 = build_code_graph(ext_no_t3, enable_oop_resolution=True)
    c_sym = next(s for s in graph_no_t3.symbols() if s.name == "concrete_oneliner")
    assert detect_stub_status(graph_no_t3, c_sym.symbol_id) == StubStatus.INDETERMINATE
    assert ContextTier.TIER_3_FULL_CODE not in eligible_tiers_v121(graph_no_t3, c_sym.symbol_id)


def test_refined_udd2_requirement_partition(tmp_path: Path) -> None:
    graph = _build_graph_from_files(
        tmp_path,
        {
            "billing.py": (
                "class InvoiceService:\n"
                "    def calculate_total(self, amount: float) -> float:\n"
                "        return amount * 1.1\n"
            )
        },
    )
    task = (
        "Fix `calculate_total` in billing.py when `raw` input or `self.max_delay` is negative "
        "and interacts with `GhostValidator.check`."
    )
    res = extract_requirements_v121(
        task,
        graph,
        explicit_constraints=("NonExistentExplicitTarget",),
    )
    # Tier A explicit constraint is unresolved explicit user
    unres_explicit_texts = {r.text for r in res.unresolved_explicit_user}
    assert "NonExistentExplicitTarget" in unres_explicit_texts
    assert "raw" not in unres_explicit_texts
    assert "self.max_delay" not in unres_explicit_texts

    # Prose local variables go strictly to unmatched_local_mentions (out-of-band)
    local_texts = {r.text for r in res.unmatched_local_mentions}
    assert "raw" in local_texts
    assert "self.max_delay" in local_texts

    # Qualified/PascalCase mention goes to unresolved_qualified_mentions (advisory)
    qual_texts = {r.text for r in res.unresolved_qualified_mentions}
    assert "GhostValidator.check" in qual_texts


def test_role_damped_ppr_matches_v11_at_gamma_1_and_suppresses_hubs(tmp_path: Path) -> None:
    src = (
        "def helper() -> int:\n"
        "    return 1\n\n"
        "def target() -> int:\n"
        "    return helper()\n\n"
        "def sibling_a() -> int:\n"
        "    return 2\n\n"
        "def sibling_b() -> int:\n"
        "    return 3\n\n"
        "def sibling_c() -> int:\n"
        "    return 4\n"
    )
    graph = _build_graph_from_files(tmp_path, {"mod.py": src})
    target_sym = next(s for s in graph.symbols() if s.name == "target")
    mod_sym = next(s for s in graph.symbols() if s.symbol_type == SymbolType.MODULE)

    v11_ppr = compute_fixed_seed_ppr(graph, [target_sym.symbol_id], task_kind=TaskKind.BUG_FIX)
    v12_unit_ppr = compute_role_damped_ppr(
        graph,
        [target_sym.symbol_id],
        task_kind=TaskKind.BUG_FIX,
        gamma_mod=1.0,
        gamma_cls=1.0,
    )
    for sid, val in v11_ppr.items():
        assert abs(val - v12_unit_ppr[sid]) < 1e-12

    v12_damped = compute_role_damped_ppr(
        graph,
        [target_sym.symbol_id],
        task_kind=TaskKind.BUG_FIX,
        gamma_mod=0.15,
        gamma_cls=0.35,
    )
    assert v12_damped[mod_sym.symbol_id] < v11_ppr[mod_sym.symbol_id]
    assert v12_damped[target_sym.symbol_id] > v12_damped[mod_sym.symbol_id]


def test_mandatory_deps_excludes_module_and_nested_function_parents_and_closes_c_ext(
    tmp_path: Path,
) -> None:
    src = (
        "def leaf_helper(x: int) -> int:\n"
        "    return x + 1\n\n"
        "class Processor:\n"
        "    def run(self, x: int) -> int:\n"
        "        def inner(y: int) -> int:\n"
        "            return leaf_helper(y)\n"
        "        return inner(x)\n"
    )
    graph = _build_graph_from_files(tmp_path, {"proc.py": src})
    mod_sym = next(s for s in graph.symbols() if s.symbol_type == SymbolType.MODULE)
    cls_sym = next(s for s in graph.symbols() if s.name == "Processor")
    run_sym = next(s for s in graph.symbols() if s.name == "run")
    inner_sym = next(s for s in graph.symbols() if s.name == "inner")
    leaf_sym = next(s for s in graph.symbols() if s.name == "leaf_helper")

    # run's M_1_2 includes Processor (enclosing CLASS) and inner (CALLS), NEVER MODULE
    run_deps = mandatory_dependencies_v121(graph, run_sym.symbol_id)
    assert cls_sym.symbol_id in run_deps
    assert mod_sym.symbol_id not in run_deps
    assert enclosing_class_for_v121(graph, run_sym.symbol_id) == cls_sym.symbol_id

    # A2a_restore_mod ablation restores MODULE when enabled
    run_deps_a2a = mandatory_dependencies_v121(
        graph, cls_sym.symbol_id, include_module_closure=True
    )
    assert mod_sym.symbol_id in run_deps_a2a

    # Nested function inner does NOT have run (FUNCTION/METHOD) as enclosing mandatory dep
    inner_deps = mandatory_dependencies_v121(graph, inner_sym.symbol_id)
    assert run_sym.symbol_id not in inner_deps
    assert leaf_sym.symbol_id in inner_deps

    # Closed universe C_ext brings in mandatory deps even when max_candidates is tiny
    intel = generate_candidates_v121(
        graph,
        "Fix inner",
        task_kind=TaskKind.BUG_FIX,
        config=ADCOv121Config(max_candidates=1, top_k_seeds=1, max_expansion_hops=0),
    )
    assert inner_sym.symbol_id in intel.candidate_ids_c
    assert leaf_sym.symbol_id in intel.closed_universe_ids
    assert leaf_sym.symbol_id in intel.dependency_only_ids
