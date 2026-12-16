"""Safe, sandboxed repository toolset shared identically by Arm A and Arm B.

Remediation guarantees (B1):
- ``run_tests`` restricts execution strictly to the configured safe test command
  (or a safe ``pytest`` subset with allowlisted flags and workspace-validated
  relative test paths). Arbitrary ``python``, ``python3``, ``uv``, shell operators,
  absolute paths, and ``..`` traversal are strictly rejected.
- Every subprocess executed by ``run_tests`` receives a sanitized environment
  stripped of all API keys, secret keys, tokens, and Langfuse credentials.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from graphlox.pilot.schema import AgentLimitsConfig, ToolCallTrace

_SKIP_DIRS: frozenset[str] = frozenset(
    {".git", ".graphlox", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv"}
)

_DISALLOWED_SHELL_TOKENS: tuple[str, ...] = (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r")

_SAFE_PYTEST_BOOL_FLAGS: frozenset[str] = frozenset(
    {
        "-q",
        "--quiet",
        "-v",
        "--verbose",
        "-vv",
        "-x",
        "--exitfirst",
        "-s",
        "--no-header",
        "--tb=short",
        "--tb=line",
        "--tb=no",
        "--tb=auto",
    }
)
_SAFE_PYTEST_VALUE_FLAGS: frozenset[str] = frozenset({"-k", "--maxfail"})

_SENSITIVE_ENV_PREFIXES: tuple[str, ...] = (
    "ANTHROPIC_",
    "OPENAI_",
    "GEMINI_",
    "GOOGLE_API",
    "OPENROUTER_",
    "DEEPSEEK_",
    "GROQ_",
    "MISTRAL_",
    "TOGETHERAI_",
    "LANGFUSE_",
    "LITELLM_",
    "AWS_",
    "GITHUB_",
    "GH_TOKEN",
    "HF_TOKEN",
    "HUGGING_FACE_",
)
_SENSITIVE_ENV_SUBSTRINGS: tuple[str, ...] = (
    "API_KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "CREDENTIAL",
    "PRIVATE_KEY",
)


def build_sanitized_subprocess_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a subprocess environment stripped of all API keys, secrets, and Langfuse creds."""
    source = dict(os.environ) if base_env is None else dict(base_env)
    sanitized: dict[str, str] = {}
    for key, val in source.items():
        upper = key.upper()
        if any(upper.startswith(pref) for pref in _SENSITIVE_ENV_PREFIXES):
            continue
        if any(sub in upper for sub in _SENSITIVE_ENV_SUBSTRINGS):
            continue
        sanitized[key] = val
    return sanitized


TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List relative file paths inside the repository workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative subdirectory path (default '.').",
                    },
                    "max_entries": {
                        "type": "integer",
                        "description": "Maximum file entries to return (default 200).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Search source files in the workspace for a substring or regex pattern.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Substring or Python regular expression to search for.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative file or directory to search (default '.').",
                    },
                    "max_matches": {
                        "type": "integer",
                        "description": "Maximum matching lines to return (default 50).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read line-numbered text content from a repository file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative file path inside the repository.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "1-based start line (default 1).",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional inclusive 1-based end line.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "Apply an exact text replacement to a repository file, or create a new file "
                "when old_text is empty and the file does not exist."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative file path inside the repository.",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "Exact unique text to replace (empty to create a new file).",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "Replacement text (or full content for a new file).",
                    },
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": (
                "Run the configured repository test command (or a restricted pytest subset "
                "targeting relative paths inside the workspace)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": (
                            "Optional restricted pytest command (e.g. 'pytest -q tests/test_x.py "
                            "-k test_foo'); omit to run the task's configured test command."
                        ),
                    },
                },
                "required": [],
            },
        },
    },
)


class WorkspaceToolError(ValueError):
    """Raised when a tool argument violates workspace safety or schema constraints."""


