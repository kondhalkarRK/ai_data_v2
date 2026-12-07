"""Analytics Builder round 2: period comparison, exclude and threshold filters, drill paths,
and adding a Custom analysis to an AskBI report."""

from __future__ import annotations

import uuid
from datetime import date
from functools import lru_cache
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core.config import Industry, get_settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import AnalyticsSpec
from app.semantic.service import SemanticService
from app.services.analytics.bi.repository import analysis_panels
from app.services.analytics.catalog import Catalog
from app.services.analytics.compiler import (
    BuilderCompileError,
    compile_builder_query,
    compile_previous_period,
)
from app.services.analytics.runner import AnalyticsService, _change_pct
from app.services.chat.question_understanding import ExtractedFilter, filter_predicate


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(
        Industry.AUTOMOTIVE, SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    )


# -- drill paths -------------------------------------------------------------------------


def test_drill_paths_follow_the_pack_hierarchies_without_loops() -> None:
    paths = auto().drill_paths()
    assert paths["make"] == "car_type" and paths["car_type"] == "model"
    assert paths["dealer"] == "salesperson"
    for start in paths:  # following any path ends instead of cycling
        seen, step = {start}, paths[start]
        while step in paths:
            assert step not in seen
            seen.add(step)
            step = paths[step]
    caps = auto().capabilities()
    assert {d.id: d.drill_to for d in caps.dimensions}["make"] == "car_type"


# -- exclude and threshold filters ---------------------------------------------------------


def test_exclude_filter_compiles_not_in_and_keeps_unknown_values() -> None:
    query = compile_builder_query(
        AnalyticsSpec(
            metrics=["revenue"],
            dimensions=["make"],
            date_preset="ytd",
            filters=[{"domain": "make", "values": ["Tata", "Kia"], "operator": "!="}],
        ),
        auto(),
    )
    assert "NOT IN ('Tata', 'Kia')" in query.sql
    assert "IS NULL OR" in query.sql


def test_not_in_predicate_renders_for_one_value() -> None:
    filt = ExtractedFilter(
        column="x.make", operator="NOT IN", value="Tata", label="", values=("Tata",)
    )
    assert filter_predicate("v.make", filt) == "(v.make IS NULL OR v.make NOT IN ('Tata'))"


def test_value_filter_is_a_having_on_the_primary_metric() -> None:
    spec = AnalyticsSpec(
        metrics=["revenue"],
        dimensions=["model"],
        analysis="top_n",
        limit=5,
        value_filter={"operator": ">=", "value": 1e9},
    )
    sql = compile_builder_query(spec, auto()).sql
    assert "HAVING SUM(" in sql and ">= 1000000000.0" in sql
    # The threshold applies before ranking, so "top 5" means top 5 of the qualifying models.
    assert sql.index("HAVING") < sql.index("ROW_NUMBER()")


def test_value_filter_rejects_non_finite_numbers() -> None:
    with pytest.raises(ValueError):
        AnalyticsSpec(metrics=["revenue"], value_filter={"operator": ">", "value": float("inf")})


# -- period comparison ---------------------------------------------------------------------


def test_previous_period_query_is_unranked_unlimited_and_unthresholded() -> None:
    spec = AnalyticsSpec(
        metrics=["revenue"],
        dimensions=["model"],
        analysis="top_n",
        limit=3,
        date_preset="last_month",
        compare_to="previous_period",
        value_filter={"operator": ">", "value": 10},
    )
    query, label = compile_previous_period(spec, auto(), "previous_period")
    assert label == "the period before"
    assert "ROW_NUMBER" not in query.sql and "HAVING" not in query.sql
    assert "LIMIT 500" in query.sql
    assert "age(" in query.sql  # same elapsed span, capped at the latest loaded date

    _, year_label = compile_previous_period(spec, auto(), "previous_year")
    assert year_label == "the same period a year earlier"


def test_previous_period_needs_a_date_range() -> None:
    with pytest.raises(BuilderCompileError):
        compile_previous_period(AnalyticsSpec(metrics=["revenue"]), auto(), "previous_period")


def test_change_pct() -> None:
    assert _change_pct(110, 100) == 10.0
    assert _change_pct(90, -100) == 190.0
    assert _change_pct(5, 0) is None and _change_pct(None, 4) is None


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Rows:
        return self

    def fetchmany(self, _n: int) -> list[dict[str, Any]]:
        return self._rows


