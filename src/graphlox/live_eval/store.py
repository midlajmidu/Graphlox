"""Atomic, append-only live evaluation result store with attempt preservation (Stage 4.4A.6/8).

Guarantees:
- Every attempted run (including ``FAILED``, ``TIMED_OUT``, ``INFRASTRUCTURE_ERROR``) is
  persisted atomically via temporary file + ``os.replace``.
- Retries receive distinct ``attempt_id`` identifiers and NEVER overwrite earlier attempts.
- Thread-safe under concurrent execution via an internal lock.
- Supports deterministic resume-after-interruption and duplicate-completed-run prevention.
- Keeps raw model outputs, delivered contexts, patches, and Docker logs in separate
  artifact files referenced from the JSONL result record.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from graphlox.live_eval.providers import CredentialRedactor
from graphlox.live_eval.schema import AttemptArtifactRefs, LiveRunRecord, RunStatus


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


class LiveEvalResultStore:
    """Thread-safe atomic store for Phase 4 live evaluation records and raw artifacts."""

    def __init__(
        self,
        output_dir: Path | str,
        experiment_id: str,
        *,
        redactor: CredentialRedactor | None = None,
    ) -> None:
        self._root = Path(output_dir).resolve()
        self._experiment_id = experiment_id
        self._exp_dir = self._root / experiment_id
        self._records_path = self._exp_dir / "records.jsonl"
        self._artifacts_dir = self._exp_dir / "artifacts"
        self._lock = threading.Lock()
        self._redactor = redactor or CredentialRedactor()

    @property
    def experiment_dir(self) -> Path:
        return self._exp_dir

    @property
    def records_path(self) -> Path:
        return self._records_path

    def write_attempt_artifacts(
        self,
        *,
        attempt_id: str,
        delivered_context: str | None = None,
        raw_model_output: str | None = None,
        patch_text: str | None = None,
        docker_stdout: str | None = None,
        docker_stderr: str | None = None,
    ) -> AttemptArtifactRefs:
        """Persist raw model outputs & logs atomically in separate per-attempt artifact files."""
        attempt_dir = self._artifacts_dir / attempt_id
        attempt_dir.mkdir(parents=True, exist_ok=True)

        def _save(filename: str, text: str | None) -> str | None:
            if text is None:
                return None
            safe = self._redactor.redact(text)
            dest = attempt_dir / filename
            _atomic_write_text(dest, safe)
            return str(dest.relative_to(self._exp_dir))

        return AttemptArtifactRefs(
            delivered_context_path=_save("delivered_context.txt", delivered_context),
            raw_model_output_path=_save("raw_model_output.txt", raw_model_output),
            patch_path=_save("generated.patch", patch_text),
            docker_stdout_path=_save("docker_stdout.log", docker_stdout),
            docker_stderr_path=_save("docker_stderr.log", docker_stderr),
        )

    def load_raw_records(self) -> list[dict[str, Any]]:
        """Read all persisted attempt records in append order."""
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> list[dict[str, Any]]:
        if not self._records_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self._records_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                out.append(json.loads(stripped))
        return out

    def completed_run_keys(self) -> set[tuple[str, str, int]]:
        """Return ``(task_id, arm, budget)`` keys that already reached ``RunStatus.COMPLETED``."""
        keys: set[tuple[str, str, int]] = set()
        for rec in self.load_raw_records():
            if rec.get("run_status") == RunStatus.COMPLETED.value:
                ident = rec.get("identity", {})
                ret = rec.get("retrieval") or {}
                keys.add(
                    (
                        str(ident.get("task_id", "")),
                        str(ident.get("experiment_arm", "")),
                        int(ret.get("token_budget", 0)),
                    )
                )
        return keys

    def attempt_count_for(self, task_id: str, arm: str, budget: int) -> int:
        """Count existing attempts for ``(task_id, arm, budget)`` to assign next attempt number."""
        count = 0
        for rec in self.load_raw_records():
            ident = rec.get("identity", {})
            ret = rec.get("retrieval") or {}
            if (
                ident.get("task_id") == task_id
                and ident.get("experiment_arm") == arm
                and int(ret.get("token_budget", budget)) == budget
            ):
                count += 1
        return count

    def append_record(self, record: LiveRunRecord) -> None:
        """Atomically append *record* without mutating or deleting any previous attempt."""
        safe_line = self._redactor.redact(record.to_json())
        with self._lock:
            existing = (
                self._records_path.read_text(encoding="utf-8")
                if self._records_path.exists()
                else ""
            )
            # Enforce unique attempt_id so retries can NEVER overwrite earlier attempts.
            for line in existing.splitlines():
                if not line.strip():
                    continue
                parsed = json.loads(line)
                if parsed.get("identity", {}).get("attempt_id") == record.attempt_id:
                    raise ValueError(
                        f"Duplicate attempt_id {record.attempt_id!r} rejected; retries must use a "
                        f"distinct attempt_id to preserve original outcomes"
                    )
            new_content = existing + safe_line + "\n"
            _atomic_write_text(self._records_path, new_content)

    def export_summary(self, output_path: Path | str, *, fmt: str = "json") -> Path:
        """Export a deterministic summary report (JSON or CSV) from persisted JSONL records."""
        records = self.load_raw_records()
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        rows: list[dict[str, Any]] = []
        for rec in records:
            ident = rec.get("identity", {})
            ret = rec.get("retrieval") or {}
            ag = rec.get("agent") or {}
            usg = rec.get("usage") or {}
            val = rec.get("validation") or {}
            rows.append(
                {
                    "experiment_id": ident.get("experiment_id"),
                    "run_id": ident.get("run_id"),
                    "attempt_id": ident.get("attempt_id"),
                    "task_id": ident.get("task_id"),
                    "repository_id": ident.get("repository_id"),
                    "experiment_arm": ident.get("experiment_arm"),
                    "algorithm_version": ident.get("algorithm_version"),
                    "token_budget": ret.get("token_budget"),
                    "run_status": rec.get("run_status"),
                    "failure_category": rec.get("failure_category"),
                    "test_outcome": val.get("test_outcome"),
                    "docker_status": val.get("docker_execution_status"),
                    "retrieval_tokens": ret.get("retrieval_token_count"),
                    "budget_compliant": ret.get("budget_compliant"),
                    "tier2_complete_ratio": ret.get("tier2_complete_ratio"),
                    "input_tokens": usg.get("input_tokens"),
                    "output_tokens": usg.get("output_tokens"),
                    "cache_read_tokens": usg.get("cache_read_tokens"),
                    "cache_creation_tokens": usg.get("cache_creation_tokens"),
                    "billed_cost": usg.get("billed_cost"),
                    "usage_drop": ag.get("usage_drop"),
                }
            )

        if fmt == "csv":
            fieldnames = list(rows[0].keys()) if rows else ["attempt_id", "run_status"]
            with target.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            return target

        summary_payload = {
            "experiment_id": self._experiment_id,
            "total_attempts": len(records),
            "status_counts": {
                st.value: sum(1 for r in records if r.get("run_status") == st.value)
                for st in RunStatus
            },
            "passed_count": sum(
                1 for r in records if (r.get("validation") or {}).get("test_outcome") is True
            ),
            "rows": rows,
        }
        _atomic_write_text(
            target, json.dumps(summary_payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
        )
        return target
