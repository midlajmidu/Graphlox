"""LiteLLM Python SDK provider abstraction with strict credential redaction.

Remediation guarantees (B2, B5, B6):
- Uses LiteLLM's Python SDK (``litellm.completion`` / ``litellm.completion_cost``)
  without making LiteLLM a mandatory import for core GraphLox.
- Handles provider-specific parameter constraints cleanly (e.g. omitting ``None``
  parameters, omitting ``seed`` and conflicting ``top_p`` when targeting Anthropic
  models, and passing ``drop_params=True`` when enabled).
- Records effective per-call ``request_params``, exact normalized ``messages``,
  and ``tool_definitions`` BEFORE each call for exact request reconstruction.
- Preserves nullable assistant ``content`` (``str | None``) without coercing
  ``None`` to ``""``.
- Captures raw provider ``usage`` alongside normalized token/cache/cost metrics,
  leaving unavailable fields strictly ``None``.
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from graphlox.live_eval.providers import CredentialRedactor
from graphlox.pilot.schema import ModelCallUsage, PilotModelConfig

_EXTRA_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"pk-lf-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-lf-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-or-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"gsk_[A-Za-z0-9_\-]{12,}"),
)

_PROVIDER_PREFIX_TO_ENV: tuple[tuple[str, str], ...] = (
    ("anthropic/", "ANTHROPIC_API_KEY"),
    ("claude-", "ANTHROPIC_API_KEY"),
    ("openai/", "OPENAI_API_KEY"),
    ("gpt-", "OPENAI_API_KEY"),
    ("o1-", "OPENAI_API_KEY"),
    ("o3-", "OPENAI_API_KEY"),
    ("o4-", "OPENAI_API_KEY"),
    ("gemini/", "GEMINI_API_KEY"),
    ("openrouter/", "OPENROUTER_API_KEY"),
    ("deepseek/", "DEEPSEEK_API_KEY"),
    ("groq/", "GROQ_API_KEY"),
    ("mistral/", "MISTRAL_API_KEY"),
    ("together_ai/", "TOGETHERAI_API_KEY"),
)

_KNOWN_SECRET_ENV_VARS: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "TOGETHERAI_API_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_PUBLIC_KEY",
)


def is_anthropic_model(model: str) -> bool:
    """Return True when *model* targets Anthropic Messages API via LiteLLM."""
    lowered = model.strip().lower()
    return lowered.startswith(("anthropic/", "claude-"))


class PilotCredentialRedactor:
    """Extends GraphLox's ``CredentialRedactor`` to also scrub Langfuse/OpenRouter keys."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        env_secrets = [
            os.environ.get(var, "").strip()
            for var in _KNOWN_SECRET_ENV_VARS
            if os.environ.get(var, "").strip()
        ]
        all_secrets = [s for s in (*secrets, *env_secrets) if s and len(s) >= 6]
        self._base = CredentialRedactor(all_secrets)

    def redact(self, text: str) -> str:
        out = self._base.redact(text)
        for pat in _EXTRA_SECRET_PATTERNS:
            out = pat.sub("[REDACTED_CREDENTIAL]", out)
        return out

    def redact_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, list):
            return [self.redact_obj(v) for v in obj]
        if isinstance(obj, tuple):
            return [self.redact_obj(v) for v in obj]
        if isinstance(obj, dict):
            return {str(k): self.redact_obj(v) for k, v in obj.items()}
        return obj


def infer_api_key_env(model: str, explicit_env: str | None = None) -> str | None:
    """Resolve the environment variable expected for *model* (None for local Ollama)."""
    if explicit_env:
        return explicit_env.strip()
    lowered = model.strip().lower()
    if lowered.startswith(("ollama/", "ollama_chat/")):
        return None
    for prefix, env_name in _PROVIDER_PREFIX_TO_ENV:
        if lowered.startswith(prefix):
            return env_name
    return "OPENAI_API_KEY"


