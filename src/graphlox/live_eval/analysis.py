"""Phase 4 Preregistered Statistical Analysis Pipeline (Spec 37 §§2–6).

Consumes authoritative ``LiveRunRecord`` JSONL logs produced by
:class:`graphlox.live_eval.store.LiveEvalResultStore`, validates against the
frozen dataset manifest (preserving exact ``manifest_sha256`` and
``records_sha256``), and executes the frozen statistical protocol:

- Robust JSONL ingestion with line-numbered validation errors, safe handling of
  ``retrieval=None`` and ``token_budget=null`` via cryptographic ``run_id``
  budget recovery, and explicit orphan-record reporting.
- Deterministic, line-order-invariant attempt selection preserving all attempts
  in audit outputs (earliest ``COMPLETED`` attempt under Spec 37 §4.2's
  single-pass protocol; latest failed attempt when no attempt completed).
- Intent-to-treat primary binary outcomes (retaining all ``N`` manifest tasks),
  separating recorded infrastructure failures, missing-from-records cells, and
  genuine coding-agent failures.
- Omnibus multi-arm Cochran's Q test across observed live core arms with
  explicit 4-arm completeness tracking.
- Primary 2-way Holm–Bonferroni binary endpoint family (P1 & P2 per budget),
  separate secondary & staged-ablation Holm–Bonferroni family, and paired
  Wilcoxon signed-rank + Cliff's delta on continuous ``tier2_complete_ratio``.
- Deterministic paired bootstrap 95% confidence intervals (default 10,000
  resamples, fixed seed ``42``).
- Automated evaluation of all 5 preregistered falsification criteria (Spec 37 §6)
  with strict incomplete-evidence protection (missing/``None`` cells never
  silently pass Gates 1 or 2).
- Strict null-safety: unavailable telemetry remains ``None`` (JSON ``null``),
  never imputed as ``0``; atomic persistence for JSON, CSV, and Markdown.
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import io
import json
import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from graphlox.benchmarks.v121_harness import V121_DEFAULT_BUDGETS, DatasetSplit
from graphlox.live_eval.dataset import ValidatedDatasetManifest, load_and_validate_manifest
from graphlox.live_eval.orchestrator import LIVE_CORE_ARMS, STAGED_LIVE_ABLATION_ARMS
from graphlox.live_eval.schema import DockerExecutionStatus, FailureCategory, RunStatus
from graphlox.live_eval.store import _atomic_write_text

ANALYSIS_SCHEMA_VERSION = "4.5.2"

_KNOWN_PROTOCOL_BUDGETS: frozenset[int] = frozenset(V121_DEFAULT_BUDGETS)
_ATTEMPT_NUM_RE = re.compile(r"_att(\d+)$", flags=re.IGNORECASE)
_BUDGET_TOKEN_RE = re.compile(r"(?:^|[_:\-])(?:[bB])?(\d+)(?:$|[_:\-])")

INFRASTRUCTURE_FAILURE_CATEGORIES: frozenset[str] = frozenset(
    {
        FailureCategory.PROVIDER_AUTH_ERROR.value,
        FailureCategory.PROVIDER_RATE_LIMITED.value,
        FailureCategory.PROVIDER_TIMEOUT.value,
        FailureCategory.PROVIDER_UNAVAILABLE.value,
        FailureCategory.DOCKER_UNAVAILABLE.value,
        FailureCategory.CONTAINER_STARTUP_FAILED.value,
        FailureCategory.SNAPSHOT_INTEGRITY_ERROR.value,
        FailureCategory.INFRASTRUCTURE_ERROR.value,
        "missing_from_records",
    }
)

AGENT_FAILURE_CATEGORIES: frozenset[str] = frozenset(
    {
        FailureCategory.AGENT_TEST_FAILED.value,
        FailureCategory.AGENT_PATCH_APPLY_FAILED.value,
        FailureCategory.AGENT_EMPTY_PATCH.value,
        FailureCategory.AGENT_TIMEOUT.value,
        FailureCategory.TEST_TIMEOUT.value,
    }
)


class JSONLValidationError(ValueError):
    """Raised when ``records.jsonl`` contains malformed JSON or invalid record structure."""


# ---------------------------------------------------------------------------
# Pure Statistical Primitives (Exact McNemar, Cochran's Q, Wilcoxon, Cliff's d,
# Holm-Bonferroni, Deterministic Paired Bootstrap)
# ---------------------------------------------------------------------------


def exact_mcnemar_test(
    baseline_bin: Sequence[int],
    candidate_bin: Sequence[int],
) -> dict[str, Any]:
    """Exact two-sided McNemar test over paired binary outcomes ``(0/1)``."""
    if len(baseline_bin) != len(candidate_bin):
        raise ValueError("Paired binary vectors must have equal length.")
    n = len(baseline_bin)
    n11 = n10 = n01 = n00 = 0
    for b_val, c_val in zip(baseline_bin, candidate_bin, strict=True):
        if b_val == 1 and c_val == 1:
            n11 += 1
        elif b_val == 0 and c_val == 1:
            n10 += 1  # candidate passed, baseline failed
        elif b_val == 1 and c_val == 0:
            n01 += 1  # baseline passed, candidate failed
        else:
            n00 += 1

    discordant = n10 + n01
    if discordant == 0:
        p_val = 1.0
    else:
        k = min(n10, n01)
        # Use log-space for huge discordant counts to avoid float overflow, exact integer for <=1022
        if discordant <= 1022:
            denom = float(1 << discordant)
            tail = sum(math.comb(discordant, i) for i in range(k + 1)) / denom
        else:
            log_denom = discordant * math.log(2.0)
            tail = sum(
                math.exp(
                    math.lgamma(discordant + 1)
                    - math.lgamma(i + 1)
                    - math.lgamma(discordant - i + 1)
                    - log_denom
                )
                for i in range(k + 1)
            )
        p_val = min(1.0, 2.0 * tail)

    rate_base = (n11 + n01) / n if n > 0 else None
    rate_cand = (n11 + n10) / n if n > 0 else None
    risk_diff = (
        (rate_cand - rate_base) if (rate_cand is not None and rate_base is not None) else None
    )
    return {
        "n_paired": n,
        "n11_both_pass": n11,
        "n10_cand_only_pass": n10,
        "n01_base_only_pass": n01,
        "n00_both_fail": n00,
        "baseline_rate": round(rate_base, 6) if rate_base is not None else None,
        "candidate_rate": round(rate_cand, 6) if rate_cand is not None else None,
        "risk_difference_cand_minus_base": round(risk_diff, 6) if risk_diff is not None else None,
        "p_value": p_val,
    }


def _chi2_sf(x: float, df: int) -> float:
    """Upper-tail survival probability ``P(Chi2(df) >= x)``."""
    if x <= 0.0 or df <= 0:
        return 1.0
    try:
        stats_mod = importlib.import_module("scipy.stats")
        return float(stats_mod.chi2.sf(x, df))
    except ImportError:
        pass
    # Exact closed forms for df = 1, 2, 3 (Phase 4 core has k=4 -> df=3)
    if df == 1:
        return math.erfc(math.sqrt(x / 2.0))
    if df == 2:
        return math.exp(-x / 2.0)
    if df == 3:
        return math.erfc(math.sqrt(x / 2.0)) + math.sqrt(2.0 * x / math.pi) * math.exp(-x / 2.0)
    # Wilson-Hilferty cube-root approximation fallback for df >= 4 without SciPy
    z = ((x / df) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * df))) / math.sqrt(2.0 / (9.0 * df))
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def cochrans_q_test(arm_vectors: Mapping[str, Sequence[int]]) -> dict[str, Any]:
    """Omnibus Cochran's Q test across ``k >= 2`` paired binary arms."""
    arms = list(arm_vectors.keys())
    k = len(arms)
    if k < 2:
        return {
            "arms": arms,
            "k": k,
            "n_tasks": 0,
            "q_statistic": None,
            "df": max(0, k - 1),
            "p_value": None,
        }
    n = len(arm_vectors[arms[0]])
    if n == 0 or any(len(arm_vectors[a]) != n for a in arms):
        raise ValueError("All arms in Cochran's Q must have identical non-empty lengths.")

    col_sums = [sum(int(v) for v in arm_vectors[a]) for a in arms]
    row_sums = [sum(int(arm_vectors[a][i]) for a in arms) for i in range(n)]
    mean_t = sum(col_sums) / k
    denom = k * sum(row_sums) - sum(r * r for r in row_sums)
    df = k - 1
    if denom == 0:
        q_stat = 0.0
        p_val = 1.0
    else:
        q_stat = (k * (k - 1) * sum((t - mean_t) ** 2 for t in col_sums)) / denom
        p_val = _chi2_sf(q_stat, df)
    return {
        "arms": arms,
        "k": k,
        "n_tasks": n,
        "q_statistic": round(q_stat, 6),
        "df": df,
        "p_value": p_val,
    }


def cliffs_delta(baseline_vals: Sequence[float], candidate_vals: Sequence[float]) -> float | None:
    """Compute exact Cliff's delta effect size ``(candidate vs baseline)`` in ``[-1, 1]``."""
    na = len(baseline_vals)
    nb = len(candidate_vals)
    if na == 0 or nb == 0:
        return None
    gt = 0
    lt = 0
    for c_val in candidate_vals:
        for b_val in baseline_vals:
            if c_val > b_val:
                gt += 1
            elif c_val < b_val:
                lt += 1
    return (gt - lt) / (na * nb)


