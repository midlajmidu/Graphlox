"""Unit tests for PythonParser, exact byte spans, tiers, and syntactic evidence."""

from __future__ import annotations

import hashlib

from graphlox.interfaces import ParserInterface
from graphlox.models import RelationshipType, ResolutionStatus, SourceFile, SymbolType
from graphlox.parsing import ParseStatus, PythonParser


def _sf(rel_path: str, raw: bytes) -> SourceFile:
    return SourceFile.create(
        repo_id="repo_test",
        relative_path=rel_path,
        language="python",
        content_hash=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
    )


def test_parser_conformance_and_abi() -> None:
    parser = PythonParser()
    assert isinstance(parser, ParserInterface)
    assert parser.language == "python"
    assert parser.abi_version >= 14


def test_exact_byte_spans_utf8_crlf_and_no_trailing_newline() -> None:
    # Mix multi-byte UTF-8 comment + identifier, CRLF line endings, and no trailing newline.
    src = (
        "# 日本語コメント\r\n"
        "@dec\r\n"
        "async def café(\r\n"
        "    x: int,\r\n"
        ") -> int:\r\n"
        "    return helper(x)"
    ).encode()
    sf = _sf("pkg/unicode_mod.py", src)
    parser = PythonParser()
    parsed = parser.parse_file(sf, src)
    assert parsed.status == ParseStatus.OK
    res = parser.extract_all(parsed, include_tier3_content=True)

    fn_sym = next(s for s in res.symbols if s.name == "café")
    fn_span = next(sp for sp in res.spans if sp.symbol_id == fn_sym.symbol_id)
    fn_t2 = next(t for t in res.tier2_signatures if t.symbol_id == fn_sym.symbol_id)
    fn_t3 = next(t for t in res.tier3_code if t.symbol_id == fn_sym.symbol_id)

    # Exact byte slice must equal original bytes verbatim (including decorator & CRLF).
    extracted_bytes = src[fn_span.start_byte : fn_span.end_byte]
    assert extracted_bytes.startswith(b"@dec\r\nasync def caf")
    assert extracted_bytes.endswith(b"return helper(x)")
    assert fn_t3.content == extracted_bytes.decode("utf-8")
    assert fn_span.start_line == 2
    assert fn_span.end_line == 6

    # Tier 2 preserves decorator + multiline signature without function body.
    assert "@dec" in fn_t2.signature_text
    assert "async def café" in fn_t2.signature_text
    assert "return helper(x)" not in fn_t2.signature_text

    # Call evidence extracted with UNRESOLVED status.
    assert any(c.callee_expression == "helper" for c in res.call_evidence)
    call_rels = [r for r in res.relationships if r.relation_type == RelationshipType.CALLS]
    assert call_rels and all(r.resolution_status == ResolutionStatus.UNRESOLVED for r in call_rels)


def test_syntax_error_isolation_and_empty_file() -> None:
    parser = PythonParser()

    # Empty file
    empty_sf = _sf("empty.py", b"")
    empty_res = parser.extract_all(parser.parse_file(empty_sf, b""))
    assert empty_res.parse_status == ParseStatus.OK
    assert len(empty_res.symbols) == 1
    assert empty_res.symbols[0].symbol_type == SymbolType.MODULE
    assert empty_res.spans[0].start_byte == 0 and empty_res.spans[0].end_byte == 0

    # Malformed syntax file
    bad_src = b"def ok() -> int:\n    return 1\n\ndef broken(a, :\n    return a\n"
    bad_sf = _sf("broken.py", bad_src)
    bad_parsed = parser.parse_file(bad_sf, bad_src)
    assert bad_parsed.status == ParseStatus.PARTIAL
    assert len(bad_parsed.diagnostics) >= 1
    bad_res = parser.extract_all(bad_parsed)
    assert any(s.name == "ok" for s in bad_res.symbols)


def test_deterministic_repeated_parsing() -> None:
    src = b"class Base:\n    pass\n\nclass Child(Base):\n    def f(self) -> None:\n        pass\n"
    sf = _sf("pkg/det.py", src)
    parser = PythonParser()
    r1 = parser.extract_all(parser.parse_file(sf, src))
    r2 = parser.extract_all(parser.parse_file(sf, src))
    assert r1.symbols == r2.symbols
    assert r1.spans == r2.spans
    assert r1.tier1_summaries == r2.tier1_summaries
    assert r1.tier2_signatures == r2.tier2_signatures
    assert r1.tier3_code == r2.tier3_code
    assert r1.inheritance_evidence == r2.inheritance_evidence
