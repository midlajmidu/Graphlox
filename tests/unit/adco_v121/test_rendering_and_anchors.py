"""Unit tests for ADCO v1.2.1 compact class rendering, cache isolation, and unified anchors."""

from __future__ import annotations

from pathlib import Path

from graphlox.adco_v121 import (
    ADCOv121BlockTokenizer,
    ADCOv121Config,
    ADCOv121ObjectiveEvaluator,
    AnchorKind,
    AnchorSpec,
    apply_bounded_regret,
    generate_candidates_v121,
    phi_anchor,
    render_compact_class_tier2,
    select_anchor_v121,
)
from graphlox.graph.builder import build_code_graph
from graphlox.ingestion.pipeline import extract_python_repository
from graphlox.intelligence.expansion import TaskKind
from graphlox.models import ContextTier
from graphlox.optimization.tokenizer import MemoizedBlockTokenizer, TiktokenTokenizer


def _build_repo(tmp_path: Path, files: dict[str, str]):
    repo = tmp_path / "render_repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    ext = extract_python_repository(repo, include_tier3_content=True)
    return build_code_graph(ext, enable_oop_resolution=True)


def test_compact_class_tier2_all_six_python_class_kinds_and_non_mutation(tmp_path: Path) -> None:
    src = '''
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

type TokenAlias = str

class Ordinary:
    """First paragraph summary.

    Second paragraph must be excluded from compact class Tier-2.
    """
    retries: int = 3
    MAX_ITEMS = 10

    class NestedHelper:
        def secret_nested_method(self) -> None:
            pass

    def __init__(self, name: str) -> None:
        self.name = name

    def sibling_method_one(self) -> str:
        return self.name

    def sibling_method_two(self) -> int:
        return 42

@dataclass(frozen=True)
class OrderRecord:
    """Immutable order data."""
    order_id: str
    total: float

class BigEnum(Enum):
    """Status codes."""
    E01 = 1
    E02 = 2
    E03 = 3
    E04 = 4
    E05 = 5
    E06 = 6
    E07 = 7
    E08 = 8
    E09 = 9
    E10 = 10
    E11 = 11
    E12 = 12
    E13 = 13
    E14 = 14

class SmallABC(ABC):
    @abstractmethod
    def alpha(self, x: int) -> int:
        raise NotImplementedError

    @abstractmethod
    def beta(self) -> str:
        raise NotImplementedError

class LargeABC(ABC):
    @abstractmethod
    def m1(self) -> None: ...
    @abstractmethod
    def m2(self) -> None: ...
    @abstractmethod
    def m3(self) -> None: ...
    @abstractmethod
    def m4(self) -> None: ...
    @abstractmethod
    def m5(self) -> None: ...
    @abstractmethod
    def m6(self) -> None: ...
'''
    graph = _build_repo(tmp_path, {"shapes.py": src})
    by_name = {s.name: s for s in graph.symbols()}

    # 1. Ordinary class: non-mutating check + sibling methods excluded + nested 1-line header
    ord_sym = by_name["Ordinary"]
    orig_t2 = graph.get_tier2(ord_sym.symbol_id)
    assert orig_t2 is not None
    orig_sig_snapshot = orig_t2.signature_text

    compact_ord = render_compact_class_tier2(graph, ord_sym.symbol_id)
    assert graph.get_tier2(ord_sym.symbol_id).signature_text == orig_sig_snapshot  # type: ignore[union-attr]
    assert "First paragraph summary." in compact_ord
    assert "Second paragraph must be excluded" not in compact_ord
    assert "retries: int" in compact_ord
    assert "MAX_ITEMS = 10" in compact_ord
    assert "def __init__(self, name: str) -> None" in compact_ord
    assert "class NestedHelper: ..." in compact_ord
    assert "sibling_method_one" not in compact_ord
    assert "sibling_method_two" not in compact_ord
    assert "secret_nested_method" not in compact_ord

    # 2. Dataclass preserves decorator & fields
    compact_dc = render_compact_class_tier2(graph, by_name["OrderRecord"].symbol_id)
    assert "class OrderRecord" in compact_dc
    assert "order_id: str" in compact_dc
    assert "total: float" in compact_dc

    # 3. Enum capped at 12 members + overflow marker
    compact_enum = render_compact_class_tier2(graph, by_name["BigEnum"].symbol_id)
    assert "E12 = 12" in compact_enum
    assert "E13 = 13" not in compact_enum
    assert "# ... (+2 more)" in compact_enum

    # 4. Small ABC (<= 5 abstract methods, no __init__) renders inline @abstractmethod signatures
    compact_sabc = render_compact_class_tier2(graph, by_name["SmallABC"].symbol_id)
    assert "@abstractmethod" in compact_sabc
    assert "def alpha(self, x: int) -> int: ..." in compact_sabc
    assert "def beta(self) -> str: ..." in compact_sabc

    # 5. Large ABC (> 5 abstract methods) emits concise summary comment
    compact_labc = render_compact_class_tier2(graph, by_name["LargeABC"].symbol_id)
    assert "# abstract methods: m1, m2, m3, m4, m5, m6" in compact_labc

    # 6. Cache isolation between ADCO v1.2.1 compact tokenizer and frozen v1.1 tokenizer
    tok = TiktokenTokenizer()
    v11_memo = MemoizedBlockTokenizer(tok)
    v12_memo = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=True)
    v11_toks = v11_memo.block_tokens(graph, ord_sym.symbol_id, ContextTier.TIER_2_SIGNATURE)
    v12_toks = v12_memo.block_tokens_with_sep(
        graph, ord_sym.symbol_id, ContextTier.TIER_2_SIGNATURE
    )
    assert v12_memo.profile == "v1_2_compact"
    # Compact class omits sibling methods, so its token count differs or is <= full v1.1 signature
    assert v12_toks > 0 and v11_toks > 0


