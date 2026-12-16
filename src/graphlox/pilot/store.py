"""Authoritative JSONL + SQLite persistence store for the GraphLox pilot runner.

Guarantees:
- Local JSONL (``runs.jsonl``) and SQLite (``pilot.sqlite``) are the authoritative
  experiment records regardless of whether optional Langfuse is enabled.
- Every per-attempt artifact (exact rendered GraphLox context, context metadata,
  full model-call request/response log with effective ``request_params`` and
  ``raw_usage``, tool traces including blocked calls, final patch, test logs) is
  saved atomically under ``artifacts/<attempt_id>/``.
- Supports deterministic resume and duplicate-completed-run prevention, plus
  strict rejection of duplicate ``attempt_id`` writes.
- Redacts all credentials via :class:`PilotCredentialRedactor` before persistence.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from graphlox.live_eval.schema import RunStatus
from graphlox.live_eval.store import _atomic_write_text
from graphlox.pilot.provider import PilotCredentialRedactor
from graphlox.pilot.schema import PilotExperimentConfig, PilotRunRecord

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    attempt_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    task_title TEXT NOT NULL,
    arm TEXT NOT NULL,
    status TEXT NOT NULL,
    termination_reason TEXT NOT NULL,
    passed INTEGER,
    initial_context_tokens INTEGER,
    initial_context_tokenizer_id TEXT,
    total_input_tokens INTEGER,
    total_output_tokens INTEGER,
    total_cache_read_tokens INTEGER,
    total_cache_creation_tokens INTEGER,
    total_cost_usd REAL,
    agent_turns INTEGER NOT NULL,
    total_tool_calls INTEGER NOT NULL,
    execution_seconds REAL NOT NULL,
    commit_sha TEXT,
    working_tree_sha256 TEXT NOT NULL,
    patch_sha256 TEXT,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    error TEXT,
    record_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_task_arm ON runs (experiment_id, task_id, arm);

CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id TEXT NOT NULL,
    call_index INTEGER NOT NULL,
    turn_index INTEGER NOT NULL,
    model_requested TEXT NOT NULL,
    model_reported TEXT,
    response_id TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_creation_tokens INTEGER,
    cost_usd REAL,
    raw_usage_json TEXT,
    latency_ms REAL NOT NULL,
    request_timestamp_utc TEXT NOT NULL,
    response_timestamp_utc TEXT NOT NULL,
    finish_reason TEXT,
    error TEXT,
    request_params_json TEXT NOT NULL,
    messages_json TEXT NOT NULL,
    tools_json TEXT NOT NULL,
    assistant_json TEXT,
    tool_results_json TEXT NOT NULL,
    FOREIGN KEY (attempt_id) REFERENCES runs (attempt_id)
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id TEXT NOT NULL,
    call_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    ok INTEGER NOT NULL,
    blocked_by_limit INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    files_accessed_json TEXT NOT NULL,
    files_modified_json TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    output_text TEXT NOT NULL,
    error TEXT,
    FOREIGN KEY (attempt_id) REFERENCES runs (attempt_id)
);
"""


