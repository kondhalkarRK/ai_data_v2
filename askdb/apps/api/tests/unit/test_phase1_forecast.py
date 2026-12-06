"""Phase 1: actual vs forecast in the semantic model, catalog, compiler and narrator."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import sqlglot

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


def spec(**kwargs: Any) -> AnalyticsSpec:
    return AnalyticsSpec(analysis="actual_vs_forecast", **kwargs)


def codes(s: AnalyticsSpec) -> list[str]:
    return [i.code for i in auto().inspect(s).issues if i.severity == "error"]


def test_semantic_model_has_forecast_measures() -> None:
    pack = SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    text = str(pack)
    assert "fact_forecast_monthly" in text
    assert "forecast_units" in text and "forecast_revenue" in text


def test_forecast_validation_rules() -> None:
    assert codes(spec(metrics=["revenue"], dimensions=["month"])) == []
    assert codes(spec(metrics=["units_sold"], dimensions=["region", "month"])) == []
    assert codes(spec(metrics=["orders"], dimensions=["month"])) != []
    assert codes(spec(metrics=["revenue"], dimensions=["make", "region", "month"])) != []


def test_forecast_compiles_to_valid_postgres_with_separate_aggregates() -> None:
    q = compile_builder_query(
        spec(
            metrics=["revenue"],
            dimensions=["region", "month"],
            filters=[{"domain": "Make", "values": ["Tata"]}],
        ),
        auto(),
    )
    sql = q.sql
    assert "SUM(fc.forecast_revenue)" in sql
    assert "SUM(f.total_sales)" in sql
    assert "FULL OUTER JOIN forecast USING (region, month)" in sql
    assert "v.make = " in sql and sql.count("v.make") >= 2
    assert sqlglot.parse_one(sql, read="postgres") is not None
    assert q.overlay_columns == ["actual", "forecast"]
    assert q.time_column == "month"
    assert q.category_columns == ["region"]


def test_forecast_without_dimensions_is_a_single_row() -> None:
    q = compile_builder_query(spec(metrics=["units_sold"]), auto())
    assert "CROSS JOIN forecast" in q.sql
    assert "SUM(fc.forecast_units)" in q.sql
    sqlglot.parse_one(q.sql, read="postgres")


def test_hard_coded_chat_formulas_match_the_semantic_model() -> None:
    """The chat compiler's formulas must stay the YAML measures, or two numbers disagree."""
    import re
    from pathlib import Path

    import yaml

    from app.services.chat.question_understanding import QuestionPlan
    from app.services.chat.semantic_analytics import _metric_spec

    path = Path(__file__).resolve().parents[2] / "semantic/packs/automotive/semantic_model.yaml"
    measures = yaml.safe_load(path.read_text(encoding="utf-8"))["measures"]
    for metric in ("revenue", "units", "orders", "average_selling_price", "active_salespeople"):
        spec = _metric_spec(
            QuestionPlan(
                industry=Industry.AUTOMOTIVE,
                intent="aggregation",
                entity="metric_only",
                metric=metric,  # type: ignore[arg-type]
            )
        )
        code = re.sub(r"\s+", " ", spec.expression.format(alias="x").replace("x.", ""))
        model = re.sub(r"\s+", " ", measures[spec.alias]["expression"])
        assert code == model, f"{metric}: {code!r} != {model!r}"


def test_forecast_narration_skips_future_months() -> None:
    q = compile_builder_query(spec(metrics=["revenue"], dimensions=["month"]), auto())
    def row(month: str, actual: float | None, forecast: float) -> dict[str, Any]:
        pct = None if actual is None else 100.0 * actual / forecast
        return {"month": month, "actual": actual, "forecast": forecast,
                "forecast_achievement_pct": pct}

    rows = [row("2026-09-01", 90.0, 100.0), row("2026-10-01", 110.0, 100.0),
            row("2026-11-01", None, 120.0)]
    narration = build_narration(
        InsightContext(query=q, columns=list(rows[0]), rows=rows, metric_label="Revenue")
    )
    assert narration is not None
    assert "100.0% of forecast" in narration.summary
    assert any("no actual yet" in h for h in narration.highlights)
