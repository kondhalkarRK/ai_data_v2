"""Phase 8: the AI's plan is checked by code before anything runs (no LLM, no database)."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat import ai_plan
from app.services.chat.ai_plan import (
    AiPeriod,
    AiPlanOut,
    _period,
    build_plan,
    plan_to_ai,
    plan_with_ai,
    same_reading,
    value_candidates,
)
from app.services.chat.conversation_context import plan_state
from app.services.chat.engine_v2 import compile_v2
from app.services.chat.pipeline import turn_from_plan
from app.services.chat.value_dictionary import build_snapshot

A = Industry.AUTOMOTIVE


@pytest.fixture(scope="module")
def pack() -> Any:
    return SemanticService(get_settings())._load_pack(A)


@pytest.fixture(scope="module")
def catalog(pack: Any) -> Catalog:
    return Catalog(A, pack)


def _column(catalog: Catalog, name: str) -> str:
    return next(d.qualified_column for d in catalog.domains if d.name == name)


@pytest.fixture(scope="module")
def snapshot(catalog: Catalog, pack: Any) -> Any:
    model, make, city = (_column(catalog, n) for n in ("Model", "Make", "City"))
    car_type = _column(catalog, "Car Type")
    rows = [
        (car_type, "SUV", 500),
        (car_type, "Compact SUV", 500),
        (car_type, "Mid SUV", 500),
        (car_type, "Premium SUV", 300),
        (car_type, "Sedan", 400),
        (model, "XUV700", 900),
        (model, "Safari", 700),
        (model, "Punch", 800),
        (model, "Nexon", 950),
        (make, "Mahindra", 2000),
        (make, "Tata", 2500),
        (city, "Mumbai", 1200),
        (city, "Pune", 600),
    ]
    return build_snapshot(A, rows, pack=pack)


def _build(out: dict[str, Any], question: str, catalog: Catalog, snapshot: Any, **kw: Any) -> Any:
    return build_plan(
        AiPlanOut.model_validate(out),
        industry=A,
        question=question,
        catalog=catalog,
        snapshot=snapshot,
        resolution=kw.get("resolution", snapshot.resolve(question)),
        previous=kw.get("previous"),
        data_as_of=kw.get("data_as_of", date(2026, 6, 30)),
        rules_metric=kw.get("rules_metric"),
    )


COMPARE = "give me revnue of xuv700 and show the comprasion with safri for q1 2026"


def test_comparison_plan_is_checked_and_compiles(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {
            "metric": "revenue",
            "dimensions": ["model"],
            "filters": [{"field": "Model", "values": ["XUV700", "Safri"]}],  # typo snaps
            "period": {"type": "range", "start": "2026-01-01", "end": "2026-03-31"},
        },
        COMPARE,
        catalog,
        snapshot,
    )
    assert built.errors == [], built.errors
    plan = built.plan
    assert plan is not None
    assert plan.intent == "comparison"
    assert sorted(plan.filters[0].values or [plan.filters[0].value]) == ["Safari", "XUV700"]
    assert plan.period is not None and plan.period.start == date(2026, 1, 1)
    assert plan.period.end == date(2026, 4, 1)  # end-exclusive
    assert compile_v2(plan, COMPARE, catalog).sql is not None


def test_dropping_a_named_value_is_rejected(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {
            "metric": "revenue",
            "dimensions": ["model"],
            "filters": [{"field": "Model", "values": ["XUV700"]}],
        },
        "revenue of xuv700 vs safari",
        catalog,
        snapshot,
    )
    assert any("safari" in e.lower() for e in built.errors), built.errors


def test_unknown_names_go_to_unmatched_not_silently_away(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {
            "metric": "revenue",
            "filters": [{"field": "Model", "values": ["Zyxwq"]}],
        },
        "revenue of zyxwq",
        catalog,
        snapshot,
    )
    assert "Zyxwq" in built.unmatched


def test_typos_the_ai_lists_as_unmatched_do_not_trigger_a_question(
    catalog: Catalog, snapshot: Any
) -> None:
    built = _build(
        {
            "metric": "revenue",
            "dimensions": ["model"],
            "filters": [{"field": "Model", "values": ["XUV700", "Safari"]}],
            "period": {"type": "range", "start": "2026-01-01", "end": "2026-03-31"},
            "unmatched": ["revnue", "comprasion", "safri"],
        },
        COMPARE,
        catalog,
        snapshot,
    )
    assert built.errors == [] and built.unmatched == []


def test_family_word_means_every_value_of_the_family(catalog: Catalog, snapshot: Any) -> None:
    question = "SUV units sold by make last 12 months"
    built = _build(
        {
            "metric": "units",
            "dimensions": ["make"],
            "filters": [{"field": "Car Type", "values": ["SUV"]}],
            "period": {"type": "relative", "relative": "last_n_months", "count": 12},
        },
        question,
        catalog,
        snapshot,
    )
    assert built.errors == [], built.errors
    (only,) = built.plan.filters
    assert set(only.values) == {"SUV", "Compact SUV", "Mid SUV", "Premium SUV"}
    assert built.plan.dimensions == ["make"]  # one family word is not a comparison split


def test_ranking_size_only_from_the_question(catalog: Catalog, snapshot: Any) -> None:
    out = {"metric": "units", "dimensions": ["model"], "analysis": "ranking", "limit": 1}
    assert _build(out, "best selling car", catalog, snapshot).plan.limit == 10
    assert _build(out, "top 3 cars by units", catalog, snapshot).plan.limit == 3
    assert _build(out, "which five models sold best", catalog, snapshot).plan.limit == 5


def test_time_split_only_when_asked(catalog: Catalog, snapshot: Any) -> None:
    out = {
        "metric": "units",
        "dimensions": ["make", "month"],
        "analysis": "trend",
        "period": {"type": "relative", "relative": "last_n_months", "count": 6},
    }
    plan = _build(out, "units sold by make last 6 months", catalog, snapshot).plan
    assert plan.dimensions == ["make"] and plan.analysis == "breakdown"
    plan = _build(out, "monthly units sold by make last 6 months", catalog, snapshot).plan
    assert "month" in plan.dimensions


def test_growth_questions_rank_by_change(catalog: Catalog, snapshot: Any) -> None:
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": ["region"],
            "analysis": "period_growth",
            "period": {"type": "relative", "relative": "last_quarter"},
        },
        "which region grew the most last quarter compared to the previous quarter",
        catalog,
        snapshot,
    ).plan
    assert plan.analysis == "growth_ranking"


def test_this_year_is_year_to_date_and_measure_defaults_follow_the_rules(
    catalog: Catalog, snapshot: Any
) -> None:
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": ["region"],
            "analysis": "growth_ranking",
            "period": {"type": "relative", "relative": "last_year"},
        },
        "which region declined the most this year",
        catalog,
        snapshot,
        rules_metric="units",
    ).plan
    assert plan.period.relative == "ytd"
    assert plan.metric == "units"  # no measure named: the pack/rules default applies


def test_named_values_are_split_and_these_means_previous_rows(
    catalog: Catalog, snapshot: Any
) -> None:
    previous = {
        "metric": "units",
        "dimensions": ["region"],
        "filters": [
            {"column": _column(catalog, "Make"), "value": "Mahindra", "values": []},
        ],
        "limit": 10,
    }
    plan = _build(
        {
            "metric": "units",
            "dimensions": ["region"],
            "filters": [{"field": "Make", "values": ["Mahindra", "Tata"]}],
            "uses_previous": True,
        },
        "add tata",
        catalog,
        snapshot,
        previous=previous,
    ).plan
    assert plan.dimensions == ["region", "make"]

    previous = {
        "metric": "revenue",
        "dimensions": ["city"],
        "filters": [],
        "resultDimension": "city",
        "resultValues": ["Mumbai", "Pune"],
    }
    plan = _build(
        {"metric": "units", "dimensions": ["city"], "uses_previous": True},
        "units sold for these cities",
        catalog,
        snapshot,
        previous=previous,
    ).plan
    (only,) = plan.filters
    assert set(only.values) == {"Mumbai", "Pune"}


def test_follow_ups_keep_the_breakdown_and_carried_values_do_not_split(
    catalog: Catalog, snapshot: Any
) -> None:
    car_type = _column(catalog, "Car Type")
    family = ["SUV", "Compact SUV", "Mid SUV", "Premium SUV"]
    previous = {
        "metric": "revenue",
        "dimensions": ["make"],
        "filters": [{"column": car_type, "value": "SUV", "values": family}],
    }
    plan = _build(
        {
            "metric": "units",
            "dimensions": ["make"],
            "filters": [{"field": "Car Type", "values": family}],
            "uses_previous": True,
        },
        "what about units sold?",
        catalog,
        snapshot,
        previous=previous,
    ).plan
    assert plan.dimensions == ["make"]

    previous = {"metric": "revenue", "dimensions": ["region"], "filters": []}
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": ["quarter"],
            "analysis": "trend",
            "uses_previous": True,
        },
        "by quarter",
        catalog,
        snapshot,
        previous=previous,
    ).plan
    assert plan.dimensions == ["region", "quarter"]


def test_same_months_in_two_years(catalog: Catalog, snapshot: Any) -> None:
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": ["year"],
            "analysis": "period_growth",
            "period": {"type": "years", "years": [2024, 2025], "months": [1, 3]},
        },
        "revenue jan to mar 2025 vs jan to mar 2024",
        catalog,
        snapshot,
    ).plan
    assert set(plan.period.years) == {2024, 2025}
    assert plan.dimensions == ["year"] and plan.analysis == "breakdown"

    # The AI's other reading (one range across both years) ends the same way.
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": [],
            "period": {"type": "range", "start": "2024-01-01", "end": "2025-03-31"},
        },
        "revenue jan to mar 2025 vs jan to mar 2024",
        catalog,
        snapshot,
    ).plan
    assert set(plan.period.years) == {2024, 2025} and plan.dimensions == ["year"]


def test_a_named_year_cannot_be_dropped(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {
            "metric": "revenue",
            "period": {"type": "range", "start": "2025-01-01", "end": "2025-12-31"},
        },
        "revenue in 2024 and 2025",
        catalog,
        snapshot,
    )
    assert any("2024" in e for e in built.errors), built.errors


def test_unknown_ids_are_errors(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {"metric": "profit_margin", "dimensions": ["galaxy"], "analysis": "magic"},
        "profit margin by galaxy",
        catalog,
        snapshot,
    )
    joined = " ".join(built.errors)
    assert "metric 'profit_margin'" in joined
    assert "dimension 'galaxy'" in joined
    assert "analysis 'magic'" in joined


def test_exclusion_is_refused(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {"metric": "revenue", "filters": [{"field": "Make", "values": ["Tata"], "exclude": True}]},
        "revenue except tata",
        catalog,
        snapshot,
    )
    assert any("excluding" in e for e in built.errors)


def test_period_parser_fills_a_missing_period_and_invented_years_are_refused() -> None:
    parsed, err = _period(AiPeriod(type="none"), "revenue for q1 2026", None, date(2026, 6, 30))
    assert err is None and parsed is not None and parsed.start == date(2026, 1, 1)

    _, err = _period(
        AiPeriod(type="range", start="2023-01-01", end="2023-12-31"),
        "revenue by model",
        None,
        None,
    )
    assert err is not None  # the user never named 2023

    rel, err = _period(
        AiPeriod(type="relative", relative="last_n_months", count=6), "recent revenue", None, None
    )
    assert err is None and rel is not None and rel.count == 6

    _, err = _period(AiPeriod(type="relative", relative="last_decade"), "x", None, None)
    assert err is not None


def test_ai_period_is_kept_and_the_parser_only_checks_it() -> None:
    # The AI's reading is the answer's period; the parser no longer overrides it.
    chosen, err = _period(
        AiPeriod(type="relative", relative="this_quarter"),
        "revenue this quarter vs last quarter",
        None,
        None,
    )
    assert err is None and chosen is not None and chosen.relative == "this_quarter"
    # A fiscal year the user named allows its calendar years ("FY2025" = Apr 2024 - Mar 2025).
    fy, err = _period(
        AiPeriod(type="range", start="2024-04-01", end="2025-03-31"),
        "units for SUVs vs sedans by quarter in FY2025",
        None,
        date(2026, 6, 30),
    )
    assert err is None and fy is not None and fy.start == date(2024, 4, 1)


def test_several_named_periods_need_a_covering_time_split(catalog: Catalog, snapshot: Any) -> None:
    q1 = "How did revenue this quarter compare with last quarter?"
    one_quarter = _build(
        {
            "metric": "revenue",
            "dimensions": ["quarter"],
            "analysis": "trend",
            "period": {"type": "relative", "relative": "last_quarter"},
        },
        q1,
        catalog,
        snapshot,
    )
    assert {p.relative for p in one_quarter.period_conflict} == {"last_quarter", "this_quarter"}
    covering = _build(
        {
            "metric": "revenue",
            "dimensions": ["quarter"],
            "analysis": "period_growth",
            "period": {"type": "relative", "relative": "last_n_months", "count": 6},
        },
        q1,
        catalog,
        snapshot,
    )
    assert covering.period_conflict == [] and "quarter" in covering.plan.dimensions

    q2 = (
        "Which region contributed the highest share of total revenue last quarter, and how "
        "has its share changed over the last 4 quarters?"
    )
    share = _build(
        {
            "metric": "revenue",
            "dimensions": ["region", "quarter"],
            "analysis": "contribution",
            "period": {"type": "relative", "relative": "last_n_months", "count": 12},
        },
        q2,
        catalog,
        snapshot,
    )
    assert share.period_conflict == []
    sql = compile_v2(share.plan, q2, catalog).sql or ""
    assert "PARTITION BY quarter" in sql  # share within each quarter


def test_one_named_period_must_match() -> None:
    assert ai_plan.period_conflict(None, [], "revenue by make", None) == []
    named = ai_plan.named_periods("revenue last quarter", None)
    assert ai_plan.period_conflict(named[0], [], "revenue last quarter", None) == []
    wrong = ai_plan.Period("last month", relative="last_month")
    assert ai_plan.period_conflict(wrong, [], "revenue last quarter", None)


def test_unsupported_offers_the_rules_reading_instead_of_answering_over_the_ai(
    catalog: Catalog, snapshot: Any
) -> None:
    rules = _build(
        {
            "metric": "revenue",
            "dimensions": ["region"],
            "analysis": "contribution",
            "period": {"type": "relative", "relative": "last_quarter"},
        },
        "revenue share by region last quarter",
        catalog,
        snapshot,
    ).plan
    clar = ai_plan.unsupported_clarification("two analyses at once", rules, "share last quarter")
    assert clar is not None and "two analyses at once" in clar.message
    assert clar.options and "region" in clar.options[0].lower()


def test_compare_with_previous_period_answers_both_quarters(
    catalog: Catalog, snapshot: Any
) -> None:
    q = "How did revenue this quarter compare with last quarter?"
    built = _build(
        {
            "metric": "revenue",
            "analysis": "basic",
            "period": {"type": "relative", "relative": "this_quarter"},
            "compare": "previous_period",
        },
        q,
        catalog,
        snapshot,
    )
    assert not built.errors and built.period_conflict == []
    assert built.plan.compare_to == "previous_period" and built.plan.dimensions == []
    compiled = compile_v2(built.plan, q, catalog)
    assert compiled.sql and "current_revenue" in compiled.sql and "previous_revenue" in compiled.sql
    assert compiled.spec.compare_to == "previous_period"
    # The comparison survives the follow-up memory format.
    assert plan_state(built.plan)["compareTo"] == "previous_period"


def test_compare_needs_a_period(catalog: Catalog, snapshot: Any) -> None:
    built = _build(
        {"metric": "revenue", "analysis": "basic", "compare": "previous_period"},
        "revenue vs the previous period",
        catalog,
        snapshot,
    )
    assert any("compare needs" in e for e in built.errors)


def test_question_parts_find_a_second_ask() -> None:
    parts = ai_plan.question_parts(
        "Which region contributed the highest share of total revenue last quarter, and how "
        "has its share changed over the last 4 quarters?"
    )
    assert len(parts) == 2 and parts[1].lower().startswith("how has")
    assert len(ai_plan.question_parts("Compare SUVs and sedans by quarter")) == 1
    assert len(ai_plan.question_parts("Which make and model sold the most")) == 1


def test_then_step_inherits_and_builds(catalog: Catalog, snapshot: Any) -> None:
    q = "Which 3 makes grew revenue the fastest in the last 6 months, and which dealers drove it?"
    out = AiPlanOut.model_validate(
        {
            "metric": "revenue",
            "dimensions": ["make"],
            "analysis": "growth_ranking",
            "limit": 3,
            "period": {"type": "relative", "relative": "last_n_months", "count": 6},
            "then": {"dimensions": ["dealer"], "analysis": "growth_ranking", "limit": 5},
        }
    )
    first = _build(out.model_dump(), q, catalog, snapshot).plan
    second, dim, errors = ai_plan._second_step(
        out,
        first,
        industry=A,
        question=q,
        catalog=catalog,
        snapshot=snapshot,
        resolution=snapshot.resolve(q),
        data_as_of=date(2026, 6, 30),
        rules_metric=None,
    )
    assert errors == [] and dim == "make"
    assert second.plan.metric == "revenue" and second.plan.period.count == 6
    assert second.plan.limit == 5 and "dealer" in second.plan.dimensions


def test_then_step_needs_a_ranked_first_step(catalog: Catalog, snapshot: Any) -> None:
    out = AiPlanOut.model_validate(
        {
            "metric": "revenue",
            "dimensions": ["month"],
            "analysis": "trend",
            "then": {"dimensions": ["dealer"]},
        }
    )
    first = _build(out.model_dump(), "revenue by month, and which dealers", catalog, snapshot).plan
    _, _, errors = ai_plan._second_step(
        out,
        first,
        industry=A,
        question="x",
        catalog=catalog,
        snapshot=snapshot,
        resolution=None,
        data_as_of=None,
        rules_metric=None,
    )
    assert errors


def test_relative_period_synonyms_are_accepted() -> None:
    p, err = _period(AiPeriod(type="relative", relative="this_year"), "units", None, None)
    assert err is None and p is not None and p.relative == "ytd"
    p, err = _period(AiPeriod(type="relative", relative="previous_quarter"), "units", None, None)
    assert err is None and p is not None and p.relative == "last_quarter"


def test_last_n_quarters_is_a_period_not_a_ranking_size() -> None:
    assert ai_plan._COUNT.search("how has it changed over the last 4 quarters") is None
    assert ai_plan._COUNT.search("top 5 dealers") is not None


def test_share_step_keeps_every_value(catalog: Catalog, snapshot: Any) -> None:
    share = _build(
        {
            "metric": "revenue",
            "dimensions": ["quarter", "region"],
            "analysis": "contribution",
            "period": {"type": "relative", "relative": "last_n_months", "count": 12},
        },
        "region share by quarter",
        catalog,
        snapshot,
    ).plan
    assert ai_plan.step_filter_keeps_all(share, "region")
    growth = _build(
        {"metric": "revenue", "dimensions": ["dealer"], "analysis": "growth_ranking"},
        "dealer growth last 6 months",
        catalog,
        snapshot,
    ).plan
    assert not ai_plan.step_filter_keeps_all(growth, "make")


def test_spell_check_keeps_real_words() -> None:
    from app.services.chat.spell import correct_question

    assert correct_question("how has its share changed").corrections == []
    assert correct_question("perfomance of dealers").text == "performance of dealers"


def test_value_candidates_find_misspellings(snapshot: Any) -> None:
    found = value_candidates("revnue of xuv700 vs safri", snapshot, snapshot.resolve("x"))
    assert "Safari" in found.get("Model", [])
    assert "XUV700" in found.get("Model", [])


def test_same_reading_and_round_trip(catalog: Catalog, snapshot: Any) -> None:
    out = {
        "metric": "revenue",
        "dimensions": ["model"],
        "filters": [{"field": "Model", "values": ["XUV700", "Safari"]}],
        "period": {"type": "range", "start": "2026-01-01", "end": "2026-03-31"},
    }
    first = _build(out, COMPARE, catalog, snapshot).plan
    again = _build(plan_to_ai(plan_state(first), catalog), COMPARE, catalog, snapshot).plan
    assert same_reading(first, again)
    other = _build({**out, "metric": "units"}, COMPARE, catalog, snapshot).plan
    assert not same_reading(first, other)


def test_turn_from_plan_keeps_the_ai_reading(catalog: Catalog, snapshot: Any, pack: Any) -> None:
    plan = _build(
        {
            "metric": "revenue",
            "dimensions": ["model"],
            "filters": [{"field": "Model", "values": ["XUV700", "Safari"]}],
        },
        "revenue of xuv700 vs safari",
        catalog,
        snapshot,
    ).plan
    turn = turn_from_plan(A, "revenue of xuv700 vs safari", plan, pack=pack, allowed_schema=None)
    assert turn.clarification is None
    understood = turn.planned.understood
    assert understood.metric == "revenue"
    assert {f.column for f in understood.filters} == {_column(catalog, "Model")}


# --- the AI call: retry with errors, fall back on failure -----------------------------------


def _reply(content: str | None, **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        model="test-model",
        prompt_tokens=100,
        completion_tokens=20,
        error=kw.get("error"),
        timed_out=kw.get("timed_out", False),
        circuit_open=False,
    )


def _run(monkeypatch: pytest.MonkeyPatch, replies: list[Any], question: str, **kw: Any) -> Any:
    calls: list[dict[str, Any]] = []

    async def fake_complete_text(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return replies.pop(0)

    monkeypatch.setattr(ai_plan, "complete_text", fake_complete_text)
    outcome = asyncio.run(
        plan_with_ai(
            settings=get_settings(),
            industry=A,
            question=question,
            catalog=kw["catalog"],
            snapshot=kw["snapshot"],
            resolution=kw["snapshot"].resolve(question),
            resolver=None,
            data_as_of="2026-06-30",
        )
    )
    return outcome, calls


def test_bad_plan_gets_one_retry_with_the_error(
    monkeypatch: pytest.MonkeyPatch, catalog: Catalog, snapshot: Any
) -> None:
    bad = (
        '{"metric": "revenue", "dimensions": ["model"], '
        '"filters": [{"field": "Model", "values": ["XUV700"]}]}'
    )
    good = (
        '{"metric": "revenue", "dimensions": ["model"], '
        '"filters": [{"field": "Model", "values": ["XUV700", "Safari"]}]}'
    )
    outcome, calls = _run(
        monkeypatch,
        [_reply(bad), _reply(good)],
        "revenue of xuv700 vs safari",
        catalog=catalog,
        snapshot=snapshot,
    )
    assert outcome.status == "planned", outcome.error
    assert outcome.attempts == 2
    assert "rejected" in calls[1]["user"]
    assert outcome.prompt_tokens == 200


def test_ai_failure_reports_failed_so_rules_answer(
    monkeypatch: pytest.MonkeyPatch, catalog: Catalog, snapshot: Any
) -> None:
    outcome, _ = _run(
        monkeypatch,
        [_reply(None, timed_out=True)],
        "revenue by model",
        catalog=catalog,
        snapshot=snapshot,
    )
    assert outcome.status == "failed" and outcome.plan is None

    outcome, calls = _run(
        monkeypatch,
        [_reply("not json"), _reply("still not json")],
        "revenue by model",
        catalog=catalog,
        snapshot=snapshot,
    )
    assert outcome.status == "failed" and len(calls) == 2
