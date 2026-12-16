"""Core service module exercising classes, inheritance, async, overloads, and Unicode."""

from __future__ import annotations

import os as operating_system
from typing import overload

from .helpers import normalize_token

type TokenStr = str
DEFAULT_TTL: int = 3600


class BaseService:
    """Base service contract."""

    service_name: str = "base"

    def health(self) -> bool:
        return True


def trace_call(fn):
    return fn


class AuthService(BaseService):
    """Authentication service with nested types and async method."""

    max_retries: int = 3

    class Config:
        strict: bool = True

    @overload
    def verify(self, token: str) -> bool: ...

    @overload
    def verify(self, token: bytes) -> bool: ...

    @trace_call
    def verify(self, token: str | bytes) -> bool:
        # Unicode comment: vérifie le jeton — 日本語
        cleaned = normalize_token(str(token))
        return bool(cleaned and operating_system.name)

    async def refresh_async(
        self,
        token: TokenStr,
        ttl: int = DEFAULT_TTL,
    ) -> TokenStr:
        def _inner(val: str) -> str:
            return val.strip()

        return _inner(token)
