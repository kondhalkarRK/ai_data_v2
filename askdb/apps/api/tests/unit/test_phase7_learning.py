"""Phase 7: verified readings from the pack, and the quality report's bookkeeping."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

from app.core.config import Industry
from app.services.chat.chat_vocabulary import verified_reading
from app.services.chat.quality import _outcome, _percentile, verified_entry

AUTO = Industry.AUTOMOTIVE


def _pack(tmp_path: Path, body: str) -> str:
    folder = tmp_path / "automotive"
    folder.mkdir(exist_ok=True)
    (folder / "verified_questions.yaml").write_text(body, encoding="utf-8")
    return str(tmp_path)


def test_verified_reading_matches_ignoring_case_and_punctuation(tmp_path: Path) -> None:
    packs = _pack(
        tmp_path, "verified:\n  - question: How are we doing?\n    reads_as: revenue trend by month\n"
    )
    assert verified_reading(AUTO, "how are we DOING", packs) == "revenue trend by month"
    assert verified_reading(AUTO, "how are we doing in 2025", packs) is None


def test_a_promotion_applies_without_restart(tmp_path: Path) -> None:
    packs = _pack(tmp_path, "verified: []\n")
    assert verified_reading(AUTO, "who sells the most", packs) is None
    path = tmp_path / "automotive" / "verified_questions.yaml"
    path.write_text(
        "verified:\n  - question: who sells the most\n    reads_as: top 10 dealers by units sold\n",
        encoding="utf-8",
    )
    later = time.time() + 5
    os.utime(path, (later, later))  # a new modification time, even on coarse clocks
    assert verified_reading(AUTO, "who sells the most", packs) == "top 10 dealers by units sold"


def test_no_file_means_no_reading(tmp_path: Path) -> None:
    assert verified_reading(AUTO, "anything", str(tmp_path)) is None


def test_the_shipped_examples_plan_as_data_questions() -> None:
    from app.services.chat.question_understanding import understand_question

    for question in ["how are we doing", "who sells the most"]:
        reading = verified_reading(AUTO, question)
        assert reading, question
        assert understand_question(AUTO, reading).metric != "unknown"


def test_who_are_you_is_answered_from_the_pack() -> None:
    from app.core.config import get_settings
    from app.semantic.service import SemanticService
    from app.services.chat.message_classifier import MessageRoute, classify_message
    from app.services.chat.non_data_handlers import app_help_reply
    from app.services.security.region_scope import RegionScope

    for question in ["who are you?", "what can you do?", "help"]:
        assert classify_message(question, AUTO, enabled=True).route is MessageRoute.APP_HELP
    assert classify_message("who are the top dealers", AUTO, enabled=True).route is MessageRoute.PASSTHROUGH
    pack = SemanticService(get_settings())._load_pack(AUTO)
    reply = app_help_reply(
        "who are you?", industry=AUTO, pack=pack, allowed_schema={},
        scope=RegionScope(unrestricted=True, zones=()),
    )
    assert reply.startswith("I'm the Ask DB data assistant") and "Revenue by month" in reply


def _row(status: str = "completed", path: str = "semantic_compiler", sql: str | None = "SELECT 1"):
    return SimpleNamespace(status=status, sql_text=sql, trust_breakdown={"path": path})


def test_outcomes() -> None:
    assert _outcome(_row()) == "governed"
    assert _outcome(_row(path="semantic_llm")) == "ai_sql"
    assert _outcome(_row(path="clarification", sql=None)) == "clarified"
    assert _outcome(_row(path="general_chat", sql=None)) == "non_data"
    assert _outcome(_row(status="failed", sql=None)) == "failed"
    assert _outcome(_row(status="cancelled")) == "cancelled"


def test_percentile_and_entry() -> None:
    assert _percentile([], 0.5) is None
    assert _percentile([100, 200, 300, 400], 0.5) in {200, 300}
    assert _percentile([100, 200, 300, 400], 0.95) == 400
    assert verified_entry('top "brand"  now') == (
        "  - question: \"top 'brand' now\"\n    reads_as: \"\"  # how it should be read"
    )
