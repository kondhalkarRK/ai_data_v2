"""A used-up weekly AI quota answers chat without the AI instead of refusing the question."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.api.routes import chat as chat_routes
from app.core.config import get_settings
from app.core.exceptions import QuotaExceededError
from app.services import llm
from app.services.chat.service import _ai_paused_note


@pytest.mark.asyncio
async def test_used_up_quota_pauses_the_ai_instead_of_refusing() -> None:
    exhausted = QuotaExceededError(details={"resetsAt": "2026-12-14T00:00:00+00:00"})
    with (
        patch.object(chat_routes, "sync_llm_config", AsyncMock()),
        patch.object(chat_routes, "enforce_quota", AsyncMock(side_effect=exhausted)),
    ):
        resets = await chat_routes._prepare_question(None, get_settings(), SimpleNamespace(id=1))
    assert resets == "2026-12-14T00:00:00+00:00"

    with (
        patch.object(chat_routes, "sync_llm_config", AsyncMock()),
        patch.object(chat_routes, "enforce_quota", AsyncMock()),
    ):
        assert await chat_routes._prepare_question(None, get_settings(), None) is None


@pytest.mark.asyncio
async def test_paused_requests_make_no_ai_call() -> None:
    settings = get_settings()
    before = llm.llm_configured(settings)
    token = llm.pause_ai()
    try:
        assert llm.ai_paused() and not llm.llm_configured(settings)
        with patch.object(llm, "_one_completion", AsyncMock()) as network:
            result = await llm.complete_text(settings=settings, system="s", user="u")
        network.assert_not_called()
        assert result.error and not result.content

        # Work started during the request (the shadow AI plan) is paused too.
        async def child() -> bool:
            return llm.llm_configured(settings)

        assert await asyncio.create_task(child()) is False
    finally:
        llm.resume_ai(token)
    assert llm.llm_configured(settings) == before and not llm.ai_paused()


@pytest.mark.asyncio
async def test_pause_is_per_request() -> None:
    async def other_request() -> bool:
        await asyncio.sleep(0.01)
        return llm.ai_paused()

    other = asyncio.create_task(other_request())  # started before this request pauses
    token = llm.pause_ai()
    try:
        assert await other is False
    finally:
        llm.resume_ai(token)


def test_answer_says_why_and_when() -> None:
    note = _ai_paused_note("2026-12-14T00:00:00+00:00")
    assert "14 Dec" in note and "without the AI" in note
