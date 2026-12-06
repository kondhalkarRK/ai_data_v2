"""LLM_QUOTA_ENABLED=false skips the weekly limit; the default enforces it."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.exceptions import QuotaExceededError
from app.services.governance import quota


def _exhausted() -> quota.WeeklyUsage:
    return quota.WeeklyUsage(10, 5, 10, 5, quota.week_start())


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_quota_switch(enabled: bool) -> None:
    with (
        patch.object(quota, "weekly_usage", AsyncMock(return_value=_exhausted())),
        patch.object(quota, "get_settings", lambda: SimpleNamespace(llm_quota_enabled=enabled)),
    ):
        if enabled:
            with pytest.raises(QuotaExceededError):
                await quota.enforce_quota(None, None)
        else:
            assert (await quota.enforce_quota(None, None)).exhausted
