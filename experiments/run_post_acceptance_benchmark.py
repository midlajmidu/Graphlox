"""Controlled 12-task x 5-arm (60-run) post-acceptance live research benchmark.

Evaluates 5 repositories across 4 task categories (3 tasks each):
- BUG_FIX (3 tasks): graphlox_repo, taskflow_repo, inventory_repo
- FEATURE (3 tasks): billing_demo, taskflow_repo, inventory_repo
- REFACTOR (3 tasks): billing_demo, taskflow_repo, sample_repo
- DEPENDENCY_TRACING / EXPLAIN (3 tasks): graphlox_repo, taskflow_repo, inventory_repo

Compares 5 arms under 100% identical repository snapshots, prompts, model settings
(ollama/qwen3:1.7b, temperature=0, seed=42, num_ctx=4096), and strict token budgets:
  1. bm25_flat
  2. adco_v1_1 (frozen, unmodified canonical ADCO v1.1)
  3. adco_h1_edit_fidelity (isolated experimental variant H1)
  4. adco_h2_callable_anchor (isolated experimental variant H2)
  5. adco_h3_v1_2_candidate (isolated experimental variant H3)

Preserves all original acceptance results untouched; writes new results strictly to:
- experiments/results/post_acceptance_12task_benchmark.json
- experiments/results/post_acceptance_12task_benchmark.csv
"""

from __future__ import annotations

import ast
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from experiments.adco_variants import (
    VARIANT_SPECS,
    _variant_mandatory_deps,
    run_experimental_variant,
)
from graphlox import GraphLoxConfig, GraphLoxWorkspace, TaskKind
from graphlox.benchmarks.baselines import run_arm
from graphlox.benchmarks.runner import _compute_dependency_completeness
from graphlox.intelligence import generate_candidates
from graphlox.models import CodeGraph, ContextTier
from graphlox.optimization import TiktokenTokenizer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "qwen3:1.7b"
MODEL_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 512}

ARMS: tuple[str, ...] = (
    "bm25_flat",
    "adco_v1_1",
    "adco_h1_edit_fidelity",
    "adco_h2_callable_anchor",
    "adco_h3_v1_2_candidate",
)

CODE_SYSTEM_PROMPT = (
    "You are a precise Python software engineering agent. "
    "Complete the coding task using ONLY the provided repository context. "
    "Return a single ```python code block containing ONLY the complete Python function "
    "or method definition (`def ...`), unindented at top level. "
    "Do not wrap it in a class and do not add extra prose."
)

TRACE_SYSTEM_PROMPT = (
    "You are a precise software architecture analyst. "
    "Using ONLY the provided repository context, identify the exact dependency symbols "
    "requested by the user. Respond with ONLY a valid JSON object: "
    '{"dependencies": ["Name1", "Name2", ...]}. Do not include prose outside JSON.'
)


@dataclass(frozen=True)
class BenchmarkTaskCase:
    task_id: str
    category: str  # bug_fix | feature | refactor | dependency_tracing
    task_kind: TaskKind
    repo_name: str
    source_repo_rel: str
    target_file: str
    target_symbol: str
    budget: int
    prompt: str
    gold_symbols: tuple[str, ...]
    # Code task fields (None for dependency_tracing)
    mutate_search: str | None = None
    mutate_replace: str | None = None
    extra_test_file: str | None = None
    extra_test_code: str | None = None
    pytest_target: str | None = None
    insert_into_class: str | None = None  # For new methods added to an existing class
    # Dependency tracing ground truth (empty for code tasks)
    expected_trace_terms: tuple[str, ...] = ()


@dataclass
class PostAcceptanceRecord:
    task_id: str
    category: str
    task_kind: str
    repo_name: str
    arm: str
    model: str
    token_budget: int
    full_repo_tokens: int
    context_tokens: int
    context_size_reduction_pct: float
    within_budget: bool
    target_tier_selected: int
    target_body_included: bool
    gold_recall: float
    gold_f1: float
    dep_completeness_v1_1: float
    dep_completeness_callable: float
    retrieval_latency_ms: float
    prompt_eval_ms: float
    llm_total_ms: float
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    api_cost_usd: float
    task_success: bool
    pytest_passed: int
    pytest_failed: int
    trace_recall: float | None
    patch_applied: bool
    note: str


