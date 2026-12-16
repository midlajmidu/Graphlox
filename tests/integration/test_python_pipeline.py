"""Integration test scanning and extracting the complete Python fixture repository."""

from __future__ import annotations

from pathlib import Path

from graphlox.ingestion import extract_python_repository
from graphlox.models import SymbolType
from graphlox.parsing import ParseStatus

FIXTURE_REPO = (
    Path(__file__).resolve().parents[1] / "fixtures" / "python_repositories" / "sample_repo"
)


def test_extract_complete_fixture_repository() -> None:
    result = extract_python_repository(
        FIXTURE_REPO, revision="fixture-v1", include_tier3_content=True
    )

    # All 6 fixture Python files discovered deterministically.
    rel_paths = [fr.source_file.relative_path for fr in result.file_results]
    assert rel_paths == [
        "pkg/__init__.py",
        "pkg/broken.py",
        "pkg/empty.py",
        "pkg/helpers.py",
        "pkg/service.py",
        "tests/test_service.py",
    ]
    assert result.stats.files_scanned == 6
    assert result.stats.files_parsed == 6
    assert result.stats.parse_failures == 1  # pkg/broken.py isolated as PARTIAL

    by_path = {fr.source_file.relative_path: fr for fr in result.file_results}

    # Malformed file isolated without breaking rest of repo.
    assert by_path["pkg/broken.py"].parse_status == ParseStatus.PARTIAL
    assert len(by_path["pkg/broken.py"].diagnostics) >= 1

    # Service module covers classes, nested class, overloads, async, nested fn, inheritance.
    svc = by_path["pkg/service.py"]
    assert svc.parse_status == ParseStatus.OK
    sym_names = {s.name for s in svc.symbols}
    assert {
        "BaseService",
        "AuthService",
        "Config",
        "verify",
        "refresh_async",
        "_inner",
        "TokenStr",
        "DEFAULT_TTL",
    } <= sym_names

    # Overloaded verify methods get unique deterministic symbol IDs.
    verify_syms = [s for s in svc.symbols if s.name == "verify"]
    assert len(verify_syms) == 3
    assert len({s.symbol_id for s in verify_syms}) == 3

    # Parent/child span nesting verified: AuthService span contains verify spans.
    span_by_sym = {sp.symbol_id: sp for sp in svc.spans}
    auth_sym = next(s for s in svc.symbols if s.name == "AuthService")
    for vs in verify_syms:
        assert span_by_sym[auth_sym.symbol_id].contains(span_by_sym[vs.symbol_id])

    # Inheritance, relative import, and aliased import evidence present.
    assert any(ie.base_expression == "BaseService" for ie in svc.inheritance_evidence)
    assert any(im.relative_level == 1 and im.module_name == "helpers" for im in svc.import_evidence)
    assert any(im.alias == "operating_system" for im in svc.import_evidence)

    # Wildcard import and Unicode identifier in helpers.py.
    helpers = by_path["pkg/helpers.py"]
    assert any(im.is_wildcard for im in helpers.import_evidence)
    assert any(s.name == "café_helper" for s in helpers.symbols)

    # Test function detected as SymbolType.TEST.
    test_mod = by_path["tests/test_service.py"]
    assert any(
        s.name == "test_verify_returns_true" and s.symbol_type == SymbolType.TEST
        for s in test_mod.symbols
    )
