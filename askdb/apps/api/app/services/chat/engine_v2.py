"""Chat engine v2: compile a chat plan with the Analytics Builder's governed compiler.

The chat's QuestionPlan becomes an AnalyticsSpec (the same IR the Builder uses), is checked
by the catalog, and compiled to SQL. One compiler serves both the Builder and the chat, so
the two give the same number for the same question.

``settings.chat_engine``:
- ``v2`` (default): v2 answers whenever it compiles the whole question; v1 answers only
  what v2 declines (``_lost_in_mapping``).
- ``v1``: the existing governed templates only (rollback).
- ``shadow``: v1 answers; v2 compiles alongside and is logged for comparison. Questions only
  v2 can answer (actual vs target / forecast) use v2.
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass
from typing import Any

from app.schemas.analytics import AnalyticsSpec
from app.services.analytics.catalog import (
    FORECAST_DIMENSIONS,
    FORECAST_METRICS,
    TARGET_DIMENSIONS,
    TARGET_METRICS,
    Catalog,
)
from app.services.analytics.compiler import (
    BuilderCompileError,
    BuilderQuery,
    compile_builder_query,
)
from app.services.analytics.insights import InsightContext, build_narration
from app.services.analytics.runner import assist_spec
from app.services.chat.question_understanding import QuestionPlan

logger = logging.getLogger(__name__)

_COMPARE = (
    r"(?:vs\.?|versus|against|compared?\s+(?:to|with)|accuracy|achievement|achieved|variance|"
    r"gap|beat(?:ing)?|miss(?:ed|ing)?|hit(?:ting)?|meet(?:ing)?|met|on\s+track)"
)
_FORECAST = re.compile(
    rf"\b(?:{_COMPARE}\b.*\bforecast(?:ed)?|forecast(?:ed)?\b.*\b{_COMPARE})\b", re.I
)
_TARGET = re.compile(
    rf"\b(?:{_COMPARE}\b.*\b(?:targets?|quotas?|plan)|(?:targets?|quotas?)\b.*\b{_COMPARE})\b",
    re.I,
)
# "Sales forecast for next quarter": the plan itself, not a comparison with actuals.
_FORECAST_PLAIN = re.compile(r"\b(?:forecast(?:s|ed)?|projections?|projected|outlook)\b", re.I)
_HORIZON = (
    (re.compile(r"\bnext\s+quarter\b", re.I), "next_quarter"),
    (re.compile(r"\bnext\s+(?:3|three)\s+months\b", re.I), "next_3_months"),
    (re.compile(r"\bnext\s+(?:6|six)\s+months\b|\bnext\s+half\b", re.I), "next_6_months"),
    (re.compile(r"\bnext\s+(?:12|twelve)\s+months\b|\bnext\s+year\b", re.I), "next_12_months"),
)
_PREVIOUS_PERIOD = re.compile(
    r"\b(?:previous|prior|preceding|last)\s+(?:period|month|quarter|half)\b|\bqoq\b|\bmom\b|"
    r"\b(?:quarter|month)[-\s]+(?:over|on)[-\s]+(?:quarter|month)\b",
    re.I,
)
_PREVIOUS_YEAR = re.compile(
    r"\bsame\s+(?:period|time|months?|quarter)\s+(?:last|previous|prior)\s+year\b|\byoy\b|"
    r"\byear[-\s]+(?:over|on)[-\s]+year\b|\bvs\.?\s+last\s+year\b|\bcompared\s+(?:to|with)\s+"
    r"last\s+year\b",
    re.I,
)
_TIME = {"month", "quarter", "year"}
# Ranked answers keep their Top-N; every other shape returns the whole governed result.
_RANKED = {"top_n", "bottom_n", "top_n_per_group", "ranking"}
_FULL_LIMIT = 500
_V2_ANALYSES = frozenset(
    {"actual_vs_target", "actual_vs_forecast", "growth_contribution", "divergence"}
)


@dataclass(slots=True)
class V2Compiled:
    sql: str | None
    title: str | None = None
    analysis: str | None = None
    spec: AnalyticsSpec | None = None
    reason: str | None = None
    notes: tuple[str, ...] = ()
    query: BuilderQuery | None = None
    metric_label: str = ""

    def trace(self) -> dict[str, Any]:
        return {
            "compiled": self.sql is not None,
            "analysis": self.analysis,
            "reason": self.reason,
            "spec": self.spec.model_dump() if self.spec else None,
        }

    @property
    def only_v2(self) -> bool:
        """Shapes v1 can't answer, or answers wrongly; v2 answers them even in shadow mode.

        Verified live 2026-12-05: v1 turns a plain total into a monthly trend, and ranks one
        period instead of comparing two for "which X grew the most".
        """
        if self.sql is None:
            return False
        if self.analysis in _V2_ANALYSES or self.analysis == "top_n_per_group":
            # v1 runs "top 3 models per brand" as an overall top 3 (verified 2026-12-05).
            return True
        return self.analysis == "basic" and self.spec is not None and not self.spec.dimensions

    @property
    def custom_narration(self) -> bool:
        """Analyses whose columns the generic chat narrator can't read."""
        return self.analysis in _V2_ANALYSES


