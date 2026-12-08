"""Analytics Builder: Pareto / ABC, quartiles, outliers and indexed growth."""

from __future__ import annotations

from functools import lru_cache

import pytest

from app.core.config import Industry, get_settings
from app.schemas.analytics import AnalyticsSpec
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.analytics.compiler import compile_builder_query
from app.services.analytics.insights import InsightContext, build_narration


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(
        Industry.AUTOMOTIVE, SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    )


NEW = ("pareto", "quartiles", "outliers", "indexed_trend")


def test_new_analyses_are_offered_in_the_builder() -> None:
    offered = {a.id: a for a in auto().capabilities().analyses}
    for analysis in NEW:
        assert analysis in offered
    assert offered["pareto"].group == "Distribution"
    assert offered["indexed_trend"].group == "Growth"
    # The builder asks for fields per analysis from these rules (analysis-first flow).
    pareto, trend = offered["pareto"], offered["trend"]
    assert (pareto.time, pareto.min_categories, pareto.max_categories) == ("forbidden", 1, 1)
    assert pareto.additive_only is True
    assert (trend.time, trend.max_dimensions) == ("required", 2)


def test_pareto_classes_by_share_before_each_value() -> None:
    query = compile_builder_query(
        AnalyticsSpec(
            metrics=["revenue"], dimensions=["model"], analysis="pareto", date_preset="ytd"
        ),
        auto(),
    )
    assert "cumulative_share_pct" in query.sql and "abc_class" in query.sql
    # The value that crosses 80% is still class A.
    assert "cumulative_share_pct - revenue_share_pct < 80" in query.sql
    assert query.value_column == "revenue" and query.metric_format == "currency"


def test_outliers_and_index_report_plain_scores() -> None:
    outliers = compile_builder_query(
        AnalyticsSpec(metrics=["units_sold"], dimensions=["dealer"], analysis="outliers"), auto()
    )
    assert "STDDEV_SAMP" in outliers.sql and outliers.value_column == "z_score"
    assert outliers.metric_format == "number"
    indexed = compile_builder_query(
        AnalyticsSpec(
            metrics=["revenue"],
            dimensions=["month", "make"],
            analysis="indexed_trend",
            date_preset="last_12_months",
        ),
        auto(),
    )
    assert "FIRST_VALUE(revenue) OVER (PARTITION BY" in indexed.sql
    assert indexed.value_column == "index_revenue" and indexed.metric_format == "number"


@pytest.mark.parametrize(
    ("analysis", "dimensions", "code"),
    [
        ("pareto", ["month", "make"], "time_not_allowed"),
        ("quartiles", [], "category_required"),
        ("indexed_trend", ["make"], "time_required"),
    ],
)
def test_rules_explain_what_to_change(analysis: str, dimensions: list[str], code: str) -> None:
    report = auto().inspect(
        AnalyticsSpec(metrics=["revenue"], dimensions=dimensions, analysis=analysis)  # type: ignore[arg-type]
    )
    issue = next(i for i in report.issues if i.severity == "error")
    assert issue.code == code and issue.fixes
    if code == "time_not_allowed":
        assert "whole selected period" in issue.message


def test_pareto_needs_a_total_type_metric() -> None:
    rate = next(m for m in auto().metrics if m.supported and not m.additive)
    spec = AnalyticsSpec(metrics=[rate.id], dimensions=["make"], analysis="pareto")
    report = auto().inspect(spec)
    assert any(i.code == "metric_not_additive" for i in report.issues)


def test_narrations_for_new_analyses() -> None:
    pareto = compile_builder_query(
        AnalyticsSpec(metrics=["revenue"], dimensions=["model"], analysis="pareto"), auto()
    )
    rows = [
        {"model": "A", "revenue": 80.0, "cumulative_share_pct": 80.0, "abc_class": "A"},
        {"model": "B", "revenue": 15.0, "cumulative_share_pct": 95.0, "abc_class": "B"},
        {"model": "C", "revenue": 5.0, "cumulative_share_pct": 100.0, "abc_class": "C"},
    ]
    text = build_narration(InsightContext(pareto, list(rows[0]), rows, "Revenue"))
    assert text is not None and text.summary.startswith("1 of 3 values")

    outliers = compile_builder_query(
        AnalyticsSpec(metrics=["units_sold"], dimensions=["dealer"], analysis="outliers"), auto()
    )
    calm = [{"dealer_name": "X", "units_sold": 5, "z_score": 0.4, "outlier_flag": "Typical"}]
    text = build_narration(InsightContext(outliers, list(calm[0]), calm, "Units sold"))
    assert text is not None and "No value" in text.summary