def _call_ollama(
    messages: list[dict[str, str]], *, num_predict: int | None = None
) -> dict[str, Any]:
    opts = dict(MODEL_OPTIONS)
    if num_predict is not None:
        opts["num_predict"] = num_predict
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(
            {
                "model": MODEL_NAME,
                "messages": messages,
                "stream": False,
                "think": False,
                "options": opts,
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    data["_wall_ms"] = (time.perf_counter() - t0) * 1000.0
    return data


def _flush_kv() -> None:
    _call_ollama(
        [{"role": "user", "content": f"flush_{time.time_ns()}"}],
        num_predict=4,
    )


def _compute_full_repo_tokens(repo_dir: Path, tok: TiktokenTokenizer) -> int:
    total = 0
    for py in sorted(repo_dir.rglob("*.py")):
        parts = set(py.relative_to(repo_dir).parts)
        if parts & {".git", ".venv", "__pycache__", ".graphlox", ".pytest_cache"}:
            continue
        try:
            total += tok.count_tokens(py.read_text(encoding="utf-8"))
        except OSError:
            continue
    return total


def _prepare_sandbox(case: BenchmarkTaskCase, tmp_root: Path) -> Path:
    repo_dir = tmp_root / case.repo_name
    ignore = shutil.ignore_patterns(
        ".git", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".graphlox"
    )
    if case.repo_name == "graphlox_repo":
        repo_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PROJECT_ROOT / "src", repo_dir / "src", ignore=ignore)
        shutil.copytree(PROJECT_ROOT / "tests", repo_dir / "tests", ignore=ignore)
        shutil.copy2(PROJECT_ROOT / "pyproject.toml", repo_dir / "pyproject.toml")
    else:
        shutil.copytree(PROJECT_ROOT / case.source_repo_rel, repo_dir, ignore=ignore)

    if case.mutate_search is not None and case.mutate_replace is not None:
        tpath = repo_dir / case.target_file
        src = tpath.read_text(encoding="utf-8")
        if case.mutate_search not in src:
            raise RuntimeError(f"Mutation anchor missing in {tpath}")
        tpath.write_text(src.replace(case.mutate_search, case.mutate_replace, 1), encoding="utf-8")

    if case.extra_test_file and case.extra_test_code:
        tfile = repo_dir / case.extra_test_file
        tfile.parent.mkdir(parents=True, exist_ok=True)
        existing = tfile.read_text(encoding="utf-8") if tfile.exists() else ""
        tfile.write_text(existing.rstrip() + "\n\n" + case.extra_test_code + "\n", encoding="utf-8")
    return repo_dir


def _run_pytest(repo_dir: Path, pytest_target: str) -> tuple[bool, int, int, str]:
    env = dict(os.environ)
    py_paths = [str(repo_dir)]
    if (repo_dir / "src").is_dir():
        py_paths.insert(0, str(repo_dir / "src"))
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            pytest_target,
            "--tb=short",
            "--no-header",
        ],
        cwd=str(repo_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    mp = re.search(r"(\d+)\s+passed", out)
    mf = re.search(r"(\d+)\s+failed", out)
    me = re.search(r"(\d+)\s+error", out)
    passed = int(mp.group(1)) if mp else 0
    failed = (int(mf.group(1)) if mf else 0) + (int(me.group(1)) if me else 0)
    return proc.returncode == 0 and passed > 0 and failed == 0, passed, failed, out[-800:]


def _extract_python_code(text: str) -> str | None:
    blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", text, flags=re.DOTALL)
    if blocks:
        return blocks[0].strip()
    idx = text.find("def ")
    return text[idx:].strip() if idx != -1 else None


def _apply_def_patch(
    file_path: Path,
    symbol_name: str,
    new_code: str,
    *,
    insert_into_class: str | None = None,
) -> tuple[bool, str]:
    source = file_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, f"orig_syntax:{exc}"

    cleaned = new_code.strip("\n")
    try:
        parsed_new = ast.parse(cleaned)
    except SyntaxError:
        lines = cleaned.splitlines()
        min_ind = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
        cleaned = "\n".join(ln[min_ind:] if len(ln) >= min_ind else ln for ln in lines)
        try:
            parsed_new = ast.parse(cleaned)
        except SyntaxError as exc2:
            return False, f"model_syntax:{exc2}"

    expected_fn = symbol_name.split(".")[-1]
    clean_lines = cleaned.splitlines()
    new_fn_src: str | None = None
    for node in ast.walk(parsed_new):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == expected_fn
            and node.end_lineno is not None
        ):
            fn_lines = clean_lines[node.lineno - 1 : node.end_lineno]
            fn_ind = min((len(ln) - len(ln.lstrip()) for ln in fn_lines if ln.strip()), default=0)
            new_fn_src = "\n".join(ln[fn_ind:] if len(ln) >= fn_ind else ln for ln in fn_lines)
            break
    if new_fn_src is None:
        return False, f"missing_def:{expected_fn}"

    parts = symbol_name.split(".")
    target_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    target_cls: ast.ClassDef | None = None
    if len(parts) == 1:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == parts[0]:
                target_node = node
                break
    elif len(parts) == 2:
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == parts[0]:
                target_cls = node
                for item in node.body:
                    if (
                        isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and item.name == parts[1]
                    ):
                        target_node = item
                        break

    orig_lines = source.splitlines()
    if target_node is not None and target_node.end_lineno is not None:
        indent = " " * target_node.col_offset
        reind = [(indent + ln) if ln.strip() else "" for ln in new_fn_src.splitlines()]
        updated = (
            "\n".join(
                orig_lines[: target_node.lineno - 1] + reind + orig_lines[target_node.end_lineno :]
            )
            + "\n"
        )
    elif insert_into_class and target_cls is not None and target_cls.end_lineno is not None:
        indent = " " * (target_cls.col_offset + 4)
        reind = [""] + [(indent + ln) if ln.strip() else "" for ln in new_fn_src.splitlines()]
        updated = (
            "\n".join(
                orig_lines[: target_cls.end_lineno] + reind + orig_lines[target_cls.end_lineno :]
            )
            + "\n"
        )
    else:
        return False, f"symbol_not_found:{symbol_name}"

    try:
        ast.parse(updated)
    except SyntaxError as exc:
        return False, f"patched_syntax:{exc}"
    file_path.write_text(updated, encoding="utf-8")
    return True, "ok"


