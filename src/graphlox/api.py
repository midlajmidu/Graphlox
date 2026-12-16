"""Stable high-level public Python API for GraphLox (Phase 1.8).

Provides an ergonomic, agent-agnostic facade (:class:`GraphLoxWorkspace`) covering
repository initialization, indexing, incremental updates, inspection, candidate
intelligence, ADCO v1.1 optimization, deterministic context assembly, explicit
delivery acknowledgment, and JSON/Markdown export.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from graphlox.adco_v121 import (
    ADCOv121Assembler,
    ADCOv121Config,
    ADCOv121Result,
    ADCOv121TurnResult,
    AlgorithmVersion,
)
from graphlox.assembly import (
    AssembledContext,
    AssemblyConfig,
    AssemblyMode,
    AssemblyTurnResult,
    ContextAssembler,
    SessionAssemblyState,
    create_session_state,
    reset_session_epoch,
    restore_session_state,
)
from graphlox.ingestion import (
    FileExtractionCache,
    IncrementalUpdateResult,
    incremental_update_graph,
)
from graphlox.intelligence import CandidateIntelligenceResult, TaskKind, generate_candidates
from graphlox.interfaces.tokenizer import TokenizerInterface
from graphlox.models import CodeGraph, make_repo_id, normalize_relative_path
from graphlox.optimization import ADCOConfig, ADCOOptimizer, ADCOResult, TiktokenTokenizer
from graphlox.persistence import SQLiteGraphStore

logger = logging.getLogger("graphlox")

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class GraphLoxError(RuntimeError):
    """Base user-facing error raised by the high-level GraphLox API."""


def _validate_session_id(session_id: str) -> str:
    if not _SESSION_ID_RE.match(session_id):
        raise GraphLoxError(
            f"Invalid session_id {session_id!r}; must match ^[A-Za-z0-9_.-]{{1,64}}$"
        )
    return session_id


class FileSystemSourceHashProvider:
    """Live :class:`SourceHashProvider` computing SHA-256 digests safely under a repo root.

    Lives strictly outside ``src/graphlox/assembly/`` so assembly remains pure and I/O-free
    (UDD-1.7-D). Rejects path traversal and symlinks escaping the repository root.
    """

    def __init__(self, repo_root: Path | str, repo_id: str) -> None:
        self._root = Path(repo_root).resolve()
        self._repo_id = repo_id

    def get_source_hash(self, repo_id: str, relative_path: str) -> str | None:
        if repo_id != self._repo_id:
            return None
        try:
            norm = normalize_relative_path(relative_path)
        except ValueError:
            return None
        candidate = (self._root / norm).resolve()
        try:
            candidate.relative_to(self._root)
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        hasher = hashlib.sha256()
        with candidate.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                hasher.update(chunk)
        return hasher.hexdigest()


@dataclass(frozen=True, slots=True)
class GraphLoxConfig:
    """High-level configuration for a :class:`GraphLoxWorkspace`."""

    state_dir_name: str = ".graphlox"
    default_budget: int = 4096
    default_mode: AssemblyMode = AssemblyMode.TWO_ZONE_APPEND_ONLY
    default_task_kind: TaskKind = TaskKind.BUG_FIX
    include_tier3_content: bool = True
    algorithm_version: AlgorithmVersion | str = AlgorithmVersion.ADCO_V1_1
    adco_config: ADCOConfig = field(default_factory=ADCOConfig)
    adco_v121_config: ADCOv121Config = field(default_factory=ADCOv121Config)

    def __post_init__(self) -> None:
        if not self.state_dir_name or "/" in self.state_dir_name or "\\" in self.state_dir_name:
            raise ValueError(f"Invalid state_dir_name: {self.state_dir_name!r}")
        if self.default_budget <= 0:
            raise ValueError(f"default_budget must be > 0, got: {self.default_budget}")
        object.__setattr__(self, "algorithm_version", AlgorithmVersion(str(self.algorithm_version)))


@dataclass(frozen=True, slots=True)
class GraphLoxContextBundle:
    """End-to-end structured result of running GraphLox for a coding task."""

    task_text: str
    task_kind: TaskKind
    intelligence: CandidateIntelligenceResult
    adco_result: ADCOResult | None
    assembly_result: AssemblyTurnResult
    algorithm_version: AlgorithmVersion = AlgorithmVersion.ADCO_V1_1
    adco_v121_result: ADCOv121Result | None = None
    adco_v121_turn_result: ADCOv121TurnResult | None = None

    @property
    def context(self) -> AssembledContext:
        return self.assembly_result.context

    @property
    def rendered_markdown(self) -> str:
        return self.assembly_result.rendered_text

    def to_dict(self) -> dict[str, Any]:
        if self.algorithm_version == AlgorithmVersion.ADCO_V1_2_1 and self.adco_v121_result:
            adco_block: dict[str, Any] = self.adco_v121_result.to_dict()
        elif self.adco_result is not None:
            adco_block = {
                "objective_value": round(self.adco_result.objective_value, 9),
                "stopping_reason": self.adco_result.stopping_reason.value,
                "chosen_branch": self.adco_result.chosen_branch,
                "working_budget": self.adco_result.working_budget,
                "exact_rendered_tokens": self.adco_result.exact_rendered_tokens,
            }
        else:
            adco_block = {}
        payload: dict[str, Any] = {
            "algorithm_version": self.algorithm_version.value,
            "task_text": self.task_text,
            "task_kind": self.task_kind.value,
            "adco": adco_block,
            "assembled_context": self.assembly_result.context.to_dict(),
            "rendered_text": self.assembly_result.rendered_text,
            "prefix_reset_occurred": self.assembly_result.prefix_reset_occurred,
            "excluded_symbol_ids": list(self.assembly_result.excluded_symbol_ids),
            "provenance_issues": [
                {
                    "symbol_id": i.symbol_id,
                    "issue_kind": i.issue_kind,
                    "message": i.message,
                }
                for i in self.assembly_result.provenance_issues
            ],
        }
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2, ensure_ascii=False)


class GraphLoxWorkspace:
    """High-level public facade for indexing, querying, optimizing, and assembling repo context."""

    def __init__(
        self,
        repo_root: Path | str,
        *,
        config: GraphLoxConfig | None = None,
        tokenizer: TokenizerInterface | None = None,
    ) -> None:
        resolved = Path(repo_root).resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise GraphLoxError(f"Repository root does not exist or is not a directory: {resolved}")
        self._root = resolved
        self._config = config or GraphLoxConfig()
        self._tokenizer = tokenizer or TiktokenTokenizer()
        self._repo_id = make_repo_id(str(self._root))
        self._state_dir = self._root / self._config.state_dir_name
        self._db_path = self._state_dir / "graphlox.db"
        self._sessions_dir = self._state_dir / "sessions"
        self._config_path = self._state_dir / "config.json"
        self._extraction_cache = FileExtractionCache()
        self._graph: CodeGraph | None = None
        self._optimizer = ADCOOptimizer(
            config=self._config.adco_config,
            tokenizer=self._tokenizer,
        )
        self._assembler = ContextAssembler(tokenizer=self._tokenizer)
        self._v121_assembler = ADCOv121Assembler(
            config=self._config.adco_v121_config,
            tokenizer=self._tokenizer,
        )

    @property
    def repo_root(self) -> Path:
        return self._root

    @property
    def repo_id(self) -> str:
        return self._repo_id

    @property
    def state_dir(self) -> Path:
        return self._state_dir

    @property
    def config(self) -> GraphLoxConfig:
        return self._config

    @property
    def tokenizer(self) -> TokenizerInterface:
        return self._tokenizer

    def init(self) -> Path:
        """Initialize the ``.graphlox`` workspace directory, SQLite store, and config manifest."""
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._sessions_dir.mkdir(parents=True, exist_ok=True)
        SQLiteGraphStore(self._db_path)
        manifest = {
            "algorithm_version": AlgorithmVersion(str(self._config.algorithm_version)).value,
            "repo_id": self._repo_id,
            "root_path": str(self._root),
            "default_budget": self._config.default_budget,
            "default_mode": self._config.default_mode.value,
            "default_task_kind": self._config.default_task_kind.value,
            "include_tier3_content": self._config.include_tier3_content,
            "tokenizer_id": self._tokenizer.tokenizer_id,
        }
        self._config_path.write_text(
            json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
        logger.info("Initialized GraphLox workspace at %s", self._state_dir)
        return self._state_dir

    def index(
        self,
        *,
        incremental: bool = True,
        force_full_rebuild: bool = False,
        revision: str | None = None,
        enable_oop_resolution: bool | None = None,
    ) -> IncrementalUpdateResult:
        """Index or incrementally re-index the repository and persist atomically to SQLite."""
        self.init()
        store = SQLiteGraphStore(self._db_path)
        prev_graph = self._graph
        if prev_graph is None and incremental and not force_full_rebuild:
            prev_graph = store.load_graph(self._repo_id)

        use_oop = (
            enable_oop_resolution
            if enable_oop_resolution is not None
            else (
                self._config.adco_v121_config.enable_oop_resolution
                if AlgorithmVersion(str(self._config.algorithm_version))
                == AlgorithmVersion.ADCO_V1_2_1
                else False
            )
        )
        result = incremental_update_graph(
            self._root,
            prev_graph if incremental else None,
            cache=self._extraction_cache,
            store=store,
            revision=revision,
            extra_excluded_dirs=(self._config.state_dir_name,),
            include_tier3_content=self._config.include_tier3_content,
            force_full_rebuild=force_full_rebuild or not incremental,
            enable_oop_resolution=use_oop,
        )
        self._graph = result.graph
        logger.info(
            "Indexed repo=%s reparsed=%d cached=%d full_rebuild=%s",
            self._repo_id,
            result.files_reparsed,
            result.files_reused_from_cache,
            result.full_rebuild_performed,
        )
        return result

    def load_graph(self) -> CodeGraph:
        """Return in-memory graph or load persisted graph from SQLite."""
        if self._graph is not None:
            return self._graph
        if not self._db_path.exists():
            raise GraphLoxError(
                f"Workspace is not indexed at {self._root}; run `index()` or `graphlox index`."
            )
        loaded = SQLiteGraphStore(self._db_path).load_graph(self._repo_id)
        if loaded is None:
            raise GraphLoxError(
                f"No graph found for repo_id={self._repo_id!r} in {self._db_path}; run `index()`."
            )
        self._graph = loaded
        return loaded

    def inspect(self) -> dict[str, Any]:
        """Return deterministic summary metadata for the indexed repository and sessions."""
        graph = self.load_graph()
        stats = graph.stats()
        return {
            "repo_id": graph.repo_id,
            "root_path": str(self._root),
            "schema_version": graph.schema_version,
            "source_file_count": stats.source_file_count,
            "symbol_count": stats.symbol_count,
            "relationship_count": stats.relationship_count,
            "relationship_counts_by_type": dict(sorted(stats.relationship_counts_by_type.items())),
            "sessions": self.list_sessions(),
            "tokenizer_id": self._tokenizer.tokenizer_id,
        }

    def list_sessions(self) -> list[str]:
        if not self._sessions_dir.exists():
            return []
        return sorted(p.stem for p in self._sessions_dir.glob("*.json"))

    def load_session(self, session_id: str) -> SessionAssemblyState | None:
        sid = _validate_session_id(session_id)
        spath = self._sessions_dir / f"{sid}.json"
        if not spath.exists():
            return None
        return restore_session_state(spath.read_text(encoding="utf-8"))

    def save_session(self, state: SessionAssemblyState) -> Path:
        sid = _validate_session_id(state.session_id)
        self._sessions_dir.mkdir(parents=True, exist_ok=True)
        spath = self._sessions_dir / f"{sid}.json"
        spath.write_text(state.to_json() + "\n", encoding="utf-8")
        return spath

    def reset_session(
        self,
        session_id: str,
        *,
        reason: str = "manual_reset",
    ) -> SessionAssemblyState:
        sid = _validate_session_id(session_id)
        existing = self.load_session(sid)
        if existing is None:
            fresh = create_session_state(sid, self._repo_id)
            self.save_session(fresh)
            return fresh
        reset_state, _ = reset_session_epoch(
            existing, turn_index=existing.last_turn_index + 1, reason=reason
        )
        self.save_session(reset_state)
        return reset_state

    def build_context(
        self,
        task_text: str,
        *,
        token_budget: int | None = None,
        mode: AssemblyMode | None = None,
        task_kind: TaskKind | None = None,
        explicit_constraints: Sequence[str] = (),
        session_id: str | None = None,
        verify_live_hashes: bool = True,
        include_edges: bool = True,
        include_provenance_headers: bool = True,
        include_notices: bool = True,
        algorithm_version: AlgorithmVersion | str | None = None,
    ) -> GraphLoxContextBundle:
        """Run candidate intelligence, ADCO optimization, and context assembly.

        Defaults strictly to frozen ``adco_v1_1``. Pass ``algorithm_version="adco_v1_2_1"``
        (or configure ``GraphLoxConfig(algorithm_version="adco_v1_2_1")``) to select
        ADCO v1.2.1 explicitly.

        Note: Does NOT automatically mark context as delivered to an AI model. Call
        :meth:`acknowledge_delivery` once the model actually receives the prompt.
        """
        if not task_text or not task_text.strip():
            raise GraphLoxError("task_text must be a non-empty string")
        graph = self.load_graph()
        budget = token_budget if token_budget is not None else self._config.default_budget
        asm_mode = mode if mode is not None else self._config.default_mode
        kind = task_kind if task_kind is not None else self._config.default_task_kind
        algo = AlgorithmVersion(
            str(
                algorithm_version
                if algorithm_version is not None
                else self._config.algorithm_version
            )
        )

        sess_state: SessionAssemblyState | None = None
        if asm_mode == AssemblyMode.TWO_ZONE_APPEND_ONLY and session_id is not None:
            sid = _validate_session_id(session_id)
            sess_state = self.load_session(sid) or create_session_state(sid, graph.repo_id)

        asm_cfg = AssemblyConfig(
            mode=asm_mode,
            token_budget=budget,
            include_edges=include_edges,
            include_provenance_headers=include_provenance_headers,
            include_notices=include_notices,
            reset_prefix_on_overflow=True,
        )
        hash_provider = (
            FileSystemSourceHashProvider(self._root, graph.repo_id) if verify_live_hashes else None
        )

        if algo == AlgorithmVersion.ADCO_V1_2_1:
            from graphlox.adco_v121.intelligence import generate_candidates_v121

            intel_121 = generate_candidates_v121(
                graph,
                task_text,
                task_kind=kind,
                explicit_constraints=explicit_constraints,
                config=self._config.adco_v121_config,
            )
            turn_121 = self._v121_assembler.assemble_turn(
                graph=graph,
                task_text=task_text,
                assembly_config=asm_cfg,
                task_kind=kind,
                explicit_constraints=explicit_constraints,
                intelligence=intel_121,
                session_state=sess_state,
                session_id=session_id,
                hash_provider=hash_provider,
            )
            asm_res_121 = AssemblyTurnResult(
                context=turn_121.context,
                rendered_text=turn_121.rendered_text,
                session_state=sess_state,
                provenance_issues=turn_121.provenance_issues,
                excluded_symbol_ids=turn_121.excluded_symbol_ids,
                downgraded_targets=turn_121.adco_result.downgraded_targets,
                degraded_dependencies=turn_121.adco_result.degraded_dependencies,
                prefix_reset_occurred=turn_121.prefix_reset_occurred,
            )
            return GraphLoxContextBundle(
                task_text=task_text,
                task_kind=kind,
                intelligence=intel_121.base_intelligence,
                adco_result=None,
                assembly_result=asm_res_121,
                algorithm_version=AlgorithmVersion.ADCO_V1_2_1,
                adco_v121_result=turn_121.adco_result,
                adco_v121_turn_result=turn_121,
            )

        # Default frozen ADCO v1.1 path (100% preserved)
        intel = generate_candidates(
            graph,
            task_text,
            task_kind=kind,
            explicit_constraints=explicit_constraints,
        )
        adco_res = self._optimizer.optimize(graph, intel, token_budget=budget)
        asm_res = self._assembler.assemble_turn(
            graph=graph,
            selection=adco_res.selection,
            config=asm_cfg,
            intelligence=intel,
            session_state=sess_state,
            session_id=session_id,
            hash_provider=hash_provider,
            objective_config=self._config.adco_config,
        )
        return GraphLoxContextBundle(
            task_text=task_text,
            task_kind=kind,
            intelligence=intel,
            adco_result=adco_res,
            assembly_result=asm_res,
            algorithm_version=AlgorithmVersion.ADCO_V1_1,
        )

    def acknowledge_delivery(
        self,
        session_id: str,
        assembled: AssembledContext,
    ) -> SessionAssemblyState:
        """Explicitly acknowledge model delivery and persist the updated Zone-1 session state."""
        sid = _validate_session_id(session_id)
        current = self.load_session(sid) or create_session_state(sid, self._repo_id)
        updated = self._assembler.acknowledge_delivery(current, assembled)
        self.save_session(updated)
        return updated

    def export_context(
        self,
        bundle: GraphLoxContextBundle,
        output_path: Path | str,
        *,
        fmt: Literal["markdown", "json"] = "markdown",
    ) -> Path:
        """Write deterministic Markdown or JSON context export without assuming model delivery."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        content = bundle.rendered_markdown if fmt == "markdown" else bundle.to_json()
        target.write_text(content + ("\n" if not content.endswith("\n") else ""), encoding="utf-8")
        return target

    def export_graph_json(self, output_path: Path | str) -> Path:
        """Export the persisted knowledge graph as a deterministic JSON file."""
        graph = self.load_graph()
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(graph.to_dict(), sort_keys=True, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target
