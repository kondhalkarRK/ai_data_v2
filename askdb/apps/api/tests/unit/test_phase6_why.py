"""Phase 6: "why" questions show what moved the measure; "X and its best Y" in one query."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.chat.engine_v2 import compile_v2
from app.services.chat.narration import narrate
from app.services.chat.question_understanding import ExtractedFilter, understand_question

AUTO = Industry.AUTOMOTIVE
TATA = ExtractedFilter(
    column="automotive.dim_carline.make", operator="=", value="Tata", label="Make = Tata"
)


@lru_cache(maxsize=1)
def auto() -> Catalog:
    return Catalog(AUTO, SemanticService(get_settings())._load_pack(AUTO))


def test_why_compares_the_two_periods_by_the_driver_split() -> None:
    plan = understand_question(AUTO, "why did revenue drop last month")
    assert plan.analysis == "growth_ranking" and plan.dimensions == ["make"]
    assert plan.order_direction == "asc"  # biggest drops first
    compiled = compile_v2(plan, "why did revenue drop last month", auto())
    assert compiled.analysis == "growth_contribution" and compiled.sql
    assert "the period before" in (compiled.title or "")


def test_why_uses_the_next_split_when_the_brand_is_pinned() -> None:
    plan = understand_question(AUTO, "why did Tata sales fall in 2025", value_filters=[TATA])
    assert plan.dimensions == ["model"]
    compiled = compile_v2(plan, "why did Tata sales fall in 2025", auto())
    assert "a year earlier" in (compiled.title or "")


def test_driver_words_and_a_named_split() -> None:
    assert understand_question(AUTO, "what drove revenue growth in 2025").analysis == "growth_ranking"
    assert understand_question(AUTO, "which brands contributed most to growth this year").dimensions == ["make"]
    assert understand_question(AUTO, "why did units fall by region").dimensions == ["region"]


def test_while_is_not_read_as_the_colour_white() -> None:
    from app.services.chat.pipeline import plan_turn
    from app.services.chat.value_dictionary import BusinessValue, ValueDictionarySnapshot

    snapshot = ValueDictionarySnapshot(
        AUTO, (BusinessValue("Colour", "automotive.dim_color.colour_name", "Pearl White", 1),)
    )
    pack = SemanticService(get_settings())._load_pack(AUTO)
    turn = plan_turn(
        AUTO, "which models grew revenue while units fell",
        snapshot=snapshot, pack=pack, allowed_schema=None,
    )
    assert turn.plan is not None and turn.plan.analysis == "divergence"
    assert not turn.plan.filters


def test_why_without_a_measure_is_not_a_driver_question() -> None:
    assert understand_question(AUTO, "why is the sky blue").analysis != "growth_ranking"


def test_why_words_are_not_read_as_unknown_names() -> None:
    from app.services.chat.pipeline import plan_turn
    from app.services.chat.value_dictionary import BusinessValue, ValueDictionarySnapshot

    snapshot = ValueDictionarySnapshot(
        AUTO, (BusinessValue("Make", "automotive.dim_carline.make", "Tata", 1),)
    )
    pack = SemanticService(get_settings())._load_pack(AUTO)
    for question in ["why did revenue drop last month", "what drove revenue growth in 2025"]:
        turn = plan_turn(AUTO, question, snapshot=snapshot, pack=pack, allowed_schema=None)
        assert turn.clarification is None, question
        assert turn.plan is not None and turn.plan.analysis == "growth_ranking"


def test_year_column_is_a_label_not_a_measure() -> None:
    rows = [
        {"make": make, "year": year, "revenue": value}
        for make, year, value in [("Tata", 2025, 10.0), ("Kia", 2025, 8.0), ("MG", 2025, 3.0)]
    ]
    story = narrate(["make", "year", "revenue"], rows)
    assert story is not None and "revenue" in story.summary and "leads year" not in story.summary
