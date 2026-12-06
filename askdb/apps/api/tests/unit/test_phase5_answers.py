"""Phase 5: follow-up chips come from the answered plan and the pack, not fixed lists."""

from __future__ import annotations

from app.core.config import Industry
from app.services.chat.conversation_context import apply_followup, is_contextual_followup
from app.services.chat.intents import suggested_followups
from app.services.chat.question_understanding import understand_question
from app.services.chat.response_meta import plan_followups

AUTO = Industry.AUTOMOTIVE


def test_chips_offer_what_the_answer_does_not_show() -> None:
    plan = understand_question(AUTO, "revenue by month")
    chips = plan_followups(plan, AUTO)
    assert chips == [
        "Break this down by brand",
        "Compare with previous year",
        "Break this down by region",
    ]


def test_chips_skip_a_split_pinned_to_one_value() -> None:
    plan = understand_question(AUTO, "SUV revenue by make")
    chips = plan_followups(plan, AUTO) or []
    assert "Break this down by brand" not in chips  # already split by brand
    assert "Break this down by car type" not in chips  # SUV only: one row
    assert "Break this down by month" in chips


def test_every_chip_is_read_as_a_followup_that_keeps_the_filters() -> None:
    plan = understand_question(AUTO, "SUV revenue by make")
    for chip in plan_followups(plan, AUTO) or []:
        assert is_contextual_followup(chip), chip
        after = apply_followup(plan, chip)
        assert after.metric == plan.metric
        assert [f.label for f in after.filters] == ["Car type = SUV"]


def test_no_growth_chip_on_a_growth_answer() -> None:
    plan = understand_question(AUTO, "revenue growth by month")
    assert "Compare with previous year" not in (plan_followups(plan, AUTO) or [])


def test_packs_without_splits_keep_the_old_chips() -> None:
    plan = understand_question(Industry.INSURANCE, "claims by region")
    assert plan_followups(plan, Industry.INSURANCE) is None
    assert "Show loss ratio" in suggested_followups(Industry.INSURANCE, "out_of_bounds")


def test_month_split_with_another_split_defaults_to_24_months() -> None:
    from app.core.config import get_settings
    from app.semantic.service import SemanticService
    from app.services.analytics.catalog import Catalog
    from app.services.chat.engine_v2 import compile_v2

    catalog = Catalog(AUTO, SemanticService(get_settings())._load_pack(AUTO))
    both = compile_v2(understand_question(AUTO, "revenue by make and month"), "q", catalog)
    assert both.spec is not None and both.spec.date_preset == "last_24_months"
    assert any("24 months" in note for note in both.notes)
    # A named period wins, and a plain monthly series is left as it was.
    named = compile_v2(understand_question(AUTO, "revenue by make and month in 2024"), "q", catalog)
    assert named.spec is not None and named.spec.date_preset != "last_24_months"
    single = compile_v2(understand_question(AUTO, "revenue by month"), "q", catalog)
    assert single.spec is not None and single.spec.date_preset is None


def test_brand_by_month_is_ranked_on_totals_not_rows() -> None:
    from app.services.chat.narration import narrate

    rows = [
        {"make": make, "month": f"2025-{m:02d}", "revenue": base * m}
        for make, base in [("Tata", 100.0), ("Kia", 80.0), ("MG", 30.0)]
        for m in (1, 2, 3)
    ]
    story = narrate(["make", "month", "revenue"], rows)
    assert story is not None
    assert story.summary.startswith("Summed over the 3 periods shown: Tata")
    assert "ahead of Kia" in story.summary and "ahead of Tata" not in story.summary


def test_trailing_limit() -> None:
    from app.services.chat.sql_limits import has_stricter_limit, trailing_limit

    assert trailing_limit("SELECT a FROM t ORDER BY a LIMIT 500") == 500
    assert trailing_limit("SELECT a FROM t") is None
    assert has_stricter_limit("SELECT a FROM t LIMIT 5", 501)


def test_non_data_chips_come_from_the_pack() -> None:
    assert suggested_followups(AUTO, "small_talk") == [
        "Revenue by month",
        "Top brand by revenue",
        "Maruti Suzuki sales by year",
    ]
