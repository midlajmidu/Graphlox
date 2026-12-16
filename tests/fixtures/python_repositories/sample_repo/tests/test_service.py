"""Sample test module."""

from pkg.service import AuthService


def test_verify_returns_true() -> None:
    svc = AuthService()
    assert svc.verify("abc")
