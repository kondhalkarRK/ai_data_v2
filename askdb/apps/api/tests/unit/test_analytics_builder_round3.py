"""Analytics Builder round 3: content from the pack and AskBI cross-filtering."""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.core.config import Industry, get_settings
from app.core.exceptions import ValidationError
from app.schemas.analytics_workspace import WorkspaceFilter
from app.schemas.bi import BiReportFilter
from app.semantic.service import SemanticService
from app.services.analytics.bi import planning
from app.services.analytics.builder_pack import load_builder_pack
from app.services.analytics.catalog import Catalog

NOW = datetime(2026, 12, 8, 10, tzinfo=ZoneInfo("Asia/Kolkata"))


@lru_cache(maxsize=2)
def catalog(industry: Industry = Industry.AUTOMOTIVE) -> Catalog:
    return Catalog(industry, SemanticService(get_settings())._load_pack(industry))


def test_starters_come_from_the_pack_and_are_validated() -> None:
    auto = catalog().capabilities().starters
    assert [s.label for s in auto][:2] == ["Revenue trend, last 12 months", "Top 10 models"]
    assert any(s.spec.compare_to == "previous_year" for s in auto)
    insurance = catalog(Industry.INSURANCE).capabilities().starters
    assert insurance and all("revenue" not in s.spec.metrics for s in insurance)


def test_missing_or_broken_pack_file_means_no_content(tmp_path: Path) -> None:
    assert load_builder_pack(Industry.AUTOMOTIVE, str(tmp_path)).starters == []
    folder = tmp_path / "automotive"
    folder.mkdir()
    (folder / "analytics_builder.yaml").write_text("starters: [{label: x}]", encoding="utf-8")
    assert load_builder_pack(Industry.AUTOMOTIVE, str(tmp_path)).reports == []


def test_report_templates_build_from_the_pack() -> None:
    questions = planning.leadership_questions()
    assert "Sales Report for CEO" in questions and len(questions) == 6
    plan = planning.leadership_plan("sales report for ceo.", NOW)
    assert plan and plan.plan
    panels = plan.plan.panels
    assert [p.spec.viz for p in panels] == ["kpi", "kpi", "line", "bar", "treemap", "bar"]
    assert panels[3].spec.analysis == "top_n" and panels[3].spec.limit == 10
    lift = planning.leadership_plan("Show revenue lift against a 10% target", NOW)
    assert lift and lift.plan
    ids = [p.id for p in lift.plan.panels]
    assert ids[1] == "revenue-lift-baseline" and ids[4] == "revenue-lift-region-baseline"
    assert lift.plan.panels[1].spec.date_from < lift.plan.panels[0].spec.date_from
    assert any("scenarios" in a for a in lift.plan.assumptions)


def _ceo():
    proposal = planning.leadership_plan("Sales Report for CEO", NOW)
    assert proposal and proposal.plan
    return proposal.plan


def test_cross_filter_filters_the_other_panels_and_highlights_the_source() -> None:
    plan = _ceo()
    source = next(p for p in plan.panels if p.spec.dimensions == ["make"])
    filtered, answer = planning.apply_cross_filter(plan, source.id, "Tata", catalog())
    assert filtered.cross_filter and filtered.cross_filter.value == "Tata"
    assert filtered.cross_filter.domain == "make" and "Brand: Tata" in answer
    for panel in filtered.panels:
        makes = [f.values for f in panel.spec.filters if f.domain == "make"]
        assert makes == ([] if panel.id == source.id else [["Tata"]])


def test_cross_filter_restores_own_filters_and_report_filter_clears_it() -> None:
    plan = _ceo()
    plan.panels[0].spec.filters = [WorkspaceFilter(domain="make", values=["Kia"])]
    source = next(p for p in plan.panels if p.spec.dimensions == ["make"])
    filtered, _ = planning.apply_cross_filter(plan, source.id, "Tata", catalog())
    assert filtered.panels[0].spec.filters[0].values == ["Tata"]
    cleared, answer = planning.apply_cross_filter(filtered, source.id, "", catalog())
    assert cleared.cross_filter is None and "Cleared" in answer
    assert cleared.panels[0].spec.filters[0].values == ["Kia"]
    assert all(not p.spec.filters for p in cleared.panels[1:])

    again, _ = planning.apply_cross_filter(plan, source.id, "Tata", catalog())
    period = BiReportFilter(period="month", year=2026, month=10)
    scoped = planning.apply_report_filter(again, period)
    assert scoped.cross_filter is None


def test_cross_filter_needs_a_category_panel() -> None:
    plan = _ceo()
    with pytest.raises(ValidationError):
        planning.apply_cross_filter(plan, plan.panels[0].id, "Tata", catalog())  # a KPI
    with pytest.raises(ValidationError):
        planning.apply_cross_filter(plan, "missing", "Tata", catalog())