class PilotResultStore:
    """Thread-safe atomic JSONL + SQLite experiment persistence store."""

    def __init__(
        self,
        output_dir: Path | str,
        experiment_id: str,
        *,
        redactor: PilotCredentialRedactor | None = None,
    ) -> None:
        self._root = Path(output_dir).resolve()
        self._experiment_id = experiment_id
        self._exp_dir = self._root / experiment_id
        self._jsonl_path = self._exp_dir / "runs.jsonl"
        self._sqlite_path = self._exp_dir / "pilot.sqlite"
        self._artifacts_dir = self._exp_dir / "artifacts"
        self._redactor = redactor or PilotCredentialRedactor()
        self._lock = threading.Lock()
        self._init_storage()

    @property
    def experiment_dir(self) -> Path:
        return self._exp_dir

    @property
    def jsonl_path(self) -> Path:
        return self._jsonl_path

    @property
    def sqlite_path(self) -> Path:
        return self._sqlite_path

    def _init_storage(self) -> None:
        self._exp_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._sqlite_path) as conn:
            conn.executescript(_SCHEMA_SQL)
            conn.commit()

    def save_experiment_config(self, config: PilotExperimentConfig) -> Path:
        """Persist redacted experiment configuration to disk and SQLite."""
        cfg_json = self._redactor.redact(
            json.dumps(config.to_dict(), sort_keys=True, indent=2, ensure_ascii=False)
        )
        cfg_path = self._exp_dir / "experiment_config.json"
        _atomic_write_text(cfg_path, cfg_json + "\n")
        now_utc = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock, sqlite3.connect(self._sqlite_path) as conn:
            conn.execute(
                """
                INSERT INTO experiments (experiment_id, config_json, created_at_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(experiment_id) DO UPDATE SET config_json = excluded.config_json
                """,
                (self._experiment_id, cfg_json, now_utc),
            )
            conn.commit()
        return cfg_path

    def write_attempt_artifacts(
        self,
        *,
        attempt_id: str,
        record: PilotRunRecord,
        final_patch: str,
    ) -> tuple[tuple[str, str], ...]:
        """Persist per-attempt raw context, full model calls, patch, and test logs atomically."""
        attempt_dir = self._artifacts_dir / attempt_id
        attempt_dir.mkdir(parents=True, exist_ok=True)
        refs: list[tuple[str, str]] = []

        def _write(filename: str, content: str) -> None:
            dest = attempt_dir / filename
            _atomic_write_text(dest, self._redactor.redact(content))
            refs.append((filename, str(dest.relative_to(self._exp_dir))))

        if record.graphlox_context is not None:
            _write("graphlox_context.txt", record.graphlox_context.rendered_context)
            _write(
                "graphlox_context_metadata.json",
                json.dumps(
                    record.graphlox_context.to_metadata_dict(),
                    sort_keys=True,
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
            )

        _write(
            "model_calls.json",
            json.dumps(
                [c.to_dict() for c in record.model_calls],
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
        )
        _write(
            "tool_traces.json",
            json.dumps(
                [t.to_dict() for t in record.tool_traces],
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
        )
        _write("final.patch", final_patch)
        if record.evaluation is not None:
            _write("test_stdout.log", record.evaluation.stdout)
            _write("test_stderr.log", record.evaluation.stderr)

        return tuple(refs)

    def load_records(self) -> list[dict[str, Any]]:
        """Load all persisted attempt records from authoritative JSONL in append order."""
        with self._lock:
            if not self._jsonl_path.exists():
                return []
            rows: list[dict[str, Any]] = []
            for line in self._jsonl_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped:
                    rows.append(json.loads(stripped))
            return rows

    def completed_run_keys(self) -> set[tuple[str, str]]:
        """Return ``(task_id, arm)`` pairs that already reached ``RunStatus.COMPLETED``."""
        keys: set[tuple[str, str]] = set()
        for rec in self.load_records():
            if rec.get("status") == RunStatus.COMPLETED.value:
                keys.add((str(rec.get("task_id", "")), str(rec.get("arm", ""))))
        return keys

    def attempt_count_for(self, task_id: str, arm_value: str) -> int:
        """Count existing attempts for ``(task_id, arm)`` to assign deterministic attempt IDs."""
        return sum(
            1
            for rec in self.load_records()
            if rec.get("task_id") == task_id and rec.get("arm") == arm_value
        )

    def append_record(self, record: PilotRunRecord) -> None:
        """Atomically persist *record* to both JSONL and SQLite (rejecting duplicate attempt_id)."""
        safe_line = self._redactor.redact(record.to_json(include_full_traces=True))
        with self._lock:
            existing = (
                self._jsonl_path.read_text(encoding="utf-8") if self._jsonl_path.exists() else ""
            )
            for line in existing.splitlines():
                if not line.strip():
                    continue
                parsed = json.loads(line)
                if parsed.get("attempt_id") == record.attempt_id:
                    raise ValueError(
                        f"Duplicate attempt_id {record.attempt_id!r} rejected; retries must use "
                        "distinct attempt_id values to preserve earlier attempts."
                    )

            passed_int: int | None = None
            if record.evaluation is not None and record.evaluation.passed is not None:
                passed_int = 1 if record.evaluation.passed else 0

            with sqlite3.connect(self._sqlite_path) as conn:
                conn.execute(
                    """
                    INSERT INTO runs (
                        attempt_id, experiment_id, task_id, task_title, arm, status,
                        termination_reason, passed, initial_context_tokens,
                        initial_context_tokenizer_id, total_input_tokens, total_output_tokens,
                        total_cache_read_tokens, total_cache_creation_tokens, total_cost_usd,
                        agent_turns, total_tool_calls, execution_seconds, commit_sha,
                        working_tree_sha256, patch_sha256, started_at_utc, finished_at_utc,
                        error, record_json
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        record.attempt_id,
                        record.experiment_id,
                        record.task_id,
                        record.task_title,
                        record.arm.value,
                        record.status.value,
                        record.termination_reason,
                        passed_int,
                        record.usage_totals.initial_graphlox_context_tokens,
                        record.usage_totals.initial_context_tokenizer_id,
                        record.usage_totals.total_model_input_tokens,
                        record.usage_totals.total_model_output_tokens,
                        record.usage_totals.total_cache_read_tokens,
                        record.usage_totals.total_cache_creation_tokens,
                        record.usage_totals.total_cost_usd,
                        record.agent_turns,
                        record.total_tool_calls,
                        round(record.total_execution_seconds, 3),
                        record.workspace.commit_sha,
                        record.workspace.working_tree_sha256,
                        record.final_patch_sha256,
                        record.started_at_utc,
                        record.finished_at_utc,
                        self._redactor.redact(record.error) if record.error else None,
                        safe_line,
                    ),
                )
                for call in record.model_calls:
                    conn.execute(
                        """
                        INSERT INTO model_calls (
                            attempt_id, call_index, turn_index, model_requested, model_reported,
                            response_id, input_tokens, output_tokens, total_tokens,
                            cache_read_tokens, cache_creation_tokens, cost_usd, raw_usage_json,
                            latency_ms, request_timestamp_utc, response_timestamp_utc,
                            finish_reason, error, request_params_json, messages_json, tools_json,
                            assistant_json, tool_results_json
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                        )
                        """,
                        (
                            record.attempt_id,
                            call.call_index,
                            call.turn_index,
                            call.model_requested,
                            call.model_reported,
                            call.response_id,
                            call.usage.input_tokens,
                            call.usage.output_tokens,
                            call.usage.total_tokens,
                            call.usage.cache_read_tokens,
                            call.usage.cache_creation_tokens,
                            call.usage.cost_usd,
                            json.dumps(call.usage.raw_usage, sort_keys=True)
                            if call.usage.raw_usage is not None
                            else None,
                            round(call.latency_ms, 3),
                            call.request_timestamp_utc,
                            call.response_timestamp_utc,
                            call.finish_reason,
                            self._redactor.redact(call.error) if call.error else None,
                            self._redactor.redact(json.dumps(call.request_params, sort_keys=True)),
                            self._redactor.redact(
                                json.dumps(list(call.normalized_messages), sort_keys=True)
                            ),
                            self._redactor.redact(
                                json.dumps(list(call.tool_definitions), sort_keys=True)
                            ),
                            self._redactor.redact(
                                json.dumps(call.assistant_message, sort_keys=True)
                            )
                            if call.assistant_message is not None
                            else None,
                            self._redactor.redact(
                                json.dumps(list(call.tool_results_after_call), sort_keys=True)
                            ),
                        ),
                    )
                for tr in record.tool_traces:
                    conn.execute(
                        """
                        INSERT INTO tool_calls (
                            attempt_id, call_id, turn_index, tool_name, ok, blocked_by_limit,
                            latency_ms, started_at_utc, finished_at_utc, files_accessed_json,
                            files_modified_json, arguments_json, output_text, error
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.attempt_id,
                            tr.call_id,
                            tr.turn_index,
                            tr.tool_name,
                            1 if tr.ok else 0,
                            1 if tr.blocked_by_limit else 0,
                            round(tr.latency_ms, 3),
                            tr.started_at_utc,
                            tr.finished_at_utc,
                            json.dumps(list(tr.files_accessed)),
                            json.dumps(list(tr.files_modified)),
                            self._redactor.redact(json.dumps(tr.arguments, sort_keys=True)),
                            self._redactor.redact(tr.output),
                            self._redactor.redact(tr.error) if tr.error else None,
                        ),
                    )
                conn.commit()

            _atomic_write_text(self._jsonl_path, existing + safe_line + "\n")
