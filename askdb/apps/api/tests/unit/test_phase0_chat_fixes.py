"""Phase 0 regressions: questions the chat used to mis-route or mis-describe."""

from __future__ import annotations

import pytest

from app.core.config import Industry, Settings
from app.services.chat.intents import is_whatif, parse_whatif
from app.services.chat.message_classifier import MessageRoute, classify_message
from app.services.chat.narration import narrate
from app.services.chat.query_router import explicit_document_question, has_document_cue
from app.services.chat.response_meta import build_insights
from app.services.chat.sql_limits import ensure_result_limit, has_stricter_limit


@pytest.mark.parametrize(
    "question",
    [
        "Show sales forecast for next quarter",
        "Forecast units by region",
        "Compare actual revenue with forecast",
    ],
)
def test_forecast_is_a_business_word_not_live_data(question: str) -> None:
    route = classify_message(question, Industry.AUTOMOTIVE, enabled=True).route
    assert route is not MessageRoute.OUT_OF_SCOPE_LIVE


def test_weather_forecast_is_still_external() -> None:
    route = classify_message("What is the weather forecast?", Industry.AUTOMOTIVE, enabled=True)
    assert route.route is MessageRoute.OUT_OF_SCOPE_LIVE


@pytest.mark.parametrize(
    "question",
    [
        "Summarize sales for 2025",
        "Summary of revenue by region",
        "Key findings for SUV sales last quarter",
        "Any concerns in dealer performance?",
    ],
)
def test_generic_summary_words_stay_data_questions(question: str) -> None:
    assert not explicit_document_question(question)
    assert not has_document_cue(question)
    route = classify_message(question, Industry.AUTOMOTIVE, enabled=True).route
    assert route is not MessageRoute.DOCUMENT_QUERY


@pytest.mark.parametrize(
    "question",
    [
        "Summarize the dealer network policy document",
        "What are the key findings in the dealer report?",
        "Summarize key findings from the uploaded report on claims",
    ],
)
def test_named_documents_still_route_to_documents(question: str) -> None:
    assert has_document_cue(question)


@pytest.mark.parametrize(
    "question",
    [
        "Which models' sales increased in 2025?",
        "Show regions where revenue decreased",
        "Did EV sales grow last year?",
        "Lower performing dealers by units",
    ],
)
def test_growth_words_are_not_scenarios(question: str) -> None:
    assert not is_whatif(question)
    assert parse_whatif(question) is None


def test_scenario_amount_ignores_years() -> None:
    parsed = parse_whatif("What if 2025 revenue increases by 10%?")
    assert parsed is not None
    assert parsed["change_value"] == 10.0
    assert parsed["change_type"] == "percent"


def test_limit_inside_subquery_is_never_rewritten() -> None:
    sql = (
        "WITH top_dealers AS (SELECT dealer_id FROM f ORDER BY units DESC LIMIT 50)\n"
        "SELECT region, SUM(units) FROM top_dealers GROUP BY region"
    )
    capped = ensure_result_limit(sql, 21)
    assert "LIMIT 50)" in capped
    assert capped.endswith("LIMIT 21")


def test_trailing_limit_rules() -> None:
    assert ensure_result_limit("SELECT 1 FROM t LIMIT 5;", 201).endswith("LIMIT 5")
    assert ensure_result_limit("SELECT 1 FROM t LIMIT 500", 201).endswith("LIMIT 201")
    assert has_stricter_limit("SELECT 1 FROM t ORDER BY 1 DESC LIMIT 5", 201)
    assert not has_stricter_limit("SELECT 1 FROM t\nLIMIT 201", 201)


def test_default_chat_settings() -> None:
    settings = Settings()
    assert settings.nlq_default_result_limit >= 100
    assert settings.nlq_llm_reasoning_mode == "governed_first"


_TOP5 = (
    ["make", "units_sold"],
    [
        {"make": "Maruti Suzuki", "units_sold": 500},
        {"make": "Hyundai", "units_sold": 300},
        {"make": "Tata", "units_sold": 200},
        {"make": "Mahindra", "units_sold": 150},
        {"make": "Kia", "units_sold": 100},
    ],
)


def test_partial_results_never_claim_share_of_total() -> None:
    columns, rows = _TOP5
    story = narrate(columns, rows, complete=False)
    assert story is not None
    text = f"{story.executive_text()} {story.analyst_text()}"
    assert "of the total" not in text
    insights = build_insights(narrative="", columns=columns, rows=rows, path="x", complete=False)
    assert "of the total" not in insights["executive"]


def test_complete_results_keep_share_of_total() -> None:
    columns, rows = _TOP5
    story = narrate(columns, rows, complete=True)
    assert story is not None
    assert "of the total" in story.executive_text()