def _variance_kind(question: str) -> str | None:
    if _FORECAST.search(question) or _FORECAST_PLAIN.search(question):
        return "actual_vs_forecast"
    if _TARGET.search(question):
        return "actual_vs_target"
    return None


def _strip_window_words(question: str) -> str:
    """Drop the period being measured ("last quarter") so only the comparison base remains."""
    return re.sub(
        r"^(.*?)\b(?:last|this|previous)\s+(?:month|quarter|half|year)\b", r"\1", question, count=1,
        flags=re.I,
    )


def _horizon(question: str) -> str | None:
    return next((preset for pattern, preset in _HORIZON if pattern.search(question)), None)


def _variance_spec(
    spec: AnalyticsSpec, kind: str, question: str = ""
) -> AnalyticsSpec | None:
    metric = spec.metrics[0] if spec.metrics else "revenue"
    metrics = FORECAST_METRICS if kind == "actual_vs_forecast" else TARGET_METRICS
    allowed = FORECAST_DIMENSIONS if kind == "actual_vs_forecast" else TARGET_DIMENSIONS
    if metric not in metrics:
        return None
    time = [d for d in spec.dimensions if d in _TIME][:1]
    category = [d for d in spec.dimensions if d not in _TIME and d in allowed][:1]
    dimensions = [*category, *time]
    update: dict[str, Any] = {"metrics": [metric], "analysis": kind}
    if kind == "actual_vs_forecast" and not _FORECAST.search(question):
        # Forecast only: look ahead from the latest loaded month, month by month.
        update.update(
            date_preset=_horizon(question) or "next_6_months", date_from=None, date_to=None
        )
        if not time:
            dimensions = [*category, "month"]
    elif kind == "actual_vs_forecast" and spec.date_preset == "ytd":
        # "vs forecast this year": the whole year, so the months still ahead show their
        # forecast instead of being cut off at the latest sale.
        update["date_preset"] = "calendar_year"
    if kind == "actual_vs_target" and not dimensions:
        dimensions = ["month"]
    update["dimensions"] = dimensions
    return spec.model_copy(update=update)


# Plan analyses the Builder spec has no shape for; mapping them would answer a plain total.
_NO_SPEC_SHAPE = frozenset({"year_window_compare"})


def _lost_in_mapping(plan: QuestionPlan, spec: AnalyticsSpec, catalog: Catalog) -> str | None:
    """Why the spec would answer a different question than the plan, or None when it is whole.

    ``assist_spec`` maps what it can and skips the rest; the chat must not answer a narrower
    question than was asked, so anything skipped leaves the answer to v1.
    """
    if plan.analysis in _NO_SPEC_SHAPE:
        return f"no spec shape for {plan.analysis}"
    if not spec.metrics:
        return f"metric {plan.metric} not in the catalog"
    for filt in plan.filters:
        if filt.operator.strip().upper() not in {"=", "IN"}:
            return f"filter operator {filt.operator} not supported"
    if len(spec.filters) < len(plan.filters):
        known = {d.qualified_column for d in catalog.domains}
        missing = [f.label for f in plan.filters if f.column not in known]
        return f"filter not in the catalog: {', '.join(missing) or 'unknown'}"
    unknown = [d for d in plan.dimensions if catalog.dimension(d) is None]
    if unknown:
        return f"dimension not in the catalog: {', '.join(unknown)}"
    if plan.period is not None and not (spec.date_preset or spec.date_from or spec.years):
        return f"period {plan.period.label} has no date preset"
    return None