class WorkspaceToolset:
    """Executes repository tools safely inside an isolated workspace."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        default_test_command: tuple[str, ...],
        limits: AgentLimitsConfig,
    ) -> None:
        self._root = workspace_root.resolve()
        self._default_test_command = tuple(default_test_command)
        self._limits = limits

    def _resolve_safe_path(
        self, rel_path: str, *, allow_nonexistent: bool = False
    ) -> tuple[Path, str]:
        if not rel_path or rel_path.strip() == "":
            rel_path = "."
        raw = Path(rel_path)
        if raw.is_absolute():
            raise WorkspaceToolError(f"Absolute paths are prohibited: {rel_path!r}")
        if ".." in raw.parts:
            raise WorkspaceToolError(f"Parent-directory traversal is prohibited: {rel_path!r}")
        candidate = (self._root / raw).resolve()
        try:
            rel = candidate.relative_to(self._root)
        except ValueError as exc:
            raise WorkspaceToolError(f"Path escapes workspace boundary: {rel_path!r}") from exc
        if any(part in _SKIP_DIRS for part in rel.parts):
            raise WorkspaceToolError(f"Access to restricted path prohibited: {rel.as_posix()!r}")
        if not allow_nonexistent and not candidate.exists():
            raise WorkspaceToolError(f"Path not found: {rel.as_posix()!r}")
        return candidate, rel.as_posix()

    def _validate_test_command(self, cmd_str: str) -> list[str]:
        """Strictly validate a ``run_tests`` command string (B1 security hardening)."""
        for tok in _DISALLOWED_SHELL_TOKENS:
            if tok in cmd_str:
                raise WorkspaceToolError(f"Disallowed shell operator {tok!r} in run_tests command.")
        cmd = shlex.split(cmd_str)
        if not cmd:
            return list(self._default_test_command)

        # Exact match to the experiment owner's configured command is always permitted.
        if tuple(cmd) == self._default_test_command:
            return list(self._default_test_command)

        # Otherwise ONLY bare `pytest` with strictly validated flags and in-workspace paths.
        if cmd[0] != "pytest":
            raise WorkspaceToolError(
                f"Arbitrary executable {cmd[0]!r} is prohibited in run_tests. "
                "Omit 'command' to run the configured test command, or pass a safe "
                "'pytest <relative-test-path>' subset."
            )

        validated: list[str] = [
            self._pytest_executable_prefix()[0],
            *self._pytest_executable_prefix()[1:],
        ]
        idx = 1
        while idx < len(cmd):
            arg = cmd[idx]
            if arg in _SAFE_PYTEST_BOOL_FLAGS:
                validated.append(arg)
                idx += 1
                continue
            if arg in _SAFE_PYTEST_VALUE_FLAGS:
                if idx + 1 >= len(cmd):
                    raise WorkspaceToolError(f"Flag {arg!r} requires a value.")
                val = cmd[idx + 1]
                if arg == "--maxfail" and not val.isdigit():
                    raise WorkspaceToolError(f"--maxfail requires a positive integer, got {val!r}.")
                if arg == "-k" and (not val.strip() or len(val) > 200):
                    raise WorkspaceToolError("Invalid -k expression.")
                validated.extend([arg, val])
                idx += 2
                continue
            if arg.startswith("--maxfail="):
                num = arg.split("=", 1)[1]
                if not num.isdigit():
                    raise WorkspaceToolError(f"Invalid --maxfail value: {arg!r}.")
                validated.append(arg)
                idx += 1
                continue
            if arg.startswith("-"):
                raise WorkspaceToolError(
                    f"Flag {arg!r} is not allowlisted in run_tests for workspace safety."
                )
            # Positional pytest node/file target: validate path portion strictly inside workspace!
            file_part = arg.split("::", 1)[0]
            if not file_part:
                raise WorkspaceToolError(f"Invalid pytest target: {arg!r}")
            _, norm_file = self._resolve_safe_path(file_part)
            node_suffix = "::" + arg.split("::", 1)[1] if "::" in arg else ""
            validated.append(norm_file + node_suffix)
            idx += 1
        return validated

    def _pytest_executable_prefix(self) -> list[str]:
        """Use the same pytest runner configured in default_test_command when available."""
        if (
            len(self._default_test_command) >= 3
            and self._default_test_command[1] == "-m"
            and self._default_test_command[2] == "pytest"
        ):
            return list(self._default_test_command[:3])
        return ["pytest"]

    def _truncate(self, text: str) -> str:
        limit = self._limits.max_tool_output_chars
        if len(text) <= limit:
            return text
        return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"

    def execute(
        self,
        *,
        call_id: str,
        turn_index: int,
        tool_name: str,
        raw_arguments: str | dict[str, Any],
    ) -> ToolCallTrace:
        """Execute *tool_name* safely and return a structured :class:`ToolCallTrace`."""
        started = datetime.now(UTC).isoformat(timespec="milliseconds")
        t0 = time.perf_counter()

        try:
            if isinstance(raw_arguments, str):
                parsed_args = json.loads(raw_arguments) if raw_arguments.strip() else {}
            else:
                parsed_args = dict(raw_arguments)
            if not isinstance(parsed_args, dict):
                raise WorkspaceToolError("Tool arguments must decode to a JSON object.")
        except Exception as exc:  # noqa: BLE001
            finished = datetime.now(UTC).isoformat(timespec="milliseconds")
            return ToolCallTrace(
                call_id=call_id,
                turn_index=turn_index,
                tool_name=tool_name,
                arguments={"raw": str(raw_arguments)},
                started_at_utc=started,
                finished_at_utc=finished,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                ok=False,
                output="",
                error=f"Invalid tool arguments: {exc}",
            )

        files_accessed: list[str] = []
        files_modified: list[str] = []
        try:
            if tool_name == "list_files":
                output = self._tool_list_files(parsed_args)
            elif tool_name == "search_code":
                output, files_accessed = self._tool_search_code(parsed_args)
            elif tool_name == "read_file":
                output, files_accessed = self._tool_read_file(parsed_args)
            elif tool_name == "edit_file":
                output, files_accessed, files_modified = self._tool_edit_file(parsed_args)
            elif tool_name == "run_tests":
                output = self._tool_run_tests(parsed_args)
            else:
                raise WorkspaceToolError(f"Unknown tool: {tool_name!r}")

            finished = datetime.now(UTC).isoformat(timespec="milliseconds")
            return ToolCallTrace(
                call_id=call_id,
                turn_index=turn_index,
                tool_name=tool_name,
                arguments=parsed_args,
                started_at_utc=started,
                finished_at_utc=finished,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                ok=True,
                output=self._truncate(output),
                error=None,
                files_accessed=tuple(sorted(set(files_accessed))),
                files_modified=tuple(sorted(set(files_modified))),
            )
        except Exception as exc:  # noqa: BLE001
            finished = datetime.now(UTC).isoformat(timespec="milliseconds")
            return ToolCallTrace(
                call_id=call_id,
                turn_index=turn_index,
                tool_name=tool_name,
                arguments=parsed_args,
                started_at_utc=started,
                finished_at_utc=finished,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                ok=False,
                output="",
                error=str(exc),
                files_accessed=tuple(sorted(set(files_accessed))),
                files_modified=tuple(sorted(set(files_modified))),
            )

    def _tool_list_files(self, args: dict[str, Any]) -> str:
        rel_dir = str(args.get("path", "."))
        max_entries = max(1, min(1000, int(args.get("max_entries", 200))))
        target, _ = self._resolve_safe_path(rel_dir)
        if not target.is_dir():
            raise WorkspaceToolError(f"Not a directory: {rel_dir!r}")
        entries: list[str] = []
        for p in sorted(target.rglob("*")):
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(self._root)
            if any(part in _SKIP_DIRS for part in rel.parts):
                continue
            entries.append(rel.as_posix())
            if len(entries) >= max_entries:
                break
        if not entries:
            return "(no files found)"
        return "\n".join(entries)

    def _tool_search_code(self, args: dict[str, Any]) -> tuple[str, list[str]]:
        query = str(args.get("query", ""))
        if not query:
            raise WorkspaceToolError("search_code requires a non-empty 'query'")
        rel_target = str(args.get("path", "."))
        max_matches = max(1, min(200, int(args.get("max_matches", 50))))
        target, _ = self._resolve_safe_path(rel_target)

        try:
            pattern = re.compile(query)
        except re.error:
            pattern = re.compile(re.escape(query))

        candidates = [target] if target.is_file() else sorted(target.rglob("*"))
        matches: list[str] = []
        accessed: list[str] = []
        for p in candidates:
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(self._root)
            if any(part in _SKIP_DIRS for part in rel.parts):
                continue
            try:
                if p.stat().st_size > self._limits.max_file_read_bytes:
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            file_matched = False
            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(f"{rel.as_posix()}:{lineno}: {line.strip()}")
                    file_matched = True
                    if len(matches) >= max_matches:
                        break
            if file_matched:
                accessed.append(rel.as_posix())
            if len(matches) >= max_matches:
                break
        if not matches:
            return f"No matches found for {query!r}.", accessed
        return "\n".join(matches), accessed

    def _tool_read_file(self, args: dict[str, Any]) -> tuple[str, list[str]]:
        rel_path = str(args.get("path", ""))
        if not rel_path:
            raise WorkspaceToolError("read_file requires 'path'")
        target, norm = self._resolve_safe_path(rel_path)
        if not target.is_file():
            raise WorkspaceToolError(f"Not a regular file: {norm!r}")
        size = target.stat().st_size
        if size > self._limits.max_file_read_bytes:
            raise WorkspaceToolError(
                f"File {norm!r} exceeds max_file_read_bytes ({size} > "
                f"{self._limits.max_file_read_bytes})"
            )
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(args.get("start_line", 1)))
        raw_end = args.get("end_line")
        end = len(lines) if raw_end is None else min(len(lines), max(start, int(raw_end)))
        rendered = [
            f"{idx}: {lines[idx - 1]}" for idx in range(start, end + 1) if 1 <= idx <= len(lines)
        ]
        header = f"# File: {norm} (lines {start}-{end} of {len(lines)})"
        return header + "\n" + "\n".join(rendered), [norm]

    def _tool_edit_file(self, args: dict[str, Any]) -> tuple[str, list[str], list[str]]:
        rel_path = str(args.get("path", ""))
        if not rel_path:
            raise WorkspaceToolError("edit_file requires 'path'")
        old_text = str(args.get("old_text", ""))
        new_text = str(args.get("new_text", ""))
        target, norm = self._resolve_safe_path(rel_path, allow_nonexistent=True)

        if not target.exists():
            if old_text != "":
                raise WorkspaceToolError(
                    f"File {norm!r} does not exist; pass empty old_text to create a new file."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_text, encoding="utf-8")
            return f"Created file {norm} ({len(new_text)} chars).", [norm], [norm]

        if not target.is_file():
            raise WorkspaceToolError(f"Not a regular file: {norm!r}")
        content = target.read_text(encoding="utf-8")
        if old_text == "":
            raise WorkspaceToolError(
                f"File {norm!r} already exists; old_text must be non-empty for replacement."
            )
        occurrences = content.count(old_text)
        if occurrences == 0:
            raise WorkspaceToolError(f"old_text not found in {norm!r}.")
        if occurrences > 1:
            raise WorkspaceToolError(
                f"old_text matched {occurrences} times in {norm!r}; provide more surrounding "
                f"context for a unique edit."
            )
        updated = content.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        return f"Updated {norm} (1 replacement applied).", [norm], [norm]

    def _tool_run_tests(self, args: dict[str, Any]) -> str:
        raw_cmd = args.get("command")
        if raw_cmd is None or not str(raw_cmd).strip():
            cmd = list(self._default_test_command)
        else:
            cmd = self._validate_test_command(str(raw_cmd).strip())

        safe_env = build_sanitized_subprocess_env()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self._root),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=self._limits.tool_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            out_s = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else str(exc.stdout or "")
            )
            err_s = (
                exc.stderr.decode("utf-8", errors="replace")
                if isinstance(exc.stderr, bytes)
                else str(exc.stderr or "")
            )
            return (
                f"TEST COMMAND TIMED OUT after {self._limits.tool_timeout_seconds}s: "
                f"{' '.join(cmd)}\nstdout:\n{out_s}\nstderr:\n{err_s}"
            )
        return (
            f"command: {' '.join(cmd)}\n"
            f"exit_code: {proc.returncode}\n"
            f"stdout:\n{proc.stdout}\n"
            f"stderr:\n{proc.stderr}"
        )
