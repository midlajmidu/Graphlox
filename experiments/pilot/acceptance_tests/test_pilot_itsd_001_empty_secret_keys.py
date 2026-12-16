"""Independent post-run acceptance tests for pilot_itsd_001_reject_empty_secret_keys."""

from __future__ import annotations

import pytest
from itsdangerous import Serializer, Signer


def test_signer_rejects_empty_list() -> None:
    with pytest.raises(ValueError, match="secret key"):
        Signer([])


def test_signer_rejects_empty_tuple_and_generator() -> None:
    with pytest.raises(ValueError, match="secret key"):
        Signer(())
    with pytest.raises(ValueError, match="secret key"):
        Signer(k for k in ())


def test_serializer_rejects_empty_secret_keys() -> None:
    with pytest.raises(ValueError, match="secret key"):
        Serializer([])


def test_valid_single_and_multi_key_still_work() -> None:
    s1 = Signer("single-secret")
    token = s1.sign("payload")
    assert s1.unsign(token) == b"payload"

    s2 = Signer(["old-secret", "new-secret"])
    token2 = s2.sign("payload2")
    assert s2.unsign(token2) == b"payload2"
    assert s2.secret_key == b"new-secret"
