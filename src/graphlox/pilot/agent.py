"""Controlled multi-turn coding agent loop shared identically across Arm A and Arm B.

Remediation guarantees (B5, B6, B7, B8):
- Arm A receives zero GraphLox context; Arm B receives exact rendered ADCO v1.2.1 context.
- Records effective per-call ``request_params``, exact normalized ``messages``,
  ``tool_definitions``, nullable ``assistant_message.content``, and ``tool_results_after_call``.
- Records blocked tool calls (when ``max_tool_calls`` is reached) in ``tool_traces`` as
  well as in chat history and observability hooks.
- Distinguishes ``max_turns`` exhaustion (``RunStatus.TIMED_OUT``,
  ``termination_reason="max_turns_reached"``) from normal completion
  (``RunStatus.COMPLETED``, ``termination_reason="final_response"``).
- Separately tracks ``initial_context_files``, ``tool_accessed_files``,
  ``reread_context_files`` (initial context files later accessed via tools),
  ``additional_files_accessed``, and ``all_files_accessed``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from graphlox.live_eval.schema import RunStatus
from graphlox.pilot.observability import NoOpObserver, PilotObserver
from graphlox.pilot.provider import PilotModelClient
from graphlox.pilot.schema import (
    AgentLimitsConfig,
    GraphLoxContextRecord,
    ModelCallRecord,
    PilotArm,
    PilotModelConfig,
    PilotTaskConfig,
    PilotUsageTotals,
    ToolCallTrace,
    aggregate_usage_totals,
)
from graphlox.pilot.tools import TOOL_DEFINITIONS, WorkspaceToolset


def build_initial_user_message(
    *,
    task: PilotTaskConfig,
    arm: PilotArm,
    graphlox_context: GraphLoxContextRecord | None,
) -> str:
    """Build initial user message identically across arms, adding GraphLox context only for B."""
    parts: list[str] = [
        f"# Coding Task: {task.title} (`{task.task_id}`)",
        "",
        "## Task Description",
        task.description.strip(),
    ]
    if task.explicit_constraints:
        parts.append("")
        parts.append("## Explicit Constraints")
        for item in task.explicit_constraints:
            parts.append(f"- {item}")

    if arm == PilotArm.GRAPHLOX:
        if graphlox_context is None:
            raise ValueError("Arm B (GraphLox) requires a pre-generated GraphLoxContextRecord.")
        parts.extend(
            [
                "",
                "## GraphLox ADCO v1.2.1 Repository Context",
                graphlox_context.rendered_context,
            ]
        )
    elif graphlox_context is not None:
        raise ValueError("Arm A (Baseline) must NEVER receive a GraphLoxContextRecord.")

    parts.extend(
        [
            "",
            "## Instructions",
            "Use the provided repository tools to inspect, edit, and test the code. "
            "When finished, return a concise summary without further tool calls.",
        ]
    )
    return "\n".join(parts)


def _safe_parse_args(raw_arguments: Any) -> dict[str, Any]:
    if isinstance(raw_arguments, dict):
        return dict(raw_arguments)
    if isinstance(raw_arguments, str) and raw_arguments.strip():
        try:
            parsed = json.loads(raw_arguments)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {"raw": str(raw_arguments)}


@dataclass(frozen=True, slots=True)
class PilotAgentOutcome:
    """Complete execution output from the controlled multi-turn agent loop."""

    status: RunStatus
    termination_reason: str
    model_calls: tuple[ModelCallRecord, ...]
    tool_traces: tuple[ToolCallTrace, ...]
    initial_context_files: tuple[str, ...]
    tool_accessed_files: tuple[str, ...]
    reread_context_files: tuple[str, ...]
    additional_files_accessed: tuple[str, ...]
    all_files_accessed: tuple[str, ...]
    usage_totals: PilotUsageTotals
    agent_turns: int
    total_tool_calls: int
    final_summary: str
    error: str | None = None


class ControlledCodingAgent:
    """Minimal, deterministic multi-turn coding-agent loop identical across arms."""

    def __init__(
        self,
        *,
        provider: PilotModelClient,
        model_config: PilotModelConfig,
        limits: AgentLimitsConfig,
        system_prompt: str,
        observer: PilotObserver | None = None,
    ) -> None:
        self._provider = provider
        self._model_config = model_config
        self._limits = limits
        self._system_prompt = system_prompt
        self._observer = observer or NoOpObserver()

    def run(
        self,
        *,
        workspace_path: Path,
        task: PilotTaskConfig,
        arm: PilotArm,
        default_test_command: tuple[str, ...],
        graphlox_context: GraphLoxContextRecord | None,
        trace_handle: Any = None,
    ) -> PilotAgentOutcome:
        """Execute the agent loop inside *workspace_path* under identical limits."""
        toolset = WorkspaceToolset(
            workspace_root=workspace_path,
            default_test_command=task.test_command or default_test_command,
            limits=self._limits,
        )
        initial_user = build_initial_user_message(
            task=task,
            arm=arm,
            graphlox_context=graphlox_context,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._system_prompt},
            {"role": "user", "content": initial_user},
        ]

        model_calls: list[ModelCallRecord] = []
        tool_traces: list[ToolCallTrace] = []
        accessed_via_tools: set[str] = set()
        tool_calls_executed = 0
        final_summary = ""
        error_msg: str | None = None
        status = RunStatus.COMPLETED
        termination_reason = "final_response"

        for turn in range(1, self._limits.max_turns + 1):
            call_index = len(model_calls) + 1
            outcome = self._provider.complete(
                messages=messages,
                tools=TOOL_DEFINITIONS,
                model_config=self._model_config,
            )

            if outcome.error is not None or outcome.assistant_message is None:
                error_msg = outcome.error or "Model returned empty choice without assistant message"
                status = RunStatus.FAILED
                termination_reason = "provider_error"
                rec = ModelCallRecord(
                    call_index=call_index,
                    turn_index=turn,
                    request_timestamp_utc=outcome.request_timestamp_utc,
                    response_timestamp_utc=outcome.response_timestamp_utc,
                    latency_ms=outcome.latency_ms,
                    model_requested=outcome.model_requested,
                    model_reported=outcome.model_reported,
                    response_id=outcome.response_id,
                    normalized_messages=outcome.normalized_messages,
                    tool_definitions=outcome.tool_definitions,
                    assistant_message=outcome.assistant_message,
                    tool_results_after_call=(),
                    finish_reason=outcome.finish_reason,
                    usage=outcome.usage,
                    error=error_msg,
                    request_params=outcome.request_params,
                )
                model_calls.append(rec)
                self._observer.record_model_call(trace_handle, rec)
                break

            assistant_msg = outcome.assistant_message
            messages.append(assistant_msg)
            raw_tool_calls = assistant_msg.get("tool_calls") or []
            turn_tool_results: list[dict[str, Any]] = []

            if raw_tool_calls:
                for tc in raw_tool_calls:
                    tc_id = str(tc.get("id", f"call_{call_index}_{len(tool_traces) + 1}"))
                    fn = tc.get("function", {})
                    fn_name = str(fn.get("name", ""))
                    fn_args = fn.get("arguments", "{}")

                    if tool_calls_executed >= self._limits.max_tool_calls:
                        now_utc = datetime.now(UTC).isoformat(timespec="milliseconds")
                        limit_err = (
                            f"Tool-call limit reached ({self._limits.max_tool_calls}). "
                            "Please stop calling tools and provide your final summary."
                        )
                        blocked_trace = ToolCallTrace(
                            call_id=tc_id,
                            turn_index=turn,
                            tool_name=fn_name,
                            arguments=_safe_parse_args(fn_args),
                            started_at_utc=now_utc,
                            finished_at_utc=now_utc,
                            latency_ms=0.0,
                            ok=False,
                            output="",
                            error=limit_err,
                            blocked_by_limit=True,
                        )
                        tool_traces.append(blocked_trace)
                        self._observer.record_tool_call(trace_handle, blocked_trace)
                        tool_msg = {
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": fn_name,
                            "content": f"ERROR: {limit_err}",
                        }
                        messages.append(tool_msg)
                        turn_tool_results.append(tool_msg)
                        continue

                    tool_calls_executed += 1
                    trace = toolset.execute(
                        call_id=tc_id,
                        turn_index=turn,
                        tool_name=fn_name,
                        raw_arguments=fn_args,
                    )
                    tool_traces.append(trace)
                    accessed_via_tools.update(trace.files_accessed)
                    self._observer.record_tool_call(trace_handle, trace)

                    content_str = trace.output if trace.ok else f"ERROR: {trace.error}"
                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": fn_name,
                        "content": content_str,
                    }
                    messages.append(tool_msg)
                    turn_tool_results.append(tool_msg)

                rec = ModelCallRecord(
                    call_index=call_index,
                    turn_index=turn,
                    request_timestamp_utc=outcome.request_timestamp_utc,
                    response_timestamp_utc=outcome.response_timestamp_utc,
                    latency_ms=outcome.latency_ms,
                    model_requested=outcome.model_requested,
                    model_reported=outcome.model_reported,
                    response_id=outcome.response_id,
                    normalized_messages=outcome.normalized_messages,
                    tool_definitions=outcome.tool_definitions,
                    assistant_message=assistant_msg,
                    tool_results_after_call=tuple(turn_tool_results),
                    finish_reason=outcome.finish_reason,
                    usage=outcome.usage,
                    error=None,
                    request_params=outcome.request_params,
                )
                model_calls.append(rec)
                self._observer.record_model_call(trace_handle, rec)
                continue

            rec = ModelCallRecord(
                call_index=call_index,
                turn_index=turn,
                request_timestamp_utc=outcome.request_timestamp_utc,
                response_timestamp_utc=outcome.response_timestamp_utc,
                latency_ms=outcome.latency_ms,
                model_requested=outcome.model_requested,
                model_reported=outcome.model_reported,
                response_id=outcome.response_id,
                normalized_messages=outcome.normalized_messages,
                tool_definitions=outcome.tool_definitions,
                assistant_message=assistant_msg,
                tool_results_after_call=(),
                finish_reason=outcome.finish_reason,
                usage=outcome.usage,
                error=None,
                request_params=outcome.request_params,
            )
            model_calls.append(rec)
            self._observer.record_model_call(trace_handle, rec)
            final_summary = str(assistant_msg.get("content") or "")
            break
        else:
            status = RunStatus.TIMED_OUT
            termination_reason = "max_turns_reached"
            final_summary = (
                f"Reached max_turns ({self._limits.max_turns}) before final assistant summary."
            )

        initial_files = graphlox_context.selected_files if graphlox_context is not None else ()
        initial_set = set(initial_files)
        tool_accessed = tuple(sorted(accessed_via_tools))
        reread_files = tuple(sorted(accessed_via_tools & initial_set))
        additional_files = tuple(sorted(accessed_via_tools - initial_set))
        all_files = tuple(sorted(initial_set | accessed_via_tools))
        initial_ctx_tokens = (
            graphlox_context.initial_context_tokens if graphlox_context is not None else None
        )
        initial_ctx_tok_id = graphlox_context.tokenizer_id if graphlox_context is not None else None
        totals = aggregate_usage_totals(
            tuple(model_calls),
            initial_graphlox_context_tokens=initial_ctx_tokens,
            initial_context_tokenizer_id=initial_ctx_tok_id,
        )

        return PilotAgentOutcome(
            status=status,
            termination_reason=termination_reason,
            model_calls=tuple(model_calls),
            tool_traces=tuple(tool_traces),
            initial_context_files=initial_files,
            tool_accessed_files=tool_accessed,
            reread_context_files=reread_files,
            additional_files_accessed=additional_files,
            all_files_accessed=all_files,
            usage_totals=totals,
            agent_turns=len(model_calls),
            total_tool_calls=tool_calls_executed,
            final_summary=final_summary,
            error=error_msg,
        )
