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


def test_period_parser_wins_and_invented_years_are_refused() -> None:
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
