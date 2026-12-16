"""Provider-neutral model abstraction with strict credential redaction (Stage 4.4A.3).

Supports commercial APIs (Anthropic Messages API, OpenAI Chat Completions API) and
local Ollama (explicitly selected only — NEVER silently falling back to a weaker model).
Uses Python stdlib ``urllib`` so core GraphLox adds zero third-party SDK dependencies.

Security guarantees:
- API keys are read strictly from environment variables.
- :class:`CredentialRedactor` scrubs active secrets and common API key patterns from all
  logs, exception messages, and serialized artifacts.
- Missing credentials raise :class:`AuthenticationError` immediately on preflight.
- Unavailable usage, cache, or cost fields remain ``None`` (never substituted with ``0``).
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from graphlox.live_eval.schema import FailureCategory, ModelMetadata, ProviderUsage

FROZEN_PHASE_4_SYSTEM_PROMPT = (
    "You are a software engineering assistant. You are given a GitHub issue description "
    "and a strictly budgeted repository context block. Produce a minimal, syntactically "
    "valid unified diff (`git apply` compatible) that resolves the issue without breaking "
    "existing tests. Output ONLY the unified diff enclosed in a single ```diff ... ``` "
    "fenced code block. Do not invent symbols or files not grounded in the provided context."
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{16,}"),
    re.compile(r"(?i)(authorization:\s*bearer\s+)[^\s\"']+"),
    re.compile(r"(?i)(x-api-key:\s*)[^\s\"']+"),
)


class CredentialRedactor:
    """Scrubs known API keys and credential patterns from arbitrary text/traces."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = tuple(
            sorted({s for s in secrets if s and len(s) >= 6}, key=len, reverse=True)
        )

    def redact(self, text: str) -> str:
        out = text
        for secret in self._secrets:
            out = out.replace(secret, "[REDACTED_CREDENTIAL]")
        for pat in _SECRET_PATTERNS:
            if pat.groups >= 1:
                out = pat.sub(r"\1[REDACTED_CREDENTIAL]", out)
            else:
                out = pat.sub("[REDACTED_CREDENTIAL]", out)
        return out


class ProviderError(RuntimeError):
    """Base error raised by model providers with explicit retryability and category."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        category: FailureCategory,
        retry_after_seconds: float | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.category = category
        self.retry_after_seconds = retry_after_seconds
        self.status_code = status_code


class AuthenticationError(ProviderError):
    """Missing or rejected credentials (non-retryable preflight/runtime error)."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(
            message,
            retryable=False,
            category=FailureCategory.PROVIDER_AUTH_ERROR,
            status_code=status_code,
        )


class RateLimitError(ProviderError):
    """Provider HTTP 429 rate-limit response (retryable with optional Retry-After)."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        status_code: int = 429,
    ) -> None:
        super().__init__(
            message,
            retryable=True,
            category=FailureCategory.PROVIDER_RATE_LIMITED,
            retry_after_seconds=retry_after_seconds,
            status_code=status_code,
        )


class ProviderTimeoutError(ProviderError):
    """Request exceeded configured wall-clock timeout (retryable)."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            retryable=True,
            category=FailureCategory.PROVIDER_TIMEOUT,
        )


class ProviderUnavailableError(ProviderError):
    """Provider endpoint unreachable or HTTP 5xx (retryable)."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(
            message,
            retryable=True,
            category=FailureCategory.PROVIDER_UNAVAILABLE,
            status_code=status_code,
        )


@dataclass(frozen=True, slots=True)
class FrozenInferenceConfig:
    """Frozen Phase 4.2/4.3 inference configuration applied identically across all arms."""

    temperature: float = 0.0
    top_p: float = 1.0
    seed: int = 42
    max_tokens: int = 2048
    num_ctx: int = 8192
    timeout_seconds: float = 180.0
    system_prompt: str = FROZEN_PHASE_4_SYSTEM_PROMPT

    def to_items(self) -> tuple[tuple[str, Any], ...]:
        return (
            ("temperature", self.temperature),
            ("top_p", self.top_p),
            ("seed", self.seed),
            ("max_tokens", self.max_tokens),
            ("num_ctx", self.num_ctx),
            ("timeout_seconds", self.timeout_seconds),
        )


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """Single provider-neutral generation request."""

    system_prompt: str
    user_prompt: str
    inference: FrozenInferenceConfig
    stream: bool = False
    on_chunk: Callable[[str], None] | None = None


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Structured provider response with null-safe usage and cost telemetry."""

    text: str
    model_identifier: str
    model_version: str | None
    request_id: str | None
    usage: ProviderUsage
    latency_ms: float
    raw_metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ProviderPreflightResult:
    """Outcome of verifying provider authentication/reachability without paid generation."""

    provider_name: str
    model_identifier: str
    ready: bool
    detail: str


