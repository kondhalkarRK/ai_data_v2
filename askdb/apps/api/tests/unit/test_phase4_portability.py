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
    # v2 has no shape for it yet, so it declines and v1 answers.
    assert compile_v2(planned.understood, question, auto()).sql is None


def test_v2_declines_what_it_would_drop() -> None:
    plan = understand_question(AUTO, "revenue by make")
    plan.filters = [
        ExtractedFilter(column="automotive.dim_carline.make", operator="!=", value="Tata",
                        label="Make != Tata")
    ]
    compiled = compile_v2(plan, "revenue by make excluding tata", auto())
    assert compiled.sql is None and "operator" in (compiled.reason or "")


def test_v2_declines_month_growth() -> None:
    # The shared compiler's month/quarter growth SQL fails on the database: v1 answers.
    plan = understand_question(AUTO, "revenue growth by month")
    assert plan.analysis == "period_growth"
    compiled = compile_v2(plan, "revenue growth by month", auto())
    assert compiled.sql is None and "growth" in (compiled.reason or "")


def test_v2_declines_a_period_without_preset() -> None:
    plan = understand_question(AUTO, "revenue last 2 months")
    assert compile_v2(plan, "revenue last 2 months", auto()).sql is None