def _find_target_sid(graph: CodeGraph, target_file: str, target_symbol: str) -> str | None:
    short = target_symbol.split(".")[-1]
    fmap = {sf.file_id: sf.relative_path for sf in graph.source_files()}
    cands: list[str] = []
    for s in graph.symbols():
        if fmap.get(s.file_id) == target_file and (
            s.qualified_name == target_symbol
            or s.qualified_name.endswith(f".{target_symbol}")
            or s.name == short
        ):
            cands.append(s.symbol_id)
    for sid in cands:
        if graph.get_symbol(sid).symbol_type.value in ("function", "method"):
            return sid
    return cands[0] if cands else None


def _callable_dep_completeness(graph: CodeGraph, state: dict[str, ContextTier]) -> float:
    total = 0
    satisfied = 0
    for sid, tier in state.items():
        if tier != ContextTier.TIER_3_FULL_CODE:
            continue
        deps = _variant_mandatory_deps(graph, sid, exclude_module=True)
        for d in deps:
            total += 1
            if state.get(d, ContextTier.EXCLUDED) >= ContextTier.TIER_2_SIGNATURE:
                satisfied += 1
    return 1.0 if total == 0 else satisfied / total


def _gold_recall_f1(
    graph: CodeGraph,
    state: dict[str, ContextTier],
    gold_symbols: tuple[str, ...],
) -> tuple[float, float]:
    selected_names: set[str] = set()
    for sid, tier in state.items():
        if tier > ContextTier.EXCLUDED and graph.has_symbol(sid):
            sym = graph.get_symbol(sid)
            selected_names.add(sym.name)
            selected_names.add(sym.qualified_name)
    matched = 0
    for g in gold_symbols:
        short = g.split(".")[-1]
        if any(name == g or name.endswith(f".{g}") or name == short for name in selected_names):
            matched += 1
    recall = matched / max(1, len(gold_symbols))
    n_sel = sum(1 for t in state.values() if t > ContextTier.EXCLUDED)
    prec = matched / max(1, n_sel)
    f1 = (2 * prec * recall / (prec + recall)) if (prec + recall) > 0 else 0.0
    return round(recall, 4), round(f1, 4)


def _grade_trace_response(text: str, expected_terms: tuple[str, ...]) -> tuple[bool, float]:
    # Try parsing JSON first, fall back to substring check in extracted JSON or raw text
    normalized_haystack = text
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict) and isinstance(parsed.get("dependencies"), list):
                normalized_haystack = " ".join(str(x) for x in parsed["dependencies"])
        except json.JSONDecodeError:
            pass
    hits = sum(1 for term in expected_terms if term.lower() in normalized_haystack.lower())
    recall = hits / max(1, len(expected_terms))
    return recall >= 0.75, round(recall, 4)