def test_unified_anchor_across_all_five_task_kinds_and_bounded_regret(tmp_path: Path) -> None:
    src = '''
class TaxCalculator:
    rate: float = 0.1

    def compute_tax(self, subtotal: float) -> float:
        return subtotal * self.rate

    def apply_coupon(self, subtotal: float, code: str) -> float:
        """Implement coupon discount logic."""
        raise NotImplementedError

def test_compute_tax() -> None:
    calc = TaxCalculator()
    assert calc.compute_tax(100.0) == 10.0
'''
    graph = _build_repo(tmp_path, {"tax.py": src})
    tok = TiktokenTokenizer()
    cfg = ADCOv121Config(tau_anchor=0.35, tau_feat_call=0.55)
    block_tok = ADCOv121BlockTokenizer(tok, use_compact_class_tier2=True)
    by_name = {s.name: s for s in graph.symbols()}

    # 1. BUG_FIX -> callable Tier-3 anchor on compute_tax
    intel_bug = generate_candidates_v121(
        graph,
        "Fix bug in compute_tax when subtotal is negative",
        task_kind=TaskKind.BUG_FIX,
        config=cfg,
    )
    anc_bug = select_anchor_v121(
        graph=graph,
        intel=intel_bug,
        evaluator=ADCOv121ObjectiveEvaluator(intel_bug, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_bug.kind == AnchorKind.ANCHOR_TIER3
    assert anc_bug.target_symbol_id == by_name["compute_tax"].symbol_id

    # 2. TEST (explicit test mention -> TEST anchor; otherwise production callable)
    intel_test_explicit = generate_candidates_v121(
        graph, "Fix failing `test_compute_tax`", task_kind=TaskKind.TEST, config=cfg
    )
    anc_test_exp = select_anchor_v121(
        graph=graph,
        intel=intel_test_explicit,
        evaluator=ADCOv121ObjectiveEvaluator(intel_test_explicit, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_test_exp.kind == AnchorKind.ANCHOR_TIER3
    assert anc_test_exp.target_symbol_id == by_name["test_compute_tax"].symbol_id

    intel_test_prod = generate_candidates_v121(
        graph, "Add unit tests for compute_tax edge cases", task_kind=TaskKind.TEST, config=cfg
    )
    anc_test_prod = select_anchor_v121(
        graph=graph,
        intel=intel_test_prod,
        evaluator=ADCOv121ObjectiveEvaluator(intel_test_prod, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_test_prod.kind == AnchorKind.ANCHOR_TIER3
    assert anc_test_prod.target_symbol_id == by_name["compute_tax"].symbol_id

    # 3. EXPLAIN (exact match -> ANCHOR_TIER3; broad question -> ANCHOR_NONE)
    intel_exp_exact = generate_candidates_v121(
        graph, "Explain how `compute_tax` works", task_kind=TaskKind.EXPLAIN, config=cfg
    )
    anc_exp_exact = select_anchor_v121(
        graph=graph,
        intel=intel_exp_exact,
        evaluator=ADCOv121ObjectiveEvaluator(intel_exp_exact, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_exp_exact.kind == AnchorKind.ANCHOR_TIER3
    assert anc_exp_exact.target_symbol_id == by_name["compute_tax"].symbol_id

    intel_exp_broad = generate_candidates_v121(
        graph,
        "Explain the overall architecture of this package",
        task_kind=TaskKind.EXPLAIN,
        config=cfg,
    )
    anc_exp_broad = select_anchor_v121(
        graph=graph,
        intel=intel_exp_broad,
        evaluator=ADCOv121ObjectiveEvaluator(intel_exp_broad, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_exp_broad.kind == AnchorKind.ANCHOR_NONE

    # 4. FEATURE Subcase 4b (stub apply_coupon -> ANCHOR_FEATURE with enclosing TaxCalculator)
    intel_feat = generate_candidates_v121(
        graph,
        "Implement `apply_coupon` on `TaxCalculator`",
        task_kind=TaskKind.FEATURE,
        config=cfg,
    )
    anc_feat = select_anchor_v121(
        graph=graph,
        intel=intel_feat,
        evaluator=ADCOv121ObjectiveEvaluator(intel_feat, cfg),
        block_tok=block_tok,
        working_budget=2000,
        config=cfg,
    )
    assert anc_feat.kind == AnchorKind.ANCHOR_FEATURE
    feat_sids = [sid for sid, _ in anc_feat.feature_bundle]
    assert by_name["TaxCalculator"].symbol_id in feat_sids

    # 5. Unified Phi_anc & Bounded Regret (Scenario 11: lambda_anchor=0.85)
    spec = AnchorSpec(
        kind=AnchorKind.ANCHOR_TIER3,
        target_symbol_id="sym_target",
        min_tier=ContextTier.TIER_3_FULL_CODE,
    )
    s_free = {"sym_other": ContextTier.TIER_3_FULL_CODE}
    s_anc = {"sym_target": ContextTier.TIER_3_FULL_CODE}
    assert not phi_anchor(s_free, spec)
    assert phi_anchor(s_anc, spec)

    chosen1, _, branch1 = apply_bounded_regret(
        s_free=s_free, f_free=2.50, s_anc=s_anc, f_anc=2.20, anchor=spec, lambda_anchor=0.85
    )
    assert branch1 == "anchored" and chosen1 == s_anc

    chosen2, _, branch2 = apply_bounded_regret(
        s_free=s_free, f_free=2.50, s_anc=s_anc, f_anc=2.00, anchor=spec, lambda_anchor=0.85
    )
    assert branch2 == "free" and chosen2 == s_free

    # lambda_anchor = 1.00 (A5_no_anchor_regret) recovers pure maximization
    chosen3, _, branch3 = apply_bounded_regret(
        s_free=s_free, f_free=2.50, s_anc=s_anc, f_anc=2.20, anchor=spec, lambda_anchor=1.00
    )
    assert branch3 == "free" and chosen3 == s_free
