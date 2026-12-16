"""GraphLox Controlled Coding Experiment Runner (Development Pilot).

Standalone, isolated pilot runner comparing an AI coding agent working:
- Arm A (Baseline): without GraphLox context injection.
- Arm B (GraphLox): with frozen ADCO v1.2.1 context injection.

This package is strictly isolated from frozen ADCO v1.1 (``optimization``),
frozen ADCO v1.2.1 (``adco_v121``), and the frozen Phase 4 held-out runner
(``live_eval``).
"""

from graphlox.pilot.agent import (
    ControlledCodingAgent,
    PilotAgentOutcome,
    build_initial_user_message,
)
from graphlox.pilot.config import PilotConfigError, load_held_out_task_ids, load_pilot_config
from graphlox.pilot.context import generate_arm_b_context
from graphlox.pilot.evaluation import evaluate_workspace
from graphlox.pilot.observability import (
    LangfusePilotObserver,
    NoOpObserver,
    ObservabilityStatus,
    PilotObserver,
    create_observer,
    inspect_langfuse_status,
)
from graphlox.pilot.provider import (
    ChatCompletionOutcome,
    LiteLLMProvider,
    PilotCredentialRedactor,
    PilotModelClient,
    ProviderReadiness,
    build_litellm_request_kwargs,
    extract_litellm_usage,
    infer_api_key_env,
    is_anthropic_model,
)
from graphlox.pilot.report import (
    build_comparison_summary,
    render_comparison_markdown,
    write_comparison_reports,
)
from graphlox.pilot.runner import (
    PilotExecutionSummary,
    PilotExperimentRunner,
    PilotPreflightSummary,
)
from graphlox.pilot.schema import (
    DEFAULT_PILOT_SYSTEM_PROMPT,
    PILOT_SCHEMA_VERSION,
    AgentLimitsConfig,
    GraphLoxContextConfig,
    GraphLoxContextRecord,
    ModelCallRecord,
    ModelCallUsage,
    ObservabilityConfig,
    PilotArm,
    PilotExperimentConfig,
    PilotModelConfig,
    PilotRepoConfig,
    PilotRunRecord,
    PilotTaskConfig,
    PilotUsageTotals,
    SelectedSpanRecord,
    TestEvaluationResult,
    ToolCallTrace,
    WorkspaceSnapshot,
    aggregate_usage_totals,
)
from graphlox.pilot.store import PilotResultStore
from graphlox.pilot.tools import (
    TOOL_DEFINITIONS,
    WorkspaceToolError,
    WorkspaceToolset,
    build_sanitized_subprocess_env,
)
from graphlox.pilot.workspace import IsolatedWorkspace, create_isolated_workspace

__all__ = [
    "AgentLimitsConfig",
    "ChatCompletionOutcome",
    "ControlledCodingAgent",
    "DEFAULT_PILOT_SYSTEM_PROMPT",
    "GraphLoxContextConfig",
    "GraphLoxContextRecord",
    "IsolatedWorkspace",
    "LangfusePilotObserver",
    "LiteLLMProvider",
    "ModelCallRecord",
    "ModelCallUsage",
    "NoOpObserver",
    "ObservabilityConfig",
    "ObservabilityStatus",
    "PILOT_SCHEMA_VERSION",
    "PilotAgentOutcome",
    "PilotArm",
    "PilotConfigError",
    "PilotCredentialRedactor",
    "PilotExecutionSummary",
    "PilotExperimentConfig",
    "PilotExperimentRunner",
    "PilotModelClient",
    "PilotModelConfig",
    "PilotObserver",
    "PilotPreflightSummary",
    "PilotRepoConfig",
    "PilotResultStore",
    "PilotRunRecord",
    "PilotTaskConfig",
    "PilotUsageTotals",
    "ProviderReadiness",
    "SelectedSpanRecord",
    "TOOL_DEFINITIONS",
    "TestEvaluationResult",
    "ToolCallTrace",
    "WorkspaceSnapshot",
    "WorkspaceToolError",
    "WorkspaceToolset",
    "aggregate_usage_totals",
    "build_comparison_summary",
    "build_initial_user_message",
    "build_litellm_request_kwargs",
    "build_sanitized_subprocess_env",
    "create_isolated_workspace",
    "create_observer",
    "evaluate_workspace",
    "extract_litellm_usage",
    "generate_arm_b_context",
    "infer_api_key_env",
    "inspect_langfuse_status",
    "is_anthropic_model",
    "load_held_out_task_ids",
    "load_pilot_config",
    "render_comparison_markdown",
    "write_comparison_reports",
]