def _wilcoxon_exact_untied_two_sided_pvalue(m: int, w_stat: int) -> float:
    """Exact two-sided Wilcoxon signed-rank p-value for ``m`` untied non-zero differences."""
    max_sum = m * (m + 1) // 2
    dp = [0] * (max_sum + 1)
    dp[0] = 1
    for rank in range(1, m + 1):
        for s in range(max_sum, rank - 1, -1):
            dp[s] += dp[s - rank]
    tail = sum(dp[: w_stat + 1]) / float(1 << m)
    return min(1.0, 2.0 * tail)


def _wilcoxon_pure_python(nonzero: Sequence[float]) -> tuple[float, float]:
    """Pure-Python two-sided Wilcoxon signed-rank calculation with tie handling.

    Uses exact dynamic programming when ``len(nonzero) <= 25`` and there are no
    magnitude ties; otherwise uses average tie ranks with the standard
    tie-adjusted asymptotic normal approximation.
    """
    m = len(nonzero)
    indexed = sorted(enumerate(nonzero), key=lambda kv: abs(kv[1]))
    ranks = [0.0] * m
    i = 0
    tie_term = 0.0
    has_ties = False
    while i < m:
        j = i + 1
        while j < m and abs(indexed[j][1]) == abs(indexed[i][1]):
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        for idx_k in range(i, j):
            ranks[indexed[idx_k][0]] = avg_rank
        t_cnt = j - i
        if t_cnt > 1:
            has_ties = True
            tie_term += t_cnt * (t_cnt * t_cnt - 1)
        i = j

    w_plus = sum(r for r, d in zip(ranks, nonzero, strict=True) if d > 0)
    w_minus = sum(r for r, d in zip(ranks, nonzero, strict=True) if d < 0)
    stat_val = min(w_plus, w_minus)

    if not has_ties and m <= 25:
        return stat_val, _wilcoxon_exact_untied_two_sided_pvalue(m, int(round(stat_val)))

    mean_w = m * (m + 1) / 4.0
    var_w = (m * (m + 1) * (2 * m + 1) - 0.5 * tie_term) / 24.0
    if var_w <= 0.0:
        return stat_val, 1.0
    z = abs(stat_val - mean_w) / math.sqrt(var_w)
    return stat_val, min(1.0, math.erfc(z / math.sqrt(2.0)))


def wilcoxon_signed_rank_test(
    baseline_vals: Sequence[float],
    candidate_vals: Sequence[float],
) -> dict[str, Any]:
    """Two-sided paired Wilcoxon signed-rank test on ``candidate - baseline``.

    Zero differences are excluded per ``zero_method="wilcox"`` and counted in
    ``ties``; magnitude ties receive average ranks.
    """
    if len(baseline_vals) != len(candidate_vals):
        raise ValueError("Paired continuous vectors must have equal length.")
    n = len(baseline_vals)
    diffs = [c - b for b, c in zip(baseline_vals, candidate_vals, strict=True)]
    nonzero = [d for d in diffs if d != 0.0]
    wins = sum(1 for d in diffs if d > 0.0)
    losses = sum(1 for d in diffs if d < 0.0)
    ties = n - wins - losses

    if not nonzero:
        return {
            "n_paired": n,
            "n_nonzero": 0,
            "wins": wins,
            "ties": ties,
            "losses": losses,
            "statistic": 0.0 if n > 0 else None,
            "p_value": 1.0 if n > 0 else None,
            "cliffs_delta": cliffs_delta(baseline_vals, candidate_vals),
            "backend": "trivial_all_zero_diffs",
        }

    stat_val: float
    p_val: float
    backend: str
    try:
        stats_mod = importlib.import_module("scipy.stats")
        res = stats_mod.wilcoxon(nonzero, zero_method="wilcox", alternative="two-sided")
        stat_val = float(res.statistic)
        p_val = float(res.pvalue)
        backend = "scipy"
    except ImportError:
        stat_val, p_val = _wilcoxon_pure_python(nonzero)
        backend = "pure_python_fallback"

    return {
        "n_paired": n,
        "n_nonzero": len(nonzero),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "statistic": round(stat_val, 6),
        "p_value": p_val,
        "cliffs_delta": cliffs_delta(baseline_vals, candidate_vals),
        "backend": backend,
    }


def holm_bonferroni_adjust(p_values: Sequence[float | None]) -> list[float | None]:
    """Step-down Holm–Bonferroni adjustment preserving ``None`` entries."""
    indexed = [(i, p) for i, p in enumerate(p_values) if p is not None]
    m = len(indexed)
    adjusted: list[float | None] = [None] * len(p_values)
    if m == 0:
        return adjusted
    indexed.sort(key=lambda pair: pair[1])
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        adj = min(1.0, (m - rank) * p)
        running_max = max(running_max, adj)
        adjusted[orig_idx] = running_max
    return adjusted


