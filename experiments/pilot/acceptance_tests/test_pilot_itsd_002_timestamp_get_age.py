"""Independent post-run acceptance tests for pilot_itsd_002_timestamp_signer_get_age."""

from __future__ import annotations

import pytest
from itsdangerous import BadSignature, BadTimeSignature, Signer, TimestampSigner


class _FrozenClockTimestampSigner(TimestampSigner):
    def __init__(self, secret_key: str, *, now: int) -> None:
        super().__init__(secret_key)
        self._now = now

    def get_timestamp(self) -> int:
        return self._now


def test_get_age_positive_zero_and_negative() -> None:
    signer = _FrozenClockTimestampSigner("secret-key", now=1_700_000_100)
    signed = signer.sign("hello")

    # Zero age at signing instant
    assert signer.get_age(signed) == 0

    # Positive age 45 seconds later (does not raise even without max_age)
    signer._now = 1_700_000_145
    assert signer.get_age(signed) == 45

    # Negative age when clock is earlier than signing timestamp
    signer._now = 1_700_000_080
    assert signer.get_age(signed) == -20


def test_get_age_rejects_bad_signature_and_missing_timestamp() -> None:
    signer = _FrozenClockTimestampSigner("secret-key", now=1_700_000_100)
    signed = signer.sign("hello")
    tampered = signed[:-1] + (b"A" if signed[-1:] != b"A" else b"B")

    with pytest.raises(BadTimeSignature):
        signer.get_age(tampered)

    # Signed without timestamp using plain Signer
    no_ts = Signer("secret-key").sign("hello")
    with pytest.raises(BadSignature):
        signer.get_age(no_ts)


def test_unsign_remains_backward_compatible() -> None:
    signer = _FrozenClockTimestampSigner("secret-key", now=1_700_000_100)
    signed = signer.sign("data")
    signer._now = 1_700_000_110
    assert signer.unsign(signed, max_age=20) == b"data"
