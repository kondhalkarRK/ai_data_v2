"""The harness around the AI planner: semantic brief, reading cross-check, result checks,
locked plans (verified questions with a confirmed plan) and their quality-page entries."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat.ai_plan import reading_conflicts, semantic_brief
from app.services.chat.chat_vocabulary import verified_plan, verified_reading
from app.services.chat.conversation_context import state_to_plan
from app.services.chat.quality import locked_entry
from app.services.chat.question_understanding import QuestionPlan
from app.services.chat.result_checks import result_checks
from app.services.chat.time_periods import Period

A = Industry.AUTOMOTIVE


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog(A, SemanticService(get_settings())._load_pack(A))


def _plan(**kw: Any) -> QuestionPlan:
    return QuestionPlan(
        industry=A,
        intent=kw.pop("intent", "aggregation"),
        entity="metric_only",
        metric=kw.pop("metric", "revenue"),
        **kw,
    )


# --- 1. semantic brief ----------------------------------------------------------------------


def test_brief_carries_definitions_ontology_and_rules(catalog: Catalog) -> None:
    brief = semantic_brief(catalog)
    assert "Units Sold" in brief and "Top selling means units sold" in brief
    assert "Dealer is an outlet" in brief  # glossary disambiguation
    assert "Sales Organization: region > city > dealer > salesperson" in brief  # hierarchy
    assert "Profit" in brief and "cannot be computed" in brief  # what does not exist
    assert "(Sedan, SUV, Hatchback" in brief  # the pack's entity text arrives whole
    # SQL-level rules are the compiler's job, not the reader's.
    assert "NULLIF" not in brief and "first_name" not in brief


# --- 2. reading cross-check -----------------------------------------------------------------


def test_named_measure_must_be_used() -> None:
    q = "top 5 dealers by units last month"
    assert reading_conflicts(A, q, [_plan(metric="revenue", dimensions=["dealer"])])
    assert not reading_conflicts(A, q, [_plan(metric="units", dimensions=["dealer"])])


def test_bare_sales_is_not_a_named_measure() -> None:
    q = "sales by colour"
    assert not reading_conflicts(A, q, [_plan(metric="units", dimensions=["colour"])])


def test_named_split_must_be_split_or_filtered() -> None:
    q = "revenue by city for Maruti"
    assert reading_conflicts(A, q, [_plan(dimensions=["region"])])
    assert not reading_conflicts(A, q, [_plan(dimensions=["city"])])


def test_two_steps_count_together() -> None:
    q = "Which 3 makes grew revenue the fastest, and which dealers drove that growth?"
    first, second = _plan(dimensions=["make"]), _plan(dimensions=["dealer"])
    assert not reading_conflicts(A, q, [first, second])
    assert reading_conflicts(A, q, [first])


# --- 3. result checks -----------------------------------------------------------------------


def test_partial_last_and_first_quarter() -> None:
    plan = _plan(
        dimensions=["quarter"], period=Period("last 12 months", relative="last_n_months", count=12)
    )
    rows = [
        {"quarter": q, "revenue": 1}
        for q in ("2025-10", "2026-01", "2026-04", "2026-07", "2026-10")
    ]
    notes = result_checks(plan, ["quarter", "revenue"], rows, "2026-11-23")
    assert any("latest quarter (Q4 2026)" in n and "23 Nov 2026" in n for n in notes)
    assert any("first quarter (Q4 2025)" in n and "01 Dec 2025" in n for n in notes)


def test_complete_periods_say_nothing() -> None:
    rows = [{"month": "2026-09", "revenue": 1}, {"month": "2026-10", "revenue": 2}]
    assert (
        result_checks(_plan(dimensions=["month"]), ["month", "revenue"], rows, "2026-10-31") == []
    )


def test_shares_over_100_are_flagged() -> None:
    rows = [
        {"region_name": "South", "revenue_share_pct": 70},
        {"region_name": "West", "revenue_share_pct": 60},
    ]
    notes = result_checks(_plan(), ["region_name", "revenue_share_pct"], rows, None)
    assert any("130%" in n for n in notes)
    ok = [
        {"region_name": "South", "revenue_share_pct": 55},
        {"region_name": "West", "revenue_share_pct": 45},
    ]
    assert result_checks(_plan(), ["region_name", "revenue_share_pct"], ok, None) == []


def test_new_items_have_no_change_pct() -> None:
    cols = ["model", "current_units_sold", "previous_units_sold"]
    rows = [
        {"model": "Bayon", "current_units_sold": 171, "previous_units_sold": 0},
        {"model": "Creta", "current_units_sold": 10254, "previous_units_sold": 9375},
    ]
    assert any("1 of the 2" in n for n in result_checks(_plan(), cols, rows, None))


def test_one_row_ranking() -> None:
    plan = _plan(intent="ranking", limit=5, dimensions=["dealer"])
    notes = result_checks(
        plan, ["dealer_name", "revenue"], [{"dealer_name": "X", "revenue": 1}], None
    )
    assert any("nothing to rank" in n for n in notes)


# --- 5. locked plans --------------------------------------------------------------------------


def test_locked_entry_round_trips_into_a_verified_plan(tmp_path: Path, catalog: Catalog) -> None:
    state = {
        "metric": "revenue",
        "entity": "metric_only",
        "intent": "comparison",
        "dimensions": [],
        "timeGrain": None,
        "analysis": "growth_ranking",
        "yearFilter": None,
        "period": {
            "label": "quarter to date",
            "start": None,
            "end": None,
            "relative": "this_quarter",
            "count": 0,
            "years": [],
        },
        "limit": 10,
        "orderDirection": "desc",
        "partitionBy": [],
        "aggregation": "sum",
        "compareTo": "previous_period",
        "filters": [],
        "resultDimension": None,
        "resultValues": [],
    }
    q = "How did revenue this quarter compare with last quarter?"
    entry = locked_entry(q, state)
    pack = tmp_path / "automotive"
    pack.mkdir()
    (pack / "verified_questions.yaml").write_text(
        f'version: "1.0"\nverified:\n{entry}\n', encoding="utf-8"
    )
    assert yaml.safe_load((pack / "verified_questions.yaml").read_text(encoding="utf-8"))
    locked = verified_plan(A, q.upper(), packs_dir=str(tmp_path))  # matching ignores case
    assert locked is not None and locked["compareTo"] == "previous_period"
    plan = state_to_plan(A, locked)
    assert plan.compare_to == "previous_period" and plan.period.relative == "this_quarter"
    # A locked entry is not also re-read as text.
    assert verified_reading(A, q, packs_dir=str(tmp_path)) is None
    assert date.today()  # keeps the import meaningful on all platforms
