"""Unit tests for LiteLLM provider, usage extraction, config guards, and optional Langfuse."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from graphlox.live_eval.schema import RunStatus
from graphlox.pilot.config import PilotConfigError, load_held_out_task_ids, load_pilot_config
from graphlox.pilot.observability import (
    LangfusePilotObserver,
    NoOpObserver,
    create_observer,
    inspect_langfuse_status,
)
from graphlox.pilot.provider import (
    LiteLLMProvider,
    PilotCredentialRedactor,
    extract_litellm_usage,
    infer_api_key_env,
)
from graphlox.pilot.schema import (
    AgentLimitsConfig,
    ModelCallRecord,
    ModelCallUsage,
    ObservabilityConfig,
    PilotArm,
    PilotModelConfig,
    PilotRunRecord,
    PilotUsageTotals,
    ToolCallTrace,
    WorkspaceSnapshot,
    aggregate_usage_totals,
)


def test_litellm_usage_extraction_and_missing_usage_handling() -> None:
    # Full OpenAI/Anthropic-style usage with cache tokens and cost
    resp_full = {
        "id": "chatcmpl-123",
        "model": "claude-sonnet-4-20250514",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Done."},
            }
        ],
        "usage": {
            "prompt_tokens": 1200,
            "completion_tokens": 300,
            "total_tokens": 1500,
            "cache_read_input_tokens": 800,
            "cache_creation_input_tokens": 100,
        },
        "_hidden_params": {"response_cost": 0.00425},
    }
    u_full = extract_litellm_usage(resp_full)
    assert u_full.input_tokens == 1200
    assert u_full.output_tokens == 300
    assert u_full.total_tokens == 1500
    assert u_full.cache_read_tokens == 800
    assert u_full.cache_creation_tokens == 100
    assert u_full.cost_usd == pytest.approx(0.00425)
    assert u_full.usage_source == "litellm_provider_usage"

    # OpenAI prompt_tokens_details cached_tokens + cost_fn fallback
    resp_oai = {
        "usage": {
            "prompt_tokens": 500,
            "completion_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 250},
        }
    }
    u_oai = extract_litellm_usage(resp_oai, cost_fn=lambda **_kw: 0.0015)
    assert u_oai.input_tokens == 500
    assert u_oai.output_tokens == 100
    assert u_oai.total_tokens == 600
    assert u_oai.cache_read_tokens == 250
    assert u_oai.cache_creation_tokens is None
    assert u_oai.cost_usd == pytest.approx(0.0015)

    # Missing usage stays strictly None (NEVER fabricated as 0)
    resp_missing: dict[str, Any] = {"id": "no-usage", "choices": []}
    u_none = extract_litellm_usage(resp_missing)
    assert u_none.input_tokens is None
    assert u_none.output_tokens is None
    assert u_none.total_tokens is None
    assert u_none.cache_read_tokens is None
    assert u_none.cache_creation_tokens is None
    assert u_none.cost_usd is None
    assert u_none.usage_source == "unavailable"

    # Partial usage across turns leaves aggregated total_model_input_tokens strictly None
    c1 = ModelCallRecord(
        call_index=1,
        turn_index=1,
        request_timestamp_utc="2026-12-15T00:00:00Z",
        response_timestamp_utc="2026-12-15T00:00:01Z",
        latency_ms=100.0,
        model_requested="anthropic/claude-sonnet-4-20250514",
        model_reported="claude-sonnet-4-20250514",
        response_id="r1",
        normalized_messages=(),
        tool_definitions=(),
        assistant_message={"role": "assistant", "content": "hi"},
        tool_results_after_call=(),
        finish_reason="stop",
        usage=u_full,
    )
    c2 = ModelCallRecord(
        call_index=2,
        turn_index=2,
        request_timestamp_utc="2026-12-15T00:00:02Z",
        response_timestamp_utc="2026-12-15T00:00:03Z",
        latency_ms=100.0,
        model_requested="anthropic/claude-sonnet-4-20250514",
        model_reported=None,
        response_id="r2",
        normalized_messages=(),
        tool_definitions=(),
        assistant_message={"role": "assistant", "content": "bye"},
        tool_results_after_call=(),
        finish_reason="stop",
        usage=u_none,
    )
    totals = aggregate_usage_totals((c1, c2), initial_graphlox_context_tokens=420)
    assert totals.initial_graphlox_context_tokens == 420
    assert totals.total_model_input_tokens is None
    assert totals.total_model_output_tokens is None
    assert totals.total_cost_usd is None
    assert totals.calls_total == 2
    assert totals.calls_with_input_usage == 1
    assert totals.calls_with_cost == 1


def test_litellm_provider_env_credentials_redaction_and_precall_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cfg = PilotModelConfig(model="anthropic/claude-sonnet-4-20250514")
    assert infer_api_key_env(cfg.model) == "ANTHROPIC_API_KEY"
    assert infer_api_key_env("ollama/qwen2.5-coder:7b") is None

    # Without injected completion_fn and missing env key -> fails safely with no API call
    real_provider = LiteLLMProvider()
    readiness = real_provider.check_readiness(cfg)
    assert readiness.credentials_present is False
    assert readiness.ready is False

    out_no_key = real_provider.complete(
        messages=[{"role": "user", "content": "hi"}], tools=[], model_config=cfg
    )
    assert out_no_key.error is not None and "ANTHROPIC_API_KEY" in out_no_key.error
    assert out_no_key.usage.input_tokens is None

    # Secret redaction when an exception leaks a key
    secret = "sk-ant-supersecret1234567890"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)

    def _failing_completion(**_kwargs: Any) -> Any:
        raise RuntimeError(f"Auth failed with key {secret} and pk-lf-abc12345678")

    prov_err = LiteLLMProvider(
        completion_fn=_failing_completion,
        redactor=PilotCredentialRedactor([secret]),
    )
    msgs = [{"role": "user", "content": "original"}]
    err_out = prov_err.complete(messages=msgs, tools=[], model_config=cfg)
    assert err_out.error is not None
    assert secret not in err_out.error
    assert "pk-lf-abc12345678" not in err_out.error
    assert "[REDACTED_CREDENTIAL]" in err_out.error
    # Verify normalized_messages is an immutable snapshot before mutation
    msgs[0]["content"] = "mutated_after_call"
    assert err_out.normalized_messages[0]["content"] == "original"


def test_langfuse_optional_behavior_and_privacy_controls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Disabled -> NoOpObserver
    obs_off = create_observer(ObservabilityConfig(langfuse_enabled=False))
    assert isinstance(obs_off, NoOpObserver)
    st_off = inspect_langfuse_status(ObservabilityConfig(langfuse_enabled=False))
    assert st_off.active is False

    # 2. Enabled without SDK / env vars -> safe fallback without crashing
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    obs_missing = LangfusePilotObserver(ObservabilityConfig(langfuse_enabled=True))
    assert obs_missing.is_active is False
    assert len(obs_missing.warnings) >= 1

    # 3. Enabled with injected mock client & capture_prompts_and_code=False (privacy mode)
    captured: dict[str, Any] = {"traces": [], "generations": [], "spans": [], "updates": []}

    class _FakeTrace:
        def generation(self, **kwargs: Any) -> None:
            captured["generations"].append(kwargs)

        def span(self, **kwargs: Any) -> None:
            captured["spans"].append(kwargs)

        def update(self, **kwargs: Any) -> None:
            captured["updates"].append(kwargs)

    class _FakeLangfuse:
        def __init__(self) -> None:
            self.flushed = False

        def trace(self, **kwargs: Any) -> _FakeTrace:
            captured["traces"].append(kwargs)
            return _FakeTrace()

        def flush(self) -> None:
            self.flushed = True

    fake_client = _FakeLangfuse()
    obs_private = LangfusePilotObserver(
        ObservabilityConfig(langfuse_enabled=True, capture_prompts_and_code=False),
        client=fake_client,
    )
    assert obs_private.is_active is True
    handle = obs_private.start_run(
        experiment_id="exp1",
        attempt_id="att1",
        task_id="t1",
        arm=PilotArm.GRAPHLOX,
        metadata={"note": "sk-ant-secretvalue123456"},
    )
    assert "[REDACTED_CREDENTIAL]" in captured["traces"][0]["metadata"]["note"]

    call_rec = ModelCallRecord(
        call_index=1,
        turn_index=1,
        request_timestamp_utc="2026-12-15T00:00:00Z",
        response_timestamp_utc="2026-12-15T00:00:01Z",
        latency_ms=42.0,
        model_requested="anthropic/claude-sonnet-4-20250514",
        model_reported="claude-sonnet-4-20250514",
        response_id="id-1",
        normalized_messages=({"role": "user", "content": "PROPRIETARY_SECRET_CODE"},),
        tool_definitions=(),
        assistant_message={"role": "assistant", "content": "PROPRIETARY_RESPONSE"},
        tool_results_after_call=(),
        finish_reason="stop",
        usage=ModelCallUsage(input_tokens=100, output_tokens=20, total_tokens=120),
    )
    obs_private.record_model_call(handle, call_rec)
    gen = captured["generations"][0]
    assert gen["input"]["redacted_for_privacy"] is True
    assert "PROPRIETARY_SECRET_CODE" not in json.dumps(gen)
    assert gen["usage"] == {"input": 100, "output": 20, "total": 120}

    tool_tr = ToolCallTrace(
        call_id="c1",
        turn_index=1,
        tool_name="read_file",
        arguments={"path": "secret.py"},
        started_at_utc="2026-12-15T00:00:00Z",
        finished_at_utc="2026-12-15T00:00:01Z",
        latency_ms=5.0,
        ok=True,
        output="PROPRIETARY_FILE_CONTENTS",
        files_accessed=("secret.py",),
    )
    obs_private.record_tool_call(handle, tool_tr)
    assert captured["spans"][0]["output"]["redacted_for_privacy"] is True
    assert "PROPRIETARY_FILE_CONTENTS" not in json.dumps(captured["spans"][0])

    dummy_run = PilotRunRecord(
        experiment_id="exp1",
        attempt_id="att1",
        task_id="t1",
        task_title="T1",
        arm=PilotArm.GRAPHLOX,
        status=RunStatus.COMPLETED,
        workspace=WorkspaceSnapshot("src", "ws", "git_worktree", "abc", False, "", "", "h"),
        model_config=PilotModelConfig(model="anthropic/claude-sonnet-4-20250514"),
        limits=AgentLimitsConfig(),
        system_prompt="sys",
        user_task="desc",
        graphlox_context=None,
        model_calls=(call_rec,),
        tool_traces=(tool_tr,),
        initial_context_files=(),
        additional_files_accessed=("secret.py",),
        all_files_accessed=("secret.py",),
        changed_files=(),
        final_patch_sha256=None,
        final_summary="ok",
        evaluation=None,
        usage_totals=PilotUsageTotals(None, 100, 20, None, None, None, 1, 1, 1, 0, 0, 0),
        agent_turns=1,
        total_tool_calls=1,
        total_execution_seconds=1.2,
        started_at_utc="2026-12-15T00:00:00Z",
        finished_at_utc="2026-12-15T00:00:01Z",
    )
    obs_private.finish_run(handle, dummy_run)
    obs_private.flush()
    assert fake_client.flushed is True
    assert len(captured["updates"]) == 1


def test_config_rejects_held_out_tasks_and_embedded_secrets(tmp_path: Path) -> None:
    held_out = load_held_out_task_ids()
    assert len(held_out) == 80
    sample_held_out_id = sorted(held_out)[0]

    # 1. Held-out task rejection
    bad_task_cfg = tmp_path / "bad_held_out.json"
    bad_task_cfg.write_text(
        json.dumps(
            {
                "experiment_id": "bad_exp",
                "repo": {"repo_id": "demo/repo", "repo_url": "https://x", "local_path": "/tmp/x"},
                "model": {"model": "anthropic/claude-sonnet-4-20250514"},
                "tasks": [{"task_id": sample_held_out_id, "title": "Leak", "description": "No"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PilotConfigError, match="held-out"):
        load_pilot_config(bad_task_cfg)

    # 2. Embedded secret rejection
    bad_secret_cfg = tmp_path / "bad_secret.json"
    bad_secret_cfg.write_text(
        json.dumps(
            {
                "experiment_id": "bad_sec",
                "repo": {"repo_id": "demo/repo", "repo_url": "https://x", "local_path": "/tmp/x"},
                "model": {
                    "model": "anthropic/claude-sonnet-4-20250514",
                    "api_key": "sk-ant-neverputsecretsinconfig1234",
                },
                "tasks": [{"task_id": "pilot_1", "title": "T", "description": "Fix bug"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PilotConfigError, match="embedded API secret"):
        load_pilot_config(bad_secret_cfg)

    # 3. Example 3-task pilot config loads cleanly and has zero overlap with held-out tasks
    example_cfg = load_pilot_config("experiments/pilot/pilot_config.example.json")
    assert len(example_cfg.tasks) == 3
    assert example_cfg.graphlox.algorithm_version == "adco_v1_2_1"
    assert example_cfg.observability.langfuse_enabled is False
    assert example_cfg.observability.capture_prompts_and_code is False
