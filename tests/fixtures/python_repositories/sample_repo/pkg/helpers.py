"""Helper utilities including Unicode identifier and wildcard import."""

from math import *  # noqa: F403


def normalize_token(raw: str) -> str:
    return raw.strip().lower()


def café_helper(x: int) -> int:
    return x + 1