def paired_bootstrap_ci(
    baseline_vals: Sequence[float],
    candidate_vals: Sequence[float],
    *,
    n_resamples: int = 10_000,
    seed: int = 42,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Deterministic paired percentile bootstrap CI for ``mean(candidate - baseline)``."""
    if len(baseline_vals) != len(candidate_vals):
        raise ValueError("Paired vectors must have equal length.")
    if n_resamples < 1:
        raise ValueError(f"n_resamples must be >= 1, got {n_resamples}")
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    n = len(baseline_vals)
    if n == 0:
        return {
            "n_paired": 0,
            "mean_diff": None,
            "ci_low": None,
            "ci_high": None,
            "n_resamples": n_resamples,
            "seed": seed,
        }
    diffs = [float(c) - float(b) for b, c in zip(baseline_vals, candidate_vals, strict=True)]
    obs_mean = sum(diffs) / n
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_resamples):
        sample_sum = 0.0
        for _ in range(n):
            sample_sum += diffs[rng.randrange(n)]
        means.append(sample_sum / n)
    means.sort()
    lo_idx = max(0, min(n_resamples - 1, int(math.floor((alpha / 2.0) * n_resamples))))
    hi_idx = max(0, min(n_resamples - 1, int(math.floor((1.0 - alpha / 2.0) * n_resamples))))
    return {
        "n_paired": n,
        "mean_diff": round(obs_mean, 6),
        "ci_low": round(means[lo_idx], 6),
        "ci_high": round(means[hi_idx], 6),
        "n_resamples": n_resamples,
        "seed": seed,
    }


# ---------------------------------------------------------------------------
# Record Parsing, Budget Recovery, Deterministic Attempt Selection & Metrics
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NormalizedCellOutcome:
    """Normalized intent-to-treat outcome for one ``(task_id, arm, budget)`` cell."""

    task_id: str
    task_category: str
    arm: str
    budget: int
    present_in_records: bool
    is_missing_from_records: bool
    attempt_count: int
    selected_attempt_id: str | None
    attempt_audit: tuple[dict[str, Any], ...]
    run_status: str
    failure_category: str
    is_infrastructure_failure: bool
    is_recorded_infrastructure_failure: bool
    is_agent_failure: bool
    resolve_binary: int
    budget_compliant: bool | None
    solver_regime: str | None
    tier2_complete_ratio: float | None
    tier1_degraded_count: int | None
    omitted_dependency_count: int | None
    retrieval_latency_ms: float | None
    inference_latency_ms: float | None
    model_visible_context_tokens: int | None
    agent_turns: int | None
    agent_filesystem_read_tokens: int | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    billed_cost: float | None
    usage_drop: float | None
    file_precision: float | None
    file_recall: float | None
    file_f1: float | None
    symbol_precision: float | None
    symbol_recall: float | None
    symbol_f1: float | None
    symbol_prf_status: str


def _compute_set_prf(
    selected_items: Sequence[str] | None,
    expected_items: Sequence[str],
) -> tuple[float | None, float | None, float | None]:
    """Compute exact precision, recall, and F1 over evaluation-only expected items."""
    if selected_items is None or not expected_items:
        return None, None, None
    sel_set = set(selected_items)
    exp_set = set(expected_items)
    tp = len(sel_set & exp_set)
    prec = tp / len(sel_set) if sel_set else 0.0
    rec = tp / len(exp_set)
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return prec, rec, f1


def _orchestrator_run_id(experiment_id: str, task_id: str, arm: str, budget: int) -> str:
    """Recompute the exact deterministic ``run_id`` from ``orchestrator._make_run_id``."""
    raw = f"{experiment_id}:{task_id}:{arm}:{budget}"
    return f"run_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]}"


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _recover_record_budget(
    rec: Mapping[str, Any],
    candidate_budgets: Sequence[int],
) -> tuple[int | None, str]:
    """Determine authoritative ``token_budget`` for *rec* without ever inventing ``0``.

    Resolution priority:
    1. ``retrieval.token_budget`` when present and non-null.
    2. ``identity.token_budget`` when present and non-null.
    3. Cryptographic exact match against ``orchestrator._make_run_id`` over
       *candidate_budgets* (handles ``retrieval=None`` pre-retrieval failures).
    4. Explicit unambiguous budget token in ``identity.run_id`` / ``attempt_id``
       matching *candidate_budgets*.
    5. ``(None, "unrecoverable_budget")`` if genuinely unattributable.
    """
    ret = rec.get("retrieval")
    if isinstance(ret, Mapping) and ret.get("token_budget") is not None:
        raw_b = ret["token_budget"]
        if _is_positive_int(raw_b):
            return int(raw_b), "retrieval.token_budget"
        return None, "invalid_retrieval_token_budget"

    ident = rec.get("identity")
    if not isinstance(ident, Mapping):
        return None, "unrecoverable_budget"

    if ident.get("token_budget") is not None:
        raw_ib = ident["token_budget"]
        if _is_positive_int(raw_ib):
            return int(raw_ib), "identity.token_budget"
        return None, "invalid_identity_token_budget"

    exp_id = str(ident.get("experiment_id") or "")
    task_id = str(ident.get("task_id") or "")
    arm = str(ident.get("experiment_arm") or "")
    run_id = str(ident.get("run_id") or "")
    attempt_id = str(ident.get("attempt_id") or "")

    # 3. Exact cryptographic match against orchestrator._make_run_id
    if exp_id and task_id and arm and run_id:
        for b in candidate_budgets:
            if run_id == _orchestrator_run_id(exp_id, task_id, arm, b):
                return b, "recovered_from_run_id_hash"

    # 4. Unambiguous explicit token pattern in run_id or attempt_id
    cand_set = set(candidate_budgets)
    for id_text in (run_id, attempt_id):
        if not id_text:
            continue
        matched = sorted(
            {
                int(m.group(1))
                for m in _BUDGET_TOKEN_RE.finditer(id_text)
                if int(m.group(1)) in cand_set
            }
        )
        if len(matched) == 1:
            return matched[0], "recovered_from_id_pattern"

    return None, "unrecoverable_budget"


def _parse_iso_utc(ts_value: Any) -> float | None:
    if not isinstance(ts_value, str) or not ts_value.strip():
        return None
    s = ts_value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _extract_attempt_num(attempt_id: str | None) -> int | None:
    if not attempt_id:
        return None
    m = _ATTEMPT_NUM_RE.search(attempt_id)
    return int(m.group(1)) if m else None


def _canonical_record_digest(rec: Mapping[str, Any]) -> str:
    payload = json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _attempt_sort_key(rec: Mapping[str, Any]) -> tuple[int, float, int, int, str, str]:
    """Line-order-invariant chronological sort key for repeated attempts.

    Orders by:
    1. Valid ``reproducibility.execution_timestamp_utc`` ascending (missing last).
    2. Numeric ``_attNNN`` suffix in ``identity.attempt_id`` ascending (missing last).
    3. Lexicographical ``identity.attempt_id`` ascending.
    4. Canonical SHA-256 digest of the record (guarantees determinism even with
       missing timestamps and duplicate ``attempt_id``s).
    """
    repro = rec.get("reproducibility")
    ts_raw = repro.get("execution_timestamp_utc") if isinstance(repro, Mapping) else None
    ts_epoch = _parse_iso_utc(ts_raw)
    ident = rec.get("identity")
    att_id = str(ident.get("attempt_id") or "") if isinstance(ident, Mapping) else ""
    att_num = _extract_attempt_num(att_id)
    return (
        0 if ts_epoch is not None else 1,
        ts_epoch if ts_epoch is not None else 0.0,
        0 if att_num is not None else 1,
        att_num if att_num is not None else 0,
        att_id,
        _canonical_record_digest(rec),
    )


def _select_authoritative_attempt(
    attempts: Sequence[dict[str, Any]],
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...]]:
    """Select the authoritative attempt deterministically and build a full audit trail.

    Under Protocol 37 §4.2 (one deterministic pass per cell, retries only upon
    retryable infrastructure errors per ``orchestrator.py:377`` and
    ``store.py:116``):
    - Attempts are first sorted deterministically by :func:`_attempt_sort_key`
      (completely independent of JSONL line order).
    - If one or more attempts reached ``RunStatus.COMPLETED``, the **earliest**
      ``COMPLETED`` attempt is authoritative (prevents overwriting an original
      completed run with a later failed rerun or post-hoc rerun).
    - If no attempt reached ``RunStatus.COMPLETED``, the **latest** attempt is
      authoritative (final outcome of the retry sequence).
    - Every attempt is preserved in the returned ``attempt_audit`` tuple.
    """
    ordered = sorted(attempts, key=_attempt_sort_key)
    completed = [a for a in ordered if a.get("run_status") == RunStatus.COMPLETED.value]
    chosen = completed[0] if completed else ordered[-1]
    chosen_digest = _canonical_record_digest(chosen)

    audit: list[dict[str, Any]] = []
    marked_chosen = False
    for rec in ordered:
        ident_raw = rec.get("identity")
        ident: Mapping[str, Any] = ident_raw if isinstance(ident_raw, Mapping) else {}
        repro_raw = rec.get("reproducibility")
        repro: Mapping[str, Any] = repro_raw if isinstance(repro_raw, Mapping) else {}
        rec_digest = _canonical_record_digest(rec)
        is_selected = (not marked_chosen) and (rec_digest == chosen_digest)
        if is_selected:
            marked_chosen = True
        audit.append(
            {
                "attempt_id": ident.get("attempt_id"),
                "execution_timestamp_utc": repro.get("execution_timestamp_utc"),
                "run_status": rec.get("run_status"),
                "failure_category": rec.get("failure_category"),
                "record_sha256": rec_digest[:16],
                "selected_as_authoritative": is_selected,
            }
        )
    return chosen, tuple(audit)


def _normalize_cell(
    *,
    task_id: str,
    task_category: str,
    expected_files: Sequence[str],
    expected_symbols: Sequence[str],
    arm: str,
    budget: int,
    attempts: Sequence[dict[str, Any]],
) -> NormalizedCellOutcome:
    if not attempts:
        return NormalizedCellOutcome(
            task_id=task_id,
            task_category=task_category,
            arm=arm,
            budget=budget,
            present_in_records=False,
            is_missing_from_records=True,
            attempt_count=0,
            selected_attempt_id=None,
            attempt_audit=(),
            run_status="MISSING",
            failure_category="missing_from_records",
            is_infrastructure_failure=True,
            is_recorded_infrastructure_failure=False,
            is_agent_failure=False,
            resolve_binary=0,
            budget_compliant=None,
            solver_regime=None,
            tier2_complete_ratio=None,
            tier1_degraded_count=None,
            omitted_dependency_count=None,
            retrieval_latency_ms=None,
            inference_latency_ms=None,
            model_visible_context_tokens=None,
            agent_turns=None,
            agent_filesystem_read_tokens=None,
            input_tokens=None,
            output_tokens=None,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            billed_cost=None,
            usage_drop=None,
            file_precision=None,
            file_recall=None,
            file_f1=None,
            symbol_precision=None,
            symbol_recall=None,
            symbol_f1=None,
            symbol_prf_status="unavailable_missing_record",
        )

    rec, audit_trail = _select_authoritative_attempt(attempts)
    ident_raw = rec.get("identity")
    ident: Mapping[str, Any] = ident_raw if isinstance(ident_raw, Mapping) else {}
    run_status = str(rec.get("run_status", "UNKNOWN"))
    failure_cat = str(rec.get("failure_category", FailureCategory.NONE.value))
    ret_raw = rec.get("retrieval")
    ret: Mapping[str, Any] = ret_raw if isinstance(ret_raw, Mapping) else {}
    ag_raw = rec.get("agent")
    ag: Mapping[str, Any] = ag_raw if isinstance(ag_raw, Mapping) else {}
    usg_raw = rec.get("usage")
    usg: Mapping[str, Any] = usg_raw if isinstance(usg_raw, Mapping) else {}
    val_raw = rec.get("validation")
    val: Mapping[str, Any] = val_raw if isinstance(val_raw, Mapping) else {}

    resolved = (
        run_status == RunStatus.COMPLETED.value
        and val.get("docker_execution_status") == DockerExecutionStatus.PASSED.value
        and val.get("test_outcome") is True
    )
    is_infra = (
        failure_cat in INFRASTRUCTURE_FAILURE_CATEGORIES
        or run_status == RunStatus.INFRASTRUCTURE_ERROR.value
    )
    # Disjoint partition: infrastructure failure takes precedence over agent failure
    is_agent = (not resolved) and (not is_infra)

    # Evaluation-only file-level ContextBench PRF (None if retrieval missing!)
    if isinstance(ret_raw, Mapping) and isinstance(ret_raw.get("selected_files"), list):
        f_prec, f_rec, f_f1 = _compute_set_prf(ret_raw["selected_files"], expected_files)
    else:
        f_prec, f_rec, f_f1 = None, None, None

    # Evaluation-only symbol-level ContextBench PRF:
    # Only computable when human-readable symbol names are explicitly recorded;
    # standard schema v4.4a.1 stores opaque hashed `sym_<16hex>` IDs in selected_nodes,
    # so missing symbol names MUST remain None (never fabricated as 0.0).
    if not expected_symbols:
        s_prec, s_rec, s_f1, s_status = None, None, None, "unavailable_no_expected_symbols"
    elif isinstance(ret_raw, Mapping) and isinstance(ret_raw.get("selected_symbol_names"), list):
        s_prec, s_rec, s_f1 = _compute_set_prf(ret_raw["selected_symbol_names"], expected_symbols)
        s_status = "computed_from_selected_symbol_names"
    elif not isinstance(ret_raw, Mapping):
        s_prec, s_rec, s_f1, s_status = None, None, None, "unavailable_missing_retrieval"
    else:
        s_prec, s_rec, s_f1, s_status = (
            None,
            None,
            None,
            "unavailable_schema_records_hashed_symbol_ids_only",
        )

    sel_att_id = ident.get("attempt_id")
    return NormalizedCellOutcome(
        task_id=task_id,
        task_category=task_category,
        arm=arm,
        budget=budget,
        present_in_records=True,
        is_missing_from_records=False,
        attempt_count=len(attempts),
        selected_attempt_id=str(sel_att_id) if sel_att_id is not None else None,
        attempt_audit=audit_trail,
        run_status=run_status,
        failure_category=failure_cat,
        is_infrastructure_failure=is_infra,
        is_recorded_infrastructure_failure=is_infra,
        is_agent_failure=is_agent,
        resolve_binary=1 if resolved else 0,
        budget_compliant=(
            bool(ret["budget_compliant"]) if ret.get("budget_compliant") is not None else None
        ),
        solver_regime=str(ret["solver_regime"]) if ret.get("solver_regime") is not None else None,
        tier2_complete_ratio=(
            float(ret["tier2_complete_ratio"])
            if ret.get("tier2_complete_ratio") is not None
            else None
        ),
        tier1_degraded_count=(
            int(ret["tier1_degraded_count"])
            if ret.get("tier1_degraded_count") is not None
            else None
        ),
        omitted_dependency_count=(
            int(ret["omitted_dependency_count"])
            if ret.get("omitted_dependency_count") is not None
            else None
        ),
        retrieval_latency_ms=(
            float(ret["retrieval_latency_ms"])
            if ret.get("retrieval_latency_ms") is not None
            else None
        ),
        inference_latency_ms=(
            float(ag["inference_latency_ms"])
            if ag.get("inference_latency_ms") is not None
            else None
        ),
        model_visible_context_tokens=(
            int(ret["model_visible_context_tokens"])
            if ret.get("model_visible_context_tokens") is not None
            else None
        ),
        agent_turns=int(ag["agent_turns"]) if ag.get("agent_turns") is not None else None,
        agent_filesystem_read_tokens=(
            int(ag["filesystem_read_tokens"])
            if ag.get("filesystem_read_tokens") is not None
            else None
        ),
        input_tokens=int(usg["input_tokens"]) if usg.get("input_tokens") is not None else None,
        output_tokens=int(usg["output_tokens"]) if usg.get("output_tokens") is not None else None,
        cache_read_tokens=(
            int(usg["cache_read_tokens"]) if usg.get("cache_read_tokens") is not None else None
        ),
        cache_creation_tokens=(
            int(usg["cache_creation_tokens"])
            if usg.get("cache_creation_tokens") is not None
            else None
        ),
        billed_cost=float(usg["billed_cost"]) if usg.get("billed_cost") is not None else None,
        usage_drop=float(ag["usage_drop"]) if ag.get("usage_drop") is not None else None,
        file_precision=f_prec,
        file_recall=f_rec,
        file_f1=f_f1,
        symbol_precision=s_prec,
        symbol_recall=s_rec,
        symbol_f1=s_f1,
        symbol_prf_status=s_status,
    )


def _null_safe_mean(values: Sequence[float | int | None]) -> tuple[float | None, int]:
    present = [float(v) for v in values if v is not None]
    if not present:
        return None, 0
    return sum(present) / len(present), len(present)


def _null_safe_sum(values: Sequence[float | int | None]) -> tuple[float | None, int]:
    present = [float(v) for v in values if v is not None]
    if not present:
        return None, 0
    return sum(present), len(present)


def _paired_non_null(
    base_cells: Sequence[NormalizedCellOutcome],
    cand_cells: Sequence[NormalizedCellOutcome],
    attr: str,
) -> tuple[list[float], list[float]]:
    b_out: list[float] = []
    c_out: list[float] = []
    for bc, cc in zip(base_cells, cand_cells, strict=True):
        bv = getattr(bc, attr)
        cv = getattr(cc, attr)
        if bv is not None and cv is not None:
            b_out.append(float(bv))
            c_out.append(float(cv))
    return b_out, c_out


def _parse_and_validate_jsonl(
    *,
    raw_bytes: bytes,
    records_path: Path,
    error_policy: str,
) -> tuple[list[tuple[int, dict[str, Any]]], list[dict[str, Any]]]:
    """Parse JSONL lines with exact 1-based line numbers and structural validation."""
    if error_policy not in ("strict", "skip_invalid"):
        raise ValueError(
            f"Unsupported error_policy {error_policy!r}; expected 'strict' or 'skip_invalid'."
        )

    valid: list[tuple[int, dict[str, Any]]] = []
    invalid: list[dict[str, Any]] = []

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise JSONLValidationError(f"{records_path}: invalid UTF-8 encoding ({exc})") from exc

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            msg = f"{records_path}:{lineno}: malformed JSON ({exc.msg} at column {exc.colno})"
            if error_policy == "strict":
                raise JSONLValidationError(msg) from exc
            invalid.append({"line_number": lineno, "error_type": "malformed_json", "detail": msg})
            continue

        if not isinstance(parsed, dict):
            msg = (
                f"{records_path}:{lineno}: expected JSON object record, got {type(parsed).__name__}"
            )
            if error_policy == "strict":
                raise JSONLValidationError(msg)
            invalid.append(
                {"line_number": lineno, "error_type": "non_object_record", "detail": msg}
            )
            continue

        ident = parsed.get("identity")
        if not isinstance(ident, dict):
            msg = f"{records_path}:{lineno}: missing or non-object 'identity' field"
            if error_policy == "strict":
                raise JSONLValidationError(msg)
            invalid.append({"line_number": lineno, "error_type": "missing_identity", "detail": msg})
            continue

        tid = ident.get("task_id")
        arm = ident.get("experiment_arm")
        if not isinstance(tid, str) or not tid.strip():
            msg = f"{records_path}:{lineno}: missing or empty 'identity.task_id'"
            if error_policy == "strict":
                raise JSONLValidationError(msg)
            invalid.append({"line_number": lineno, "error_type": "missing_task_id", "detail": msg})
            continue
        if not isinstance(arm, str) or not arm.strip():
            msg = f"{records_path}:{lineno}: missing or empty 'identity.experiment_arm'"
            if error_policy == "strict":
                raise JSONLValidationError(msg)
            invalid.append(
                {"line_number": lineno, "error_type": "missing_experiment_arm", "detail": msg}
            )
            continue

        ret = parsed.get("retrieval")
        if ret is not None and not isinstance(ret, dict):
            msg = (
                f"{records_path}:{lineno}: 'retrieval' must be null or JSON object, "
                f"got {type(ret).__name__}"
            )
            if error_policy == "strict":
                raise JSONLValidationError(msg)
            invalid.append(
                {"line_number": lineno, "error_type": "invalid_retrieval_field", "detail": msg}
            )
            continue

        if isinstance(ret, dict) and ret.get("token_budget") is not None:
            tb = ret["token_budget"]
            if not _is_positive_int(tb):
                msg = (
                    f"{records_path}:{lineno}: invalid 'retrieval.token_budget' value {tb!r}; "
                    f"expected positive integer or null"
                )
                if error_policy == "strict":
                    raise JSONLValidationError(msg)
                invalid.append(
                    {"line_number": lineno, "error_type": "invalid_token_budget", "detail": msg}
                )
                continue

        valid.append((lineno, parsed))

    return valid, invalid


def analyze_phase4_records(
    *,
    records_path: Path | str,
    manifest_path: Path | str,
    expected_manifest_sha256: str | None = None,
    required_split: DatasetSplit = DatasetSplit.HELD_OUT_PRIMARY_TEST,
    n_bootstrap: int = 10_000,
    seed: int = 42,
    error_policy: str = "strict",
) -> dict[str, Any]:
    """Run the full preregistered Phase 4 statistical analysis over ``records.jsonl``.

    Args:
        records_path: Path to append-only ``LiveRunRecord`` JSONL log.
        manifest_path: Path to frozen Phase 4 dataset manifest JSON.
        expected_manifest_sha256: Optional SHA-256 integrity pin for manifest.
        required_split: Required split assignment in manifest.
        n_bootstrap: Paired bootstrap resample count (Spec 37 §5.2 default: 10,000).
        seed: Deterministic RNG seed (Spec 37 §5.2 default: 42).
        error_policy: ``"strict"`` (raise :class:`JSONLValidationError` with exact
            line number on malformed/invalid JSONL lines) or ``"skip_invalid"``
            (preserve all valid records and report rejected lines explicitly).
    """
    rpath = Path(records_path).resolve()
    raw_bytes = rpath.read_bytes()
    records_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    manifest: ValidatedDatasetManifest = load_and_validate_manifest(
        manifest_path,
        expected_manifest_sha256=expected_manifest_sha256,
        required_split=required_split,
    )
    manifest_task_ids = {t.task_id for t in manifest.tasks}

    parsed_valid, invalid_records = _parse_and_validate_jsonl(
        raw_bytes=raw_bytes,
        records_path=rpath,
        error_policy=error_policy,
    )

    # Pass 1: collect all explicitly observed positive budgets to inform run_id hash recovery
    observed_positive_budgets: set[int] = set()
    for _, rec in parsed_valid:
        ret = rec.get("retrieval")
        if isinstance(ret, Mapping) and _is_positive_int(ret.get("token_budget")):
            observed_positive_budgets.add(int(ret["token_budget"]))
        ident = rec.get("identity")
        if isinstance(ident, Mapping) and _is_positive_int(ident.get("token_budget")):
            observed_positive_budgets.add(int(ident["token_budget"]))
    candidate_budgets = sorted(observed_positive_budgets | _KNOWN_PROTOCOL_BUDGETS)

    # Pass 2: group manifest records by (task_id, arm, budget), track orphans/unattributed/metadata
    grouped: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    observed_arms_by_budget: dict[int, set[str]] = defaultdict(set)
    orphan_records: list[dict[str, Any]] = []
    unattributed_budget_records: list[dict[str, Any]] = []
    budget_source_counts: Counter[str] = Counter()
    seen_attempt_ids: Counter[str] = Counter()
    missing_attempt_id_count = 0
    missing_timestamp_count = 0

    for lineno, rec in parsed_valid:
        ident = rec["identity"]
        tid = str(ident["task_id"]).strip()
        arm = str(ident["experiment_arm"]).strip()
        att_id = ident.get("attempt_id")
        if isinstance(att_id, str) and att_id.strip():
            seen_attempt_ids[att_id.strip()] += 1
        else:
            missing_attempt_id_count += 1
        repro = rec.get("reproducibility")
        ts_val = repro.get("execution_timestamp_utc") if isinstance(repro, Mapping) else None
        if _parse_iso_utc(ts_val) is None:
            missing_timestamp_count += 1

        if tid not in manifest_task_ids:
            orphan_records.append(
                {
                    "line_number": lineno,
                    "task_id": tid,
                    "experiment_arm": arm,
                    "attempt_id": att_id,
                }
            )
            continue

        budget, source = _recover_record_budget(rec, candidate_budgets)
        budget_source_counts[source] += 1
        if budget is None:
            unattributed_budget_records.append(
                {
                    "line_number": lineno,
                    "task_id": tid,
                    "experiment_arm": arm,
                    "run_id": ident.get("run_id"),
                    "attempt_id": att_id,
                    "reason": source,
                }
            )
            continue

        grouped[(tid, arm, budget)].append(rec)
        observed_arms_by_budget[budget].add(arm)

    duplicate_attempt_ids = sorted(aid for aid, cnt in seen_attempt_ids.items() if cnt > 1)

    budgets = sorted(observed_arms_by_budget.keys())
    task_list = list(manifest.tasks)
    n_tasks = len(task_list)

    # Normalize full intent-to-treat grid per observed (budget, arm) across ALL manifest tasks
    cells_by_budget_arm: dict[tuple[int, str], list[NormalizedCellOutcome]] = {}
    arm_summaries: list[dict[str, Any]] = []
    multi_attempt_audit: list[dict[str, Any]] = []

    for budget in budgets:
        for arm in sorted(observed_arms_by_budget[budget]):
            cells = [
                _normalize_cell(
                    task_id=t.task_id,
                    task_category=t.task_category.value,
                    expected_files=t.expected_files_evaluation_only,
                    expected_symbols=t.expected_symbols_evaluation_only,
                    arm=arm,
                    budget=budget,
                    attempts=grouped.get((t.task_id, arm, budget), ()),
                )
                for t in task_list
            ]
            cells_by_budget_arm[(budget, arm)] = cells

            for c in cells:
                if c.attempt_count > 1:
                    multi_attempt_audit.append(
                        {
                            "token_budget": budget,
                            "experiment_arm": arm,
                            "task_id": c.task_id,
                            "attempt_count": c.attempt_count,
                            "selected_attempt_id": c.selected_attempt_id,
                            "attempts": list(c.attempt_audit),
                        }
                    )

            resolved_n = sum(c.resolve_binary for c in cells)
            present_n = sum(1 for c in cells if c.present_in_records)
            missing_n = sum(1 for c in cells if c.is_missing_from_records)
            infra_n = sum(1 for c in cells if c.is_infrastructure_failure)
            recorded_infra_n = sum(1 for c in cells if c.is_recorded_infrastructure_failure)
            agent_fail_n = sum(1 for c in cells if c.is_agent_failure)

            compliant_vals = [c.budget_compliant for c in cells if c.budget_compliant is not None]
            n_budget_compliant = sum(1 for v in compliant_vals if v)
            n_budget_missing_or_null = n_tasks - len(compliant_vals)
            comp_rate = (n_budget_compliant / len(compliant_vals)) if compliant_vals else None

            regime_counts: Counter[str] = Counter(
                c.solver_regime if c.solver_regime is not None else "null" for c in cells
            )
            strict_cells = [c for c in cells if c.solver_regime == "strict"]
            strict_min_t2 = (
                min(
                    (
                        c.tier2_complete_ratio
                        for c in strict_cells
                        if c.tier2_complete_ratio is not None
                    ),
                    default=None,
                )
                if strict_cells
                else None
            )

            mean_t2, n_t2 = _null_safe_mean([c.tier2_complete_ratio for c in cells])
            mean_t1_deg, n_t1_deg = _null_safe_mean([c.tier1_degraded_count for c in cells])
            tot_t1_deg, _ = _null_safe_sum([c.tier1_degraded_count for c in cells])
            mean_omit, n_omit = _null_safe_mean([c.omitted_dependency_count for c in cells])
            tot_omit, _ = _null_safe_sum([c.omitted_dependency_count for c in cells])

            mean_in, n_in = _null_safe_mean([c.input_tokens for c in cells])
            mean_out, n_out = _null_safe_mean([c.output_tokens for c in cells])
            mean_cr, n_cr = _null_safe_mean([c.cache_read_tokens for c in cells])
            mean_cc, n_cc = _null_safe_mean([c.cache_creation_tokens for c in cells])
            mean_cost, n_cost = _null_safe_mean([c.billed_cost for c in cells])
            tot_cost, _ = _null_safe_sum([c.billed_cost for c in cells])
            mean_ret_ms, n_ret_ms = _null_safe_mean([c.retrieval_latency_ms for c in cells])
            mean_inf_ms, n_inf_ms = _null_safe_mean([c.inference_latency_ms for c in cells])
            mean_vis_toks, n_vis_toks = _null_safe_mean(
                [c.model_visible_context_tokens for c in cells]
            )
            mean_turns, n_turns = _null_safe_mean([c.agent_turns for c in cells])
            mean_fs_toks, n_fs_toks = _null_safe_mean(
                [c.agent_filesystem_read_tokens for c in cells]
            )
            mean_drop, n_drop = _null_safe_mean([c.usage_drop for c in cells])
            mean_f_prec, n_f_prf = _null_safe_mean([c.file_precision for c in cells])
            mean_f_rec, _ = _null_safe_mean([c.file_recall for c in cells])
            mean_f1, _ = _null_safe_mean([c.file_f1 for c in cells])
            mean_s_prec, n_s_prf = _null_safe_mean([c.symbol_precision for c in cells])
            mean_s_rec, _ = _null_safe_mean([c.symbol_recall for c in cells])
            mean_s_f1, _ = _null_safe_mean([c.symbol_f1 for c in cells])
            sym_status_counts = dict(sorted(Counter(c.symbol_prf_status for c in cells).items()))

            by_cat: dict[str, dict[str, Any]] = {}
            for cat in sorted({c.task_category for c in cells}):
                sub = [c for c in cells if c.task_category == cat]
                by_cat[cat] = {
                    "n": len(sub),
                    "resolved": sum(c.resolve_binary for c in sub),
                    "resolve_rate": round(sum(c.resolve_binary for c in sub) / len(sub), 6),
                }

            arm_summaries.append(
                {
                    "token_budget": budget,
                    "experiment_arm": arm,
                    "n_manifest_tasks": n_tasks,
                    "n_present_in_records": present_n,
                    "n_missing_from_records": missing_n,
                    "n_resolved": resolved_n,
                    "resolve_rate_itt": round(resolved_n / n_tasks, 6) if n_tasks > 0 else None,
                    "n_agent_failures": agent_fail_n,
                    "n_recorded_infrastructure_failures": recorded_infra_n,
                    "n_infrastructure_failures": infra_n,
                    "infrastructure_failure_rate": (
                        round(infra_n / n_tasks, 6) if n_tasks > 0 else None
                    ),
                    "n_budget_compliant": n_budget_compliant,
                    "n_budget_evaluated": len(compliant_vals),
                    "n_budget_missing_or_null": n_budget_missing_or_null,
                    "budget_compliance_rate": (
                        round(comp_rate, 6) if comp_rate is not None else None
                    ),
                    "strict_regime_count": len(strict_cells),
                    "solver_regime_distribution": dict(sorted(regime_counts.items())),
                    "strict_min_tier2_complete_ratio": (
                        round(strict_min_t2, 6) if strict_min_t2 is not None else None
                    ),
                    "mean_tier2_complete_ratio": round(mean_t2, 6) if mean_t2 is not None else None,
                    "n_tier2_non_null": n_t2,
                    "mean_tier1_degraded_count": (
                        round(mean_t1_deg, 4) if mean_t1_deg is not None else None
                    ),
                    "total_tier1_degraded_count": (
                        int(tot_t1_deg) if tot_t1_deg is not None else None
                    ),
                    "n_tier1_degraded_non_null": n_t1_deg,
                    "mean_omitted_dependency_count": (
                        round(mean_omit, 4) if mean_omit is not None else None
                    ),
                    "total_omitted_dependency_count": (
                        int(tot_omit) if tot_omit is not None else None
                    ),
                    "n_omitted_dependency_non_null": n_omit,
                    "mean_input_tokens": round(mean_in, 2) if mean_in is not None else None,
                    "n_input_tokens_non_null": n_in,
                    "mean_output_tokens": round(mean_out, 2) if mean_out is not None else None,
                    "n_output_tokens_non_null": n_out,
                    "mean_cache_read_tokens": round(mean_cr, 2) if mean_cr is not None else None,
                    "n_cache_read_non_null": n_cr,
                    "mean_cache_creation_tokens": (
                        round(mean_cc, 2) if mean_cc is not None else None
                    ),
                    "n_cache_creation_non_null": n_cc,
                    "mean_billed_cost_usd": round(mean_cost, 6) if mean_cost is not None else None,
                    "total_billed_cost_usd": round(tot_cost, 6) if tot_cost is not None else None,
                    "n_billed_cost_non_null": n_cost,
                    "mean_retrieval_latency_ms": (
                        round(mean_ret_ms, 3) if mean_ret_ms is not None else None
                    ),
                    "n_retrieval_latency_non_null": n_ret_ms,
                    "mean_inference_latency_ms": (
                        round(mean_inf_ms, 3) if mean_inf_ms is not None else None
                    ),
                    "n_inference_latency_non_null": n_inf_ms,
                    "mean_model_visible_context_tokens": (
                        round(mean_vis_toks, 2) if mean_vis_toks is not None else None
                    ),
                    "n_model_visible_context_tokens_non_null": n_vis_toks,
                    "mean_agent_turns": round(mean_turns, 4) if mean_turns is not None else None,
                    "n_agent_turns_non_null": n_turns,
                    "mean_agent_filesystem_read_tokens": (
                        round(mean_fs_toks, 2) if mean_fs_toks is not None else None
                    ),
                    "n_agent_filesystem_read_tokens_non_null": n_fs_toks,
                    "mean_usage_drop": round(mean_drop, 6) if mean_drop is not None else None,
                    "n_usage_drop_non_null": n_drop,
                    "mean_file_precision": (
                        round(mean_f_prec, 6) if mean_f_prec is not None else None
                    ),
                    "mean_file_recall": round(mean_f_rec, 6) if mean_f_rec is not None else None,
                    "mean_file_f1": round(mean_f1, 6) if mean_f1 is not None else None,
                    "n_file_f1_non_null": n_f_prf,
                    "mean_symbol_precision": (
                        round(mean_s_prec, 6) if mean_s_prec is not None else None
                    ),
                    "mean_symbol_recall": round(mean_s_rec, 6) if mean_s_rec is not None else None,
                    "mean_symbol_f1": round(mean_s_f1, 6) if mean_s_f1 is not None else None,
                    "n_symbol_prf_non_null": n_s_prf,
                    "symbol_prf_availability": sym_status_counts,
                    "by_task_category": by_cat,
                }
            )

    # Omnibus Cochran's Q per budget with explicit 4-core-arm completeness metadata
    omnibus_by_budget: dict[str, Any] = {}
    for budget in budgets:
        present_core = [a for a in LIVE_CORE_ARMS if (budget, a) in cells_by_budget_arm]
        missing_core = [a for a in LIVE_CORE_ARMS if a not in present_core]
        if len(present_core) >= 2:
            vec_map = {
                a: [c.resolve_binary for c in cells_by_budget_arm[(budget, a)]]
                for a in present_core
            }
            q_entry = cochrans_q_test(vec_map)
            q_entry["expected_core_arms"] = list(LIVE_CORE_ARMS)
            q_entry["observed_core_arms"] = present_core
            q_entry["missing_core_arms"] = missing_core
            q_entry["all_four_core_arms_present"] = len(missing_core) == 0
            omnibus_by_budget[str(budget)] = q_entry
        else:
            omnibus_by_budget[str(budget)] = {
                "arms": present_core,
                "k": len(present_core),
                "n_tasks": n_tasks,
                "q_statistic": None,
                "df": max(0, len(present_core) - 1),
                "p_value": None,
                "expected_core_arms": list(LIVE_CORE_ARMS),
                "observed_core_arms": present_core,
                "missing_core_arms": missing_core,
                "all_four_core_arms_present": False,
            }

    # Helper to build a paired comparison dict
    def _compare_pair(
        *,
        endpoint_id: str,
        budget: int,
        baseline_arm: str,
        candidate_arm: str,
        note: str,
    ) -> dict[str, Any]:
        b_cells = cells_by_budget_arm[(budget, baseline_arm)]
        c_cells = cells_by_budget_arm[(budget, candidate_arm)]
        b_bin = [c.resolve_binary for c in b_cells]
        c_bin = [c.resolve_binary for c in c_cells]
        mcn = exact_mcnemar_test(b_bin, c_bin)
        boot_bin = paired_bootstrap_ci(
            [float(x) for x in b_bin],
            [float(x) for x in c_bin],
            n_resamples=n_bootstrap,
            seed=seed,
        )
        t2_b, t2_c = _paired_non_null(b_cells, c_cells, "tier2_complete_ratio")
        t2_wilc = wilcoxon_signed_rank_test(t2_b, t2_c)
        t2_boot = paired_bootstrap_ci(t2_b, t2_c, n_resamples=n_bootstrap, seed=seed)

        in_b, in_c = _paired_non_null(b_cells, c_cells, "input_tokens")
        in_wilc = wilcoxon_signed_rank_test(in_b, in_c)

        cost_b, cost_c = _paired_non_null(b_cells, c_cells, "billed_cost")
        cost_wilc = wilcoxon_signed_rank_test(cost_b, cost_c)

        return {
            "endpoint_id": endpoint_id,
            "token_budget": budget,
            "baseline_arm": baseline_arm,
            "candidate_arm": candidate_arm,
            "note": note,
            "resolve_rate_mcnemar": mcn,
            "resolve_rate_bootstrap_ci": boot_bin,
            "tier2_complete_wilcoxon": t2_wilc,
            "tier2_complete_bootstrap_ci": t2_boot,
            "input_tokens_wilcoxon": in_wilc,
            "billed_cost_wilcoxon": cost_wilc,
        }

    # Primary Pre-Registered Endpoint Family (Spec 37 §2 & §5.2: 2-way Holm per budget: P1 & P2)
    primary_endpoints: list[dict[str, Any]] = []
    for budget in budgets:
        bud_primary: list[dict[str, Any]] = []
        if (budget, "adco_v1_1") in cells_by_budget_arm and (
            budget,
            "adco_v1_2_1",
        ) in cells_by_budget_arm:
            bud_primary.append(
                _compare_pair(
                    endpoint_id=f"P1_B{budget}",
                    budget=budget,
                    baseline_arm="adco_v1_1",
                    candidate_arm="adco_v1_2_1",
                    note="Primary P1: Recovery of adco_v1_2_1 over frozen adco_v1_1",
                )
            )
        if (budget, "bm25_flat") in cells_by_budget_arm and (
            budget,
            "adco_v1_2_1",
        ) in cells_by_budget_arm:
            bud_primary.append(
                _compare_pair(
                    endpoint_id=f"P2_B{budget}",
                    budget=budget,
                    baseline_arm="bm25_flat",
                    candidate_arm="adco_v1_2_1",
                    note=(
                        "Primary P2: adco_v1_2_1 vs bm25_flat (resolve rate pre-classified "
                        "non-inferiority/exploratory at N=80; tier2_complete paired Wilcoxon "
                        "reported alongside without altering the 2-way binary Holm family)"
                    ),
                )
            )
        p_raw = [ep["resolve_rate_mcnemar"]["p_value"] for ep in bud_primary]
        p_adj = holm_bonferroni_adjust(p_raw)
        for ep, adj in zip(bud_primary, p_adj, strict=True):
            ep["holm_adjusted_p_value_primary_family"] = adj
        primary_endpoints.extend(bud_primary)

    # Secondary & Ablation Family (Spec 37 §5.2: separate Holm-Bonferroni family)
    secondary_comparisons: list[dict[str, Any]] = []
    for budget in budgets:
        if (budget, "adco_v1_2_1") not in cells_by_budget_arm:
            continue
        sec_arms = [
            a
            for a in ("aider_repomap_style", "adco_v1_1_oop", *STAGED_LIVE_ABLATION_ARMS)
            if (budget, a) in cells_by_budget_arm
        ]
        for arm in sec_arms:
            secondary_comparisons.append(
                _compare_pair(
                    endpoint_id=f"SEC_{arm}_B{budget}",
                    budget=budget,
                    baseline_arm=arm,
                    candidate_arm="adco_v1_2_1",
                    note=f"Secondary/ablation comparison: adco_v1_2_1 vs {arm}",
                )
            )
    sec_adj = holm_bonferroni_adjust(
        [sc["resolve_rate_mcnemar"]["p_value"] for sc in secondary_comparisons]
    )
    for sc, adj in zip(secondary_comparisons, sec_adj, strict=True):
        sc["holm_adjusted_p_value_secondary_family"] = adj

    # Preregistered Falsification Criteria (Spec 37 §6)
    falsification = _evaluate_falsification_gates(
        cells_by_budget_arm=cells_by_budget_arm,
        primary_endpoints=primary_endpoints,
        budgets=budgets,
    )

    return {
        "schema_version": ANALYSIS_SCHEMA_VERSION,
        "protocol_reference": "research/37_phase_4_preregistered_experiment_protocol.md",
        "manifest_path": manifest.manifest_path,
        "manifest_sha256": manifest.manifest_sha256,
        "dataset_split": manifest.split_assignment.value,
        "records_path": str(rpath),
        "records_sha256": records_sha256,
        "total_raw_records": len(parsed_valid) + len(invalid_records),
        "valid_records_parsed": len(parsed_valid),
        "manifest_task_count": n_tasks,
        "budgets_observed": budgets,
        "bootstrap_config": {"n_resamples": n_bootstrap, "seed": seed},
        "protocol_notes": {
            "primary_holm_family": (
                "2-way Holm-Bonferroni applied per budget to paired binary resolve-rate "
                "McNemar p-values (P1 and P2) per Spec 37 §2 & §5.2 (alpha = 0.025 / 0.05)."
            ),
            "continuous_p2_metric": (
                "Spec 37 §5.2 assigns Holm-Bonferroni to paired binary McNemar families and "
                "reports paired continuous comparisons (tier2_complete_ratio) via two-sided "
                "Wilcoxon signed-rank + Cliff's delta; keeping P2 continuous unpooled avoids "
                "altering the preregistered 2-way binary family."
            ),
            "attempt_selection_policy": (
                "Line-order-invariant sort by (execution_timestamp_utc, _attNNN, attempt_id, "
                "record_sha256); earliest COMPLETED attempt is authoritative per Spec 37 §4.2 "
                "single-pass protocol, else latest non-completed attempt."
            ),
        },
        "ingestion_diagnostics": {
            "error_policy": error_policy,
            "invalid_record_count": len(invalid_records),
            "invalid_records": invalid_records,
            "orphan_record_count": len(orphan_records),
            "orphan_task_ids": sorted({r["task_id"] for r in orphan_records}),
            "orphan_records": orphan_records,
            "unattributed_budget_record_count": len(unattributed_budget_records),
            "unattributed_budget_records": unattributed_budget_records,
            "budget_source_counts": dict(sorted(budget_source_counts.items())),
            "duplicate_attempt_id_count": len(duplicate_attempt_ids),
            "duplicate_attempt_ids": duplicate_attempt_ids,
            "missing_attempt_id_count": missing_attempt_id_count,
            "missing_timestamp_count": missing_timestamp_count,
        },
        "attempt_audit_multi_attempt_cells": multi_attempt_audit,
        "arm_summaries": arm_summaries,
        "omnibus_cochrans_q": omnibus_by_budget,
        "primary_endpoints": primary_endpoints,
        "secondary_and_ablation_comparisons": secondary_comparisons,
        "falsification_gates": falsification,
    }


def _evaluate_falsification_gates(
    *,
    cells_by_budget_arm: Mapping[tuple[int, str], list[NormalizedCellOutcome]],
    primary_endpoints: Sequence[dict[str, Any]],
    budgets: Sequence[int],
) -> dict[str, Any]:
    """Evaluate all 5 preregistered falsification criteria in Spec 37 §6.

    Strict incomplete-evidence protection (B-03):
    - ``True``  (`PASS`): complete required evidence observed AND criterion satisfied.
    - ``False`` (`FAIL`): observed evidence explicitly falsifies the criterion.
    - ``None``  (`INCOMPLETE` / `MISSING_ARM` / `NOT_EVALUATED`): missing arm,
      missing cells, or ``None`` required telemetry; NEVER silently treated as
      passing, and forces ``all_five_gates_passed = False``.
    """
    v121_all = [
        cell
        for b in budgets
        if (b, "adco_v1_2_1") in cells_by_budget_arm
        for cell in cells_by_budget_arm[(b, "adco_v1_2_1")]
    ]
    gate_details: dict[str, dict[str, Any]] = {}

    # Gate 1: adco_v1_2_1 strict Tok(Render) <= B compliance == 100% across ALL manifest tasks
    if not v121_all:
        gate1_passed: bool | None = None
        gate_details["gate1_budget_compliance_100pct"] = {
            "status": "MISSING_ARM",
            "n_expected": 0,
            "n_observed": 0,
            "n_missing_or_null": 0,
            "n_violations": 0,
        }
    else:
        g1_violations = sum(1 for c in v121_all if c.budget_compliant is False)
        g1_missing_or_null = sum(
            1 for c in v121_all if (not c.present_in_records) or (c.budget_compliant is None)
        )
        g1_observed = len(v121_all) - g1_missing_or_null
        if g1_violations > 0:
            gate1_passed = False
            g1_status = "FAIL"
        elif g1_missing_or_null > 0:
            gate1_passed = None
            g1_status = "INCOMPLETE"
        else:
            gate1_passed = True
            g1_status = "PASS"
        gate_details["gate1_budget_compliance_100pct"] = {
            "status": g1_status,
            "n_expected": len(v121_all),
            "n_observed": g1_observed,
            "n_missing_or_null": g1_missing_or_null,
            "n_violations": g1_violations,
        }

    # Gate 2: every solver_regime == "strict" instance has tier2_complete_ratio == 1.00
    if not v121_all:
        gate2_passed: bool | None = None
        gate_details["gate2_strict_regime_tier2_complete_100pct"] = {
            "status": "MISSING_ARM",
            "n_strict_cells": 0,
            "n_strict_with_valid_tier2": 0,
            "n_strict_missing_or_null_tier2": 0,
            "n_unknown_regime_or_missing_cells": 0,
            "n_violations": 0,
        }
    else:
        strict_cells = [c for c in v121_all if c.solver_regime == "strict"]
        unknown_regime_cells = [
            c for c in v121_all if (not c.present_in_records) or (c.solver_regime is None)
        ]
        g2_violations = sum(
            1
            for c in strict_cells
            if c.tier2_complete_ratio is not None and c.tier2_complete_ratio < 1.0 - 1e-9
        )
        g2_strict_null = sum(1 for c in strict_cells if c.tier2_complete_ratio is None)
        g2_valid = len(strict_cells) - g2_strict_null
        if g2_violations > 0:
            gate2_passed = False
            g2_status = "FAIL"
        elif g2_strict_null > 0 or len(unknown_regime_cells) > 0:
            gate2_passed = None
            g2_status = "INCOMPLETE"
        elif not strict_cells:
            gate2_passed = None
            g2_status = "NO_STRICT_OBSERVATIONS"
        else:
            gate2_passed = True
            g2_status = "PASS"
        gate_details["gate2_strict_regime_tier2_complete_100pct"] = {
            "status": g2_status,
            "n_strict_cells": len(strict_cells),
            "n_strict_with_valid_tier2": g2_valid,
            "n_strict_missing_or_null_tier2": g2_strict_null,
            "n_unknown_regime_or_missing_cells": len(unknown_regime_cells),
            "n_violations": g2_violations,
        }

    # Gate 3: Primary P1 achieves Holm-adjusted p < 0.05 with positive recovery
    p1_eps = [ep for ep in primary_endpoints if ep["endpoint_id"].startswith("P1_")]
    if p1_eps:
        gate3_passed: bool | None = all(
            (ep["holm_adjusted_p_value_primary_family"] is not None)
            and (ep["holm_adjusted_p_value_primary_family"] < 0.05)
            and ((ep["resolve_rate_mcnemar"]["risk_difference_cand_minus_base"] or 0.0) > 0.0)
            for ep in p1_eps
        )
        g3_status = "PASS" if gate3_passed else "FAIL"
    else:
        gate3_passed = None
        g3_status = "MISSING_ARM"
    gate_details["gate3_p1_holm_significant_recovery"] = {
        "status": g3_status,
        "n_p1_endpoints": len(p1_eps),
    }

    # Gate 4: no FEATURE category regression relative to adco_v1_1
    feat_checks: list[bool] = []
    for b in budgets:
        if (b, "adco_v1_1") in cells_by_budget_arm and (b, "adco_v1_2_1") in cells_by_budget_arm:
            f_v11 = [
                c for c in cells_by_budget_arm[(b, "adco_v1_1")] if c.task_category == "feature"
            ]
            f_v121 = [
                c for c in cells_by_budget_arm[(b, "adco_v1_2_1")] if c.task_category == "feature"
            ]
            if f_v11 and f_v121:
                r11 = sum(c.resolve_binary for c in f_v11) / len(f_v11)
                r121 = sum(c.resolve_binary for c in f_v121) / len(f_v121)
                feat_checks.append(r121 >= r11 - 1e-12)
    gate4_passed: bool | None = all(feat_checks) if feat_checks else None
    gate_details["gate4_no_feature_category_regression"] = {
        "status": (
            "PASS"
            if gate4_passed is True
            else ("FAIL" if gate4_passed is False else "NOT_EVALUATED")
        ),
        "n_budgets_checked": len(feat_checks),
    }

    # Gate 5: at B=4000, non-inferior vs bm25_flat (within -3 pp) + higher tier2_complete
    if (4000, "bm25_flat") in cells_by_budget_arm and (4000, "adco_v1_2_1") in cells_by_budget_arm:
        bm_cells = cells_by_budget_arm[(4000, "bm25_flat")]
        ad_cells = cells_by_budget_arm[(4000, "adco_v1_2_1")]
        bm_rate = sum(c.resolve_binary for c in bm_cells) / len(bm_cells)
        ad_rate = sum(c.resolve_binary for c in ad_cells) / len(ad_cells)
        bm_t2, _ = _null_safe_mean([c.tier2_complete_ratio for c in bm_cells])
        ad_t2, _ = _null_safe_mean([c.tier2_complete_ratio for c in ad_cells])
        if bm_t2 is None or ad_t2 is None:
            gate5_passed: bool | None = None
            g5_status = "INCOMPLETE"
        else:
            gate5_passed = (ad_rate >= bm_rate - 0.03 - 1e-12) and (ad_t2 > bm_t2)
            g5_status = "PASS" if gate5_passed else "FAIL"
    else:
        gate5_passed = None
        g5_status = "MISSING_ARM"
    gate_details["gate5_b4000_noninferior_vs_bm25_with_higher_tier2"] = {"status": g5_status}

    gates = {
        "gate1_budget_compliance_100pct": gate1_passed,
        "gate2_strict_regime_tier2_complete_100pct": gate2_passed,
        "gate3_p1_holm_significant_recovery": gate3_passed,
        "gate4_no_feature_category_regression": gate4_passed,
        "gate5_b4000_noninferior_vs_bm25_with_higher_tier2": gate5_passed,
    }
    any_falsified = any(v is False for v in gates.values())
    all_evaluated_pass = all(v is True for v in gates.values())
    return {
        "gates": gates,
        "gate_details": gate_details,
        "falsified": any_falsified,
        "all_five_gates_passed": all_evaluated_pass,
    }


def render_phase4_analysis_markdown(report: Mapping[str, Any]) -> str:
    """Render deterministic Markdown report from :func:`analyze_phase4_records`."""
    m_sha = report["manifest_sha256"]
    m_n = report["manifest_task_count"]
    m_split = report["dataset_split"]
    r_sha = report["records_sha256"]
    r_n = report["total_raw_records"]
    b_cfg = report["bootstrap_config"]
    diag = report.get("ingestion_diagnostics", {})
    lines = [
        "# GraphLox Phase 4 Statistical Analysis Report",
        "",
        f"- **Protocol:** `{report['protocol_reference']}`",
        f"- **Manifest SHA-256:** `{m_sha}` (`N = {m_n}` tasks, split `{m_split}`)",
        f"- **Records SHA-256:** `{r_sha}` (`{r_n}` raw records, "
        f"`{diag.get('orphan_record_count', 0)}` orphan, "
        f"`{diag.get('invalid_record_count', 0)}` invalid)",
        f"- **Bootstrap:** `{b_cfg['n_resamples']}` paired resamples, `seed = {b_cfg['seed']}`",
        "",
        "## 1. Arm Summary (Intent-to-Treat Over Full Manifest Denominator)",
        "",
        (
            "| Budget | Arm | Resolved / N | Resolve Rate | Agent Fail | Infra Fail | "
            "Budget OK | Mean Tier-2 Comp | Mean File F1 | Mean In Toks | Mean Billed USD |"
        ),
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in report["arm_summaries"]:
        rr = f"{s['resolve_rate_itt']:.4f}" if s["resolve_rate_itt"] is not None else "null"
        bc = (
            f"{s['budget_compliance_rate']:.4f}"
            if s["budget_compliance_rate"] is not None
            else "null"
        )
        t2 = (
            f"{s['mean_tier2_complete_ratio']:.4f}"
            if s["mean_tier2_complete_ratio"] is not None
            else "null"
        )
        f1 = f"{s['mean_file_f1']:.4f}" if s["mean_file_f1"] is not None else "null"
        it = f"{s['mean_input_tokens']:.1f}" if s["mean_input_tokens"] is not None else "null"
        usd = (
            f"${s['mean_billed_cost_usd']:.6f}" if s["mean_billed_cost_usd"] is not None else "null"
        )
        lines.append(
            f"| {s['token_budget']} | `{s['experiment_arm']}` | "
            f"{s['n_resolved']} / {s['n_manifest_tasks']} | {rr} | "
            f"{s['n_agent_failures']} | {s['n_infrastructure_failures']} | "
            f"{bc} | {t2} | {f1} | {it} | {usd} |"
        )

    lines.extend(["", "## 2. Primary Pre-Registered Endpoints (2-Way Holm–Bonferroni)", ""])
    if not report["primary_endpoints"]:
        lines.append("_No paired primary endpoints available in the provided records._")
    else:
        lines.extend(
            [
                (
                    "| Endpoint | Budget | Comparison | Base Rate | Cand Rate | "
                    "Risk Diff (95% CI) | Raw p | Holm p | Tier-2 Wilcoxon p | Cliff's δ |"
                ),
                "|---|---:|---|---:|---:|---|---:|---:|---:|---:|",
            ]
        )
        for ep in report["primary_endpoints"]:
            m = ep["resolve_rate_mcnemar"]
            b = ep["resolve_rate_bootstrap_ci"]
            w = ep["tier2_complete_wilcoxon"]
            ci = (
                f"{b['mean_diff']:+.4f} [{b['ci_low']:+.4f}, {b['ci_high']:+.4f}]"
                if b["mean_diff"] is not None
                else "null"
            )
            wp = f"{w['p_value']:.4g}" if w["p_value"] is not None else "null"
            cd = f"{w['cliffs_delta']:+.4f}" if w["cliffs_delta"] is not None else "null"
            hp = (
                f"{ep['holm_adjusted_p_value_primary_family']:.4g}"
                if ep["holm_adjusted_p_value_primary_family"] is not None
                else "null"
            )
            lines.append(
                f"| `{ep['endpoint_id']}` | {ep['token_budget']} | "
                f"`{ep['candidate_arm']}` vs `{ep['baseline_arm']}` | "
                f"{m['baseline_rate']:.4f} | {m['candidate_rate']:.4f} | {ci} | "
                f"{m['p_value']:.4g} | {hp} | {wp} | {cd} |"
            )

    lines.extend(["", "## 3. Preregistered Falsification Criteria (Spec 37 §6)", ""])
    fg = report["falsification_gates"]
    details = fg.get("gate_details", {})
    lines.append(
        f"- **Any Gate Falsified:** `{fg['falsified']}` | "
        f"**All 5 Gates Passed:** `{fg['all_five_gates_passed']}`"
    )
    for gname, gval in fg["gates"].items():
        det_status = details.get(gname, {}).get("status")
        if gval is True:
            status_s = "PASS"
        elif gval is False:
            status_s = "FAIL (FALSIFIED)"
        else:
            status_s = f"{det_status or 'NOT_EVALUATED'} (null)"
        lines.append(f"  - `{gname}`: **{status_s}**")
    lines.append("")
    return "\n".join(lines)


def write_phase4_analysis_artifacts(
    report: Mapping[str, Any],
    output_dir: Path | str,
) -> tuple[Path, Path, Path]:
    """Atomically persist JSON, CSV, and Markdown Phase 4 statistical analysis artifacts."""
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "phase_4_statistical_report.json"
    csv_path = out / "phase_4_summary_tables.csv"
    md_path = out / "phase_4_statistical_report.md"

    _atomic_write_text(
        json_path, json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    )

    rows = report.get("arm_summaries", [])
    csv_fields = [
        "token_budget",
        "experiment_arm",
        "n_manifest_tasks",
        "n_present_in_records",
        "n_missing_from_records",
        "n_resolved",
        "resolve_rate_itt",
        "n_agent_failures",
        "n_recorded_infrastructure_failures",
        "n_infrastructure_failures",
        "infrastructure_failure_rate",
        "n_budget_compliant",
        "n_budget_evaluated",
        "n_budget_missing_or_null",
        "budget_compliance_rate",
        "strict_regime_count",
        "strict_min_tier2_complete_ratio",
        "mean_tier2_complete_ratio",
        "n_tier2_non_null",
        "mean_tier1_degraded_count",
        "total_tier1_degraded_count",
        "n_tier1_degraded_non_null",
        "mean_omitted_dependency_count",
        "total_omitted_dependency_count",
        "n_omitted_dependency_non_null",
        "mean_input_tokens",
        "n_input_tokens_non_null",
        "mean_output_tokens",
        "n_output_tokens_non_null",
        "mean_cache_read_tokens",
        "n_cache_read_non_null",
        "mean_cache_creation_tokens",
        "n_cache_creation_non_null",
        "mean_billed_cost_usd",
        "total_billed_cost_usd",
        "n_billed_cost_non_null",
        "mean_retrieval_latency_ms",
        "n_retrieval_latency_non_null",
        "mean_inference_latency_ms",
        "n_inference_latency_non_null",
        "mean_model_visible_context_tokens",
        "n_model_visible_context_tokens_non_null",
        "mean_agent_turns",
        "n_agent_turns_non_null",
        "mean_agent_filesystem_read_tokens",
        "n_agent_filesystem_read_tokens_non_null",
        "mean_usage_drop",
        "n_usage_drop_non_null",
        "mean_file_precision",
        "mean_file_recall",
        "mean_file_f1",
        "n_file_f1_non_null",
        "mean_symbol_precision",
        "mean_symbol_recall",
        "mean_symbol_f1",
        "n_symbol_prf_non_null",
    ]
    csv_buf = io.StringIO()
    writer = csv.DictWriter(
        csv_buf,
        fieldnames=csv_fields,
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    _atomic_write_text(csv_path, csv_buf.getvalue())

    _atomic_write_text(md_path, render_phase4_analysis_markdown(report))
    return json_path, csv_path, md_path
