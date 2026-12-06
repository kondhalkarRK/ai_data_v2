"""Phase 3: follow-ups are edits of the previous question (plan §6), found by live chains."""

from __future__ import annotations

from app.core.config import Industry
from app.services.chat.conversation_context import (
    apply_followup,
    is_contextual_followup,
    plan_state,
    result_entities,
    state_to_plan,
)
from app.services.chat.question_understanding import QuestionPlan, understand_question

AUTO = Industry.AUTOMOTIVE
TOP5 = ["Ambica Toyota", "Crown Nexa", "Pallava Toyota", "Heritage Mahindra Jaipur", "Shivam"]


def answered(question: str, column: str, labels: list[str]) -> QuestionPlan:
    """The plan of an answered question, with the rows it showed remembered."""
    plan = understand_question(AUTO, question)
    rows = [{column: label, "revenue": 1.0} for label in labels]
    plan.result_dimension, plan.result_values = result_entities(plan, [column, "revenue"], rows)
    # Round-trip through the stored state, as the next turn sees it.
    return state_to_plan(AUTO, plan_state(plan))


def test_result_rows_are_remembered_with_the_plan() -> None:
    prior = answered("top 5 dealers by revenue in 2025", "dealer_name", TOP5)
    assert prior.result_dimension == "dealer"
    assert prior.result_values == tuple(TOP5)


def test_these_dealers_filters_to_the_rows_shown() -> None:
    prior = answered("top 5 dealers by revenue in 2025", "dealer_name", TOP5)
    assert is_contextual_followup("units sold for these dealers")
    plan = apply_followup(prior, "units sold for these dealers")
    dealer = next(f for f in plan.filters if f.column.endswith("dealer_name"))
    assert dealer.all_values == tuple(TOP5)
    assert plan.metric == "units" and plan.dimensions == ["dealer"]
    assert plan.year_filter == 2025


def test_drill_into_one_row_replaces_the_split() -> None:
    prior = answered("revenue by region last 12 months", "region_name", ["South", "West", "North"])
    plan = apply_followup(prior, "break West down by dealer")
    assert plan.dimensions == ["dealer"]
    assert [f.label for f in plan.filters] == ["Region = West"]
    assert plan.period is not None and plan.period.count == 12


def test_remove_the_year_filter_keeps_the_rest() -> None:
    prior = answered("revenue by make in 2025", "make", ["Tata", "Kia"])
    assert is_contextual_followup("remove the year filter")
    plan = apply_followup(prior, "remove the year filter")
    assert plan.year_filter is None and plan.period is None
    assert plan.dimensions == ["make"] and plan.metric == "revenue"


def test_long_result_lists_are_not_kept_as_references() -> None:
    plan = understand_question(AUTO, "revenue by dealer")
    rows = [{"dealer_name": f"Dealer {i}", "revenue": 1.0} for i in range(150)]
    assert result_entities(plan, ["dealer_name", "revenue"], rows) == (None, ())
