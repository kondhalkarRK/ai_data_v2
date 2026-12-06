"""Phase 1: chat questions compiled by the Analytics Builder compiler (CHAT_ENGINE)."""

from __future__ import annotations

from functools import lru_cache

import pytest
import sqlglot

from app.core.config import Industry, Settings, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat.engine_v2 import V2Compiled, choose_sql, compile_v2
from app.services.chat.question_understanding import understand_question


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(
        Industry.AUTOMOTIVE, SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    )


def v2(question: str) -> V2Compiled:
    plan = understand_question(Industry.AUTOMOTIVE, question)
    return compile_v2(plan, question, auto())


def test_default_engine_is_v2() -> None:
    # Phase 4: the pack-driven compiler answers by default; v1 is the rollback.
    assert Settings.model_fields["chat_engine"].default == "v2"


@pytest.mark.parametrize(
    "question",
    [
        "revenue by make",
        "monthly units sold trend",
        "top 5 models by revenue",
        "revenue by region last 6 months",
    ],
)
def test_common_questions_compile_to_valid_postgres(question: str) -> None:
    compiled = v2(question)
    assert compiled.sql, compiled.reason
    sqlglot.parse_one(compiled.sql, read="postgres")


def test_actual_vs_forecast_question() -> None:
    compiled = v2("revenue vs forecast by month")
    assert compiled.analysis == "actual_vs_forecast", compiled.reason
    assert compiled.only_v2
    assert "fact_forecast_monthly" in (compiled.sql or "")


def test_actual_vs_target_question() -> None:
    compiled = v2("units sold against target by make")
    assert compiled.analysis == "actual_vs_target", compiled.reason
    assert "target_units" in (compiled.sql or "")


def test_plain_forecast_question_looks_ahead() -> None:
    compiled = v2("show the sales forecast for next quarter")
    assert compiled.analysis == "actual_vs_forecast", compiled.reason
    assert compiled.spec is not None and compiled.spec.date_preset == "next_quarter"
    assert "month" in compiled.spec.dimensions
    assert "INTERVAL '6 months'" in (compiled.sql or "")
    sqlglot.parse_one(compiled.sql or "", read="postgres")


def test_forecast_words_are_not_unknown_names() -> None:
    from app.services.chat.entity_resolver import _STOPWORDS

    for word in ("forecast", "projected", "budget", "actuals", "variance", "against"):
        assert word in _STOPWORDS


def test_future_window_is_only_for_forecasts() -> None:
    from app.schemas.analytics import AnalyticsSpec

    spec = AnalyticsSpec(metrics=["revenue"], dimensions=["month"], date_preset="next_quarter")
    assert "date_future" in [i.code for i in auto().inspect(spec).issues]


def test_forecast_word_alone_is_not_a_variance_question() -> None:
    assert v2("revenue by make").analysis != "actual_vs_forecast"


def test_non_ranked_answers_are_not_cut_to_the_builder_default() -> None:
    compiled = v2("revenue by model")
    assert compiled.spec is not None and compiled.spec.limit == 500


def test_choose_sql_by_mode() -> None:
    compiled = V2Compiled(sql="SELECT 2", analysis="basic")
    variance = V2Compiled(sql="SELECT 3", analysis="actual_vs_target")
    failed = V2Compiled(sql=None, reason="no")
    assert choose_sql("v1", "SELECT 1", compiled) == ("SELECT 1", "v1")
    assert choose_sql("shadow", "SELECT 1", compiled) == ("SELECT 1", "v1")
    assert choose_sql("shadow", "SELECT 1", variance) == ("SELECT 3", "v2")
    assert choose_sql("shadow", None, compiled) == ("SELECT 2", "v2")
    assert choose_sql("v2", "SELECT 1", compiled) == ("SELECT 2", "v2")
    assert choose_sql("v2", "SELECT 1", failed) == ("SELECT 1", "v1")