@dataclass(frozen=True, slots=True)
class ProviderReadiness:
    """Zero-cost preflight status for LiteLLM SDK and environment credentials."""

    model: str
    litellm_installed: bool
    required_api_key_env: str | None
    credentials_present: bool
    ready: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "litellm_installed": self.litellm_installed,
            "required_api_key_env": self.required_api_key_env,
            "credentials_present": self.credentials_present,
            "ready": self.ready,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class ChatCompletionOutcome:
    """Normalized model call outcome returned by :class:`PilotModelClient`."""

    request_timestamp_utc: str
    response_timestamp_utc: str
    latency_ms: float
    model_requested: str
    model_reported: str | None
    response_id: str | None
    normalized_messages: tuple[dict[str, Any], ...]
    tool_definitions: tuple[dict[str, Any], ...]
    assistant_message: dict[str, Any] | None
    finish_reason: str | None
    usage: ModelCallUsage
    error: str | None = None
    request_params: dict[str, Any] = field(default_factory=dict)


class PilotModelClient(Protocol):
    """Abstract model client protocol implemented by :class:`LiteLLMProvider`."""

    def check_readiness(self, model_config: PilotModelConfig) -> ProviderReadiness: ...

    def complete(
        self,
        *,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
        model_config: PilotModelConfig,
    ) -> ChatCompletionOutcome: ...


