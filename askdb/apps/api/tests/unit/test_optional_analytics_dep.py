"""An endpoint error must pass through the optional analytics dependency, not become a 500."""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from app.api.deps import get_optional_scoped_analytics
from app.core.config import Industry
from app.core.exceptions import QuotaExceededError


class _Registry:
    def __init__(self, fail_open: bool = False) -> None:
        self.fail_open = fail_open
        self.closed = False

    @asynccontextmanager
    async def analytics_connection(self, _industry):
        if self.fail_open:
            raise OSError("db down")
        try:
            yield object()
        finally:
            self.closed = True


@pytest.mark.asyncio
async def test_endpoint_error_is_not_swallowed() -> None:
    registry = _Registry()
    gen = get_optional_scoped_analytics(Industry.AUTOMOTIVE, registry, None)
    assert await gen.__anext__() is not None
    with pytest.raises(QuotaExceededError):
        await gen.athrow(QuotaExceededError())
    assert registry.closed


@pytest.mark.asyncio
async def test_connection_failure_yields_none() -> None:
    gen = get_optional_scoped_analytics(Industry.AUTOMOTIVE, _Registry(fail_open=True), None)
    assert await gen.__anext__() is None
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