def _divergence_spec(
    plan: QuestionPlan, spec: AnalyticsSpec, catalog: Catalog
) -> tuple[AnalyticsSpec | None, str]:
    """"Models with revenue up but units down": two measures, a direction each, one split."""
    moves = list(plan.divergence or [])[:2]
    metrics = [catalog.metric_for_plan(str(metric)) for metric, _ in moves]
    if len(moves) < 2 or any(m is None for m in metrics):
        return None, "divergence needs two catalog metrics"
    if metrics[0].fact != metrics[1].fact:  # type: ignore[union-attr]
        return None, "divergence metrics come from different tables"
    splits = [d for d in spec.dimensions if d not in _TIME]
    if len(splits) != 1:
        return None, "divergence needs exactly one business split"
    return (
        spec.model_copy(
            update={
                "analysis": "divergence",
                "metrics": [m.id for m in metrics],  # type: ignore[union-attr]
                "directions": [str(direction) for _, direction in moves],
                "dimensions": splits,
                "limit": 100,
            }
        ),
        "",
    )


def compile_v2(plan: QuestionPlan, question: str, catalog: Catalog) -> V2Compiled:
    """Compile a plan with the Builder compiler; ``sql`` is None with a reason when it can't."""
    try:
        spec = assist_spec(plan, catalog)
    except Exception as exc:  # the v1 path still answers; never fail the turn here
        return V2Compiled(sql=None, reason=f"plan not mappable: {exc}")
    if plan.analysis == "divergence":
        spec, why = _divergence_spec(plan, spec, catalog)
        if spec is None:
            return V2Compiled(sql=None, analysis="divergence", reason=why)
    lost = _lost_in_mapping(plan, spec, catalog)
    if lost:
        return V2Compiled(sql=None, spec=spec, analysis=spec.analysis, reason=lost)
    if plan.analysis == "moving_average" and plan.window_months:
        spec = spec.model_copy(update={"window": max(2, min(plan.window_months, 24))})
    kind = _variance_kind(question)
    extra_notes: list[str] = []
    if kind:
        variance = _variance_spec(spec, kind, question)
        if variance is not None:
            # Say so when the plan has no such grain ("target by region": targets are set
            # per brand and month), instead of quietly answering a different question.
            dropped = [d for d in spec.dimensions if d not in _TIME and d not in variance.dimensions]
            if dropped:
                what = "Targets are" if kind == "actual_vs_target" else "The forecast is"
                grain = "brand and month" if kind == "actual_vs_target" else "its planning grain"
                extra_notes.append(
                    f"{what} not set by {', '.join(d.replace('_', ' ') for d in dropped)} "
                    f"(only by {grain}), so this shows the overall figure."
                )
            spec = variance
    if spec.analysis == "growth_contribution":
        # "compared to the previous quarter" counts back from the period itself: last
        # quarter's previous quarter is the one before it, so a named "last" period is kept.
        if plan.compare_to in {"previous_period", "previous_year"}:
            # The AI plan names the comparison base itself; the wording is not re-read.
            spec = spec.model_copy(update={"compare_to": plan.compare_to})
        elif _PREVIOUS_YEAR.search(question):
            spec = spec.model_copy(update={"compare_to": "previous_year"})
        elif _PREVIOUS_PERIOD.search(_strip_window_words(question)):
            spec = spec.model_copy(update={"compare_to": "previous_period"})
    if (
        not spec.date_preset
        and not spec.date_from
        and {"day", "week", "month"} & set(spec.dimensions)
        and any(d not in _TIME | {"day", "week"} for d in spec.dimensions)
    ):
        # A fine time split crossed with another split over all history is thousands of
        # rows and gets cut off: answer the latest 24 months instead, and say so.
        spec = spec.model_copy(update={"date_preset": "last_24_months"})
        extra_notes.append("No period was named, so this covers the latest 24 months.")
    if spec.analysis not in _RANKED:
        spec = spec.model_copy(update={"limit": _FULL_LIMIT})
    issues =[i for i in catalog.inspect(spec).issues if i.severity == "error"]
    if issues:
        return V2Compiled(sql=None, spec=spec, analysis=spec.analysis, reason=issues[0].message)
    try:
        query = compile_builder_query(spec, catalog)
    except (BuilderCompileError, ValueError, KeyError) as exc:
        return V2Compiled(sql=None, spec=spec, analysis=spec.analysis, reason=str(exc))
    notes = [*extra_notes, *query.notes]
    if not spec.date_preset and not query.time_column:
        # Defaults policy: answer instead of asking, and say what was assumed.
        notes.append("No period was named, so this covers all available history.")
    return V2Compiled(
        sql=query.sql,
        title=query.title,
        analysis=spec.analysis,
        spec=spec,
        notes=tuple(notes),
        query=query,
        metric_label=_metric_label(catalog, spec),
    )


