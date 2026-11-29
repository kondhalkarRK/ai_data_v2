"""Automatic calendar policy is distinct from a verified warehouse load."""
# ruff: noqa: F811

import json
from dataclasses import replace
from datetime import date

import pytest

from app.services.chat.analytical_plan_factory import materialize_plan
from app.services.chat.analytical_plan_validation import review_plan
from app.services.chat.request_contract import InterpretedRequest
from app.services.chat.request_dates import RequestClarificationError, add_months
from tests.unit.test_analytical_plan import base_review  # noqa: F401


def question(period):
    return InterpretedRequest.model_validate_json(json.dumps({
        "outcome": "analytics", "summary": "Lowest revenue month",
        "measures": [{"id": "revenue"}], "period": period,
        "analysis_tasks": [
            {"id": "totals", "operation": "aggregate", "time_grain": "month"},
            {"id": "lowest", "operation": "select_extreme", "source": "totals",
             "ranking": {"measure_id": "revenue", "basis": "value", "direction": "asc",
                         "limit": 1, "ties": "include"}},
        ],
    }))


@pytest.mark.parametrize("today,cutoff", [
    (date(2026, 11, 29), date(2026, 11, 1)),
    (date(2026, 12, 1), date(2026, 12, 1)),
    (date(2027, 1, 5), date(2027, 1, 1)),
    (date(2028, 3, 1), date(2028, 3, 1)),
])
def test_closed_twelve_months_roll_forward_without_loaded_range(base_review, today, cutoff):
    context = replace(base_review, completeness_sources=(), automatic_calendar_reporting=True)
    plan, context = materialize_plan(question({
        "label": "last twelve months", "relative": "last_n_months", "count": 12,
    }), context, today=today)
    assert review_plan(plan, context).status == "valid"
    assert plan.steps[0].request.period.start == add_months(cutoff, -12)
    assert plan.steps[0].request.period.end_exclusive == cutoff
    source = context.completeness_sources[0]
    assert source.kind == "semantic_calendar" and not source.loaded_data_verified
    assert plan.steps[1].eligibility.mode == "closed_only"
    strict = replace(context, automatic_calendar_reporting=False)
    assert review_plan(plan, strict).status != "valid"  # No backdoor into strict mode.


def test_explicit_past_window_is_retained(base_review):
    context = replace(base_review, completeness_sources=(), automatic_calendar_reporting=True)
    plan, _ = materialize_plan(question({
        "label": "Q1 2026", "start": "2026-01-01", "end_exclusive": "2026-04-01",
    }), context, today=date(2026, 11, 29))
    assert plan.steps[0].request.period.start == date(2026, 1, 1)
    assert plan.steps[0].request.period.end_exclusive == date(2026, 4, 1)


def test_current_month_has_no_closed_month_to_invent(base_review):
    context = replace(base_review, completeness_sources=(), automatic_calendar_reporting=True)
    with pytest.raises(RequestClarificationError, match="no closed eligible period"):
        materialize_plan(question({"label": "this month", "relative": "this_month"}),
                         context, today=date(2026, 11, 29))
