"""Shared analytics compiler: month labels, last-N-months, and year / month-range filters.

These are additive: a Builder spec without the new fields compiles exactly as before.
"""

from __future__ import annotations

from functools import lru_cache

import pytest

from app.core.config import Industry, get_settings
from app.schemas.analytics import AnalyticsSpec
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog, last_n_months
from app.services.analytics.compiler import BuilderCompileError, compile_builder_query

AUTO = Industry.AUTOMOTIVE


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(AUTO, SemanticService(get_settings())._load_pack(AUTO))


def _sql(**spec) -> str:
    return compile_builder_query(AnalyticsSpec(metrics=["revenue"], **spec), auto()).sql


def test_quarter_growth_compares_labels_as_text() -> None:
    sql = _sql(dimensions=["quarter"], analysis="period_growth", date_preset="last_12_months")
    assert "to_date(cur.quarter, 'YYYY-MM') - INTERVAL '3 months'" in sql
    # The period floor compares 'YYYY-MM' text with 'YYYY-MM' text, not with a date.
    assert "cur.quarter >= to_char(date_trunc('quarter'" in sql


def test_last_n_months_preset() -> None:
    assert last_n_months("last_9_months") == 9
    assert last_n_months("last_0_months") is None and last_n_months("last_year") is None
    assert "INTERVAL '17 months'" in _sql(dimensions=["make"], date_preset="last_18_months")
    issues = auto().inspect(AnalyticsSpec(metrics=["revenue"], date_preset="last_9_months")).issues
    assert not [i for i in issues if i.code == "date_unknown"]


def test_years_and_month_range() -> None:
    sql = _sql(dimensions=["year"], years=[2024, 2022], month_range=[1, 3])
    assert "EXTRACT(YEAR FROM f.sales_date)::int IN (2022, 2024)" in sql
    assert "EXTRACT(MONTH FROM f.sales_date)::int BETWEEN 1 AND 3" in sql


def test_builder_spec_without_new_fields_is_unchanged() -> None:
    sql = _sql(dimensions=["make"], date_preset="last_12_months")
    assert "EXTRACT(YEAR" not in sql and "EXTRACT(MONTH" not in sql


def test_divergence_filters_each_metric_by_its_direction() -> None:
    sql = compile_builder_query(
        AnalyticsSpec(
            metrics=["revenue", "units_sold"],
            dimensions=["model"],
            analysis="divergence",
            directions=["up", "flat"],
        ),
        auto(),
    ).sql
    assert "NULLIF(previous_revenue, 0) > 0" in sql
    assert "NULLIF(previous_units_sold, 0) BETWEEN -5 AND 5" in sql


def test_divergence_is_not_in_the_builder_menu() -> None:
    ids = {a.id for a in auto().capabilities().analyses}
    assert "divergence" not in ids and "growth_contribution" in ids


def test_divergence_needs_two_metrics() -> None:
    with pytest.raises(BuilderCompileError):
        compile_builder_query(
            AnalyticsSpec(metrics=["revenue"], dimensions=["model"], analysis="divergence",
                          directions=["up", "down"]),
            auto(),
        )


def test_own_period_analyses_refuse_a_years_list() -> None:
    with pytest.raises(BuilderCompileError):
        _sql(dimensions=["make"], analysis="growth_contribution", years=[2024, 2025])
