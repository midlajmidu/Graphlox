"""Configuration loader and guardrail validator for the GraphLox pilot runner.

Enforces pilot safety constraints at config-load time:
1. Never allows any of the 80 frozen Phase 4 held-out SWE-bench task IDs to enter
   a development pilot configuration.
2. Never accepts embedded API keys inside configuration files (credentials must
   come exclusively from environment variables).
3. Rejects provider-incompatible parameter combinations up front (e.g. specifying
   both ``temperature`` and ``top_p`` on Anthropic Claude models).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from graphlox.intelligence.expansion import TaskKind
from graphlox.pilot.provider import is_anthropic_model
from graphlox.pilot.schema import (
    DEFAULT_PILOT_SYSTEM_PROMPT,
    AgentLimitsConfig,
    GraphLoxContextConfig,
    ObservabilityConfig,
    PilotExperimentConfig,
    PilotModelConfig,
    PilotRepoConfig,
    PilotTaskConfig,
)

_EMBEDDED_SECRET_RE = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{8,}|sk-[A-Za-z0-9_\-]{12,}|AIza[0-9A-Za-z_\-]{16,}|"
    r"pk-lf-[A-Za-z0-9_\-]{8,}|sk-lf-[A-Za-z0-9_\-]{8,})"
)


class PilotConfigError(ValueError):
    """Raised when a pilot configuration violates schema, safety, or held-out constraints."""


def load_held_out_task_ids(project_root: Path | str | None = None) -> frozenset[str]:
    """Load the 80 frozen Phase 4 held-out task IDs so the pilot cannot use them."""
    candidates: list[Path] = []
    if project_root is not None:
        candidates.append(
            Path(project_root) / "research" / "datasets" / "phase_4_dataset_manifest.json"
        )
    repo_root_guess = Path(__file__).resolve().parents[3]
    candidates.append(repo_root_guess / "research" / "datasets" / "phase_4_dataset_manifest.json")
    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                tasks = data.get("tasks", [])
                return frozenset(
                    str(t["task_id"]) for t in tasks if isinstance(t, dict) and "task_id" in t
                )
            except (OSError, ValueError):
                continue
    return frozenset()


def _parse_cmd(val: Any, fallback: tuple[str, ...] | None = None) -> tuple[str, ...]:
    if val is None:
        if fallback is None:
            raise PilotConfigError("Missing required test command.")
        return fallback
    if isinstance(val, list) and all(isinstance(x, str) and x.strip() for x in val) and val:
        return tuple(val)
    raise PilotConfigError(f"Test command must be a non-empty list of strings, got {val!r}.")


def load_pilot_config(
    config_path: Path | str,
    *,
    project_root: Path | str | None = None,
) -> PilotExperimentConfig:
    """Load and strictly validate a pilot JSON configuration file."""
    path = Path(config_path)
    if not path.is_file():
        raise PilotConfigError(f"Pilot config file not found: {path}")

    raw_text = path.read_text(encoding="utf-8")
    if _EMBEDDED_SECRET_RE.search(raw_text):
        raise PilotConfigError(
            "Pilot configuration appears to contain an embedded API secret. "
            "Load API credentials exclusively from environment variables."
        )

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PilotConfigError(f"Invalid JSON in pilot config {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise PilotConfigError("Pilot config root must be a JSON object.")

    experiment_id = str(data.get("experiment_id", "")).strip()
    if not experiment_id:
        raise PilotConfigError("experiment_id must be a non-empty string.")

    repo_raw = data.get("repo")
    if not isinstance(repo_raw, dict):
        raise PilotConfigError("Missing or invalid 'repo' object.")
    repo = PilotRepoConfig(
        repo_id=str(repo_raw.get("repo_id", "")).strip(),
        repo_url=str(repo_raw.get("repo_url", "")).strip(),
        local_path=str(repo_raw.get("local_path", "")).strip(),
        base_commit=(
            str(repo_raw["base_commit"]).strip()
            if repo_raw.get("base_commit") is not None
            else None
        ),
        default_test_command=_parse_cmd(
            repo_raw.get("default_test_command"), fallback=("pytest", "-q")
        ),
    )
    if not repo.repo_id or not repo.local_path:
        raise PilotConfigError("repo.repo_id and repo.local_path are required.")

    tasks_raw = data.get("tasks")
    if not isinstance(tasks_raw, list) or not tasks_raw:
        raise PilotConfigError("Pilot config must define at least one task in 'tasks'.")

    held_out_ids = load_held_out_task_ids(project_root)
    seen_ids: set[str] = set()
    tasks: list[PilotTaskConfig] = []
    for item in tasks_raw:
        if not isinstance(item, dict):
            raise PilotConfigError("Each task entry must be a JSON object.")
        tid = str(item.get("task_id", "")).strip()
        if not tid:
            raise PilotConfigError("Each task must have a non-empty 'task_id'.")
        if tid in seen_ids:
            raise PilotConfigError(f"Duplicate task_id in pilot config: {tid!r}")
        if tid in held_out_ids:
            raise PilotConfigError(
                f"Task {tid!r} belongs to the 80 frozen Phase 4 held-out tasks and is "
                "prohibited in development pilot experiments."
            )
        seen_ids.add(tid)

        kind_str = str(item.get("task_kind", "bug_fix")).strip().lower()
        try:
            task_kind = TaskKind(kind_str)
        except ValueError as exc:
            raise PilotConfigError(f"Unsupported task_kind {kind_str!r} in task {tid!r}") from exc

        t_cmd = _parse_cmd(item["test_command"]) if item.get("test_command") is not None else None
        acc_files_raw = item.get("acceptance_test_files") or []
        if not isinstance(acc_files_raw, list) or not all(
            isinstance(x, str) and x.strip() for x in acc_files_raw
        ):
            raise PilotConfigError(
                f"Task {tid!r} 'acceptance_test_files' must be a list of non-empty paths."
            )
        acc_cmd = (
            _parse_cmd(item["acceptance_test_command"])
            if item.get("acceptance_test_command") is not None
            else None
        )
        constraints = tuple(
            str(c).strip() for c in item.get("explicit_constraints", []) if str(c).strip()
        )
        tasks.append(
            PilotTaskConfig(
                task_id=tid,
                title=str(item.get("title", tid)).strip(),
                description=str(item.get("description", "")).strip(),
                task_kind=task_kind,
                test_command=t_cmd,
                acceptance_test_files=tuple(str(x).strip() for x in acc_files_raw),
                acceptance_test_command=acc_cmd,
                explicit_constraints=constraints,
                acceptance_notes=str(item.get("acceptance_notes", "")).strip(),
            )
        )
        if not tasks[-1].description:
            raise PilotConfigError(f"Task {tid!r} must have a non-empty 'description'.")

    model_raw = data.get("model")
    if not isinstance(model_raw, dict) or not str(model_raw.get("model", "")).strip():
        raise PilotConfigError("Missing required 'model.model' LiteLLM model string.")
    if "api_key" in model_raw:
        raise PilotConfigError(
            "'model.api_key' is prohibited; specify 'api_key_env' naming an env variable instead."
        )
    extra_raw = model_raw.get("extra_params") or {}
    if not isinstance(extra_raw, dict):
        raise PilotConfigError("'model.extra_params' must be a JSON object.")

    model_str = str(model_raw["model"]).strip()
    temp_val = (
        float(model_raw["temperature"])
        if "temperature" in model_raw and model_raw["temperature"] is not None
        else (None if "temperature" in model_raw else 0.0)
    )
    top_p_val = float(model_raw["top_p"]) if model_raw.get("top_p") is not None else None
    seed_val = int(model_raw["seed"]) if model_raw.get("seed") is not None else None

    if is_anthropic_model(model_str) and temp_val is not None and top_p_val is not None:
        raise PilotConfigError(
            f"Anthropic model {model_str!r} does not accept both 'temperature' and 'top_p' "
            "simultaneously; set 'top_p' to null (or omit it)."
        )

    model_cfg = PilotModelConfig(
        model=model_str,
        temperature=temp_val,
        top_p=top_p_val,
        max_tokens=int(model_raw.get("max_tokens", 4096)),
        timeout_seconds=float(model_raw.get("timeout_seconds", 120.0)),
        seed=seed_val,
        drop_params=bool(model_raw.get("drop_params", True)),
        api_key_env=(
            str(model_raw["api_key_env"]).strip()
            if model_raw.get("api_key_env") is not None
            else None
        ),
        api_base_env=(
            str(model_raw["api_base_env"]).strip()
            if model_raw.get("api_base_env") is not None
            else None
        ),
        extra_params=tuple(sorted(extra_raw.items())),
    )

    lim_raw = data.get("limits") or {}
    limits = AgentLimitsConfig(
        max_turns=int(lim_raw.get("max_turns", 12)),
        max_tool_calls=int(lim_raw.get("max_tool_calls", 40)),
        tool_timeout_seconds=float(lim_raw.get("tool_timeout_seconds", 60.0)),
        test_timeout_seconds=float(lim_raw.get("test_timeout_seconds", 180.0)),
        max_file_read_bytes=int(lim_raw.get("max_file_read_bytes", 200_000)),
        max_tool_output_chars=int(lim_raw.get("max_tool_output_chars", 30_000)),
    )

    gx_raw = data.get("graphlox") or {}
    gx_cfg = GraphLoxContextConfig(
        algorithm_version=str(gx_raw.get("algorithm_version", "adco_v1_2_1")).strip(),
        token_budget=int(gx_raw.get("token_budget", 2000)),
        assembly_mode=str(gx_raw.get("assembly_mode", "fresh_render")).strip(),
        include_edges=bool(gx_raw.get("include_edges", True)),
        include_provenance_headers=bool(gx_raw.get("include_provenance_headers", True)),
    )
    if gx_cfg.algorithm_version != "adco_v1_2_1":
        raise PilotConfigError(
            f"Pilot Arm B must use 'adco_v1_2_1', got {gx_cfg.algorithm_version!r}."
        )
    if gx_cfg.token_budget <= 0:
        raise PilotConfigError("graphlox.token_budget must be > 0.")

    obs_raw = data.get("observability") or {}
    obs_cfg = ObservabilityConfig(
        langfuse_enabled=bool(obs_raw.get("langfuse_enabled", False)),
        capture_prompts_and_code=bool(obs_raw.get("capture_prompts_and_code", False)),
        langfuse_host_env=str(obs_raw.get("langfuse_host_env", "LANGFUSE_HOST")),
        langfuse_public_key_env=str(obs_raw.get("langfuse_public_key_env", "LANGFUSE_PUBLIC_KEY")),
        langfuse_secret_key_env=str(obs_raw.get("langfuse_secret_key_env", "LANGFUSE_SECRET_KEY")),
    )

    return PilotExperimentConfig(
        experiment_id=experiment_id,
        description=str(data.get("description", "")).strip(),
        repo=repo,
        tasks=tuple(tasks),
        model=model_cfg,
        limits=limits,
        graphlox=gx_cfg,
        observability=obs_cfg,
        output_dir=str(data.get("output_dir", "experiments/pilot/runs")).strip(),
        system_prompt=str(data.get("system_prompt", DEFAULT_PILOT_SYSTEM_PROMPT)),
        keep_workspaces=bool(data.get("keep_workspaces", False)),
    )
