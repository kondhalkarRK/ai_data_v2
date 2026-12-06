"""Phase 2: questions read the way the user meant them (found by the live golden run)."""

from __future__ import annotations

from datetime import date
from functools import lru_cache

import sqlglot

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat.conversation_context import apply_followup
from app.services.chat.engine_v2 import V2Compiled, compile_v2
from app.services.chat.intents import needs_clarification
from app.services.chat.narration import narrate
from app.services.chat.question_understanding import (
    ExtractedFilter,
    names_several_values,
    understand_question,
)
from app.services.chat.semantic_query_planner import plan_semantic_query
from app.services.chat.time_periods import parse_period

SUV_FAMILY = ExtractedFilter(
    column="automotive.dim_carline.car_type",
    operator="IN",
    value="SUV",
    label="Car Type in (SUV, Compact SUV, Mid SUV, Premium SUV)",
    source="entity_resolver",
    values=("SUV", "Compact SUV", "Mid SUV", "Premium SUV"),
    match_type="alias",
    matched_text="SUVs",
)
TATA_AND_KIA = ExtractedFilter(
    column="automotive.dim_carline.make",
    operator="IN",
    value="Tata",
    label="Make in (Tata, Kia)",
    source="entity_resolver",
    values=("Tata", "Kia"),
    matched_text="Tata, Kia",
)


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(
        Industry.AUTOMOTIVE, SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    )


def v2(question: str) -> V2Compiled:
    return compile_v2(understand_question(Industry.AUTOMOTIVE, question), question, auto())


def test_family_word_is_one_filter_not_a_comparison() -> None:
    assert not names_several_values(SUV_FAMILY)
    assert names_several_values(TATA_AND_KIA)
    plan = understand_question(
        Industry.AUTOMOTIVE, "SUV units sold by make last 12 months", value_filters=[SUV_FAMILY]
    )
    assert plan.dimensions == ["make"]


def test_named_values_are_still_compared() -> None:
    plan = understand_question(
        Industry.AUTOMOTIVE, "compare Tata and Kia revenue", value_filters=[TATA_AND_KIA]
    )
    assert "make" in plan.dimensions


def test_follow_up_family_filter_keeps_the_breakdown() -> None:
    prior = understand_question(Industry.AUTOMOTIVE, "revenue by make last 12 months")
    plan = apply_followup(prior, "only for SUVs", value_filters=[SUV_FAMILY])
    assert plan.dimensions == ["make"]
    assert any(f.column.endswith("car_type") for f in plan.filters)


def test_last_year_follow_up_keeps_a_ranking_ordered_by_the_metric() -> None:
    prior = understand_question(
        Industry.AUTOMOTIVE, "Top selling SUV by units", value_filters=[SUV_FAMILY]
    )
    plan = apply_followup(prior, "Last year?")
    assert plan.intent == "ranking"
    assert plan.dimensions == ["model"]
    assert plan.period is not None and plan.period.relative == "last_year"


def test_this_and_last_year_count_back_from_the_data_not_the_clock() -> None:
    this_year = understand_question(Industry.AUTOMOTIVE, "revenue this year")
    assert this_year.year_filter is None and this_year.period.relative == "ytd"
    last_year = v2("revenue last year by make")
    assert last_year.spec is not None and last_year.spec.date_preset == "last_year"
    assert "MAX(" in (last_year.sql or "")


def test_past_tense_growth_is_a_growth_ranking() -> None:
    for question in (
        "which region grew the most last quarter compared to the previous quarter",
        "which make declined the most this year",
        "biggest increase in revenue by model last 6 months",
    ):
        plan = understand_question(Industry.AUTOMOTIVE, question)
        assert plan.analysis == "growth_ranking", question


def test_growth_against_the_previous_quarter() -> None:
    compiled = v2("which region grew the most last quarter compared to the previous quarter")
    assert compiled.analysis == "growth_contribution"
    assert compiled.spec is not None and compiled.spec.compare_to == "previous_period"
    assert compiled.only_v2
    sql = compiled.sql or ""
    assert "age(" in sql and "LEAST(" in sql and "ORDER BY change_units_sold DESC" in sql
    sqlglot.parse_one(sql, read="postgres")


def test_decline_this_year_is_same_period_last_year_lowest_first() -> None:
    compiled = v2("which make declined the most this year")
    sql = compiled.sql or ""
    assert "INTERVAL '1 year'" in sql
    assert "ORDER BY change_revenue ASC" in sql
    sqlglot.parse_one(sql, read="postgres")


