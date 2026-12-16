"""Optional Langfuse observability adapter for the GraphLox pilot runner.

Design guarantees:
- Langfuse is strictly optional and NEVER a mandatory runtime dependency.
- Local JSONL and SQLite stores remain the authoritative experiment records.
- Proprietary source-code logging is configurable via
  ``ObservabilityConfig.capture_prompts_and_code`` (defaults to ``False``:
  prompt/code payloads are replaced with SHA-256 fingerprints + character lengths).
- All outbound payloads pass through :class:`PilotCredentialRedactor`.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

from graphlox.pilot.provider import PilotCredentialRedactor
from graphlox.pilot.schema import (
    ModelCallRecord,
    ObservabilityConfig,
    PilotArm,
    PilotRunRecord,
    ToolCallTrace,
)


def _fingerprint_payload(obj: Any) -> dict[str, Any]:
    raw = json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False)
    return {
        "redacted_for_privacy": True,
        "chars": len(raw),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }


@dataclass(frozen=True, slots=True)
class ObservabilityStatus:
    """Preflight status for optional Langfuse integration."""

    enabled: bool
    sdk_installed: bool
    credentials_present: bool
    capture_prompts_and_code: bool
    active: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "sdk_installed": self.sdk_installed,
            "credentials_present": self.credentials_present,
            "capture_prompts_and_code": self.capture_prompts_and_code,
            "active": self.active,
            "detail": self.detail,
        }


class PilotObserver(Protocol):
    """Lifecycle hooks for experiment trace observability."""

    def start_run(
        self,
        *,
        experiment_id: str,
        attempt_id: str,
        task_id: str,
        arm: PilotArm,
        metadata: dict[str, Any],
    ) -> Any: ...

    def record_model_call(self, trace_handle: Any, call: ModelCallRecord) -> None: ...

    def record_tool_call(self, trace_handle: Any, tool: ToolCallTrace) -> None: ...

    def finish_run(self, trace_handle: Any, record: PilotRunRecord) -> None: ...

    def flush(self) -> None: ...


class NoOpObserver:
    """Default zero-dependency observer used whenever Langfuse is disabled or absent."""

    def start_run(
        self,
        *,
        experiment_id: str,
        attempt_id: str,
        task_id: str,
        arm: PilotArm,
        metadata: dict[str, Any],
    ) -> Any:
        return None

    def record_model_call(self, trace_handle: Any, call: ModelCallRecord) -> None:
        return None

    def record_tool_call(self, trace_handle: Any, tool: ToolCallTrace) -> None:
        return None

    def finish_run(self, trace_handle: Any, record: PilotRunRecord) -> None:
        return None

    def flush(self) -> None:
        return None


def inspect_langfuse_status(config: ObservabilityConfig) -> ObservabilityStatus:
    """Inspect whether optional Langfuse SDK and credentials are available (no network call)."""
    if not config.langfuse_enabled:
        return ObservabilityStatus(
            enabled=False,
            sdk_installed=False,
            credentials_present=False,
            capture_prompts_and_code=config.capture_prompts_and_code,
            active=False,
            detail="Langfuse disabled in pilot configuration (local JSONL/SQLite authoritative)",
        )
    sdk_ok = True
    try:
        importlib.import_module("langfuse")
    except ImportError:
        sdk_ok = False
    pub = bool(os.environ.get(config.langfuse_public_key_env, "").strip())
    sec = bool(os.environ.get(config.langfuse_secret_key_env, "").strip())
    creds_ok = pub and sec
    active = sdk_ok and creds_ok
    if active:
        detail = f"Langfuse active (capture_prompts_and_code={config.capture_prompts_and_code})"
    else:
        missing: list[str] = []
        if not sdk_ok:
            missing.append("langfuse package not installed")
        if not pub:
            missing.append(f"{config.langfuse_public_key_env} unset")
        if not sec:
            missing.append(f"{config.langfuse_secret_key_env} unset")
        detail = "Langfuse fallback to no-op: " + "; ".join(missing)
    return ObservabilityStatus(
        enabled=True,
        sdk_installed=sdk_ok,
        credentials_present=creds_ok,
        capture_prompts_and_code=config.capture_prompts_and_code,
        active=active,
        detail=detail,
    )


class LangfusePilotObserver:
    """Optional Langfuse trace emitter supporting v2/v3 client styles and mock injection."""

    def __init__(
        self,
        config: ObservabilityConfig,
        *,
        client: Any | None = None,
        redactor: PilotCredentialRedactor | None = None,
    ) -> None:
        self._config = config
        self._redactor = redactor or PilotCredentialRedactor()
        self._client = client
        self._warnings: list[str] = []

        if self._client is None and config.langfuse_enabled:
            status = inspect_langfuse_status(config)
            if status.active:
                try:
                    mod = importlib.import_module("langfuse")
                    cls = mod.Langfuse
                    kwargs: dict[str, Any] = {
                        "public_key": os.environ.get(config.langfuse_public_key_env, "").strip(),
                        "secret_key": os.environ.get(config.langfuse_secret_key_env, "").strip(),
                    }
                    host = os.environ.get(config.langfuse_host_env, "").strip()
                    if host:
                        kwargs["host"] = host
                    self._client = cls(**kwargs)
                except Exception as exc:  # noqa: BLE001
                    self._warnings.append(self._redactor.redact(f"Langfuse init skipped: {exc}"))
                    self._client = None
            else:
                self._warnings.append(status.detail)

    @property
    def is_active(self) -> bool:
        return self._client is not None

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    def _safe_payload(self, obj: Any) -> Any:
        if not self._config.capture_prompts_and_code:
            return _fingerprint_payload(obj)
        return self._redactor.redact_obj(obj)

    def start_run(
        self,
        *,
        experiment_id: str,
        attempt_id: str,
        task_id: str,
        arm: PilotArm,
        metadata: dict[str, Any],
    ) -> Any:
        if self._client is None:
            return None
        try:
            trace_fn = getattr(self._client, "trace", None)
            if callable(trace_fn):
                return trace_fn(
                    id=attempt_id,
                    name=f"pilot:{experiment_id}:{task_id}:{arm.value}",
                    session_id=f"{experiment_id}:{task_id}",
                    tags=[experiment_id, task_id, arm.value],
                    metadata=self._redactor.redact_obj(metadata),
                )
        except Exception as exc:  # noqa: BLE001
            self._warnings.append(self._redactor.redact(f"Langfuse start_run failed: {exc}"))
        return None

    def record_model_call(self, trace_handle: Any, call: ModelCallRecord) -> None:
        if trace_handle is None:
            return
        try:
            gen_fn = getattr(trace_handle, "generation", None)
            if not callable(gen_fn):
                return
            usage_payload: dict[str, Any] = {}
            if call.usage.input_tokens is not None:
                usage_payload["input"] = call.usage.input_tokens
            if call.usage.output_tokens is not None:
                usage_payload["output"] = call.usage.output_tokens
            if call.usage.total_tokens is not None:
                usage_payload["total"] = call.usage.total_tokens
            gen_fn(
                name=f"model_call_{call.call_index}_turn_{call.turn_index}",
                model=call.model_reported or call.model_requested,
                input=self._safe_payload(
                    {
                        "messages": list(call.normalized_messages),
                        "tools": list(call.tool_definitions),
                    }
                ),
                output=self._safe_payload(call.assistant_message),
                usage=usage_payload or None,
                level="ERROR" if call.error else "DEFAULT",
                status_message=self._redactor.redact(call.error) if call.error else None,
                metadata={
                    "call_index": call.call_index,
                    "turn_index": call.turn_index,
                    "latency_ms": round(call.latency_ms, 3),
                    "cache_read_tokens": call.usage.cache_read_tokens,
                    "cache_creation_tokens": call.usage.cache_creation_tokens,
                    "cost_usd": call.usage.cost_usd,
                    "finish_reason": call.finish_reason,
                },
            )
        except Exception as exc:  # noqa: BLE001
            self._warnings.append(self._redactor.redact(f"Langfuse model_call failed: {exc}"))

    def record_tool_call(self, trace_handle: Any, tool: ToolCallTrace) -> None:
        if trace_handle is None:
            return
        try:
            span_fn = getattr(trace_handle, "span", None)
            if not callable(span_fn):
                return
            span_fn(
                name=f"tool:{tool.tool_name}",
                input=self._safe_payload(tool.arguments),
                output=self._safe_payload(tool.output),
                level="ERROR" if not tool.ok else "DEFAULT",
                status_message=self._redactor.redact(tool.error) if tool.error else None,
                metadata={
                    "call_id": tool.call_id,
                    "turn_index": tool.turn_index,
                    "ok": tool.ok,
                    "latency_ms": round(tool.latency_ms, 3),
                    "files_accessed": list(tool.files_accessed),
                    "files_modified": list(tool.files_modified),
                },
            )
        except Exception as exc:  # noqa: BLE001
            self._warnings.append(self._redactor.redact(f"Langfuse tool_call failed: {exc}"))

    def finish_run(self, trace_handle: Any, record: PilotRunRecord) -> None:
        if trace_handle is None:
            return
        try:
            upd_fn = getattr(trace_handle, "update", None)
            if callable(upd_fn):
                upd_fn(
                    output={
                        "status": record.status.value,
                        "passed": (
                            record.evaluation.passed if record.evaluation is not None else None
                        ),
                        "changed_files": list(record.changed_files),
                        "usage_totals": record.usage_totals.to_dict(),
                        "agent_turns": record.agent_turns,
                        "total_tool_calls": record.total_tool_calls,
                        "total_execution_seconds": round(record.total_execution_seconds, 3),
                        "error": self._redactor.redact(record.error) if record.error else None,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            self._warnings.append(self._redactor.redact(f"Langfuse finish_run failed: {exc}"))

    def flush(self) -> None:
        if self._client is None:
            return
        try:
            flush_fn = getattr(self._client, "flush", None)
            if callable(flush_fn):
                flush_fn()
        except Exception as exc:  # noqa: BLE001
            self._warnings.append(self._redactor.redact(f"Langfuse flush failed: {exc}"))


def create_observer(
    config: ObservabilityConfig,
    *,
    client: Any | None = None,
) -> PilotObserver:
    """Create either an optional Langfuse observer or a zero-overhead no-op observer."""
    if not config.langfuse_enabled and client is None:
        return NoOpObserver()
    return LangfusePilotObserver(config, client=client)