def _metric_label(catalog: Catalog, spec: AnalyticsSpec) -> str:
    try:
        metric = catalog.resolve(spec).metric
    except Exception:  # label only; never fail the answer
        return ""
    return catalog.metric_label(metric) if metric is not None else ""


def narrate_v2(
    compiled: V2Compiled, columns: list[str], rows: list[dict[str, Any]]
) -> str | None:
    """Business summary for analyses the generic chat narrator doesn't understand."""
    if compiled.analysis == "divergence" and compiled.query is not None:
        return _narrate_divergence(compiled, rows)
    if not compiled.custom_narration or compiled.query is None or not rows:
        return None
    metric_label = compiled.metric_label or "The metric"
    query = compiled.query
    compared = next((n for n in compiled.notes if n.startswith("Compares the ")), None)
    if compiled.analysis == "growth_contribution" and compared:
        # The builder's date label keeps only the current window; say what it is compared with.
        query = copy.copy(query)
        query.date_label = compared.removeprefix("Compares the ").rstrip(".")
    story = build_narration(
        InsightContext(query=query, columns=columns, rows=rows, metric_label=metric_label)
    )
    if story is None:
        return None
    return " ".join([story.summary, *story.highlights]).strip()


def _narrate_divergence(compiled: V2Compiled, rows: list[dict[str, Any]]) -> str:
    """'4 models had revenue up while units fell (... vs the period before). Largest: X.'"""
    query, spec = compiled.query, compiled.spec
    assert query is not None and spec is not None
    title = query.title.split(" (")[0]  # "Revenue rose while units sold fell, by model"
    what, _, split = title.lower().partition(", by ")
    period = next((n.removeprefix("Compares the ").rstrip(".") for n in compiled.notes
                   if n.startswith("Compares the ")), "")
    scope = f" ({period})" if period else ""
    plural = split + ("s" if split and not split.endswith("s") else "")
    if not rows:
        return f"No {split or 'value'} matched: {what}{scope}."
    label_col = query.category_columns[0] if query.category_columns else next(iter(rows[0]))
    first, second = (f"{m}_change_pct" for m in _divergence_aliases(rows[0]))
    top = rows[0]
    count = len(rows)
    summary = f"{count} {plural if count != 1 else split} matched: {what}{scope}."
    lead = (
        f" Biggest move: {top.get(label_col)} ({_pct(top.get(first))} vs "
        f"{_pct(top.get(second))})."
    )
    return summary + lead


def _divergence_aliases(row: dict[str, Any]) -> list[str]:
    return [key.removesuffix("_change_pct") for key in row if key.endswith("_change_pct")][:2]


def _pct(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    return f"{number:+.2f}%" if abs(number) < 0.1 else f"{number:+.1f}%"  # small moves stay visible


def choose_sql(
    mode: str, v1_sql: str | None, v2: V2Compiled | None
) -> tuple[str | None, str]:
    """Pick the SQL that answers: returns ``(sql, engine)`` where engine is v1 or v2."""
    if mode == "v1" or v2 is None or not v2.sql:
        return v1_sql, "v1"
    if mode == "v2" or v2.only_v2 or not v1_sql:
        return v2.sql, "v2"
    return v1_sql, "v1"
