"""Phase 4: domain words come from the pack, and v2 never answers a narrower question."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat.chat_vocabulary import load_chat_vocabulary
from app.services.chat.engine_v2 import compile_v2
from app.services.chat.question_understanding import ExtractedFilter, understand_question
from app.services.chat.semantic_query_planner import plan_semantic_query

AUTO = Industry.AUTOMOTIVE


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(AUTO, SemanticService(get_settings())._load_pack(AUTO))


def test_automotive_words_live_in_the_pack() -> None:
    vocab = load_chat_vocabulary(AUTO)
    assert {name for name, _ in vocab.dimension_words} >= {"make", "model", "dealer", "region"}
    assert vocab.default_readings and vocab.vague_options


def test_pack_words_drive_the_split_and_the_defaults() -> None:
    assert understand_question(AUTO, "revenue per zone").dimensions == ["region"]
    plan = understand_question(AUTO, "how are sales doing")
    assert plan.dimensions == ["month"] and any("sales" in n for n in plan.notes)


def test_value_rules_and_entities_come_from_the_pack() -> None:
    plan = understand_question(AUTO, "grade A dealers revenue")
    assert plan.entity == "dealer"
    assert [f.label for f in plan.filters] == ["Dealer grade = A"]
    suv = understand_question(AUTO, "top selling SUVs")
    assert suv.entity == "vehicle" and suv.filters[0].value == "SUV"
    # "a grade" is an article, not grade A (case-sensitive rule).
    assert not understand_question(AUTO, "give a grade of revenue").filters


def test_bare_growth_answers_with_a_default() -> None:
    from app.services.chat.intents import needs_clarification

    assert needs_clarification("growth", AUTO) is None
    # Insurance has no default reading for it: still asks (unchanged).
    assert needs_clarification("growth", Industry.INSURANCE) is not None
    plan = understand_question(AUTO, "growth")
    assert not plan.is_ambiguous and plan.metric == "revenue"
    assert any("growth" in n for n in plan.notes)


def test_user_facing_texts_come_from_the_pack() -> None:
    from types import SimpleNamespace

    from app.services.chat.clarification import assess_resolution, plan_suggestions
    from app.services.chat.llm_assist import interpretation_vocabulary
    from app.services.chat.service import recovery_frames

    plan = understand_question(AUTO, "sales for tesla")
    term = SimpleNamespace(text="tesla", suggestions=())
    gate = assess_resolution(
        "sales for tesla", plan, SimpleNamespace(unsupported=[], unresolved=[term]),
        industry=AUTO, brands=["Tata", "Kia"],
    )
    assert gate is not None
    assert gate.message.startswith("“tesla” isn't a brand")
    assert "Available brands include Tata, Kia." in gate.message
    assert "Top brand by revenue" in plan_suggestions(None, industry=AUTO)
    assert "Revenue by month" in "".join(recovery_frames(AUTO))
    assert "Dimensions: month, quarter, year, brand" in interpretation_vocabulary(AUTO, None)


def test_same_months_in_two_years() -> None:
    question = "revenue jan to mar 2025 vs jan to mar 2024"
    planned = plan_semantic_query(AUTO, question)
    assert planned.understood is not None and planned.understood.period is not None
    assert planned.understood.period.years == (2024, 2025)
    assert "BETWEEN 1 AND 3" in (planned.sql or "")
    # v2 filters the years and the month range (shared compiler `years` / `monthRange`).
    sql = compile_v2(planned.understood, question, auto()).sql or ""
    assert "EXTRACT(YEAR FROM f.sales_date)::int IN (2024, 2025)" in sql
    assert "EXTRACT(MONTH FROM f.sales_date)::int BETWEEN 1 AND 3" in sql


def test_v2_declines_what_it_would_drop() -> None:
    plan = understand_question(AUTO, "revenue by make")
    plan.filters = [
        ExtractedFilter(column="automotive.dim_carline.make", operator="!=", value="Tata",
                        label="Make != Tata")
    ]
    compiled = compile_v2(plan, "revenue by make excluding tata", auto())
    assert compiled.sql is None and "operator" in (compiled.reason or "")


def test_v2_month_growth_shifts_the_label_as_a_date() -> None:
    plan = understand_question(AUTO, "revenue growth by month")
    sql = compile_v2(plan, "revenue growth by month", auto()).sql or ""
    # 'YYYY-MM' labels: shifted through to_date, never "text - INTERVAL".
    assert "to_char(to_date(cur.month, 'YYYY-MM') - INTERVAL '1 months', 'YYYY-MM')" in sql


def test_v2_answers_any_last_n_months() -> None:
    plan = understand_question(AUTO, "revenue last 9 months")
    compiled = compile_v2(plan, "revenue last 9 months", auto())
    assert compiled.spec is not None and compiled.spec.date_preset == "last_9_months"
    assert "INTERVAL '8 months'" in (compiled.sql or "")


def test_v2_answers_divergence() -> None:
    plan = understand_question(AUTO, "which models grew revenue while units fell")
    assert plan.analysis == "divergence"
    compiled = compile_v2(plan, "q", auto())
    assert compiled.analysis == "divergence" and compiled.spec is not None
    assert compiled.spec.metrics == ["revenue", "units_sold"]
    assert compiled.spec.directions == ["up", "down"] and compiled.spec.dimensions == ["model"]
    from app.services.chat.engine_v2 import narrate_v2

    none = narrate_v2(compiled, [], [])
    assert none is not None and none.startswith("No model matched: revenue rose while units sold fell")
    rows = [{"model": "Nexon", "revenue_change_pct": 4.2, "units_sold_change_pct": -0.04}]
    story = narrate_v2(compiled, list(rows[0]), rows) or ""
    assert story.startswith("1 model matched") and "Nexon (+4.2% vs -0.04%)" in story
