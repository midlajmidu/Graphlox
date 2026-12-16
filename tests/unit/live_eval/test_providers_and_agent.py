"""Unit tests for Stage 4.4A.3 model providers, credential redaction, and agent runner."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from graphlox.benchmarks.v121_harness import DatasetSplit
from graphlox.intelligence.expansion import TaskKind
from graphlox.live_eval import (
    FROZEN_PHASE_4_SYSTEM_PROMPT,
    AgentRunner,
    AnthropicMessagesProvider,
    ArmContextExtractor,
    AuthenticationError,
    CredentialRedactor,
    FrozenInferenceConfig,
    LiveEvalTask,
    ModelMetadata,
    ModelRequest,
    ModelResponse,
    OpenAIChatProvider,
    ProviderPreflightResult,
    ProviderTimeoutError,
    ProviderUnavailableError,
    ProviderUsage,
    RateLimitError,
    compute_usage_drop,
    extract_modified_files_from_patch,
    extract_unified_diff,
)


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.headers = headers or {"request-id": "req_mock_123"}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_credential_redactor_scrubs_secrets_and_headers() -> None:
    secret = "sk-ant-api03-SUPERSECRETKEY999999"
    redactor = CredentialRedactor([secret])
    raw = f"Failed call with key {secret}, Authorization: Bearer tok_abc123456, sk-openai9999999999"
    cleaned = redactor.redact(raw)
    assert secret not in cleaned
    assert "SUPERSECRETKEY" not in cleaned
    assert "tok_abc123456" not in cleaned
    assert "sk-openai9999999999" not in cleaned
    assert "[REDACTED_CREDENTIAL]" in cleaned


def test_anthropic_provider_success_streaming_and_null_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-secret-value-12345")
    prov = AnthropicMessagesProvider("claude-sonnet-4-20250514")
    pf = prov.verify_auth()
    assert pf.ready is True
    assert "sk-ant-" not in pf.detail

    mock_payload = {
        "id": "msg_01XYZ",
        "model": "claude-sonnet-4-20250514",
        "content": [{"type": "text", "text": "```diff\n--- a/x.py\n+++ b/x.py\n```"}],
        "usage": {
            "input_tokens": 350,
            "output_tokens": 42,
            "cache_read_input_tokens": 120,
            "cache_creation_input_tokens": 80,
        },
        "stop_reason": "end_turn",
    }
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda req, timeout=180: _FakeHTTPResponse(mock_payload)
    )

    chunks: list[str] = []
    resp = prov.generate(
        ModelRequest(
            system_prompt=FROZEN_PHASE_4_SYSTEM_PROMPT,
            user_prompt="Fix bug",
            inference=FrozenInferenceConfig(),
            stream=True,
            on_chunk=chunks.append,
        )
    )
    assert chunks and "diff" in chunks[0]
    assert resp.request_id == "msg_01XYZ"
    assert resp.usage.input_tokens == 350
    assert resp.usage.output_tokens == 42
    assert resp.usage.cache_read_tokens == 120
    assert resp.usage.cache_creation_tokens == 80
    # Cost metadata unavailable from Anthropic response -> strictly None (NEVER 0!)
    assert resp.usage.billed_cost is None
    assert resp.usage.cost_currency is None


def test_provider_errors_missing_creds_auth_rate_limit_timeout_unavailable_and_missing_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Missing credentials -> AuthenticationError (no silent fallback)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    prov = AnthropicMessagesProvider()
    assert prov.verify_auth().ready is False
    with pytest.raises(AuthenticationError, match="Missing required environment variable"):
        prov.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))

    # 2. HTTP 401 -> AuthenticationError with credential redacted
    secret = "sk-openai-secret-key-987654321"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    oai = OpenAIChatProvider("gpt-4.1-2025-04-14")

    def _raise_401(req: Any, timeout: float = 10) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(f"bad key {secret}".encode()),  # type: ignore[arg-type]
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_401)
    with pytest.raises(AuthenticationError) as exc_401:
        oai.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))
    assert secret not in str(exc_401.value)

    # 3. HTTP 429 -> RateLimitError with Retry-After
    def _raise_429(req: Any, timeout: float = 10) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            {"Retry-After": "12.5"},
            io.BytesIO(b"rate limit"),  # type: ignore[arg-type]
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_429)
    with pytest.raises(RateLimitError) as exc_429:
        oai.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))
    assert exc_429.value.retryable is True
    assert exc_429.value.retry_after_seconds == 12.5

    # 4. TimeoutError -> ProviderTimeoutError
    def _raise_timeout(req: Any, timeout: float = 10) -> Any:
        raise TimeoutError("timed out")

    monkeypatch.setattr("urllib.request.urlopen", _raise_timeout)
    with pytest.raises(ProviderTimeoutError):
        oai.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))

    # 5. HTTP 503 -> ProviderUnavailableError
    def _raise_503(req: Any, timeout: float = 10) -> Any:
        raise urllib.error.HTTPError(
            req.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"down"),  # type: ignore[arg-type]
        )

    monkeypatch.setattr("urllib.request.urlopen", _raise_503)
    with pytest.raises(ProviderUnavailableError):
        oai.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))

    # 6. Missing usage telemetry -> all usage fields strictly None
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=10: _FakeHTTPResponse(
            {"id": "chat_1", "choices": [{"message": {"content": "ok"}}]}
        ),
    )
    resp_no_usage = oai.generate(ModelRequest("sys", "usr", FrozenInferenceConfig()))
    assert resp_no_usage.usage.input_tokens is None
    assert resp_no_usage.usage.output_tokens is None
    assert resp_no_usage.usage.billed_cost is None
    assert resp_no_usage.usage.usage_metadata_source == "unavailable"


class _StubProvider:
    def __init__(self, output_text: str) -> None:
        self._output = output_text
        self.captured_requests: list[ModelRequest] = []

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_identifier(self) -> str:
        return "mock-coder-14b"

    def verify_auth(self) -> ProviderPreflightResult:
        return ProviderPreflightResult("mock", "mock-coder-14b", True, "mock ready")

    def generate(self, request: ModelRequest) -> ModelResponse:
        self.captured_requests.append(request)
        return ModelResponse(
            text=self._output,
            model_identifier="mock-coder-14b",
            model_version="mock-coder-14b-v1",
            request_id="req_mock_1",
            usage=ProviderUsage(
                input_tokens=400,
                output_tokens=50,
                cache_read_tokens=None,
                cache_creation_tokens=None,
                billed_cost=None,
                cost_currency=None,
                usage_metadata_source="mock",
            ),
            latency_ms=12.5,
            raw_metadata={},
        )

    def to_model_metadata(
        self,
        inference: FrozenInferenceConfig,
        *,
        model_version: str | None = None,
        request_ids: tuple[str, ...] = (),
    ) -> ModelMetadata:
        return ModelMetadata(
            provider="mock",
            model_identifier="mock-coder-14b",
            model_version=model_version,
            inference_config=inference.to_items(),
            request_ids=request_ids,
        )


def test_agent_runner_consistent_prompts_token_accounting_file_separation_and_usage_drop(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "unseen_calc"
    repo.mkdir()
    (repo / "math_ops.py").write_text(
        "def helper_scale(x: int) -> int:\n    return x * 2\n\n"
        "def compute_score(x: int) -> int:\n    return helper_scale(x) + 1\n",
        encoding="utf-8",
    )
    (repo / "unrelated.py").write_text("def unused_fn() -> int:\n    return 0\n", encoding="utf-8")

    task = LiveEvalTask(
        task_id="unseen__calc-1",
        repository_id="unseen/calc",
        repo_url="https://github.com/unseen/calc",
        base_commit="1234567890ab",
        environment_setup_commit=None,
        expected_snapshot_sha256=None,
        task_description="Fix `compute_score` in math_ops.py",
        task_category=TaskKind.BUG_FIX,
        validation_method="swebench",
        test_command="pytest -rA",
        fail_to_pass_tests=("tests/test_calc.py::test_score",),
        pass_to_pass_count=2,
        difficulty_classification="<15 min fix",
        dataset_provenance="test",
        split_assignment=DatasetSplit.HELD_OUT_PRIMARY_TEST,
    )

    patch_reply = (
        "```diff\n"
        "diff --git a/math_ops.py b/math_ops.py\n"
        "--- a/math_ops.py\n"
        "+++ b/math_ops.py\n"
        "@@ -4,1 +4,1 @@\n"
        "-    return helper_scale(x) + 1\n"
        "+    return helper_scale(x) + 2\n"
        "```"
    )
    assert extract_modified_files_from_patch(extract_unified_diff(patch_reply)) == ("math_ops.py",)

    extractor = ArmContextExtractor()
    stub = _StubProvider(patch_reply)
    runner = AgentRunner(stub, FrozenInferenceConfig())

    for arm in ("bm25_flat", "adco_v1_1", "adco_v1_2_1"):
        ctx = extractor.extract(arm_name=arm, task=task, checkout_path=repo, token_budget=600)
        assert ctx.retrieval.budget_compliant is True
        out = runner.execute_task(
            task=task,
            extracted=ctx,
            extra_filesystem_read_files=("unrelated.py",),
            extra_filesystem_read_tokens=99,
        )
        assert out.agent.files_modified == ("math_ops.py",)
        assert out.agent.filesystem_read_files == ("unrelated.py",)
        assert out.agent.filesystem_read_tokens == 99
        # Filesystem read tokens are NEVER double-counted into model_visible_context_tokens!
        assert ctx.retrieval.model_visible_context_tokens == ctx.retrieval.retrieval_token_count
        assert out.agent.usage_drop is not None and 0.0 <= out.agent.usage_drop <= 1.0

    # All 3 arms received identical system prompt and identical frozen inference settings
    assert len({r.system_prompt for r in stub.captured_requests}) == 1
    assert len({r.inference for r in stub.captured_requests}) == 1

    # Honest unavailable usage_drop returns None (never 0)
    ud_none, status_none = compute_usage_drop(
        model_visible_files=("math_ops.py",), files_modified=(), raw_model_output=""
    )
    assert ud_none is None and status_none == "unavailable_empty_model_output"
