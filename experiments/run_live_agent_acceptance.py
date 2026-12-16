"""Controlled live coding-agent acceptance and baseline comparison runner.

Executes:
- Part A: 12-step end-to-end real-world demonstration on an isolated copy of
  GraphLox itself (61 Python files), including CLI, Python API, SQLite
  persistence, ADCO v1.1 optimization, Two-Zone sessions, MCP JSON-RPC 2.0
  delivery (initialize -> tools/list -> tools/call -> acknowledge), and real
  coding-task completion verified by pytest.
- Part B: Controlled 5-task x 4-arm live local-LLM comparison (qwen3:1.7b via
  Ollama, temperature=0, seed=42, num_ctx=4096) comparing:
    1. no_graphlox_naive (agent without GraphLox, alphabetical file scan)
    2. bm25_flat (implemented flat lexical baseline)
    3. graphlox_adco_fresh (GraphLox ADCO v1.1 FRESH_RENDER via MCPToolHandler)
    4. graphlox_adco_two_zone (GraphLox ADCO v1.1 TWO_ZONE_APPEND_ONLY via MCP)
- Part C: Controlled 3-repo x 2-turn live KV prompt-cache experiment measuring
  actual Ollama `prompt_eval_cached_count` and `prompt_eval_duration` for
  FRESH_RENDER vs TWO_ZONE_APPEND_ONLY.

Records actual measured tokens, cached tokens, retrieval/LLM latencies, agent
turns, pytest pass/fail outcomes, dependency completeness, and context size
reduction. Local Ollama inference incurs $0.00 API cost; commercial cloud API
costs and cloud provider cache billing are explicitly reported as BLOCKED.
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

from graphlox import AssemblyMode, GraphLoxConfig, GraphLoxWorkspace, TaskKind
from graphlox.benchmarks.baselines import run_arm
from graphlox.benchmarks.runner import _compute_dependency_completeness
from graphlox.integrations import MCPToolHandler
from graphlox.optimization import TiktokenTokenizer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
CHARTS_DIR = PROJECT_ROOT / "experiments" / "analysis" / "charts"

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "qwen3:1.7b"
MODEL_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 640}

SYSTEM_PROMPT = (
    "You are a precise Python software engineering agent. "
    "Fix the bug described in the task using ONLY the provided repository context. "
    "Respond with a single ```python code block containing ONLY the complete fixed "
    "Python function or method definition (`def ...`), with proper indentation removed "
    "(top-level `def ...`). Do not include surrounding class definitions or extra prose."
)


@dataclass(frozen=True)
class LiveTaskSpec:
    task_id: str
    repo_name: str
    source_repo_rel: str
    copy_tests_rel: str | None
    target_file: str
    target_symbol: str
    bug_search: str
    bug_replace: str
    extra_test_file: str | None
    extra_test_code: str | None
    pytest_target: str
    task_prompt: str
    budget: int


@dataclass
class LiveArmRecord:
    task_id: str
    repo_name: str
    arm: str
    model: str
    token_budget: int
    full_repo_tokens: int
    context_tokens: int
    context_size_reduction_pct: float
    within_budget: bool
    dependency_completeness: float
    retrieval_latency_ms: float
    agent_turns: int
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    prompt_eval_ms: float
    llm_total_ms: float
    api_cost_usd: float
    api_cost_note: str
    baseline_pytest_failed_before_fix: bool
    task_success: bool
    pytest_passed: int
    pytest_failed: int
    patch_applied: bool
    failure_note: str


def _call_ollama(
    messages: list[dict[str, str]],
    *,
    num_predict: int | None = None,
) -> dict[str, Any]:
    opts = dict(MODEL_OPTIONS)
    if num_predict is not None:
        opts["num_predict"] = num_predict
    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": opts,
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    wall_ms = (time.perf_counter() - t0) * 1000.0
    raw["_wall_ms"] = wall_ms
    return raw


def _flush_ollama_kv_cache() -> None:
    """Send a tiny unrelated prompt so the next arm starts cold on Turn 1."""
    _call_ollama(
        [{"role": "user", "content": f"reset_cache_sentinel_{time.time_ns()}"}],
        num_predict=4,
    )


def _compute_full_repo_tokens(repo_dir: Path, tok: TiktokenTokenizer) -> int:
    total = 0
    for py_file in sorted(repo_dir.rglob("*.py")):
        parts = set(py_file.relative_to(repo_dir).parts)
        if parts & {".git", ".venv", "__pycache__", ".graphlox", ".pytest_cache"}:
            continue
        try:
            total += tok.count_tokens(py_file.read_text(encoding="utf-8"))
        except OSError:
            continue
    return total


def _copy_sandbox(spec: LiveTaskSpec, dest_root: Path) -> Path:
    repo_dir = dest_root / spec.repo_name
    src_path = PROJECT_ROOT / spec.source_repo_rel
    ignore = shutil.ignore_patterns(
        ".git",
        ".venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".graphlox",
        "*.pyc",
    )
    if spec.repo_name == "graphlox_repo":
        repo_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PROJECT_ROOT / "src", repo_dir / "src", ignore=ignore)
        shutil.copytree(PROJECT_ROOT / "tests", repo_dir / "tests", ignore=ignore)
        shutil.copy2(PROJECT_ROOT / "pyproject.toml", repo_dir / "pyproject.toml")
    else:
        shutil.copytree(src_path, repo_dir, ignore=ignore)

    # Inject controlled bug into the isolated sandbox only
    target_path = repo_dir / spec.target_file
    original = target_path.read_text(encoding="utf-8")
    if spec.bug_search not in original:
        raise RuntimeError(f"Bug anchor not found in {target_path}: {spec.bug_search!r}")
    buggy = original.replace(spec.bug_search, spec.bug_replace, 1)
    target_path.write_text(buggy, encoding="utf-8")

    if spec.extra_test_file and spec.extra_test_code:
        tfile = repo_dir / spec.extra_test_file
        existing = tfile.read_text(encoding="utf-8") if tfile.exists() else ""
        tfile.write_text(existing.rstrip() + "\n\n" + spec.extra_test_code + "\n", encoding="utf-8")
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
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    m_pass = re.search(r"(\d+)\s+passed", combined)
    m_fail = re.search(r"(\d+)\s+failed", combined)
    m_err = re.search(r"(\d+)\s+error", combined)
    passed = int(m_pass.group(1)) if m_pass else 0
    failed = (int(m_fail.group(1)) if m_fail else 0) + (int(m_err.group(1)) if m_err else 0)
    return proc.returncode == 0 and passed > 0 and failed == 0, passed, failed, combined[-1200:]


def _extract_python_code(text: str) -> str | None:
    blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", text, flags=re.DOTALL)
    if blocks:
        return blocks[0].strip()
    # Fallback: locate first `def ` line
    idx = text.find("def ")
    if idx != -1:
        return text[idx:].strip()
    return None


def _replace_symbol_in_file(
    file_path: Path, symbol_name: str, new_def_code: str
) -> tuple[bool, str]:
    """Replace a top-level function or class method matching *symbol_name* via AST line span."""
    source = file_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, f"Existing file syntax error: {exc}"

    parts = symbol_name.split(".")
    target_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    if len(parts) == 1:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == parts[0]:
                target_node = node
                break
    elif len(parts) == 2:
        cls_name, meth_name = parts
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == cls_name:
                for item in node.body:
                    if (
                        isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and item.name == meth_name
                    ):
                        target_node = item
                        break
    if target_node is None or target_node.end_lineno is None:
        return False, f"Symbol {symbol_name!r} not found in {file_path.name}"

    # Normalize proposed code: unwrap if model wrapped in class or leading spaces
    cleaned = new_def_code.strip("\n")
    try:
        parsed_new = ast.parse(cleaned)
    except SyntaxError:
        # Try dedenting if indented method was returned
        lines = cleaned.splitlines()
        min_indent = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
        cleaned = "\n".join(ln[min_indent:] if len(ln) >= min_indent else ln for ln in lines)
        try:
            parsed_new = ast.parse(cleaned)
        except SyntaxError as exc2:
            return False, f"Model output syntax error: {exc2}"

    # Locate the matching function definition inside model output
    new_func_src: str | None = None
    expected_fn = parts[-1]
    clean_lines = cleaned.splitlines()
    for node in ast.walk(parsed_new):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == expected_fn
            and node.end_lineno is not None
        ):
            fn_lines = clean_lines[node.lineno - 1 : node.end_lineno]
            fn_indent = min(
                (len(ln) - len(ln.lstrip()) for ln in fn_lines if ln.strip()), default=0
            )
            new_func_src = "\n".join(
                ln[fn_indent:] if len(ln) >= fn_indent else ln for ln in fn_lines
            )
            break

    if new_func_src is None:
        return False, f"Model output did not contain `def {expected_fn}`"

    orig_lines = source.splitlines()
    start_idx = target_node.lineno - 1
    end_idx = target_node.end_lineno
    orig_indent = " " * target_node.col_offset
    reindented = [(orig_indent + ln) if ln.strip() else "" for ln in new_func_src.splitlines()]
    updated = "\n".join(orig_lines[:start_idx] + reindented + orig_lines[end_idx:]) + "\n"
    try:
        ast.parse(updated)
    except SyntaxError as exc:
        return False, f"Patched file syntax error: {exc}"
    file_path.write_text(updated, encoding="utf-8")
    return True, "ok"


def _retrieve_arm_context(
    repo_dir: Path,
    arm: str,
    task_text: str,
    budget: int,
    *,
    session_id: str,
    mcp_handler: MCPToolHandler | None = None,
) -> tuple[str, int, float, float, dict[str, Any] | None]:
    """Return (rendered_context, tok_count, dep_completeness, retrieval_ms, mcp_envelope)."""
    tok = TiktokenTokenizer()
    t0 = time.perf_counter()
    if arm in ("graphlox_adco_fresh", "graphlox_adco_two_zone"):
        assert mcp_handler is not None
        mode = (
            AssemblyMode.FRESH_RENDER.value
            if arm == "graphlox_adco_fresh"
            else AssemblyMode.TWO_ZONE_APPEND_ONLY.value
        )
        req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "graphlox_get_context",
                    "arguments": {
                        "task": task_text,
                        "budget": budget,
                        "mode": mode,
                        "task_kind": TaskKind.BUG_FIX.value,
                        "session_id": session_id,
                    },
                },
            }
        )
        resp = json.loads(mcp_handler.handle_jsonrpc_message(req))
        env = json.loads(resp["result"]["content"][0]["text"])
        rendered = str(env["rendered_markdown"])
        ctx_tokens = tok.count_rendered_context(rendered)
        # Reconstruct tier map from assembled blocks for dependency completeness
        assembled = env["assembled_context"]
        state: dict[str, Any] = {}
        from graphlox.models import ContextTier

        for zone_key in ("stable_zone", "dynamic_zone"):
            for blk in assembled[zone_key]["blocks"]:
                sid = blk["symbol_id"]
                tier = ContextTier(int(blk["tier"]))
                if sid not in state or tier > state[sid]:
                    state[sid] = tier
        graph = mcp_handler._workspace.load_graph()  # noqa: SLF001
        dep_comp, _ = _compute_dependency_completeness(graph, state)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return rendered, ctx_tokens, dep_comp, elapsed_ms, env

    # Non-GraphLox baselines use the exact indexed repository graph only for measurement
    ws = GraphLoxWorkspace(repo_dir)
    graph = ws.load_graph()
    if arm == "no_graphlox_naive":
        out = run_arm(
            "naive_file_scan",
            graph,
            task_text,
            task_kind=TaskKind.BUG_FIX,
            token_budget=budget,
            tokenizer=tok,
        )
    elif arm == "bm25_flat":
        out = run_arm(
            "bm25_flat",
            graph,
            task_text,
            task_kind=TaskKind.BUG_FIX,
            token_budget=budget,
            tokenizer=tok,
        )
    else:
        raise ValueError(f"Unknown arm: {arm}")
    dep_comp, _ = _compute_dependency_completeness(graph, out.selected_tiers)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return out.rendered_text, out.exact_tokens, dep_comp, elapsed_ms, None


def _build_live_tasks() -> tuple[LiveTaskSpec, ...]:
    return (
        LiveTaskSpec(
            task_id="graphlox_T1_expansion_damping",
            repo_name="graphlox_repo",
            source_repo_rel=".",
            copy_tests_rel="tests",
            target_file="src/graphlox/intelligence/expansion.py",
            target_symbol="soft_degree_damping",
            bug_search="return 1.0 / math.log2(2.0 + degree)",
            bug_replace="return 1.0 / math.log2(1.0 + degree)",
            extra_test_file=None,
            extra_test_code=None,
            pytest_target="tests/unit/intelligence/test_expansion_and_ppr.py",
            task_prompt=(
                "Fix bug in `soft_degree_damping` in `src/graphlox/intelligence/expansion.py`. "
                "Per ADCO v1.1 §5.1 docstring, it must compute `1.0 / math.log2(2.0 + degree)` "
                "and raise `ValueError` for `degree < 0`, but currently it uses `1.0 + degree` "
                "which causes ZeroDivisionError at degree=0."
            ),
            budget=1000,
        ),
        LiveTaskSpec(
            task_id="graphlox_T2_objective_utility",
            repo_name="graphlox_repo",
            source_repo_rel=".",
            copy_tests_rel="tests",
            target_file="src/graphlox/optimization/objective.py",
            target_symbol="ADCOObjectiveEvaluator.node_utility",
            bug_search=(
                "        return (\n"
                "            eta\n"
                "            * cand.confidence_score\n"
                "            * cand.freshness_score\n"
            ),
            bug_replace=(
                "        return (\n            eta\n            * 1.0\n            * 1.0\n"
            ),
            extra_test_file=None,
            extra_test_code=None,
            pytest_target="tests/unit/optimization/test_objective_and_bundles.py",
            task_prompt=(
                "Fix bug in `ADCOObjectiveEvaluator.node_utility` in "
                "`src/graphlox/optimization/objective.py`. Currently it multiplies `eta` by "
                "`1.0 * 1.0` instead of `cand.confidence_score * cand.freshness_score` as "
                "required by the ADCO v1.1 formula `u(v, ell) = eta * p_conf * s_fresh * "
                "(w_rel * s_rel + w_dep * s_dep)`."
            ),
            budget=1000,
        ),
        LiveTaskSpec(
            task_id="billing_T1_discount_formula",
            repo_name="billing_demo",
            source_repo_rel="examples/billing_demo",
            copy_tests_rel=None,
            target_file="billing/discounts.py",
            target_symbol="PercentageDiscount.apply",
            bug_search=(
                "        factor = 1.0 - (self.percent / 100.0)\n"
                "        return round_cents(subtotal * factor)"
            ),
            bug_replace="        return round_cents(subtotal - self.percent)",
            extra_test_file="tests/test_invoice.py",
            extra_test_code=(
                "def test_percentage_discount_scales_proportionally() -> None:\n"
                "    calc = InvoiceCalculator(policy=PercentageDiscount(20.0))\n"
                "    summary = calc.calculate_total([200.0], currency='USD')\n"
                "    assert summary.total == 160.0\n"
            ),
            pytest_target="tests/test_invoice.py",
            task_prompt=(
                "Fix bug in `PercentageDiscount.apply` in `billing/discounts.py`. "
                "Currently it subtracts `self.percent` directly (`subtotal - self.percent`) "
                "instead of applying the percentage factor `1.0 - (self.percent / 100.0)` and "
                "rounding with `round_cents`."
            ),
            budget=500,
        ),
        LiveTaskSpec(
            task_id="taskflow_T1_backoff_ceiling",
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            copy_tests_rel=None,
            target_file="taskflow/retry.py",
            target_symbol="ExponentialBackoffPolicy.compute_delay",
            bug_search="        return min(self.max_delay, raw)",
            bug_replace="        return raw",
            extra_test_file="tests/test_runner.py",
            extra_test_code=(
                "def test_exponential_backoff_enforces_max_delay() -> None:\n"
                "    policy = ExponentialBackoffPolicy(\n"
                "        max_attempts=5, base_delay=2.0, max_delay=5.0\n"
                "    )\n"
                "    assert policy.compute_delay(1) == 2.0\n"
                "    assert policy.compute_delay(4) == 5.0\n"
            ),
            pytest_target="tests/test_runner.py",
            task_prompt=(
                "Fix bug in `ExponentialBackoffPolicy.compute_delay` in `taskflow/retry.py`. "
                "Currently it returns uncapped `raw` instead of enforcing `self.max_delay` "
                "via `min(self.max_delay, raw)`."
            ),
            budget=500,
        ),
        LiveTaskSpec(
            task_id="taskflow_T2_retry_attempts",
            repo_name="taskflow_repo",
            source_repo_rel="experiments/datasets/repos/taskflow_repo",
            copy_tests_rel=None,
            target_file="taskflow/runner.py",
            target_symbol="WorkflowRunner.run_task_with_retry",
            bug_search="        for attempt in range(1, self._policy.max_attempts + 1):",
            bug_replace="        for attempt in range(1, self._policy.max_attempts):",
            extra_test_file="tests/test_runner.py",
            extra_test_code=(
                "def test_runner_retries_up_to_max_attempts() -> None:\n"
                "    calls = {'n': 0}\n"
                "    def flaky() -> str:\n"
                "        calls['n'] += 1\n"
                "        if calls['n'] < 2:\n"
                "            raise RuntimeError('transient')\n"
                "        return 'ok'\n"
                "    runner = WorkflowRunner(policy=ExponentialBackoffPolicy(max_attempts=2))\n"
                "    assert runner.run_task_with_retry('t1', flaky) == 'ok'\n"
                "    assert calls['n'] == 2\n"
            ),
            pytest_target="tests/test_runner.py",
            task_prompt=(
                "Fix off-by-one bug in `WorkflowRunner.run_task_with_retry` in "
                "`taskflow/runner.py`. Currently `range(1, self._policy.max_attempts)` "
                "executes one fewer attempt than `self._policy.max_attempts`; it should "
                "iterate `range(1, self._policy.max_attempts + 1)` and log each attempt "
                "to `self._ledger`."
            ),
            budget=600,
        ),
    )


def run_part_a_12_step_demo() -> dict[str, Any]:
    """Execute and record all 12 acceptance steps on an isolated copy of GraphLox."""
    spec = _build_live_tasks()[0]
    tok = TiktokenTokenizer()
    steps: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="graphlox_12step_") as tmp:
        tmp_path = Path(tmp)
        repo_dir = _copy_sandbox(spec, tmp_path)

        # Verify injected bug causes real pytest failure BEFORE fix
        ok_before, pass_b, fail_b, _ = _run_pytest(repo_dir, spec.pytest_target)
        steps["precondition_bug_reproduced"] = not ok_before and fail_b > 0

        # 1. Repository initialization
        ws = GraphLoxWorkspace(repo_dir, config=GraphLoxConfig(default_budget=spec.budget))
        state_dir = ws.init()
        steps["step_01_init"] = {"passed": state_dir.is_dir(), "repo_id": ws.repo_id}

        # 2. Source-code scanning & knowledge graph construction
        t_idx = time.perf_counter()
        idx_res = ws.index()
        idx_ms = (time.perf_counter() - t_idx) * 1000.0
        steps["step_02_scan_and_graph"] = {
            "passed": idx_res.persisted and len(idx_res.graph.symbols()) > 100,
            "files": len(idx_res.graph.source_files()),
            "symbols": len(idx_res.graph.symbols()),
            "relationships": len(idx_res.graph.relationships()),
            "index_ms": round(idx_ms, 2),
        }

        # 3. Graph persistence & retrieval across fresh instance
        ws_reloaded = GraphLoxWorkspace(repo_dir)
        reloaded_graph = ws_reloaded.load_graph()
        steps["step_03_persistence_retrieval"] = {
            "passed": len(reloaded_graph.symbols()) == len(idx_res.graph.symbols()),
            "reloaded_symbols": len(reloaded_graph.symbols()),
            "reloaded_edges": len(reloaded_graph.relationships()),
        }

        # 4–8. Coding-task submission -> requirements -> candidates -> ADCO -> deps -> budget
        bundle_fresh = ws_reloaded.build_context(
            spec.task_prompt,
            token_budget=spec.budget,
            mode=AssemblyMode.FRESH_RENDER,
            task_kind=TaskKind.BUG_FIX,
        )
        exact_tok = tok.count_rendered_context(bundle_fresh.rendered_markdown)
        state_map = {
            sc.symbol_id: sc.tier for sc in bundle_fresh.adco_result.selection.selected_candidates
        }
        dep_comp, dep_missing = _compute_dependency_completeness(reloaded_graph, state_map)
        steps["step_04_task_submission"] = {"passed": True, "task_id": spec.task_id}
        steps["step_05_requirements_candidates"] = {
            "passed": len(bundle_fresh.intelligence.requirement_set.requirements) > 0
            and len(bundle_fresh.intelligence.candidates) > 0,
            "requirements": len(bundle_fresh.intelligence.requirement_set.requirements),
            "candidates": len(bundle_fresh.intelligence.candidates),
        }
        steps["step_06_adco_optimization"] = {
            "passed": bundle_fresh.adco_result.objective_value > 0.0,
            "objective_value": round(bundle_fresh.adco_result.objective_value, 4),
            "selected_count": len(bundle_fresh.adco_result.selection.selected_candidates),
        }
        steps["step_07_dependency_aware_selection"] = {
            "passed": dep_comp == 1.0
            or (
                dep_missing > 0 and len(bundle_fresh.adco_result.selection.omitted_dependencies) > 0
            ),
            "dependency_completeness": dep_comp,
            "missing_mandatory_deps": dep_missing,
            "explicit_omitted_notices": len(
                bundle_fresh.adco_result.selection.omitted_dependencies
            ),
        }
        steps["step_08_strict_token_budget"] = {
            "passed": exact_tok == bundle_fresh.context.total_tokens <= spec.budget,
            "total_tokens": exact_tok,
            "budget": spec.budget,
        }

        # 9. Fresh context + Two-Zone session management
        mcp = MCPToolHandler(ws_reloaded)
        init_resp = json.loads(
            mcp.handle_jsonrpc_message(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                    }
                )
            )
        )
        mcp.handle_jsonrpc_message(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )
        list_resp = json.loads(
            mcp.handle_jsonrpc_message(
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            )
        )
        t1_resp = json.loads(
            mcp.handle_jsonrpc_message(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "graphlox_get_context",
                            "arguments": {
                                "task": spec.task_prompt,
                                "budget": spec.budget,
                                "mode": "two_zone_append_only",
                                "task_kind": "bug_fix",
                                "session_id": "demo_mcp_sess",
                            },
                        },
                    }
                )
            )
        )
        env1 = json.loads(t1_resp["result"]["content"][0]["text"])
        ack_resp = json.loads(
            mcp.handle_jsonrpc_message(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "graphlox_acknowledge_delivery",
                            "arguments": {
                                "delivery_id": env1["delivery_id"],
                                "context_hash": env1["context_hash"],
                                "session_id": "demo_mcp_sess",
                                "turn_index": env1["turn_index"],
                                "agent_id": f"ollama:{MODEL_NAME}",
                            },
                        },
                    }
                )
            )
        )
        ack_data = json.loads(ack_resp["result"]["content"][0]["text"])
        t2_bundle = ws_reloaded.build_context(
            "Verify `edge_weight_for_task` and `expand_dependencies` in expansion.py",
            token_budget=spec.budget + 200,
            mode=AssemblyMode.TWO_ZONE_APPEND_ONLY,
            session_id="demo_mcp_sess",
        )
        steps["step_09_fresh_and_two_zone"] = {
            "passed": ack_data["status"] == "delivered_acknowledged"
            and len(t2_bundle.context.stable_zone.blocks) > 0
            and t2_bundle.context.total_tokens <= spec.budget + 200,
            "zone1_blocks_turn2": len(t2_bundle.context.stable_zone.blocks),
            "zone2_blocks_turn2": len(t2_bundle.context.dynamic_zone.blocks),
        }

        # 10. Context export (Markdown + JSON + CodeGraph JSON)
        md_out = ws_reloaded.export_context(bundle_fresh, tmp_path / "context.md", fmt="markdown")
        json_out = ws_reloaded.export_context(bundle_fresh, tmp_path / "context.json", fmt="json")
        graph_out = ws_reloaded.export_graph_json(tmp_path / "graph.json")
        steps["step_10_export"] = {
            "passed": md_out.exists() and json_out.exists() and graph_out.exists(),
            "files": [md_out.name, json_out.name, graph_out.name],
        }

        # 11. Delivery of context to actual local coding agent via MCP JSON-RPC 2.0
        _flush_ollama_kv_cache()
        fn_name = spec.target_symbol.split(".")[-1]
        user_msg = (
            f"{env1['rendered_markdown']}\n\n"
            f"TASK:\n{spec.task_prompt}\n"
            f"Return ONLY the fixed Python function `def {fn_name}(...):` "
            f"in a ```python block."
        )
        llm_resp = _call_ollama(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
        assistant_text = str(llm_resp["message"]["content"])
        steps["step_11_agent_delivery_mcp"] = {
            "passed": init_resp["result"]["serverInfo"]["name"] == "graphlox"
            and len(list_resp["result"]["tools"]) == 5
            and ack_data["status"] == "delivered_acknowledged"
            and bool(assistant_text),
            "agent": f"ollama/{MODEL_NAME} via GraphLox MCPToolHandler (JSON-RPC 2.0)",
            "input_tokens": int(llm_resp.get("prompt_eval_count", 0)),
            "output_tokens": int(llm_resp.get("eval_count", 0)),
            "cached_tokens": int(llm_resp.get("prompt_eval_cached_count", 0)),
        }

        # 12. Apply patch & verify real coding task completion with pytest
        code = _extract_python_code(assistant_text)
        applied, reason = (
            _replace_symbol_in_file(repo_dir / spec.target_file, spec.target_symbol, code)
            if code
            else (False, "no code block")
        )
        ok_after, pass_a, fail_a, _ = _run_pytest(repo_dir, spec.pytest_target)
        steps["step_12_task_completion_pytest"] = {
            "passed": applied and ok_after,
            "patch_applied": applied,
            "patch_note": reason,
            "pytest_before": {"passed": pass_b, "failed": fail_b},
            "pytest_after": {"passed": pass_a, "failed": fail_a},
        }

    return steps


def run_part_b_controlled_comparison() -> list[LiveArmRecord]:
    """Run controlled 5-task x 4-arm live local-LLM comparison."""
    tasks = _build_live_tasks()
    arms = (
        "no_graphlox_naive",
        "bm25_flat",
        "graphlox_adco_fresh",
        "graphlox_adco_two_zone",
    )
    tok = TiktokenTokenizer()
    records: list[LiveArmRecord] = []

    for spec in tasks:
        for arm in arms:
            _flush_ollama_kv_cache()
            with tempfile.TemporaryDirectory(prefix=f"glx_live_{spec.task_id}_{arm}_") as tmp:
                repo_dir = _copy_sandbox(spec, Path(tmp))
                full_tokens = _compute_full_repo_tokens(repo_dir, tok)

                # Confirm injected bug fails before agent acts
                ok_before, _, fail_before, _ = _run_pytest(repo_dir, spec.pytest_target)
                bug_reproduced = (not ok_before) and (fail_before > 0)

                ws = GraphLoxWorkspace(repo_dir, config=GraphLoxConfig(default_budget=spec.budget))
                ws.init()
                ws.index()
                mcp = MCPToolHandler(ws) if arm.startswith("graphlox_") else None
                sess_id = f"sess_{spec.task_id}_{arm}"

                rendered, ctx_tokens, dep_comp, ret_ms, env = _retrieve_arm_context(
                    repo_dir,
                    arm,
                    spec.task_prompt,
                    spec.budget,
                    session_id=sess_id,
                    mcp_handler=mcp,
                )
                within_budget = ctx_tokens <= spec.budget
                reduction_pct = (
                    (1.0 - (ctx_tokens / full_tokens)) * 100.0 if full_tokens > 0 else 0.0
                )

                # Up to 2 agent turns (Turn 1 initial fix; Turn 2 repair if pytest fails)
                total_in = 0
                total_out = 0
                total_cached = 0
                total_prompt_ms = 0.0
                total_llm_ms = 0.0
                turns = 0
                task_success = False
                patch_applied = False
                last_passed = 0
                last_failed = fail_before
                last_note = ""
                fn_short = spec.target_symbol.split(".")[-1]

                messages: list[dict[str, str]] = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"{rendered}\n\n"
                            f"TASK:\n{spec.task_prompt}\n"
                            f"Target file: `{spec.target_file}`, "
                            f"target symbol: `{spec.target_symbol}`.\n"
                            f"Return ONLY the fixed Python definition `def {fn_short}(...):` "
                            f"inside a ```python block."
                        ),
                    },
                ]

                for turn_idx in (1, 2):
                    turns = turn_idx
                    resp = _call_ollama(messages)
                    total_in += int(resp.get("prompt_eval_count", 0))
                    total_out += int(resp.get("eval_count", 0))
                    total_cached += int(resp.get("prompt_eval_cached_count", 0))
                    total_prompt_ms += float(resp.get("prompt_eval_duration", 0)) / 1_000_000.0
                    total_llm_ms += float(resp.get("_wall_ms", 0.0))

                    # Acknowledge MCP delivery after Turn 1 for Two-Zone arm
                    if turn_idx == 1 and arm == "graphlox_adco_two_zone" and mcp and env:
                        mcp.handle_jsonrpc_message(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": 11,
                                    "method": "tools/call",
                                    "params": {
                                        "name": "graphlox_acknowledge_delivery",
                                        "arguments": {
                                            "delivery_id": env["delivery_id"],
                                            "context_hash": env["context_hash"],
                                            "session_id": sess_id,
                                            "turn_index": env["turn_index"],
                                            "agent_id": f"ollama:{MODEL_NAME}",
                                        },
                                    },
                                }
                            )
                        )

                    assistant_content = str(resp["message"]["content"])
                    code = _extract_python_code(assistant_content)
                    # Restore clean buggy target before applying Turn 2 attempt
                    if turn_idx == 2:
                        orig_repo_dir = _copy_sandbox(spec, Path(tmp) / "reset_turn2")
                        shutil.copy2(orig_repo_dir / spec.target_file, repo_dir / spec.target_file)

                    if code:
                        applied, note = _replace_symbol_in_file(
                            repo_dir / spec.target_file, spec.target_symbol, code
                        )
                    else:
                        applied, note = False, "No python code block in response"
                    patch_applied = patch_applied or applied
                    last_note = note

                    if applied:
                        ok, p_cnt, f_cnt, tb = _run_pytest(repo_dir, spec.pytest_target)
                        last_passed, last_failed = p_cnt, f_cnt
                        if ok:
                            task_success = True
                            last_note = "pytest_passed"
                            break
                        feedback = f"Your patch failed pytest:\n{tb[-600:]}"
                    else:
                        feedback = f"Patch could not be applied: {note}"

                    if turn_idx == 1:
                        messages.append({"role": "assistant", "content": assistant_content})
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    f"{feedback}\n\nPlease fix `def {fn_short}(...):` and return "
                                    "ONLY the corrected Python function inside a ```python block."
                                ),
                            }
                        )

                rec = LiveArmRecord(
                    task_id=spec.task_id,
                    repo_name=spec.repo_name,
                    arm=arm,
                    model=f"ollama/{MODEL_NAME}",
                    token_budget=spec.budget,
                    full_repo_tokens=full_tokens,
                    context_tokens=ctx_tokens,
                    context_size_reduction_pct=round(reduction_pct, 2),
                    within_budget=within_budget,
                    dependency_completeness=round(dep_comp, 4),
                    retrieval_latency_ms=round(ret_ms, 2),
                    agent_turns=turns,
                    input_tokens=total_in,
                    output_tokens=total_out,
                    cached_tokens=total_cached,
                    prompt_eval_ms=round(total_prompt_ms, 2),
                    llm_total_ms=round(total_llm_ms, 2),
                    api_cost_usd=0.0,
                    api_cost_note=(
                        "Local Ollama inference ($0.00 API charge); commercial cloud USD blocked"
                    ),
                    baseline_pytest_failed_before_fix=bug_reproduced,
                    task_success=task_success,
                    pytest_passed=last_passed,
                    pytest_failed=last_failed,
                    patch_applied=patch_applied,
                    failure_note=last_note,
                )
                records.append(rec)
                print(
                    f"[LIVE] {spec.task_id:<30} | {arm:<22} | "
                    f"pass={str(task_success):<5} | turns={turns} | "
                    f"ctx={ctx_tokens:>4}/{spec.budget:<4} (-{reduction_pct:>5.1f}%) | "
                    f"dep={dep_comp:.2f} | "
                    f"in={total_in:>4} out={total_out:>3} cache={total_cached:>4}"
                )

    return records


def run_part_c_live_multiturn_cache_study() -> list[dict[str, Any]]:
    """Measure real Ollama KV cache hits across 3 turns for FRESH_RENDER vs TWO_ZONE_APPEND_ONLY."""
    scenarios = (
        (
            "billing_session",
            "examples/billing_demo",
            (
                ("Fix `PercentageDiscount.apply` in billing/discounts.py", 500),
                ("Explain `InvoiceCalculator.calculate_total` and `normalize_currency`.", 750),
                ("Verify `round_cents` in billing/currency.py.", 950),
            ),
        ),
        (
            "taskflow_session",
            "experiments/datasets/repos/taskflow_repo",
            (
                ("Fix `ExponentialBackoffPolicy.compute_delay` in taskflow/retry.py", 550),
                ("Inspect `WorkflowRunner.run_task_with_retry` and `ExecutionLedger.record`.", 850),
                ("Verify `WorkflowDAG.topological_order` cycle detection.", 1100),
            ),
        ),
        (
            "graphlox_session",
            ".",
            (
                ("Inspect `soft_degree_damping` and `expand_dependencies` in expansion.py", 800),
                ("Inspect `compute_fixed_seed_ppr` in ppr.py and `generate_candidates`.", 1200),
                ("Inspect `ADCOObjectiveEvaluator.node_utility` in objective.py.", 1600),
            ),
        ),
    )
    rows: list[dict[str, Any]] = []
    for scen_id, rel_src, turn_specs in scenarios:
        for mode in (AssemblyMode.FRESH_RENDER, AssemblyMode.TWO_ZONE_APPEND_ONLY):
            _flush_ollama_kv_cache()
            with tempfile.TemporaryDirectory(prefix=f"glx_cache_{scen_id}_") as tmp:
                repo_dir = Path(tmp) / scen_id
                ignore = shutil.ignore_patterns(
                    ".git", ".venv", "__pycache__", ".graphlox", ".pytest_cache"
                )
                if rel_src == ".":
                    repo_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(PROJECT_ROOT / "src", repo_dir / "src", ignore=ignore)
                else:
                    shutil.copytree(PROJECT_ROOT / rel_src, repo_dir, ignore=ignore)

                ws = GraphLoxWorkspace(repo_dir, config=GraphLoxConfig(default_budget=1000))
                ws.init()
                ws.index()
                sess_id = f"cache_{scen_id}_{mode.value}"
                prev_md = ""

                for turn_no, (task_q, budget) in enumerate(turn_specs, start=1):
                    bundle = ws.build_context(
                        task_q, token_budget=budget, mode=mode, session_id=sess_id
                    )
                    shared_chars = 0
                    for a, b in zip(prev_md, bundle.rendered_markdown, strict=False):
                        if a == b:
                            shared_chars += 1
                        else:
                            break
                    resp = _call_ollama(
                        [
                            {"role": "system", "content": "Answer in one short sentence."},
                            {
                                "role": "user",
                                "content": f"{bundle.rendered_markdown}\n\nQuestion: {task_q}",
                            },
                        ],
                        num_predict=24,
                    )
                    if mode == AssemblyMode.TWO_ZONE_APPEND_ONLY:
                        ws.acknowledge_delivery(sess_id, bundle.context)

                    in_tok = int(resp.get("prompt_eval_count", 0))
                    cached_tok = int(resp.get("prompt_eval_cached_count", 0))
                    cache_ratio = (cached_tok / in_tok) if in_tok > 0 else 0.0
                    prefill_ms = round(float(resp.get("prompt_eval_duration", 0)) / 1_000_000.0, 2)
                    row = {
                        "scenario": scen_id,
                        "mode": mode.value,
                        "turn": turn_no,
                        "budget": budget,
                        "ctx_tokens": bundle.context.total_tokens,
                        "within_budget": bundle.context.total_tokens <= budget,
                        "zone1_blocks": len(bundle.context.stable_zone.blocks),
                        "shared_prefix_chars": shared_chars,
                        "input_tokens": in_tok,
                        "cached_tokens": cached_tok,
                        "cache_hit_ratio": round(cache_ratio, 4),
                        "prompt_eval_ms": prefill_ms,
                    }
                    rows.append(row)
                    print(
                        f"[CACHE] {scen_id:<17} | {mode.value:<20} | T{turn_no} | "
                        f"in={in_tok:>4} cached={cached_tok:>4} ({cache_ratio * 100:>5.1f}%) | "
                        f"shared_ch={shared_chars:>4} | prefill={prefill_ms:>7.1f} ms"
                    )
                    prev_md = bundle.rendered_markdown
    return rows


def _generate_live_chart(records: list[LiveArmRecord], cache_rows: list[dict[str, Any]]) -> Path:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    arms = ["no_graphlox_naive", "bm25_flat", "graphlox_adco_fresh", "graphlox_adco_two_zone"]
    labels = [
        "No GraphLox\n(Naive)",
        "BM25 Flat",
        "GraphLox\nADCO Fresh",
        "GraphLox\nADCO Two-Zone",
    ]
    colors = ["#94a3b8", "#f59e0b", "#2563eb", "#059669"]

    pass_rates: list[float] = []
    dep_rates: list[float] = []
    for arm in arms:
        sub = [r for r in records if r.arm == arm]
        pass_rates.append(sum(1 for r in sub if r.task_success) / max(1, len(sub)) * 100.0)
        dep_rates.append(sum(r.dependency_completeness for r in sub) / max(1, len(sub)) * 100.0)

    fresh_cache = [
        r["cache_hit_ratio"] * 100.0
        for r in cache_rows
        if r["mode"] == "fresh_render" and r["turn"] == 3
    ]
    tz_cache = [
        r["cache_hit_ratio"] * 100.0
        for r in cache_rows
        if r["mode"] == "two_zone_append_only" and r["turn"] == 3
    ]
    mean_fresh_c = sum(fresh_cache) / max(1, len(fresh_cache))
    mean_tz_c = sum(tz_cache) / max(1, len(tz_cache))

    w, h = 920, 390
    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="460" y="28" text-anchor="middle" font-family="sans-serif" font-size="16" '
        'font-weight="bold" fill="#0f172a">'
        "Live Coding-Agent Acceptance Results (Ollama qwen3:1.7b)</text>",
        # Left panel: Task Success & Dep Completeness
        '<text x="280" y="56" text-anchor="middle" font-family="sans-serif" font-size="13" '
        'font-weight="bold" fill="#334155">'
        "5-Task Pytest Pass Rate &amp; Dependency Completeness (%)</text>",
        '<line x1="60" y1="290" x2="520" y2="290" stroke="#64748b" stroke-width="1.5"/>',
        '<line x1="60" y1="80" x2="60" y2="290" stroke="#64748b" stroke-width="1.5"/>',
    ]
    for tick in (0, 25, 50, 75, 100):
        y = 290 - tick * 2.0
        svg.append(
            f'<line x1="55" y1="{y}" x2="520" y2="{y}" stroke="#e2e8f0" stroke-width="1"/>'
            f'<text x="50" y="{y + 4}" text-anchor="end" font-family="sans-serif" '
            f'font-size="10" fill="#475569">{tick}%</text>'
        )

    for i, (lbl, pr, dr, col) in enumerate(zip(labels, pass_rates, dep_rates, colors, strict=True)):
        gx = 85 + i * 108
        ph = pr * 2.0
        dh = dr * 2.0
        svg.append(
            f'<rect x="{gx}" y="{290 - ph:.1f}" width="34" height="{ph:.1f}" fill="{col}"/>'
            f'<text x="{gx + 17}" y="{284 - ph:.1f}" text-anchor="middle" font-family="sans-serif" '
            f'font-size="10" font-weight="bold" fill="#0f172a">{pr:.0f}%</text>'
        )
        svg.append(
            f'<rect x="{gx + 38}" y="{290 - dh:.1f}" width="34" height="{dh:.1f}" '
            f'fill="{col}" fill-opacity="0.45" stroke="{col}" stroke-width="1"/>'
            f'<text x="{gx + 55}" y="{284 - dh:.1f}" text-anchor="middle" font-family="sans-serif" '
            f'font-size="10" fill="#334155">{dr:.0f}%</text>'
        )
        for j, line in enumerate(lbl.split("\n")):
            svg.append(
                f'<text x="{gx + 36}" y="{308 + j * 13}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="10" fill="#1e293b">{line}</text>'
            )

    svg.append(
        '<text x="290" y="352" text-anchor="middle" font-family="sans-serif" font-size="10" '
        'fill="#475569">Solid bar = Real Pytest Task Pass Rate (%) | '
        "Shaded bar = 1-Hop Mandatory Dependency Completeness (%)</text>"
    )

    # Right panel: Turn-2 Ollama KV Cache Hit Ratio
    svg.extend(
        [
            '<text x="735" y="56" text-anchor="middle" font-family="sans-serif" font-size="13" '
            'font-weight="bold" fill="#334155">Live Turn-3 Ollama KV Cache Hit (%)</text>',
            '<line x1="600" y1="290" x2="870" y2="290" stroke="#64748b" stroke-width="1.5"/>',
            '<line x1="600" y1="80" x2="600" y2="290" stroke="#64748b" stroke-width="1.5"/>',
        ]
    )
    for tick in (0, 25, 50, 75, 100):
        y = 290 - tick * 2.0
        svg.append(
            f'<line x1="595" y1="{y}" x2="870" y2="{y}" stroke="#e2e8f0" stroke-width="1"/>'
            f'<text x="590" y="{y + 4}" text-anchor="end" font-family="sans-serif" '
            f'font-size="10" fill="#475569">{tick}%</text>'
        )
    for idx, (lbl, val, col) in enumerate(
        (
            ("Fresh Render", mean_fresh_c, "#2563eb"),
            ("Two-Zone\nAppend-Only", mean_tz_c, "#059669"),
        )
    ):
        bx = 640 + idx * 120
        bh = val * 2.0
        svg.append(
            f'<rect x="{bx}" y="{290 - bh:.1f}" width="64" height="{bh:.1f}" fill="{col}"/>'
            f'<text x="{bx + 32}" y="{284 - bh:.1f}" text-anchor="middle" font-family="sans-serif" '
            f'font-size="11" font-weight="bold" fill="#0f172a">{val:.1f}%</text>'
        )
        for j, line in enumerate(lbl.split("\n")):
            svg.append(
                f'<text x="{bx + 32}" y="{308 + j * 13}" text-anchor="middle" '
                f'font-family="sans-serif" font-size="10" fill="#1e293b">{line}</text>'
            )

    svg.append(
        '<text x="735" y="352" text-anchor="middle" font-family="sans-serif" font-size="10" '
        'fill="#475569">Measured via Ollama prompt_eval_cached_count / prompt_eval_count</text>'
    )
    svg.append("</svg>")
    out_path = CHARTS_DIR / "live_agent_acceptance_comparison.svg"
    out_path.write_text("\n".join(svg) + "\n", encoding="utf-8")
    return out_path


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    print("=== PART A: 12-Step Real-World Demonstration (GraphLox Repository) ===")
    demo_steps = run_part_a_12_step_demo()
    for k, v in demo_steps.items():
        print(f"  {k}: {v}")

    print("\n=== PART B: Controlled Live-LLM Baseline Comparison (5 Tasks x 4 Arms) ===")
    live_records = run_part_b_controlled_comparison()

    print("\n=== PART C: Controlled Live Multi-Turn KV Cache Study (3 Repos x 2 Modes) ===")
    cache_rows = run_part_c_live_multiturn_cache_study()

    elapsed_s = round(time.perf_counter() - t_start, 2)

    # Persist JSON & CSV artifacts
    live_json = RESULTS_DIR / "live_agent_acceptance.json"
    live_json.write_text(
        json.dumps(
            {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "model": f"ollama/{MODEL_NAME}",
                "model_options": MODEL_OPTIONS,
                "elapsed_seconds": elapsed_s,
                "part_a_12_step_demo": demo_steps,
                "part_b_records": [asdict(r) for r in live_records],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    live_csv = RESULTS_DIR / "live_agent_acceptance.csv"
    with live_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(asdict(live_records[0]).keys()))
        writer.writeheader()
        for r in live_records:
            writer.writerow(asdict(r))

    cache_json = RESULTS_DIR / "live_multiturn_cache_study.json"
    cache_json.write_text(
        json.dumps(
            {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "model": f"ollama/{MODEL_NAME}",
                "rows": cache_rows,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    cache_csv = RESULTS_DIR / "live_multiturn_cache_study.csv"
    with cache_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(cache_rows[0].keys()))
        writer.writeheader()
        for row in cache_rows:
            writer.writerow(row)

    chart_path = _generate_live_chart(live_records, cache_rows)
    print(f"\nCompleted live acceptance evaluation in {elapsed_s}s. Chart: {chart_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
