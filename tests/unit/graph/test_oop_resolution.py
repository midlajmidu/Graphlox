"""Comprehensive tests for Phase 2.2 conservative opt-in OOP dependency resolution."""

from __future__ import annotations

from pathlib import Path

from graphlox.graph import build_code_graph, find_method_overrides
from graphlox.ingestion import extract_python_repository
from graphlox.intelligence import TaskKind, generate_candidates
from graphlox.models import (
    CodeGraph,
    ConfidenceLevel,
    Relationship,
    RelationshipType,
    ResolutionStatus,
)
from graphlox.optimization import ADCOOptimizer
from graphlox.persistence import JSONGraphStore, SQLiteGraphStore


def _write_repo(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def _resolved_calls(graph: CodeGraph) -> list[tuple[str, str, str, str]]:
    """Return sorted ``(src_qname, evidence, tgt_qname, provenance)`` for resolved CALLS."""
    out: list[tuple[str, str, str, str]] = []
    for rel in graph.relationships(relation_type=RelationshipType.CALLS):
        if rel.resolution_status == ResolutionStatus.RESOLVED:
            src = graph.get_symbol(rel.source_symbol_id)
            tgt = graph.get_symbol(rel.target_symbol_id)
            if src is not None and tgt is not None:
                out.append(
                    (
                        src.qualified_name or src.name,
                        rel.evidence or "",
                        tgt.qualified_name or tgt.name,
                        rel.provenance,
                    )
                )
    return sorted(out)


def _unresolved_call_evidences(graph: CodeGraph) -> set[str]:
    return {
        rel.evidence or ""
        for rel in graph.relationships(relation_type=RelationshipType.CALLS)
        if rel.resolution_status != ResolutionStatus.RESOLVED
    }


def test_collaborator_resolution_positive_and_negative_cases(tmp_path: Path) -> None:
    repo = _write_repo(
        tmp_path / "collab_repo",
        {
            "app/__init__.py": "",
            "app/services.py": (
                "class Warehouse:\n"
                "    def process(self, sku: str) -> int:\n"
                "        return 1\n\n"
                "class PaymentService:\n"
                "    def charge(self, amount: float) -> bool:\n"
                "        return True\n\n"
                "class UnrelatedProcessor:\n"
                "    def process(self, sku: str) -> int:\n"
                "        return 0\n"
                "    def charge(self, amount: float) -> bool:\n"
                "        return False\n"
            ),
            "app/runner.py": (
                "from external_pkg import MissingClient\n"
                "from app.services import PaymentService, UnrelatedProcessor, Warehouse\n\n"
                "class OrderCoordinator:\n"
                "    warehouse: Warehouse\n"
                "    def __init__(\n"
                "        self,\n"
                "        warehouse: Warehouse,\n"
                "        payment: PaymentService | None = None,\n"
                "        untyped=None,\n"
                "        ambiguous: Warehouse | UnrelatedProcessor | None = None,\n"
                "        missing: MissingClient | None = None,\n"
                "    ) -> None:\n"
                "        self.warehouse = warehouse\n"
                "        self._payment = payment or PaymentService()\n"
                "        self._untyped = untyped\n"
                "        self._ambiguous = ambiguous\n"
                "        self._missing = missing\n"
                "        self._conflict = Warehouse()\n"
                "        self._conflict = UnrelatedProcessor()\n\n"
                "    def run(self) -> None:\n"
                "        self.warehouse.process('A')\n"
                "        self._payment.charge(10.0)\n"
                "        self._untyped.process('B')\n"
                "        self._ambiguous.process('C')\n"
                "        self._missing.process('D')\n"
                "        self._conflict.process('E')\n"
            ),
        },
    )

    ext = extract_python_repository(repo, include_tier3_content=True)
    default_graph = build_code_graph(ext)  # Default enable_oop_resolution=False
    oop_graph = build_code_graph(ext, enable_oop_resolution=True)

    # Default mode does NOT resolve collaborator attribute calls.
    default_resolved = _resolved_calls(default_graph)
    assert not any(ev == "self.warehouse.process" for _, ev, _, _ in default_resolved)
    assert not any(ev == "self._payment.charge" for _, ev, _, _ in default_resolved)

    # Opt-in OOP mode resolves ONLY unambiguous typed collaborators.
    oop_resolved = _resolved_calls(oop_graph)
    assert (
        "app.runner.OrderCoordinator.run",
        "self.warehouse.process",
        "app.services.Warehouse.process",
        "resolver:oop_collaborator_call",
    ) in oop_resolved
    assert (
        "app.runner.OrderCoordinator.run",
        "self._payment.charge",
        "app.services.PaymentService.charge",
        "resolver:oop_collaborator_call",
    ) in oop_resolved

    # UnrelatedProcessor.process / .charge must NEVER be falsely targeted by `run()`!
    assert not any(
        "UnrelatedProcessor" in tgt
        for src, _, tgt, _ in oop_resolved
        if src == "app.runner.OrderCoordinator.run"
    )

    # Missing annotation, union ambiguity, unresolvable external import, and conflicting rebind
    # MUST remain unresolved.
    unres = _unresolved_call_evidences(oop_graph)
    assert "self._untyped.process" in unres
    assert "self._ambiguous.process" in unres
    assert "self._missing.process" in unres
    assert "self._conflict.process" in unres


def test_inheritance_super_override_and_multiple_inheritance_ambiguity(tmp_path: Path) -> None:
    repo = _write_repo(
        tmp_path / "inherit_repo",
        {
            "pkg/__init__.py": "",
            "pkg/hierarchy.py": (
                "class Root:\n"
                "    def root_only(self) -> int:\n"
                "        return 1\n"
                "    def compute(self) -> int:\n"
                "        return 10\n\n"
                "class Mid(Root):\n"
                "    def mid_helper(self) -> int:\n"
                "        return self.root_only()\n\n"
                "class Leaf(Mid):\n"
                "    def compute(self) -> int:\n"
                "        return super().compute() + self.mid_helper() + self.root_only()\n"
                "    def trigger_local(self) -> int:\n"
                "        return self.compute()\n\n"
                "class MixinA:\n"
                "    def execute(self) -> str:\n"
                "        return 'a'\n\n"
                "class MixinB:\n"
                "    def execute(self) -> str:\n"
                "        return 'b'\n\n"
                "class AmbiguousChild(MixinA, MixinB):\n"
                "    def run(self) -> str:\n"
                "        return self.execute() + super().execute()\n\n"
                "class LeftBranch(Root):\n"
                "    pass\n\n"
                "class RightBranch(Root):\n"
                "    pass\n\n"
                "class DiamondChild(LeftBranch, RightBranch):\n"
                "    def call_root(self) -> int:\n"
                "        return self.root_only()\n"
            ),
        },
    )

    ext = extract_python_repository(repo, include_tier3_content=True)
    g = build_code_graph(ext, enable_oop_resolution=True)
    resolved = _resolved_calls(g)

    # Direct self.compute() on Leaf stays on Leaf.compute (does NOT jump to Root.compute).
    assert (
        "pkg.hierarchy.Leaf.trigger_local",
        "self.compute",
        "pkg.hierarchy.Leaf.compute",
        "resolver:calls",
    ) in resolved
    # super().compute() resolves to Root.compute (2 hops up via Mid -> Root), never Leaf.compute!
    assert (
        "pkg.hierarchy.Leaf.compute",
        "super().compute",
        "pkg.hierarchy.Root.compute",
        "resolver:oop_super_call",
    ) in resolved
    # Direct inherited call + multi-level inherited call both resolve deterministically.
    assert (
        "pkg.hierarchy.Leaf.compute",
        "self.mid_helper",
        "pkg.hierarchy.Mid.mid_helper",
        "resolver:oop_inherited_call",
    ) in resolved
    assert (
        "pkg.hierarchy.Leaf.compute",
        "self.root_only",
        "pkg.hierarchy.Root.root_only",
        "resolver:oop_inherited_call",
    ) in resolved
    # Diamond inheritance with single shared Root.root_only is unambiguous.
    assert (
        "pkg.hierarchy.DiamondChild.call_root",
        "self.root_only",
        "pkg.hierarchy.Root.root_only",
        "resolver:oop_inherited_call",
    ) in resolved

    # Multiple-inheritance conflict (MixinA.execute vs MixinB.execute) MUST remain unresolved!
    unres = _unresolved_call_evidences(g)
    assert "self.execute" in unres
    assert "super().execute" in unres

    # Read-only override query finds Leaf.compute overriding Root.compute (depth=2) cleanly.
    overrides = find_method_overrides(g)
    override_pairs = [
        (
            g.get_symbol(o.child_method_id).qualified_name,  # type: ignore[union-attr]
            g.get_symbol(o.parent_method_id).qualified_name,  # type: ignore[union-attr]
            o.inheritance_depth,
            o.is_dunder,
        )
        for o in overrides
    ]
    assert override_pairs == [
        ("pkg.hierarchy.Leaf.compute", "pkg.hierarchy.Root.compute", 2, False)
    ]


def test_class_level_cls_static_and_qualified_calls(tmp_path: Path) -> None:
    repo = _write_repo(
        tmp_path / "cls_repo",
        {
            "mod/__init__.py": "",
            "mod/factory.py": (
                "class OtherFactory:\n"
                "    @staticmethod\n"
                "    def normalize(raw: str) -> str:\n"
                "        return raw\n\n"
                "class WidgetFactory:\n"
                "    @staticmethod\n"
                "    def normalize(raw: str) -> str:\n"
                "        return raw.strip()\n\n"
                "    @classmethod\n"
                "    def build(cls, raw: str) -> str:\n"
                "        return cls.normalize(raw)\n\n"
                "    def fake_cls_local(self, raw: str) -> str:\n"
                "        cls = OtherFactory()\n"
                "        return cls.normalize(raw)\n"
            ),
            "mod/caller.py": (
                "from mod.factory import WidgetFactory\n"
                "import mod.factory as mf\n\n"
                "def run_calls() -> str:\n"
                "    a = WidgetFactory.build(' x ')\n"
                "    b = mf.WidgetFactory.normalize(a)\n"
                "    return b\n"
            ),
        },
    )

    ext = extract_python_repository(repo, include_tier3_content=True)
    g = build_code_graph(ext, enable_oop_resolution=True)
    resolved = _resolved_calls(g)

    assert (
        "mod.factory.WidgetFactory.build",
        "cls.normalize",
        "mod.factory.WidgetFactory.normalize",
        "resolver:oop_cls_call",
    ) in resolved
    assert (
        "mod.caller.run_calls",
        "WidgetFactory.build",
        "mod.factory.WidgetFactory.build",
        "resolver:oop_class_call",
    ) in resolved
    assert (
        "mod.caller.run_calls",
        "mf.WidgetFactory.normalize",
        "mod.factory.WidgetFactory.normalize",
        "resolver:oop_class_call",
    ) in resolved

    # `fake_cls_local` has `self` as first param, NOT `cls` -> must NOT resolve `cls.normalize`!
    assert not any(
        src == "mod.factory.WidgetFactory.fake_cls_local" and ev == "cls.normalize"
        for src, ev, _, _ in resolved
    )
    assert not any("OtherFactory.normalize" in tgt for _, _, tgt, _ in resolved)


def test_safety_circular_imports_dynamic_setattr_determinism_and_persistence(
    tmp_path: Path,
) -> None:
    repo = _write_repo(
        tmp_path / "safety_repo",
        {
            "cyc/__init__.py": "",
            "cyc/a.py": (
                "from __future__ import annotations\n"
                "from cyc.b import B\n\n"
                "class A(B):\n"
                "    def __init__(self, b: B) -> None:\n"
                "        self._b = b\n"
                "        setattr(self, '_dyn', b)\n"
                "    def ping(self) -> int:\n"
                "        return self._b.pong() + self._dyn.pong()\n"
            ),
            "cyc/b.py": (
                "from __future__ import annotations\n"
                "from cyc.a import A\n\n"
                "class B(A):\n"
                "    def pong(self) -> int:\n"
                "        return 1\n"
            ),
        },
    )

    ext1 = extract_python_repository(repo, include_tier3_content=True)
    ext2 = extract_python_repository(repo, include_tier3_content=True)
    g1 = build_code_graph(ext1, enable_oop_resolution=True)
    g2 = build_code_graph(ext2, enable_oop_resolution=True)

    # Deterministic identical output across repeated runs (even with circular A <-> B inheritance!).
    assert g1.to_dict()["symbols"] == g2.to_dict()["symbols"]
    assert g1.to_dict()["relationships"] == g2.to_dict()["relationships"]

    # `self._b.pong` resolves cleanly; dynamic `self._dyn.pong` remains UNRESOLVED!
    resolved = _resolved_calls(g1)
    assert (
        "cyc.a.A.ping",
        "self._b.pong",
        "cyc.b.B.pong",
        "resolver:oop_collaborator_call",
    ) in resolved
    assert "self._dyn.pong" in _unresolved_call_evidences(g1)

    # All OOP edges carry canonical RelationshipType.CALLS & ConfidenceLevel.INFERRED.
    oop_edges: list[Relationship] = [
        r for r in g1.relationships() if r.provenance.startswith("resolver:oop_")
    ]
    assert oop_edges
    for rel in oop_edges:
        assert rel.relation_type == RelationshipType.CALLS
        assert rel.confidence_level == ConfidenceLevel.INFERRED
        assert rel.resolution_status == ResolutionStatus.RESOLVED

    # Persistence round-trip compatibility: SQLite + JSON without any schema migration.
    sqlite_store = SQLiteGraphStore(tmp_path / "oop.sqlite")
    sqlite_store.save_graph(g1)
    reloaded_sql = sqlite_store.load_graph(g1.repo_id)
    assert reloaded_sql is not None
    assert len(reloaded_sql.relationships()) == len(g1.relationships())
    assert _resolved_calls(reloaded_sql) == resolved

    json_store = JSONGraphStore(tmp_path / "json_graphs")
    json_store.save_graph(g1)
    reloaded_json = json_store.load_graph(g1.repo_id)
    assert reloaded_json is not None
    assert _resolved_calls(reloaded_json) == resolved

    # Graceful behavior when include_tier3_content=False (no __init__ source -> no crash).
    ext_no_t3 = extract_python_repository(repo, include_tier3_content=False)
    g_no_t3 = build_code_graph(ext_no_t3, enable_oop_resolution=True)
    assert len(g_no_t3.symbols()) == len(g1.symbols())


def test_default_mode_preserves_adco_v1_1_behavior_bit_for_bit() -> None:
    billing_repo = Path(__file__).resolve().parents[3] / "examples" / "billing_demo"
    ext = extract_python_repository(billing_repo, include_tier3_content=True)

    g_default = build_code_graph(ext)
    g_explicit_false = build_code_graph(ext, enable_oop_resolution=False)
    assert g_default.to_dict()["relationships"] == g_explicit_false.to_dict()["relationships"]
    assert "oop_resolution_enabled" not in g_default.metadata
    assert not any(r.provenance.startswith("resolver:oop_") for r in g_default.relationships())

    # ADCO v1.1 optimization over default graph remains strictly deterministic and identical.
    task = "Fix `InvoiceCalculator.calculate_total` and `PercentageDiscount.apply`"
    intel1 = generate_candidates(g_default, task, task_kind=TaskKind.BUG_FIX)
    intel2 = generate_candidates(g_explicit_false, task, task_kind=TaskKind.BUG_FIX)
    opt = ADCOOptimizer()
    r1 = opt.optimize(g_default, intel1, token_budget=450)
    r2 = opt.optimize(g_explicit_false, intel2, token_budget=450)
    assert r1.objective_value == r2.objective_value
    assert r1.rendered_text == r2.rendered_text
    assert r1.selection.selected_candidates == r2.selection.selected_candidates