class ModelProviderInterface(Protocol):
    """Provider-neutral model interface (Stage 4.4A.3)."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_identifier(self) -> str: ...

    def verify_auth(self) -> ProviderPreflightResult: ...

    def generate(self, request: ModelRequest) -> ModelResponse: ...

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata: ...


def _parse_retry_after(headers: Any) -> float | None:
    if headers is None:
        return None
    val = headers.get("Retry-After") or headers.get("retry-after")
    if val is None:
        return None
    try:
        return max(0.0, float(val))
    except ValueError:
        return None


def _http_post_json(
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
    redactor: CredentialRedactor,
) -> tuple[dict[str, Any], dict[str, str]]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            raw = resp.read().decode("utf-8")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return json.loads(raw), resp_headers
    except urllib.error.HTTPError as exc:
        code = exc.code
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:  # noqa: BLE001
            pass
        safe_msg = redactor.redact(f"HTTP {code}: {err_body}")
        if code in (401, 403):
            raise AuthenticationError(safe_msg, status_code=code) from None
        if code == 429:
            raise RateLimitError(
                safe_msg, retry_after_seconds=_parse_retry_after(exc.headers), status_code=code
            ) from None
        if code >= 500:
            raise ProviderUnavailableError(safe_msg, status_code=code) from None
        raise ProviderError(
            safe_msg,
            retryable=False,
            category=FailureCategory.INFRASTRUCTURE_ERROR,
            status_code=code,
        ) from None
    except TimeoutError:
        raise ProviderTimeoutError(
            f"Provider request timed out after {timeout_seconds:.1f}s"
        ) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ProviderTimeoutError(
                f"Provider request timed out after {timeout_seconds:.1f}s"
            ) from None
        raise ProviderUnavailableError(
            redactor.redact(f"Provider connection failed: {exc.reason}")
        ) from None


class AnthropicMessagesProvider:
    """Anthropic Messages API provider reading ``ANTHROPIC_API_KEY`` strictly from env."""

    def __init__(
        self,
        model_identifier: str = "claude-sonnet-4-20250514",
        *,
        api_key_env: str = "ANTHROPIC_API_KEY",
        base_url: str = "https://api.anthropic.com/v1/messages",
        anthropic_version: str = "2023-06-01",
    ) -> None:
        self._model = model_identifier
        self._api_key_env = api_key_env
        self._base_url = base_url
        self._anthropic_version = anthropic_version

    @property
    def provider_name(self) -> str:
        return "anthropic"

    @property
    def model_identifier(self) -> str:
        return self._model

    def _require_key(self) -> tuple[str, CredentialRedactor]:
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            raise AuthenticationError(
                f"Missing required environment variable {self._api_key_env!r} for Anthropic"
            )
        return key, CredentialRedactor([key])

    def verify_auth(self) -> ProviderPreflightResult:
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            return ProviderPreflightResult(
                provider_name=self.provider_name,
                model_identifier=self._model,
                ready=False,
                detail=f"{self._api_key_env} is unset",
            )
        return ProviderPreflightResult(
            provider_name=self.provider_name,
            model_identifier=self._model,
            ready=True,
            detail=f"{self._api_key_env} is present in environment (redacted)",
        )

    def generate(self, request: ModelRequest) -> ModelResponse:
        key, redactor = self._require_key()
        t0 = time.perf_counter()
        headers = {
            "x-api-key": key,
            "anthropic-version": self._anthropic_version,
            "content-type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": request.inference.max_tokens,
            "temperature": request.inference.temperature,
            "system": request.system_prompt,
            "messages": [{"role": "user", "content": request.user_prompt}],
        }
        data, resp_headers = _http_post_json(
            url=self._base_url,
            headers=headers,
            payload=payload,
            timeout_seconds=request.inference.timeout_seconds,
            redactor=redactor,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        parts = [
            blk.get("text", "")
            for blk in data.get("content", [])
            if isinstance(blk, dict) and blk.get("type") == "text"
        ]
        text = "".join(parts)
        if request.stream and request.on_chunk is not None and text:
            request.on_chunk(text)

        raw_usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        if raw_usage is not None:
            usage = ProviderUsage(
                input_tokens=(
                    int(raw_usage["input_tokens"]) if "input_tokens" in raw_usage else None
                ),
                output_tokens=(
                    int(raw_usage["output_tokens"]) if "output_tokens" in raw_usage else None
                ),
                cache_read_tokens=(
                    int(raw_usage["cache_read_input_tokens"])
                    if "cache_read_input_tokens" in raw_usage
                    else None
                ),
                cache_creation_tokens=(
                    int(raw_usage["cache_creation_input_tokens"])
                    if "cache_creation_input_tokens" in raw_usage
                    else None
                ),
                billed_cost=None,  # Anthropic API response does not emit billed USD directly
                cost_currency=None,
                usage_metadata_source="anthropic_messages_api",
            )
        else:
            usage = ProviderUsage(usage_metadata_source="unavailable")

        req_id = data.get("id") or resp_headers.get("request-id")
        return ModelResponse(
            text=text,
            model_identifier=self._model,
            model_version=str(data["model"]) if data.get("model") else None,
            request_id=str(req_id) if req_id else None,
            usage=usage,
            latency_ms=latency_ms,
            raw_metadata={"stop_reason": data.get("stop_reason")},
        )

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata:
        return ModelMetadata(
            provider=self.provider_name,
            model_identifier=self._model,
            model_version=model_version,
            inference_config=inference.to_items(),
            request_ids=request_ids,
        )


class OpenAIChatProvider:
    """OpenAI Chat Completions API provider reading ``OPENAI_API_KEY`` strictly from env."""

    def __init__(
        self,
        model_identifier: str = "gpt-4.1-2025-04-14",
        *,
        api_key_env: str = "OPENAI_API_KEY",
        base_url: str = "https://api.openai.com/v1/chat/completions",
    ) -> None:
        self._model = model_identifier
        self._api_key_env = api_key_env
        self._base_url = base_url

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_identifier(self) -> str:
        return self._model

    def _require_key(self) -> tuple[str, CredentialRedactor]:
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            raise AuthenticationError(
                f"Missing required environment variable {self._api_key_env!r} for OpenAI provider"
            )
        return key, CredentialRedactor([key])

    def verify_auth(self) -> ProviderPreflightResult:
        key = os.environ.get(self._api_key_env, "").strip()
        if not key:
            return ProviderPreflightResult(
                provider_name=self.provider_name,
                model_identifier=self._model,
                ready=False,
                detail=f"{self._api_key_env} is unset",
            )
        return ProviderPreflightResult(
            provider_name=self.provider_name,
            model_identifier=self._model,
            ready=True,
            detail=f"{self._api_key_env} is present in environment (redacted)",
        )

    def generate(self, request: ModelRequest) -> ModelResponse:
        key, redactor = self._require_key()
        t0 = time.perf_counter()
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": request.inference.temperature,
            "top_p": request.inference.top_p,
            "seed": request.inference.seed,
            "max_tokens": request.inference.max_tokens,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }
        data, resp_headers = _http_post_json(
            url=self._base_url,
            headers=headers,
            payload=payload,
            timeout_seconds=request.inference.timeout_seconds,
            redactor=redactor,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        choices = data.get("choices", [])
        text = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message", {})
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                text = msg["content"]
        if request.stream and request.on_chunk is not None and text:
            request.on_chunk(text)

        raw_usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        if raw_usage is not None:
            details = raw_usage.get("prompt_tokens_details")
            cached_toks = (
                int(details["cached_tokens"])
                if isinstance(details, dict) and "cached_tokens" in details
                else None
            )
            usage = ProviderUsage(
                input_tokens=(
                    int(raw_usage["prompt_tokens"]) if "prompt_tokens" in raw_usage else None
                ),
                output_tokens=(
                    int(raw_usage["completion_tokens"])
                    if "completion_tokens" in raw_usage
                    else None
                ),
                cache_read_tokens=cached_toks,
                cache_creation_tokens=None,
                billed_cost=None,
                cost_currency=None,
                usage_metadata_source="openai_chat_completions_api",
            )
        else:
            usage = ProviderUsage(usage_metadata_source="unavailable")

        req_id = data.get("id") or resp_headers.get("x-request-id")
        return ModelResponse(
            text=text,
            model_identifier=self._model,
            model_version=str(data["model"]) if data.get("model") else None,
            request_id=str(req_id) if req_id else None,
            usage=usage,
            latency_ms=latency_ms,
            raw_metadata={"system_fingerprint": data.get("system_fingerprint")},
        )

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata:
        return ModelMetadata(
            provider=self.provider_name,
            model_identifier=self._model,
            model_version=model_version,
            inference_config=inference.to_items(),
            request_ids=request_ids,
        )


class OllamaLocalProvider:
    """Explicitly selected local Ollama provider (NEVER used as a silent fallback)."""

    def __init__(
        self,
        model_identifier: str = "qwen2.5-coder:7b-instruct-q4_K_M",
        *,
        base_url: str = "http://127.0.0.1:11434",
    ) -> None:
        self._model = model_identifier
        self._base_url = base_url.rstrip("/")

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_identifier(self) -> str:
        return self._model

    def verify_auth(self) -> ProviderPreflightResult:
        try:
            with urllib.request.urlopen(f"{self._base_url}/api/tags", timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return ProviderPreflightResult(
                provider_name=self.provider_name,
                model_identifier=self._model,
                ready=False,
                detail=f"Ollama daemon unreachable at {self._base_url}: {exc}",
            )
        models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
        if self._model not in models:
            return ProviderPreflightResult(
                provider_name=self.provider_name,
                model_identifier=self._model,
                ready=False,
                detail=f"Required model {self._model!r} is not installed in Ollama ({models})",
            )
        return ProviderPreflightResult(
            provider_name=self.provider_name,
            model_identifier=self._model,
            ready=True,
            detail=f"Ollama model {self._model!r} installed and reachable",
        )

    def generate(self, request: ModelRequest) -> ModelResponse:
        redactor = CredentialRedactor()
        t0 = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self._model,
            "stream": False,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "options": {
                "temperature": request.inference.temperature,
                "top_p": request.inference.top_p,
                "seed": request.inference.seed,
                "num_predict": request.inference.max_tokens,
                "num_ctx": request.inference.num_ctx,
            },
        }
        data, _ = _http_post_json(
            url=f"{self._base_url}/api/chat",
            headers={"Content-Type": "application/json"},
            payload=payload,
            timeout_seconds=request.inference.timeout_seconds,
            redactor=redactor,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        msg = data.get("message", {})
        text = str(msg.get("content", "")) if isinstance(msg, dict) else ""
        if request.stream and request.on_chunk is not None and text:
            request.on_chunk(text)

        usage = ProviderUsage(
            input_tokens=(int(data["prompt_eval_count"]) if "prompt_eval_count" in data else None),
            output_tokens=int(data["eval_count"]) if "eval_count" in data else None,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            billed_cost=0.0,
            cost_currency="USD",
            usage_metadata_source="local_ollama_zero_billing",
        )
        return ModelResponse(
            text=text,
            model_identifier=self._model,
            model_version=str(data.get("model", self._model)),
            request_id=None,
            usage=usage,
            latency_ms=latency_ms,
            raw_metadata={"done_reason": data.get("done_reason")},
        )

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata:
        return ModelMetadata(
            provider=self.provider_name,
            model_identifier=self._model,
            model_version=model_version,
            inference_config=inference.to_items(),
            request_ids=request_ids,
        )


def create_provider(
    provider_name: str,
    model_identifier: str | None = None,
) -> ModelProviderInterface:
    """Instantiate the requested provider explicitly (zero silent fallback)."""
    name = provider_name.strip().lower()
    if name == "anthropic":
        return AnthropicMessagesProvider(model_identifier or "claude-sonnet-4-20250514")
    if name == "openai":
        return OpenAIChatProvider(model_identifier or "gpt-4.1-2025-04-14")
    if name == "ollama":
        return OllamaLocalProvider(model_identifier or "qwen2.5-coder:7b-instruct-q4_K_M")
    raise ValueError(f"Unsupported model provider: {provider_name!r}")