def normalize_messages(messages: Sequence[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Deep-copy and normalize OpenAI/LiteLLM chat messages before model invocation."""
    normalized: list[dict[str, Any]] = []
    for msg in messages:
        entry: dict[str, Any] = {"role": str(msg["role"])}
        if "content" in msg:
            entry["content"] = copy.deepcopy(msg["content"])
        if "tool_calls" in msg and msg["tool_calls"] is not None:
            entry["tool_calls"] = copy.deepcopy(msg["tool_calls"])
        if "tool_call_id" in msg and msg["tool_call_id"] is not None:
            entry["tool_call_id"] = str(msg["tool_call_id"])
        if "name" in msg and msg["name"] is not None:
            entry["name"] = str(msg["name"])
        normalized.append(entry)
    return tuple(normalized)


def normalize_tool_definitions(tools: Sequence[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Deep-copy tool schema definitions so pre-call records are immutable snapshots."""
    return tuple(copy.deepcopy(dict(t)) for t in tools)


def build_litellm_request_kwargs(
    *,
    norm_messages: Sequence[dict[str, Any]],
    norm_tools: Sequence[dict[str, Any]],
    model_config: PilotModelConfig,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Construct provider-compatible ``litellm.completion`` kwargs and auditable ``request_params``.

    Prevents known provider rejections (B2):
    - Omits ``temperature``, ``top_p``, and ``seed`` whenever they are ``None``.
    - For Anthropic models: omits unsupported ``seed`` and drops ``top_p`` if
      ``temperature`` is already specified (Claude 4 rejects both simultaneously).
    - Passes ``drop_params=True`` when ``model_config.drop_params`` is enabled.
    """
    anthropic = is_anthropic_model(model_config.model)

    params: dict[str, Any] = {
        "model": model_config.model,
        "max_tokens": model_config.max_tokens,
        "timeout": model_config.timeout_seconds,
    }
    if model_config.temperature is not None:
        params["temperature"] = model_config.temperature
    if model_config.top_p is not None and not (anthropic and model_config.temperature is not None):
        params["top_p"] = model_config.top_p
    if model_config.seed is not None and not anthropic:
        params["seed"] = model_config.seed
    if norm_tools:
        params["tool_choice"] = "auto"
    if model_config.drop_params:
        params["drop_params"] = True
    if model_config.api_base_env:
        base_url = os.environ.get(model_config.api_base_env, "").strip()
        if base_url:
            params["api_base"] = base_url
    for k, v in model_config.extra_params:
        if k in ("messages", "tools", "api_key"):
            continue
        params[k] = copy.deepcopy(v)

    kwargs = copy.deepcopy(params)
    kwargs["messages"] = list(copy.deepcopy(norm_messages))
    if norm_tools:
        kwargs["tools"] = list(copy.deepcopy(norm_tools))

    return kwargs, copy.deepcopy(params)


def _get_field(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _json_roundtrip_dict(mapping: dict[str, Any]) -> dict[str, Any]:
    parsed = json.loads(json.dumps(mapping, default=str))
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _serialize_raw_usage(raw_usage: Any) -> dict[str, Any] | None:
    """Convert a LiteLLM/Pydantic/dict usage object into a plain JSON-safe dictionary."""
    if raw_usage is None:
        return None
    if isinstance(raw_usage, dict):
        return _json_roundtrip_dict(raw_usage)
    model_dump = getattr(raw_usage, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
            if isinstance(dumped, dict):
                return _json_roundtrip_dict(dumped)
        except Exception:  # noqa: BLE001
            pass
    to_dict = getattr(raw_usage, "dict", None)
    if callable(to_dict):
        try:
            dumped = to_dict()
            if isinstance(dumped, dict):
                return _json_roundtrip_dict(dumped)
        except Exception:  # noqa: BLE001
            pass
    attrs = getattr(raw_usage, "__dict__", None)
    if isinstance(attrs, dict):
        return _json_roundtrip_dict({k: v for k, v in attrs.items() if not k.startswith("_")})
    return {"repr": str(raw_usage)}


def extract_litellm_usage(
    response: Any,
    *,
    cost_fn: Callable[..., Any] | None = None,
) -> ModelCallUsage:
    """Extract provider-reported token, raw usage, and cost metrics without fabricating zeros."""
    raw_usage = _get_field(response, "usage")
    if raw_usage is None:
        return ModelCallUsage(usage_source="unavailable", raw_usage=None)

    raw_usage_dict = _serialize_raw_usage(raw_usage)

    input_tokens = _as_optional_int(_get_field(raw_usage, "prompt_tokens"))
    if input_tokens is None:
        input_tokens = _as_optional_int(_get_field(raw_usage, "input_tokens"))

    output_tokens = _as_optional_int(_get_field(raw_usage, "completion_tokens"))
    if output_tokens is None:
        output_tokens = _as_optional_int(_get_field(raw_usage, "output_tokens"))

    total_tokens = _as_optional_int(_get_field(raw_usage, "total_tokens"))
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens

    prompt_details = _get_field(raw_usage, "prompt_tokens_details")
    cache_read = _as_optional_int(_get_field(raw_usage, "cache_read_input_tokens"))
    if cache_read is None and prompt_details is not None:
        cache_read = _as_optional_int(_get_field(prompt_details, "cached_tokens"))
        if cache_read is None:
            cache_read = _as_optional_int(_get_field(prompt_details, "cache_read_tokens"))

    cache_creation = _as_optional_int(_get_field(raw_usage, "cache_creation_input_tokens"))
    if cache_creation is None and prompt_details is not None:
        cache_creation = _as_optional_int(_get_field(prompt_details, "cache_creation_tokens"))

    cost_usd: float | None = None
    hidden = _get_field(response, "_hidden_params")
    if isinstance(hidden, dict):
        cost_usd = _as_optional_float(hidden.get("response_cost"))
    if cost_usd is None:
        cost_usd = _as_optional_float(_get_field(raw_usage, "cost"))
    if cost_usd is None and cost_fn is not None:
        try:
            computed = cost_fn(completion_response=response)
            cost_usd = _as_optional_float(computed)
        except Exception:  # noqa: BLE001
            cost_usd = None

    has_any = any(
        v is not None
        for v in (input_tokens, output_tokens, total_tokens, cache_read, cache_creation, cost_usd)
    )
    return ModelCallUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cache_read_tokens=cache_read,
        cache_creation_tokens=cache_creation,
        cost_usd=cost_usd,
        usage_source="litellm_provider_usage" if has_any else "unavailable",
        raw_usage=raw_usage_dict,
    )


def extract_assistant_message(response: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Normalize first choice assistant message, preserving nullable ``content`` (B2/B6)."""
    choices = _get_field(response, "choices")
    if not choices:
        return None, None
    first = choices[0]
    finish_reason_raw = _get_field(first, "finish_reason")
    finish_reason = str(finish_reason_raw) if finish_reason_raw is not None else None
    msg = _get_field(first, "message")
    if msg is None:
        return None, finish_reason

    content = _get_field(msg, "content")
    out: dict[str, Any] = {
        "role": str(_get_field(msg, "role") or "assistant"),
        "content": copy.deepcopy(content),  # Preserve None / str / content-blocks faithfully
    }
    raw_tool_calls = _get_field(msg, "tool_calls")
    if raw_tool_calls:
        norm_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(raw_tool_calls):
            fn = _get_field(tc, "function")
            fn_name = str(_get_field(fn, "name") or "")
            fn_args = _get_field(fn, "arguments")
            if fn_args is None:
                fn_args_str = "{}"
            elif isinstance(fn_args, str):
                fn_args_str = fn_args
            else:
                fn_args_str = json.dumps(fn_args, sort_keys=True)
            norm_calls.append(
                {
                    "id": str(_get_field(tc, "id") or f"call_{idx}"),
                    "type": str(_get_field(tc, "type") or "function"),
                    "function": {"name": fn_name, "arguments": fn_args_str},
                }
            )
        out["tool_calls"] = norm_calls
    return out, finish_reason


class LiteLLMProvider:
    """LiteLLM Python SDK model provider with dependency injection for offline testing."""

    def __init__(
        self,
        *,
        completion_fn: Callable[..., Any] | None = None,
        cost_fn: Callable[..., Any] | None = None,
        redactor: PilotCredentialRedactor | None = None,
    ) -> None:
        self._completion_fn = completion_fn
        self._cost_fn = cost_fn
        self._redactor = redactor or PilotCredentialRedactor()

    def _resolve_litellm_callables(
        self,
    ) -> tuple[Callable[..., Any], Callable[..., Any] | None]:
        if self._completion_fn is not None:
            return self._completion_fn, self._cost_fn
        try:
            mod = importlib.import_module("litellm")
        except ImportError as exc:
            raise RuntimeError(
                "LiteLLM Python SDK is not installed. Install pilot dependencies with "
                "`uv run --with litellm ...` or `uv pip install -r "
                "experiments/pilot/requirements-pilot.txt`."
            ) from exc
        comp = getattr(mod, "completion", None)
        if comp is None:
            raise RuntimeError("Installed `litellm` module does not expose `completion`.")
        c_fn = self._cost_fn if self._cost_fn is not None else getattr(mod, "completion_cost", None)
        return comp, c_fn

    def check_readiness(self, model_config: PilotModelConfig) -> ProviderReadiness:
        """Check LiteLLM availability and env credentials without making any API call."""
        env_var = infer_api_key_env(model_config.model, model_config.api_key_env)
        if self._completion_fn is not None:
            return ProviderReadiness(
                model=model_config.model,
                litellm_installed=True,
                required_api_key_env=env_var,
                credentials_present=True,
                ready=True,
                detail="Injected completion callable configured (mock/offline mode)",
            )

        litellm_ok = True
        try:
            importlib.import_module("litellm")
        except ImportError:
            litellm_ok = False

        if env_var is None:
            creds_ok = True
        else:
            creds_ok = bool(os.environ.get(env_var, "").strip())

        reasons: list[str] = []
        if not litellm_ok:
            reasons.append("litellm Python package not installed")
        if env_var is not None and not creds_ok:
            reasons.append(f"{env_var} is unset")

        ready = litellm_ok and creds_ok
        detail = (
            f"LiteLLM ready ({env_var} present, redacted)"
            if ready and env_var
            else ("LiteLLM ready (local provider)" if ready else "; ".join(reasons))
        )
        return ProviderReadiness(
            model=model_config.model,
            litellm_installed=litellm_ok,
            required_api_key_env=env_var,
            credentials_present=creds_ok,
            ready=ready,
            detail=detail,
        )

    def complete(
        self,
        *,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
        model_config: PilotModelConfig,
    ) -> ChatCompletionOutcome:
        """Invoke LiteLLM completion and return normalized outcome with exact pre-call snapshot."""
        norm_messages = normalize_messages(messages)
        norm_tools = normalize_tool_definitions(tools)
        kwargs, effective_params = build_litellm_request_kwargs(
            norm_messages=norm_messages,
            norm_tools=norm_tools,
            model_config=model_config,
        )
        req_ts = datetime.now(UTC).isoformat(timespec="milliseconds")
        t0 = time.perf_counter()

        env_var = infer_api_key_env(model_config.model, model_config.api_key_env)
        active_secrets: list[str] = []
        if self._completion_fn is None and env_var is not None:
            api_key = os.environ.get(env_var, "").strip()
            if not api_key:
                resp_ts = datetime.now(UTC).isoformat(timespec="milliseconds")
                return ChatCompletionOutcome(
                    request_timestamp_utc=req_ts,
                    response_timestamp_utc=resp_ts,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    model_requested=model_config.model,
                    model_reported=None,
                    response_id=None,
                    normalized_messages=norm_messages,
                    tool_definitions=norm_tools,
                    assistant_message=None,
                    finish_reason=None,
                    usage=ModelCallUsage(usage_source="unavailable"),
                    error=f"Missing required environment variable {env_var!r} for LiteLLM model "
                    f"{model_config.model!r}.",
                    request_params=effective_params,
                )
            active_secrets.append(api_key)

        redactor = PilotCredentialRedactor(active_secrets) if active_secrets else self._redactor
        safe_params = redactor.redact_obj(effective_params)
        try:
            comp_fn, cost_fn = self._resolve_litellm_callables()
            response = comp_fn(**kwargs)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            resp_ts = datetime.now(UTC).isoformat(timespec="milliseconds")

            assistant_msg, finish_reason = extract_assistant_message(response)
            usage = extract_litellm_usage(response, cost_fn=cost_fn)
            reported_model = _get_field(response, "model")
            resp_id = _get_field(response, "id")
            return ChatCompletionOutcome(
                request_timestamp_utc=req_ts,
                response_timestamp_utc=resp_ts,
                latency_ms=latency_ms,
                model_requested=model_config.model,
                model_reported=str(reported_model) if reported_model else None,
                response_id=str(resp_id) if resp_id else None,
                normalized_messages=norm_messages,
                tool_definitions=norm_tools,
                assistant_message=assistant_msg,
                finish_reason=finish_reason,
                usage=usage,
                error=None,
                request_params=safe_params,
            )
        except Exception as exc:  # noqa: BLE001
            latency_ms = (time.perf_counter() - t0) * 1000.0
            resp_ts = datetime.now(UTC).isoformat(timespec="milliseconds")
            return ChatCompletionOutcome(
                request_timestamp_utc=req_ts,
                response_timestamp_utc=resp_ts,
                latency_ms=latency_ms,
                model_requested=model_config.model,
                model_reported=None,
                response_id=None,
                normalized_messages=norm_messages,
                tool_definitions=norm_tools,
                assistant_message=None,
                finish_reason=None,
                usage=ModelCallUsage(usage_source="unavailable"),
                error=redactor.redact(f"{type(exc).__name__}: {exc}"),
                request_params=safe_params,
            )
