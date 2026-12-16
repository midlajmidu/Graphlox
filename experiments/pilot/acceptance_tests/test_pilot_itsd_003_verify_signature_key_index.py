"""Independent post-run acceptance tests for pilot_itsd_003_verify_signature_key_index."""

from __future__ import annotations

from itsdangerous import Signer


def test_verify_signature_key_index_rotation_order() -> None:
    s_old = Signer("key-0")
    s_mid = Signer("key-1")
    s_new = Signer("key-2")

    sig_0 = s_old.get_signature("msg")
    sig_1 = s_mid.get_signature("msg")
    sig_2 = s_new.get_signature("msg")

    rotated = Signer(["key-0", "key-1", "key-2"])
    assert rotated.verify_signature_key_index("msg", sig_0) == 0
    assert rotated.verify_signature_key_index("msg", sig_1) == 1
    assert rotated.verify_signature_key_index("msg", sig_2) == 2

    # Duplicate keys must match newest-to-oldest (highest index first)
    dup = Signer(["same-key", "other-key", "same-key"])
    sig_same = Signer("same-key").get_signature("msg")
    assert dup.verify_signature_key_index("msg", sig_same) == 2


def test_verify_signature_key_index_invalid_and_verify_signature_bool() -> None:
    signer = Signer(["key-0", "key-1"])
    valid_sig = signer.get_signature("payload")
    wrong_sig = Signer("unrelated").get_signature("payload")

    assert signer.verify_signature_key_index("payload", wrong_sig) is None
    assert signer.verify_signature_key_index("payload", b"%%%not-base64%%%") is None

    res_true = signer.verify_signature("payload", valid_sig)
    res_false = signer.verify_signature("payload", wrong_sig)
    assert res_true is True
    assert res_false is False