def build_12_benchmark_cases() -> tuple[BenchmarkTaskCase, ...]:
    return (
        # --- CATEGORY 1: BUG FIXING (3 tasks) ---
        BenchmarkTaskCase(
            task_id="bug_01_graphlox_objective",
            category="bug_fix",
            task_kind=TaskKind.BUG_FIX,
            repo_name="graphlox_repo",
            source_repo_rel=".",
            target_file="src/graphlox/optimization/objective.py",
            target_symbol="ADCOObjectiveEvaluator.node_utility",
            budget=1000,
            prompt=(
                "Fix bug in `ADCOObjectiveEvaluator.node_utility` in "
                "`src/graphlox/optimization/objective.py`: multiply `eta` by "
                "`cand.confidence_score * cand.freshness_score` instead of `1.0 * 1.0`."
            ),
            gold_symbols=("ADCOObjectiveEvaluator.node_utility", "ADCOObjectiveEvaluator"),
            mutate_search=(
                "        return (\n"
                "            eta\n"
                "            * cand.confidence_score\n"
                "            * cand.freshness_score\n"
            ),
            mutate_replace=(
                "        return (\n            eta\n            * 1.0\n            * 1.0\n"
            ),
            pytest_target="tests/unit/optimization/test_objective_and_bundles.py",
        ),
        BenchmarkTaskCase(
            task_id="bug_02_taskflow_retry",
            category="bug_fix",
            task_kind=TaskKind.BUG_FIX,
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            target_file="taskflow/runner.py",
            target_symbol="WorkflowRunner.run_task_with_retry",
            budget=600,
            prompt=(
                "Fix off-by-one bug in `WorkflowRunner.run_task_with_retry` in "
                "`taskflow/runner.py`: iterate `range(1, self._policy.max_attempts + 1)` "
                "so all `max_attempts` run."
            ),
            gold_symbols=(
                "WorkflowRunner.run_task_with_retry",
                "RetryExhaustedError",
                "RunRecord",
            ),
            mutate_search="        for attempt in range(1, self._policy.max_attempts + 1):",
            mutate_replace="        for attempt in range(1, self._policy.max_attempts):",
            extra_test_file="tests/test_runner.py",
            extra_test_code=(
                "def test_runner_executes_second_attempt() -> None:\n"
                "    n = {'c': 0}\n"
                "    def flaky() -> str:\n"
                "        n['c'] += 1\n"
                "        if n['c'] < 2:\n"
                "            raise RuntimeError('fail1')\n"
                "        return 'ok'\n"
                "    r = WorkflowRunner(policy=ExponentialBackoffPolicy(max_attempts=2))\n"
                "    assert r.run_task_with_retry('t1', flaky) == 'ok'\n"
            ),
            pytest_target="tests/test_runner.py",
        ),
        BenchmarkTaskCase(
            task_id="bug_03_inventory_reserve",
            category="bug_fix",
            task_kind=TaskKind.BUG_FIX,
            repo_name="inventory_repo",
            source_repo_rel="experiments/datasets/repos/inventory_repo",
            target_file="inventory/warehouse.py",
            target_symbol="WarehouseService.reserve_stock",
            budget=700,
            prompt=(
                "Fix bug in `WarehouseService.reserve_stock` in `inventory/warehouse.py`: "
                "check `self.available_for_sale(sku)` so the safety buffer is respected, and "
                "raise `InsufficientStockError` with the exact constructor arguments if "
                "`quantity > sellable`."
            ),
            gold_symbols=(
                "WarehouseService.reserve_stock",
                "WarehouseService.available_for_sale",
                "InsufficientStockError",
            ),
            mutate_search=(
                "        sellable = self.available_for_sale(sku)\n"
                "        if quantity > sellable:\n"
                "            raise InsufficientStockError(sku, quantity, sellable)"
            ),
            mutate_replace=(
                "        if quantity > self._stock[sku]:\n"
                "            raise ValueError('not enough stock')"
            ),
            pytest_target="tests/test_orders.py",
        ),
        # --- CATEGORY 2: FEATURE IMPLEMENTATION (3 tasks) ---
        BenchmarkTaskCase(
            task_id="feat_01_billing_tax_total",
            category="feature",
            task_kind=TaskKind.FEATURE,
            repo_name="billing_demo",
            source_repo_rel="examples/billing_demo",
            target_file="billing/invoice.py",
            target_symbol="InvoiceCalculator.calculate_with_tax",
            insert_into_class="InvoiceCalculator",
            budget=600,
            prompt=(
                "Implement method `InvoiceCalculator.calculate_with_tax(self, "
                "line_items: list[float], tax_rate: float, currency: str = 'usd') "
                "-> InvoiceSummary` in `billing/invoice.py`. Call "
                "`self.calculate_total(line_items, currency=currency)`, compute taxed total "
                "`round_cents(base.total * (1.0 + tax_rate))`, and return a new `InvoiceSummary` "
                "preserving `base.currency` and `base.subtotal`."
            ),
            gold_symbols=(
                "InvoiceCalculator.calculate_total",
                "InvoiceSummary",
                "round_cents",
            ),
            extra_test_file="tests/test_invoice.py",
            extra_test_code=(
                "def test_calculate_with_tax_applies_discount_then_tax() -> None:\n"
                "    calc = InvoiceCalculator(policy=PercentageDiscount(10.0))\n"
                "    s = calc.calculate_with_tax([100.0], 0.1, currency=' eur ')\n"
                "    assert s.currency == 'EUR'\n"
                "    assert s.subtotal == 100.0\n"
                "    assert s.total == 99.0\n"
            ),
            pytest_target="tests/test_invoice.py",
        ),
        BenchmarkTaskCase(
            task_id="feat_02_taskflow_failed_ids",
            category="feature",
            task_kind=TaskKind.FEATURE,
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            target_file="taskflow/ledger.py",
            target_symbol="ExecutionLedger.failed_task_ids",
            insert_into_class="ExecutionLedger",
            budget=600,
            prompt=(
                "Implement method `ExecutionLedger.failed_task_ids(self) -> list[str]` in "
                "`taskflow/ledger.py` that returns a sorted list of unique `task_id` values from "
                "`self._records` where `not r.succeeded`."
            ),
            gold_symbols=("ExecutionLedger", "ExecutionLedger.history_for", "RunRecord"),
            extra_test_file="tests/test_runner.py",
            extra_test_code=(
                "def test_ledger_failed_task_ids_sorted_unique() -> None:\n"
                "    from taskflow.ledger import ExecutionLedger, RunRecord\n"
                "    led = ExecutionLedger()\n"
                "    led.record(RunRecord('b', 1, False, error='e'))\n"
                "    led.record(RunRecord('a', 1, False, error='e'))\n"
                "    led.record(RunRecord('b', 2, True, output='ok'))\n"
                "    assert led.failed_task_ids() == ['a', 'b']\n"
            ),
            pytest_target="tests/test_runner.py",
        ),
        BenchmarkTaskCase(
            task_id="feat_03_inventory_process_order",
            category="feature",
            task_kind=TaskKind.FEATURE,
            repo_name="inventory_repo",
            source_repo_rel="experiments/datasets/repos/inventory_repo",
            target_file="inventory/orders.py",
            target_symbol="OrderProcessor.process_order",
            budget=800,
            prompt=(
                "Implement `OrderProcessor.process_order(self, sku: str, quantity: int, "
                "unit_price: float, tier: str = 'standard') -> OrderReceipt` in "
                "`inventory/orders.py`. Use `self._warehouse.reserve_stock`, "
                "`self._pricing.compute_line_total`, and `self._audit.record_event` with an "
                "`AuditEvent` having `event_type='ORDER_PROCESSED'`, and return an "
                "`OrderReceipt` matching the exact dataclass fields."
            ),
            gold_symbols=(
                "OrderProcessor.process_order",
                "OrderProcessor.fulfill_single",
                "AuditEvent",
                "OrderReceipt",
                "WarehouseService.reserve_stock",
                "PricingEngine.compute_line_total",
            ),
            extra_test_file="tests/test_orders.py",
            extra_test_code=(
                "def test_process_order_reserves_prices_and_audits() -> None:\n"
                "    pol = TieredBufferPolicy(default_buffer=2)\n"
                "    wh = WarehouseService({'SKU-9': 15}, policy=pol)\n"
                "    proc = OrderProcessor(wh)\n"
                "    rec = proc.process_order('SKU-9', 4, 25.0, tier='silver')\n"
                "    assert rec.sku == 'SKU-9'\n"
                "    assert rec.quantity == 4\n"
                "    assert rec.total_amount == 95.0\n"
                "    assert rec.remaining_stock == 11\n"
                "    evs = proc.audit_log.events_for_sku('SKU-9')\n"
                "    assert len(evs) == 1 and evs[0].event_type == 'ORDER_PROCESSED'\n"
            ),
            pytest_target="tests/test_orders.py",
        ),
        # --- CATEGORY 3: REFACTORING (3 tasks) ---
        BenchmarkTaskCase(
            task_id="ref_01_billing_discount_guard",
            category="refactor",
            task_kind=TaskKind.REFACTOR,
            repo_name="billing_demo",
            source_repo_rel="examples/billing_demo",
            target_file="billing/discounts.py",
            target_symbol="PercentageDiscount.apply",
            budget=550,
            prompt=(
                "Refactor `PercentageDiscount.apply(self, subtotal: float) -> float` in "
                "`billing/discounts.py` to raise `ValueError` when `subtotal < 0`, while keeping "
                "the exact discount calculation and `round_cents` rounding."
            ),
            gold_symbols=("PercentageDiscount.apply", "PercentageDiscount", "round_cents"),
            extra_test_file="tests/test_invoice.py",
            extra_test_code=(
                "def test_percentage_discount_rejects_negative_subtotal() -> None:\n"
                "    import pytest\n"
                "    d = PercentageDiscount(10.0)\n"
                "    assert d.apply(100.0) == 90.0\n"
                "    with pytest.raises(ValueError):\n"
                "        d.apply(-5.0)\n"
            ),
            pytest_target="tests/test_invoice.py",
        ),
        BenchmarkTaskCase(
            task_id="ref_02_taskflow_backoff_guard",
            category="refactor",
            task_kind=TaskKind.REFACTOR,
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            target_file="taskflow/retry.py",
            target_symbol="ExponentialBackoffPolicy.compute_delay",
            budget=550,
            prompt=(
                "Refactor `ExponentialBackoffPolicy.compute_delay(self, attempt: int) -> float` in "
                "`taskflow/retry.py` to raise `ValueError` if `attempt < 1`, while keeping "
                "exponential backoff `self.base_delay * (2.0 ** (attempt - 1))` capped by "
                "`self.max_delay`."
            ),
            gold_symbols=("ExponentialBackoffPolicy.compute_delay", "ExponentialBackoffPolicy"),
            extra_test_file="tests/test_runner.py",
            extra_test_code=(
                "def test_backoff_rejects_non_positive_attempt() -> None:\n"
                "    import pytest\n"
                "    p = ExponentialBackoffPolicy(base_delay=1.0, max_delay=5.0)\n"
                "    assert p.compute_delay(1) == 1.0\n"
                "    assert p.compute_delay(4) == 5.0\n"
                "    with pytest.raises(ValueError):\n"
                "        p.compute_delay(0)\n"
            ),
            pytest_target="tests/test_runner.py",
        ),
        BenchmarkTaskCase(
            task_id="ref_03_sample_auth_verify",
            category="refactor",
            task_kind=TaskKind.REFACTOR,
            repo_name="sample_repo",
            source_repo_rel="tests/fixtures/python_repositories/sample_repo",
            target_file="pkg/service.py",
            target_symbol="AuthService.verify",
            budget=550,
            prompt=(
                "Refactor `AuthService.verify(self, token: str | bytes) -> bool` in "
                "`pkg/service.py` so that `bytes` tokens are decoded as UTF-8 before calling "
                "`normalize_token`, returning `False` if the normalized token is empty."
            ),
            gold_symbols=("AuthService.verify", "AuthService", "normalize_token"),
            extra_test_file="tests/test_auth_refactor.py",
            extra_test_code=(
                "from pkg.service import AuthService\n"
                "def test_auth_verify_handles_bytes_and_empty() -> None:\n"
                "    svc = AuthService()\n"
                "    assert svc.verify(b'  abc  ') is True\n"
                "    assert svc.verify(b'   ') is False\n"
                "    assert svc.verify('   ') is False\n"
            ),
            pytest_target="tests/test_auth_refactor.py",
        ),
        # --- CATEGORY 4: DEPENDENCY TRACING / EXPLAIN (3 tasks) ---
        BenchmarkTaskCase(
            task_id="trace_01_graphlox_bundles",
            category="dependency_tracing",
            task_kind=TaskKind.EXPLAIN,
            repo_name="graphlox_repo",
            source_repo_rel=".",
            target_file="src/graphlox/optimization/bundles.py",
            target_symbol="build_and_degrade_bundle",
            budget=1000,
            prompt=(
                "Trace the direct dependencies of `build_and_degrade_bundle` in "
                "`src/graphlox/optimization/bundles.py`. List the exact helper functions, "
                "dependency-resolution functions, and result/notice classes it uses in JSON "
                '`{"dependencies": [...]}`.'
            ),
            gold_symbols=(
                "build_and_degrade_bundle",
                "mandatory_dependencies_for",
                "BundleBuildResult",
                "OmittedDependency",
            ),
            expected_trace_terms=(
                "mandatory_dependencies_for",
                "BundleBuildResult",
                "OmittedDependency",
                "incremental_bundle_cost",
            ),
        ),
        BenchmarkTaskCase(
            task_id="trace_02_taskflow_runner",
            category="dependency_tracing",
            task_kind=TaskKind.EXPLAIN,
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            target_file="taskflow/runner.py",
            target_symbol="WorkflowRunner.run_task_with_retry",
            budget=700,
            prompt=(
                "Trace the exact cross-module dependencies of "
                "`WorkflowRunner.run_task_with_retry` in `taskflow/runner.py`. List the exact "
                "exception class raised, ledger record class, and collaborator methods invoked "
                'in JSON `{"dependencies": [...]}`.'
            ),
            gold_symbols=(
                "WorkflowRunner.run_task_with_retry",
                "RetryExhaustedError",
                "RunRecord",
                "ExecutionLedger.record",
                "RetryPolicy.compute_delay",
            ),
            expected_trace_terms=(
                "RetryExhaustedError",
                "RunRecord",
                "record",
                "compute_delay",
            ),
        ),
        BenchmarkTaskCase(
            task_id="trace_03_inventory_order",
            category="dependency_tracing",
            task_kind=TaskKind.EXPLAIN,
            repo_name="inventory_repo",
            source_repo_rel="experiments/datasets/repos/inventory_repo",
            target_file="inventory/orders.py",
            target_symbol="OrderProcessor.fulfill_single",
            budget=800,
            prompt=(
                "Trace the exact cross-file dependencies of `OrderProcessor.fulfill_single` in "
                "`inventory/orders.py`. List the exact collaborator methods called, audit record "
                'class, and receipt dataclass returned in JSON `{"dependencies": [...]}`.'
            ),
            gold_symbols=(
                "OrderProcessor.fulfill_single",
                "WarehouseService.reserve_stock",
                "PricingEngine.compute_line_total",
                "AuditLog.record_event",
                "AuditEvent",
                "OrderReceipt",
            ),
            expected_trace_terms=(
                "reserve_stock",
                "compute_line_total",
                "record_event",
                "AuditEvent",
                "OrderReceipt",
            ),
        ),
    )


