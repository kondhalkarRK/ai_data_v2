"""LLM_IGNORE_SAVED_SETTING: the environment default wins over the admin-panel choice."""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import Settings
from app.services.governance import llm_config


class _Session:
    """Returns a saved admin choice; it must not be read when the override is on."""

    def __init__(self) -> None:
        self.reads = 0

    async def get(self, *_: Any) -> Any:
        self.reads += 1
        raise AssertionError("saved setting should not be read")


def test_override_uses_the_environment_default() -> None:
    settings = Settings(llm_ignore_saved_setting=True, llm_default_model="gemini-3.5-flash-lite")
    llm_config.set_active_llm(
        llm_config.GovernedLlm(
            provider="claude", model="anthropic.claude-sonnet-5", temperature=0.2, max_tokens=6000
        )
    )
    session = _Session()
    try:
        active = asyncio.run(llm_config.sync_llm_config(session, settings))  # type: ignore[arg-type]
        assert active.model == "gemini-3.5-flash-lite"
        assert active.provider == "gemini"
        assert session.reads == 0
    finally:
        llm_config.set_active_llm(None)
