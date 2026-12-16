"""Unit tests for SymbolSpan and Tier 1/2/3 representation contracts."""

from __future__ import annotations

import hashlib

import pytest

from graphlox.models import (
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)

H1 = hashlib.sha256(b"class A:\n    def f(self): pass\n").hexdigest()
H2 = hashlib.sha256(b"other").hexdigest()


def test_symbol_span_invariants_containment_and_round_trip() -> None:
    outer = SymbolSpan(
        span_id="sp_cls",
        symbol_id="sym_cls",
        file_id="file_1",
        start_line=1,
        end_line=2,
        start_byte=0,
        end_byte=31,
        source_hash=H1,
        language="Python",
    )
    inner = SymbolSpan(
        span_id="sp_m",
        symbol_id="sym_m",
        file_id="file_1",
        start_line=2,
        end_line=2,
        start_byte=13,
        end_byte=31,
        source_hash=H1,
        language="python",
        parent_span_id="sp_cls",
    )
    assert outer.contains(inner)
    assert not inner.contains(outer)
    assert not outer.contains(outer)
    assert SymbolSpan.from_dict(inner.to_dict()) == inner

    with pytest.raises(ValueError):
        SymbolSpan("s", "sym", "f", 0, 1, 0, 5, H1, "python")
    with pytest.raises(ValueError):
        SymbolSpan("s", "sym", "f", 5, 3, 0, 5, H1, "python")
    with pytest.raises(ValueError):
        SymbolSpan("s", "sym", "f", 1, 2, -1, 5, H1, "python")
    with pytest.raises(ValueError):
        SymbolSpan("s", "sym", "f", 1, 2, 10, 5, H1, "python")
    with pytest.raises(ValueError):
        SymbolSpan("s", "sym", "f", 1, 2, 0, 5, "bad", "python")


def test_tier_representations_and_round_trips() -> None:
    span = SymbolSpan("sp_1", "sym_1", "file_1", 1, 5, 0, 80, H1, "python")

    t1 = Tier1Summary(
        symbol_id="sym_1",
        symbol_type=SymbolType.FUNCTION,
        name="verify",
        file_path="src/auth.py",
        source_location="L1-L5",
        summary_text="def verify(token: str) -> bool",
        token_cost=14,
    )
    assert Tier1Summary.from_dict(t1.to_dict()) == t1

    t2 = Tier2Signature(
        symbol_id="sym_1",
        span_id="sp_1",
        signature_text="def verify(token: str) -> bool: ...",
        class_header="class AuthService:",
        structural_declarations=("TOKEN_TTL: int",),
        import_context=("from .errors import ExpiredTokenError",),
        token_cost=28,
    )
    assert Tier2Signature.from_dict(t2.to_dict()) == t2

    t3 = Tier3FullCode(
        symbol_id="sym_1",
        span=span,
        source_hash=H1,
        source_ref="src/auth.py:0:80",
        token_cost=95,
    )
    assert Tier3FullCode.from_dict(t3.to_dict()) == t3

    with pytest.raises(ValueError):
        Tier3FullCode(symbol_id="sym_1", span=span, source_hash=H1)
    with pytest.raises(ValueError):
        Tier3FullCode(symbol_id="sym_1", span=span, source_hash=H2, source_ref="src/auth.py:0:80")