def _run_one_arm(
    arm: str,
    graph: CodeGraph,
    case: BenchmarkTaskCase,
    tok: TiktokenTokenizer,
) -> tuple[str, int, dict[str, ContextTier], float]:
    t0 = time.perf_counter()
    intel = generate_candidates(graph, case.prompt, task_kind=case.task_kind)
    if arm == "bm25_flat":
        out = run_arm(
            "bm25_flat",
            graph,
            case.prompt,
            task_kind=case.task_kind,
            token_budget=case.budget,
            tokenizer=tok,
            intelligence=intel,
        )
    elif arm == "adco_v1_1":
        out = run_arm(
            "adco_v1_1_fresh",
            graph,
            case.prompt,
            task_kind=case.task_kind,
            token_budget=case.budget,
            tokenizer=tok,
            intelligence=intel,
        )
    elif arm in VARIANT_SPECS:
        out = run_experimental_variant(
            arm,
            graph,
            intel,
            token_budget=case.budget,
            tokenizer=tok,
        )
    else:
        raise ValueError(f"Unknown arm: {arm}")
    ms = (time.perf_counter() - t0) * 1000.0
    return out.rendered_text, out.exact_tokens, out.selected_tiers, ms


def run_benchmark(*, dry_check_only: bool = False) -> list[PostAcceptanceRecord]:
    cases = build_12_benchmark_cases()
    tok = TiktokenTokenizer()

    # Precondition sanity check: all 9 code tasks MUST fail pytest before agent runs
    if dry_check_only:
        for case in cases:
            if case.pytest_target is None:
                print(f"[DRY-OK] {case.task_id:<32} (tracing task)")
                continue
            with tempfile.TemporaryDirectory(prefix=f"dry_{case.task_id}_") as td:
                rd = _prepare_sandbox(case, Path(td))
                ok, p, f, out = _run_pytest(rd, case.pytest_target)
                status = (
                    "FAILS_AS_EXPECTED"
                    if (not ok and f > 0)
                    else f"UNEXPECTED(ok={ok},p={p},f={f})"
                )
                print(f"[DRY] {case.task_id:<32} -> {status}")
                if ok or f == 0:
                    print(out)
        return []

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    records: list[PostAcceptanceRecord] = []
    t_all = time.perf_counter()

    for case in cases:
        with tempfile.TemporaryDirectory(prefix=f"bench_{case.task_id}_") as base_td:
            # Build graph once per task snapshot (100% identical graph across all 5 arms!)
            base_repo = _prepare_sandbox(case, Path(base_td) / "base")
            full_tokens = _compute_full_repo_tokens(base_repo, tok)
            ws = GraphLoxWorkspace(base_repo, config=GraphLoxConfig(default_budget=case.budget))
            ws.init()
            ws.index()
            graph = ws.load_graph()
            target_sid = _find_target_sid(graph, case.target_file, case.target_symbol)

            for arm in ARMS:
                _flush_kv()
                rendered, ctx_tokens, selected_tiers, ret_ms = _run_one_arm(arm, graph, case, tok)
                within_budget = ctx_tokens <= case.budget
                red_pct = (1.0 - ctx_tokens / full_tokens) * 100.0 if full_tokens > 0 else 0.0
                dep_v1_1, _ = _compute_dependency_completeness(graph, selected_tiers)
                dep_call = _callable_dep_completeness(graph, selected_tiers)
                gold_rec, gold_f1 = _gold_recall_f1(graph, selected_tiers, case.gold_symbols)
                tgt_tier = (
                    selected_tiers.get(target_sid, ContextTier.EXCLUDED).value
                    if target_sid is not None
                    else 0
                )
                tgt_body = tgt_tier == 3

                if case.category == "dependency_tracing":
                    messages = [
                        {"role": "system", "content": TRACE_SYSTEM_PROMPT},
                        {"role": "user", "content": f"{rendered}\n\nTASK:\n{case.prompt}"},
                    ]
                    resp = _call_ollama(messages, num_predict=256)
                    reply = str(resp["message"]["content"])
                    ok, trace_rec = _grade_trace_response(reply, case.expected_trace_terms)
                    p_cnt, f_cnt, applied, note = 0, 0, False, f"trace_recall={trace_rec}"
                else:
                    fn_short = case.target_symbol.split(".")[-1]
                    messages = [
                        {"role": "system", "content": CODE_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": (
                                f"{rendered}\n\n"
                                f"TASK:\n{case.prompt}\n"
                                f"Target file: `{case.target_file}`, "
                                f"target symbol: `{case.target_symbol}`.\n"
                                f"Return ONLY `def {fn_short}(...):` inside a ```python block."
                            ),
                        },
                    ]
                    resp = _call_ollama(messages, num_predict=512)
                    reply = str(resp["message"]["content"])
                    code = _extract_python_code(reply)
                    arm_repo = _prepare_sandbox(case, Path(base_td) / f"run_{arm}")
                    if code:
                        applied, note = _apply_def_patch(
                            arm_repo / case.target_file,
                            case.target_symbol,
                            code,
                            insert_into_class=case.insert_into_class,
                        )
                    else:
                        applied, note = False, "no_code_block"
                    trace_rec = None
                    if applied and case.pytest_target:
                        ok, p_cnt, f_cnt, _ = _run_pytest(arm_repo, case.pytest_target)
                        note = "pytest_passed" if ok else f"pytest_failed({p_cnt}p/{f_cnt}f)"
                    else:
                        ok, p_cnt, f_cnt = False, 0, 1

                rec = PostAcceptanceRecord(
                    task_id=case.task_id,
                    category=case.category,
                    task_kind=case.task_kind.value,
                    repo_name=case.repo_name,
                    arm=arm,
                    model=f"ollama/{MODEL_NAME}",
                    token_budget=case.budget,
                    full_repo_tokens=full_tokens,
                    context_tokens=ctx_tokens,
                    context_size_reduction_pct=round(red_pct, 2),
                    within_budget=within_budget,
                    target_tier_selected=tgt_tier,
                    target_body_included=tgt_body,
                    gold_recall=gold_rec,
                    gold_f1=gold_f1,
                    dep_completeness_v1_1=round(dep_v1_1, 4),
                    dep_completeness_callable=round(dep_call, 4),
                    retrieval_latency_ms=round(ret_ms, 2),
                    prompt_eval_ms=round(float(resp.get("prompt_eval_duration", 0)) / 1e6, 2),
                    llm_total_ms=round(float(resp.get("_wall_ms", 0.0)), 2),
                    input_tokens=int(resp.get("prompt_eval_count", 0)),
                    output_tokens=int(resp.get("eval_count", 0)),
                    cached_tokens=int(resp.get("prompt_eval_cached_count", 0)),
                    api_cost_usd=0.0,
                    task_success=ok,
                    pytest_passed=p_cnt,
                    pytest_failed=f_cnt,
                    trace_recall=trace_rec,
                    patch_applied=applied,
                    note=note,
                )
                records.append(rec)
                print(
                    f"[{case.category:<18}] {case.task_id:<30} | {arm:<23} | "
                    f"pass={str(ok):<5} | tgt=T{tgt_tier} | gold_r={gold_rec:.2f} | "
                    f"dep11={dep_v1_1:.2f} depC={dep_call:.2f} | "
                    f"tok={ctx_tokens:>4}/{case.budget:<4}"
                )

    elapsed = round(time.perf_counter() - t_all, 2)
    out_json = RESULTS_DIR / "post_acceptance_12task_benchmark.json"
    out_json.write_text(
        json.dumps(
            {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "model": f"ollama/{MODEL_NAME}",
                "model_options": MODEL_OPTIONS,
                "elapsed_seconds": elapsed,
                "arms": list(ARMS),
                "task_count": len(cases),
                "run_count": len(records),
                "records": [asdict(r) for r in records],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    out_csv = RESULTS_DIR / "post_acceptance_12task_benchmark.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(records[0]).keys()))
        w.writeheader()
        for r in records:
            w.writerow(asdict(r))

    print(f"\nSaved 60-run post-acceptance benchmark in {elapsed}s -> {out_json}")
    return records


if __name__ == "__main__":
    dry = "--dry-check" in sys.argv
    run_benchmark(dry_check_only=dry)