def test_plain_total_is_answered_by_v2_as_one_number() -> None:
    compiled = v2("what is total revenue")
    assert compiled.only_v2
    assert "GROUP BY" not in (compiled.sql or "")


def test_v1_template_defaults_do_not_reach_v2() -> None:
    for question in ("total units sold", "total revenue in 2025"):
        planned = plan_semantic_query(Industry.AUTOMOTIVE, question)
        assert planned.understood is not None
        assert planned.understood.dimensions == [], question
        compiled = compile_v2(planned.understood, question, auto())
        assert compiled.only_v2 and "GROUP BY" not in (compiled.sql or ""), question


def test_no_period_says_it_covers_all_history() -> None:
    assert any("all available history" in n for n in v2("units vs target by make").notes)
    assert not any("all available history" in n for n in v2("revenue last 6 months").notes)


def test_bare_questions_answer_with_a_stated_default() -> None:
    cases = {
        "sales": ("revenue", ["month"]),
        "how are sales doing?": ("revenue", ["month"]),
        "show me performance": ("revenue", ["make"]),
        "best selling car": ("units", ["model"]),
    }
    for question, (metric, dims) in cases.items():
        plan = understand_question(Industry.AUTOMOTIVE, question)
        assert not plan.is_ambiguous, question
        assert (plan.metric, plan.dimensions) == (metric, dims), question
        assert plan.notes, question
    assert needs_clarification("forecast") is None
    assert needs_clarification("show me") is not None


def test_target_and_forecast_words_default_to_revenue() -> None:
    assert v2("are we hitting target").analysis == "actual_vs_target"
    assert v2("forecast").analysis == "actual_vs_forecast"


def test_target_by_region_says_targets_are_per_brand() -> None:
    compiled = v2("target achievement by region")
    assert compiled.analysis == "actual_vs_target"
    assert any("not set by region" in note for note in compiled.notes)


def test_month_without_a_year_is_its_latest_occurrence() -> None:
    assert parse_period("revenue in october", today=date(2027, 1, 10)).start == date(2026, 10, 1)
    assert parse_period("revenue in october", today=date(2026, 12, 5)).start == date(2026, 10, 1)
    assert parse_period("may I see revenue") is None


def test_worst_ranking_leads_with_the_lowest() -> None:
    rows = [
        {"region_name": "South", "revenue": 300.0},
        {"region_name": "West", "revenue": 250.0},
        {"region_name": "Central", "revenue": 100.0},
    ]
    story = narrate(["region_name", "revenue"], rows, lowest_first=True)
    assert story is not None and story.summary.startswith("Central is lowest")
    assert "ahead of" not in story.summary


def test_brand_between_by_and_models_is_a_model_split() -> None:
    plan = understand_question(Industry.AUTOMOTIVE, "revenue by mahindra models")
    assert plan.dimensions == ["model"]


def test_top_n_per_group_is_answered_by_v2() -> None:
    compiled = v2("top 3 models per brand")
    assert compiled.analysis == "top_n_per_group" and compiled.only_v2
    assert "PARTITION BY make" in (compiled.sql or "")


def test_repeated_group_labels_name_rows_by_the_unique_column() -> None:
    rows = [
        {"make": "Maruti Suzuki", "model": "Swift", "units_sold": 125.0},
        {"make": "Maruti Suzuki", "model": "Dzire", "units_sold": 118.0},
        {"make": "Hyundai", "model": "Creta", "units_sold": 90.0},
    ]
    story = narrate(["make", "model", "units_sold"], rows)
    assert story is not None and story.summary.startswith("Swift")


def test_past_half_year_is_a_period_and_zone_is_region() -> None:
    plan = understand_question(Industry.AUTOMOTIVE, "volume by oem for the past half year")
    assert plan.dimensions == ["make"]
    assert plan.period is not None and plan.period.count == 6
    assert understand_question(Industry.AUTOMOTIVE, "turnover per zone").dimensions == ["region"]


def test_forecast_this_year_covers_the_whole_year() -> None:
    compiled = v2("revenue vs forecast by month this year")
    assert compiled.spec is not None and compiled.spec.date_preset == "calendar_year"
    assert compiled.sql is not None
    # Actuals alone stay year to date.
    assert v2("revenue this year").spec.date_preset == "ytd"


def test_breakdowns_stay_on_v1_in_shadow_mode() -> None:
    assert not v2("revenue by make").only_v2