@pytest.mark.asyncio
async def test_comparison_adds_previous_values_and_change_per_row() -> None:
    spec = AnalyticsSpec(
        metrics=["revenue"],
        dimensions=["make"],
        analysis="top_n",
        limit=2,
        date_preset="ytd",
        compare_to="previous_year",
    )
    query = compile_builder_query(spec, auto())
    previous = [{"make": "Tata", "revenue": 80.0}, {"make": "Kia", "revenue": 50.0}]
    execute = AsyncMock(return_value=_Rows(previous))
    fake = SimpleNamespace(_analytics=SimpleNamespace(execute=execute))
    rows = [
        {"make": "Tata", "revenue": 100.0, "row_number": 1},
        {"make": "MG", "revenue": 60.0, "row_number": 2},
    ]
    columns, merged, comparison, note = await AnalyticsService._compare(
        fake, spec, auto(), query, ["make", "revenue", "row_number"], rows  # type: ignore[arg-type]
    )
    assert note is None and comparison is not None
    assert columns[-2:] == ["previous_revenue", "change_pct"]
    assert merged[0]["previous_revenue"] == 80.0 and merged[0]["change_pct"] == 25.0
    assert merged[1]["previous_revenue"] is None and merged[1]["change_pct"] is None
    assert comparison["label"] == "the same period a year earlier"


@pytest.mark.asyncio
async def test_comparison_is_skipped_with_a_note_for_trends() -> None:
    spec = AnalyticsSpec(
        metrics=["revenue"], dimensions=["month"], analysis="trend", compare_to="previous_period"
    )
    query = compile_builder_query(spec, auto())
    fake = SimpleNamespace(_analytics=SimpleNamespace(execute=AsyncMock()))
    trend = [{"month": "2026-01", "revenue": 1}]
    _columns, _rows, comparison, note = await AnalyticsService._compare(
        fake, spec, auto(), query, ["month", "revenue"], trend  # type: ignore[arg-type]
    )
    assert comparison is None and note and "growth" in note
    fake._analytics.execute.assert_not_called()


# -- Custom analysis into an AskBI report --------------------------------------------------


_DATES = (date(2025, 12, 1), date(2026, 11, 30))


def _base(spec: dict[str, Any], dates: tuple[date, date] = _DATES) -> Any:
    saved = SimpleNamespace(title="Revenue by make", spec=spec)
    result = SimpleNamespace(one=lambda: dates)
    return SimpleNamespace(
        _app=SimpleNamespace(scalar=AsyncMock(return_value=saved)),
        _analytics=SimpleNamespace(execute=AsyncMock(return_value=result)),
        _user=SimpleNamespace(id=1),
    )


@pytest.mark.asyncio
async def test_relative_dates_are_pinned_and_each_metric_gets_a_panel() -> None:
    base = _base(
        {
            "metrics": ["revenue", "units_sold"],
            "dimensions": ["make"],
            "datePreset": "last_12_months",
            "compareTo": "previous_year",
            "viz": "bar",
        }
    )
    title, panels = await analysis_panels(base, uuid.uuid4(), auto(), prefix="custom-1")
    assert title == "Revenue by make" and len(panels) == 2
    assert [p.spec.metrics for p in panels] == [["revenue"], ["units_sold"]]
    assert {p.id for p in panels} == {"custom-1-1", "custom-1-2"}
    for panel in panels:
        assert (panel.spec.date_preset, panel.spec.date_from, panel.spec.date_to) == (
            "custom",
            "2025-12-01",
            "2026-11-30",
        )
        assert panel.spec.compare_to is None and panel.kind == "chart"


@pytest.mark.asyncio
async def test_reports_refuse_exclude_filters_and_missing_dates() -> None:
    excluded = _base(
        {
            "metrics": ["revenue"],
            "datePreset": "ytd",
            "filters": [{"domain": "make", "values": ["Tata"], "operator": "!="}],
        }
    )
    with pytest.raises(ValidationError, match="'is' filters"):
        await analysis_panels(excluded, uuid.uuid4(), auto(), prefix="x")
    undated = _base({"metrics": ["revenue"]})
    with pytest.raises(ValidationError, match="date range"):
        await analysis_panels(undated, uuid.uuid4(), auto(), prefix="x")
    with pytest.raises(ValidationError):
        await analysis_panels(undated, "not-a-uuid", auto(), prefix="x")
