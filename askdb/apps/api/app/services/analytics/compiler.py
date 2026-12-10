"""Governed SQL for Analytics Builder analyses.

Builds on the semantic compiler's metric, dimension, join and filter rules, and adds
what a BI builder needs: date ranges anchored to the latest loaded date, ranking
functions, moving windows, calendar-exact period growth, share of total, growth
contribution and actual vs target. Specs are checked by the catalog first; anything
reaching this module is a supported combination.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.config import Industry
from app.schemas.analytics import AnalyticsSpec
from app.services.analytics.catalog import (
    FORECAST_METRICS,
    TARGET_METRICS,
    Catalog,
    Selection,
    last_n_months,
    parse_iso,
)
from app.services.chat.question_understanding import ExtractedFilter, QuestionPlan, filter_predicate
from app.services.chat.semantic_analytics import (
    _ALIASES,
    _DATE_COLUMNS,
    DimensionSpec,
    MetricSpec,
    _dimension_expression,
    _dimension_specs,
    _join_clauses,
    _metric_spec,
    _model_tables,
    _validate_specs,
    _where_clauses,
)
from app.services.chat.time_periods import FISCAL_YEAR_START_MONTH, anchor_sql

MAX_ROWS = 500
_GRAIN_MONTHS = {"month": 1, "quarter": 3, "year": 12}
_OWN_PERIODS = frozenset(
    {"growth_contribution", "divergence", "actual_vs_target", "actual_vs_forecast"}
)
_GROWTH_NAME = {"month": "mom_growth_pct", "quarter": "qoq_growth_pct", "year": "yoy_growth_pct"}


class BuilderCompileError(ValueError):
    """The selection passed validation but could not be compiled (pack mismatch)."""


@dataclass(slots=True)
class DateWindow:
    """Half-open SQL date bounds; either side may be open."""

    start: str | None
    end: str | None
    label: str


@dataclass(slots=True)
class BuilderQuery:
    sql: str
    title: str
    analysis: str
    metric_column: str
    metric_format: str
    time_column: str | None = None
    time_grain: str | None = None
    category_columns: list[str] = field(default_factory=list)
    value_column: str = ""
    overlay_columns: list[str] = field(default_factory=list)
    date_label: str | None = None
    fact_table: str = ""
    date_column: str = ""
    notes: list[str] = field(default_factory=list)


def date_window(
    preset: str | None, date_from: str | None, date_to: str | None, anchor: str
) -> DateWindow | None:
    """SQL bounds for a preset, counted back from the latest loaded date (``anchor``)."""
    if not preset:
        return None
    day_after = f"({anchor} + INTERVAL '1 day')"
    month = f"date_trunc('month', {anchor})"
    quarter = f"date_trunc('quarter', {anchor})"
    year = f"date_trunc('year', {anchor})"
    shift = FISCAL_YEAR_START_MONTH - 1
    windows: dict[str, tuple[str | None, str | None, str]] = {
        "last_7_days": (f"({anchor} - INTERVAL '6 days')", day_after, "Last 7 days"),
        "last_30_days": (f"({anchor} - INTERVAL '29 days')", day_after, "Last 30 days"),
        "last_3_months": (f"({month} - INTERVAL '2 months')", day_after, "Last 3 months"),
        "last_6_months": (f"({month} - INTERVAL '5 months')", day_after, "Last 6 months"),
        "last_12_months": (f"({month} - INTERVAL '11 months')", day_after, "Last 12 months"),
        "last_24_months": (f"({month} - INTERVAL '23 months')", day_after, "Last 24 months"),
        "this_month": (month, day_after, "This month"),
        "last_month": (f"({month} - INTERVAL '1 month')", month, "Last month"),
        "this_quarter": (quarter, day_after, "This quarter"),
        "last_quarter": (f"({quarter} - INTERVAL '3 months')", quarter, "Last quarter"),
        "ytd": (year, day_after, "Year to date"),
        "fytd": (
            f"(date_trunc('year', {anchor} - INTERVAL '{shift} months') + INTERVAL '{shift} months')",
            day_after,
            "Fiscal year to date",
        ),
        "last_year": (f"({year} - INTERVAL '1 year')", year, "Last year"),
        # Forecast horizon: whole months after the latest loaded month.
        "next_3_months": (
            f"({month} + INTERVAL '1 month')",
            f"({month} + INTERVAL '4 months')",
            "Next 3 months",
        ),
        "next_6_months": (
            f"({month} + INTERVAL '1 month')",
            f"({month} + INTERVAL '7 months')",
            "Next 6 months",
        ),
        "next_12_months": (
            f"({month} + INTERVAL '1 month')",
            f"({month} + INTERVAL '13 months')",
            "Next 12 months",
        ),
        "next_quarter": (
            f"({quarter} + INTERVAL '3 months')",
            f"({quarter} + INTERVAL '6 months')",
            "Next quarter",
        ),
        "calendar_year": (year, f"({year} + INTERVAL '1 year')", "This calendar year"),
    }
    if preset == "custom":
        start, end = parse_iso(date_from), parse_iso(date_to)
        if start is None or end is None:
            return None
        return DateWindow(
            f"DATE '{start.isoformat()}'",
            f"(DATE '{end.isoformat()}' + INTERVAL '1 day')",
            f"{start.isoformat()} to {end.isoformat()}",
        )
    found = windows.get(preset)
    if found is None and (months := last_n_months(preset)) is not None:
        # "Last 9 months": whole months back from the latest loaded month, like the presets.
        found = (
            f"({month} - INTERVAL '{months - 1} months')" if months > 1 else month,
            day_after,
            f"Last {months} month{'s' if months != 1 else ''}",
        )
    if found is None:
        return None
    return DateWindow(*found)


def _whole_years(spec: AnalyticsSpec) -> bool:
    """A custom range of whole calendar years (2025-01-01 to 2025-12-31)."""
    start, end = parse_iso(spec.date_from), parse_iso(spec.date_to)
    return bool(
        start and end and (start.month, start.day) == (1, 1) and (end.month, end.day) == (12, 31)
    )


def spec_window(spec: AnalyticsSpec, catalog: Catalog) -> DateWindow | None:
    """The SQL date bounds a spec's date range resolves to (anchored to the latest data)."""
    selection = catalog.resolve(spec)
    if selection.metric is None or not selection.metric.supported:
        raise BuilderCompileError("No supported metric selected")
    return _Compiler(spec, selection, catalog).window


def compile_previous_period(
    spec: AnalyticsSpec, catalog: Catalog, compare_to: str
) -> tuple[BuilderQuery, str]:
    """The same totals for the comparison period, ungrouped by rank or limit.

    Used to add previous values and the change to a total or breakdown; every group is
    returned (basic analysis, row cap) so a top-N row can find its previous value even if it
    wasn't in the previous top N. The threshold filter is dropped for the same reason.
    """
    previous = spec.model_copy(
        update={"analysis": "basic", "limit": MAX_ROWS, "value_filter": None, "compare_to": None}
    )
    selection = catalog.resolve(previous)
    if selection.metric is None or not selection.metric.supported:
        raise BuilderCompileError("No supported metric selected")
    compiler = _Compiler(previous, selection, catalog)
    label = compiler.use_previous_window(compare_to)
    return compiler.compile(), label


def compile_builder_query(
    spec: AnalyticsSpec, catalog: Catalog, *, daily: bool = False, bi_grain: str | None = None
) -> BuilderQuery:
    selection = catalog.resolve(spec)
    if selection.metric is None or not selection.metric.supported:
        raise BuilderCompileError("No supported metric selected")
    if bi_grain in {"day", "week"}:
        from app.services.analytics.bi.calendar import CalendarCompiler

        if catalog.industry != Industry.AUTOMOTIVE:
            raise BuilderCompileError("BI calendar grains are automotive only")
        return CalendarCompiler(spec, selection, catalog, bi_grain).compile()
    compiler = _Compiler(spec, selection, catalog)
    if daily:
        # Auto-only grain extension. Custom/insurance capabilities remain unchanged.
        from dataclasses import replace

        if catalog.industry != Industry.AUTOMOTIVE or spec.analysis not in {"basic", "trend"}:
            raise BuilderCompileError("Daily charts require automotive basic/trend analysis")
        compiler.dims = [
            replace(d, alias="sales_day", expression="{alias}.sales_date::date", time_grain="day")
            if d.time_grain == "month"
            else d
            for d in compiler.dims
        ]
        compiler.time_dim = next((d for d in compiler.dims if d.time_grain), None)
        compiler.cat_dims = [d for d in compiler.dims if not d.time_grain]
    return compiler.compile()


class _Compiler:
    def __init__(self, spec: AnalyticsSpec, selection: Selection, catalog: Catalog) -> None:
        self.spec = spec
        self.sel = selection
        self.catalog = catalog
        self.pack = catalog.pack
        self.industry = catalog.industry
        assert selection.metric is not None
        self.metric_def = selection.metric
        self.plan = QuestionPlan(
            industry=self.industry,
            intent="aggregation",
            entity="metric_only",
            metric=selection.metric.plan_metric,  # type: ignore[arg-type]
            filters=self._filters(),
            dimensions=[d.id for d in selection.dimensions],
            limit=spec.limit,
        )
        self.metric: MetricSpec = _metric_spec(self.plan)
        self.base_table = self.metric.table
        self.alias = _ALIASES[self.base_table]
        self.physical = str(
            getattr(_model_tables(self.pack)[self.base_table], "physical_name", self.base_table)
        )
        self.date_column = _DATE_COLUMNS[self.base_table]
        self.anchor = anchor_sql(self.physical, self.date_column)
        self.window = date_window(selection.date_preset, spec.date_from, spec.date_to, self.anchor)
        try:
            self.dims: list[DimensionSpec] = _dimension_specs(self.plan, self.base_table)
            _validate_specs(self.pack, self.metric, self.dims)
        except ValueError as exc:
            raise BuilderCompileError(str(exc)) from exc
        self.time_dim = next((d for d in self.dims if d.time_grain), None)
        self.cat_dims = [d for d in self.dims if not d.time_grain]

    # -- plan pieces --

    def _filters(self) -> list[ExtractedFilter]:
        filters: list[ExtractedFilter] = []
        for domain, raw, values in self.sel.filters:
            if domain is None:
                continue
            multi = len(values) > 1
            excluded = raw in self.sel.excluded
            filters.append(
                ExtractedFilter(
                    column=domain.qualified_column,
                    operator="NOT IN" if excluded else "IN" if multi else "=",
                    value=values[0],
                    label=f"{raw} {'not in' if excluded else '='} {', '.join(values)}",
                    source="analytics_builder",
                    values=tuple(values) if multi or excluded else (),
                )
            )
        return filters

    def _where(self, *, lookback_months: int = 0) -> tuple[list[str], list[str]]:
        required: set[str] = {d.table for d in self.dims if d.table != self.base_table}
        try:
            where = _where_clauses(
                self.plan, self.pack, required, self.base_table, include_time=False
            )
            joins = _join_clauses(self.pack, self.base_table, required)
        except ValueError as exc:
            raise BuilderCompileError(str(exc)) from exc
        column = f"{self.alias}.{self.date_column}"
        if self.window is not None:
            if self.window.start:
                start = self.window.start
                if lookback_months:
                    start = f"({start} - INTERVAL '{lookback_months} months')"
                where.append(f"{column} >= {start}")
            if self.window.end:
                where.append(f"{column} < {self.window.end}")
        if self.spec.years:
            years = ", ".join(str(int(y)) for y in sorted(set(self.spec.years)))
            where.append(f"EXTRACT(YEAR FROM {column})::int IN ({years})")
        if len(self.spec.month_range) == 2:
            first, last = (int(m) for m in self.spec.month_range)
            if 1 <= first <= last <= 12:
                where.append(f"EXTRACT(MONTH FROM {column})::int BETWEEN {first} AND {last}")
        return where, joins

    def _aggregate(
        self, *, lookback_months: int = 0, extra_metrics: bool = False
    ) -> tuple[str, list[str]]:
        where, joins = self._where(lookback_months=lookback_months)
        expressions = [_dimension_expression(d) for d in self.dims]
        select = [f"{expr} AS {d.alias}" for expr, d in zip(expressions, self.dims, strict=True)]
        select.append(f"{self.metric.expression.format(alias=self.alias)} AS {self.metric.alias}")
        if extra_metrics:
            for extra in self.sel.extra_metrics:
                if extra.fact != self.metric_def.fact:
                    continue
                spec = _metric_spec(
                    QuestionPlan(
                        industry=self.industry,
                        intent="aggregation",
                        entity="metric_only",
                        metric=extra.plan_metric,
                    )
                )  # type: ignore[arg-type]
                if spec.alias not in {self.metric.alias}:
                    select.append(f"{spec.expression.format(alias=self.alias)} AS {spec.alias}")
        sql = (
            "SELECT "
            + ",\n       ".join(select)
            + f"\nFROM {self.physical} {self.alias}"
            + ("\n" + "\n".join(joins) if joins else "")
            + (f"\nWHERE {' AND '.join(where)}" if where else "")
            + (f"\nGROUP BY {', '.join(expressions)}" if expressions else "")
            + self._having()
        )
        return sql, [d.alias for d in self.dims]

    def _having(self) -> str:
        """Threshold on the primary metric per group ("models with revenue above X")."""
        rule = self.spec.value_filter
        planned = {*TARGET_METRICS.values(), *FORECAST_METRICS.values()}
        if rule is None or self.metric_def.id in planned:
            return ""
        expression = self.metric.expression.format(alias=self.alias)
        return f"\nHAVING {expression} {rule.operator} {float(rule.value)!r}"

    def use_previous_window(self, compare_to: str) -> str:
        """Swap the date range for the comparison period; returns its label.

        Same rules as growth contribution: the current range stops at the latest loaded
        date, and the previous range covers the same elapsed span, so a partial month is
        compared with the same days of the month before (or a year before).
        """
        if self.window is None or not self.window.start or not self.window.end:
            raise BuilderCompileError("A comparison needs a date range")
        start, end = self.window.start, self.window.end
        data_end = f"({self.anchor} + INTERVAL '1 day')"
        current_end = f"LEAST(({end})::date, ({data_end})::date)"
        elapsed = f"age({current_end}, ({start})::date)"
        if compare_to == "previous_year":
            previous_start = f"(({start})::date - INTERVAL '1 year')"
            label = "the same period a year earlier"
        else:
            previous_start = f"(({start})::date - age(({end})::date, ({start})::date))"
            label = "the period before"
        self.window = DateWindow(previous_start, f"({previous_start} + {elapsed})", label)
        return label

    def _period_floor(self, prefix: str = "") -> str | None:
        """Keep only periods inside the selected range after a lookback."""
        if self.window is None or not self.window.start or self.time_dim is None:
            return None
        grain = self.time_dim.time_grain or "month"
        column = f"{prefix}{self.time_dim.alias}"
        if grain == "year":
            return f"{column} >= EXTRACT(YEAR FROM {self.window.start})::int"
        # Month/quarter/half labels are 'YYYY-MM' text, which sorts like the dates it names.
        return f"{column} >= to_char(date_trunc('{grain}', {self.window.start}), 'YYYY-MM')"

    def _share_partition(self) -> list[str]:
        """Share within each period when time is present, else within the first group."""
        if len(self.dims) < 2:
            return []
        if self.time_dim is not None:
            return [self.time_dim.alias]
        return [self.dims[0].alias]

    # -- dispatch --

    def compile(self) -> BuilderQuery:
        analysis = self.sel.analysis.id
        handler = getattr(self, f"_render_{analysis}", None)
        if handler is None:
            raise BuilderCompileError(f"Analysis '{analysis}' is not available")
        if (self.spec.years or self.spec.month_range) and analysis in _OWN_PERIODS:
            # These compare their own periods; a list of years would silently not apply.
            raise BuilderCompileError(f"'{analysis}' can't be limited to a list of years or months")
        query: BuilderQuery = handler()
        query.analysis = analysis
        # A renderer whose value is a plain score (index, z-score) sets its own format.
        query.metric_format = query.metric_format or self.metric_def.format
        query.date_label = self.window.label if self.window else None
        query.fact_table = self.physical
        query.date_column = self.date_column
        if not query.value_column:
            query.value_column = query.metric_column
        return query

    def _query(self, sql: str, title: str, **extra: Any) -> BuilderQuery:
        return BuilderQuery(
            sql=sql.strip(),
            title=title,
            analysis="",
            metric_column=self.metric.alias,
            metric_format="",
            time_column=self.time_dim.alias if self.time_dim else None,
            time_grain=self.time_dim.time_grain if self.time_dim else None,
            category_columns=[d.alias for d in self.cat_dims],
            **extra,
        )

    def _title(self, prefix: str = "", suffix: str = "") -> str:
        metric = self.catalog.metric_label(self.metric_def)
        by = [d.label for d in self.sel.dimensions]
        core = f"{metric} by {' and '.join(by)}" if by else metric
        return " ".join(part for part in (prefix, core, suffix) if part).strip()

    # -- standard shapes --

    def _ordered(self, aggregate: str) -> str:
        if self.time_dim is not None:
            order = ", ".join([self.time_dim.alias, *(d.alias for d in self.cat_dims)])
            return f"{aggregate}\nORDER BY {order}\nLIMIT {MAX_ROWS}"
        if self.cat_dims:
            return f"{aggregate}\nORDER BY {self.metric.alias} DESC NULLS LAST\nLIMIT {self.spec.limit}"
        return aggregate

    def _render_basic(self) -> BuilderQuery:
        aggregate, _ = self._aggregate(extra_metrics=True)
        return self._query(self._ordered(aggregate), self._title())

    def _render_trend(self) -> BuilderQuery:
        aggregate, _ = self._aggregate(extra_metrics=True)
        return self._query(self._ordered(aggregate), self._title(suffix="trend"))

    def _render_comparison(self) -> BuilderQuery:
        aggregate, _ = self._aggregate(extra_metrics=True)
        values = next((v for dom, _r, v in self.sel.filters if dom is not None), [])
        title = f"{self.catalog.metric_label(self.metric_def)}: {' vs '.join(values[:4])}"
        if self.time_dim is not None:
            title += f" by {self.time_dim.alias}"
        return self._query(self._ordered(aggregate), title)

    # -- ranking --

    def _ranked(
        self, *, function: str, direction: str, partition: list[str], keep: int | None
    ) -> str:
        aggregate, _ = self._aggregate()
        over = (f"PARTITION BY {', '.join(partition)} " if partition else "") + (
            f"ORDER BY {self.metric.alias} {direction} NULLS LAST"
        )
        rank_name = {"ROW_NUMBER": "row_number", "DENSE_RANK": "dense_rank"}.get(function, "rank")
        keep_sql = f"\nWHERE {rank_name} <= {int(keep)}" if keep else ""
        order = ", ".join([*partition, rank_name])
        return f"""WITH base AS (
  {_indent(aggregate)}
), ranked AS (
  SELECT base.*, {function}() OVER ({over}) AS {rank_name}
  FROM base
)
SELECT *
FROM ranked{keep_sql}
ORDER BY {order}
LIMIT {MAX_ROWS}"""

    def _render_top_n(self) -> BuilderQuery:
        sql = self._ranked(
            function="ROW_NUMBER", direction="DESC", partition=[], keep=self.spec.limit
        )
        return self._query(sql, self._title(prefix=f"Top {self.spec.limit}"))

    def _render_bottom_n(self) -> BuilderQuery:
        sql = self._ranked(
            function="ROW_NUMBER", direction="ASC", partition=[], keep=self.spec.limit
        )
        return self._query(sql, self._title(prefix=f"Bottom {self.spec.limit}"))

    def _render_top_n_per_group(self) -> BuilderQuery:
        group, item = self.dims[0], self.dims[1]
        sql = self._ranked(
            function="ROW_NUMBER", direction="DESC", partition=[group.alias], keep=self.spec.limit
        )
        labels = [d.label for d in self.sel.dimensions]
        title = (
            f"Top {self.spec.limit} {labels[1].lower()}s within each {labels[0].lower()} "
            f"by {self.catalog.metric_label(self.metric_def).lower()}"
        )
        query = self._query(sql, title)
        query.category_columns = [group.alias, item.alias] if not group.time_grain else [item.alias]
        return query

    def _render_ranking(self) -> BuilderQuery:
        function = {"dense_rank": "DENSE_RANK", "row_number": "ROW_NUMBER"}.get(
            self.spec.rank_method, "RANK"
        )
        ranked = self.cat_dims[-1]
        partition = [d.alias for d in self.dims if d is not ranked]
        sql = self._ranked(
            function=function, direction="DESC", partition=partition, keep=self.spec.limit
        )
        method = {"RANK": "Rank", "DENSE_RANK": "Dense rank", "ROW_NUMBER": "Row number"}[function]
        query = self._query(sql, self._title(prefix=f"{method}:"))
        if partition:
            query.notes.append(f"Ranked within each {self.sel.dimensions[0].label.lower()}.")
        return query

    # -- distribution --

    def _render_contribution(self) -> BuilderQuery:
        aggregate, _ = self._aggregate()
        partition = self._share_partition()
        over = f"PARTITION BY {', '.join(partition)}" if partition else ""
        m = self.metric.alias
        share = f"{m}_share_pct"
        cumulative = ""
        if not partition:
            cumulative = (
                f",\n         100.0 * SUM({m}) OVER (ORDER BY {m} DESC NULLS LAST ROWS BETWEEN UNBOUNDED "
                f"PRECEDING AND CURRENT ROW) / NULLIF(SUM({m}) OVER (), 0) AS cumulative_share_pct"
            )
        order = ", ".join([*partition, f"{m} DESC NULLS LAST"])
        limit = MAX_ROWS if partition else self.spec.limit
        sql = f"""WITH base AS (
  {_indent(aggregate)}
)
SELECT base.*,
         100.0 * {m} / NULLIF(SUM({m}) OVER ({over}), 0) AS {share}{cumulative}
FROM base
ORDER BY {order}
LIMIT {limit}"""
        query = self._query(sql, self._title(prefix="Share of"))
        query.value_column = share
        return query

    # -- time intelligence --

    def _render_running_total(self) -> BuilderQuery:
        assert self.time_dim is not None
        aggregate, _ = self._aggregate()
        partition = [d.alias for d in self.cat_dims]
        over = (
            f"PARTITION BY {', '.join(partition)} " if partition else ""
        ) + f"ORDER BY {self.time_dim.alias}"
        running = f"running_{self.metric.alias}"
        order = ", ".join([*partition, self.time_dim.alias])
        sql = f"""WITH base AS (
  {_indent(aggregate)}
)
SELECT base.*,
       SUM({self.metric.alias}) OVER ({over} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS {running}
FROM base
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix="Running total of"))
        query.value_column = running
        return query

    def _render_moving_average(self) -> BuilderQuery:
        assert self.time_dim is not None
        periods = max(2, min(self.spec.window, 24))
        grain = self.time_dim.time_grain or "month"
        lookback = (periods - 1) * _GRAIN_MONTHS[grain]
        aggregate, _ = self._aggregate(lookback_months=lookback)
        partition = [d.alias for d in self.cat_dims]
        over = (f"PARTITION BY {', '.join(partition)} " if partition else "") + (
            f"ORDER BY {self.time_dim.alias} ROWS BETWEEN {periods - 1} PRECEDING AND CURRENT ROW"
        )
        moving = f"moving_avg_{self.metric.alias}"
        floor = self._period_floor()
        order = ", ".join([*partition, self.time_dim.alias])
        sql = f"""WITH base AS (
  {_indent(aggregate)}
), smoothed AS (
  SELECT base.*,
         CASE WHEN COUNT(*) OVER ({over}) >= {periods}
              THEN AVG({self.metric.alias}) OVER ({over}) END AS {moving}
  FROM base
)
SELECT *
FROM smoothed{f"{chr(10)}WHERE {floor}" if floor else ""}
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix=f"{periods}-{grain} moving average of"))
        query.value_column = moving
        query.overlay_columns = [self.metric.alias, moving]
        query.notes.append(
            f"Each point averages the latest {periods} {grain}s; the first points stay blank until "
            f"{periods} {grain}s of history are available."
        )
        return query

    def _growth(self, *, shift_months: int, name: str, label: str) -> BuilderQuery:
        assert self.time_dim is not None
        aggregate, _ = self._aggregate(lookback_months=shift_months)
        t = self.time_dim.alias
        m = self.metric.alias
        if self.time_dim.time_grain == "year":
            previous_period = f"cur.{t} - {max(1, shift_months // 12)}"
        else:
            # The label is 'YYYY-MM' text: shift it as a date, then format it back.
            previous_period = (
                f"to_char(to_date(cur.{t}, 'YYYY-MM') - INTERVAL '{shift_months} months', 'YYYY-MM')"
            )
        joins = [f"prev.{t} = {previous_period}"] + [
            f"prev.{d.alias} IS NOT DISTINCT FROM cur.{d.alias}" for d in self.cat_dims
        ]
        floor = self._period_floor("cur.")
        partition = [d.alias for d in self.cat_dims]
        order = ", ".join([*(f"cur.{p}" for p in partition), f"cur.{t}"])
        sql = f"""WITH base AS (
  {_indent(aggregate)}
)
SELECT cur.*,
       prev.{m} AS previous_{m},
       100.0 * (cur.{m} - prev.{m}) / NULLIF(prev.{m}, 0) AS {name}
FROM base cur
LEFT JOIN base prev ON {" AND ".join(joins)}{f"{chr(10)}WHERE {floor}" if floor else ""}
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix=label))
        query.value_column = name
        return query

    def _render_period_growth(self) -> BuilderQuery:
        assert self.time_dim is not None
        grain = self.time_dim.time_grain or "month"
        label = {"month": "MoM growth in", "quarter": "QoQ growth in", "year": "YoY growth in"}[
            grain
        ]
        return self._growth(
            shift_months=_GRAIN_MONTHS[grain], name=_GROWTH_NAME[grain], label=label
        )

    def _render_yoy_growth(self) -> BuilderQuery:
        return self._growth(shift_months=12, name="yoy_growth_pct", label="YoY growth in")

    def _compared_periods(self) -> tuple[list[str], list[str], str, str]:
        """WHERE/joins covering this period and the one before, the bucket CASE, and a label."""
        column = f"{self.alias}.{self.date_column}"
        data_end = f"({self.anchor} + INTERVAL '1 day')"
        if self.window is not None and self.window.start and self.window.end:
            current_start, window_end = self.window.start, self.window.end
            label = self.window.label
        else:
            current_start = f"(date_trunc('month', {self.anchor}) - INTERVAL '11 months')"
            window_end = data_end
            label = "Latest 12 months"
        # A range reaching past the loaded data (e.g. all of this year) stops at the latest date,
        # and the previous period covers the same elapsed span so the two are comparable.
        current_end = f"LEAST(({window_end})::date, ({data_end})::date)"
        compare_to = self.spec.compare_to or (
            "previous_year"
            if self.sel.date_preset in {"ytd", "fytd", "last_year"}
            or (self.sel.date_preset == "custom" and _whole_years(self.spec))
            else "previous_period"
        )
        elapsed = f"age({current_end}, ({current_start})::date)"
        if compare_to == "previous_year":
            previous_start = f"(({current_start})::date - INTERVAL '1 year')"
            period_label = f"{label} vs the same period a year earlier"
        else:
            # Calendar-aware: Jul-Sep compares with Apr-Jun ("3 mons"), not 92 days back.
            full = f"age(({window_end})::date, ({current_start})::date)"
            previous_start = f"(({current_start})::date - {full})"
            period_label = f"{label} vs the period before"
        previous_end = f"({previous_start} + {elapsed})"
        saved_window, self.window = self.window, None
        where, joins = self._where()
        self.window = saved_window
        bucket = f"CASE WHEN {column} >= {current_start} THEN 'current' ELSE 'previous' END"
        where = [
            *where,
            f"(({column} >= {current_start} AND {column} < {current_end}) OR "
            f"({column} >= {previous_start} AND {column} < {previous_end}))",
        ]
        return where, joins, bucket, period_label

    def _render_period_compare(self) -> BuilderQuery:
        """The total for the selected period against the one before (same elapsed span)."""
        where, joins, bucket, period_label = self._compared_periods()
        m_expr = self.metric.expression.format(alias=self.alias)
        m = self.metric.alias
        sql = f"""WITH bucketed AS (
  SELECT {bucket} AS period_bucket,
         {m_expr} AS {m}
  FROM {self.physical} {self.alias}
  {chr(10).join("  " + j for j in joins).strip()}
  WHERE {" AND ".join(where)}
  GROUP BY {bucket}
), compared AS (
  SELECT COALESCE(MAX({m}) FILTER (WHERE period_bucket = 'current'), 0) AS current_{m},
         COALESCE(MAX({m}) FILTER (WHERE period_bucket = 'previous'), 0) AS previous_{m}
  FROM bucketed
)
SELECT compared.*,
       current_{m} - previous_{m} AS change_{m},
       100.0 * (current_{m} - previous_{m}) / NULLIF(previous_{m}, 0) AS change_pct
FROM compared"""
        query = self._query(sql, self._title(prefix="Period comparison:", suffix=f"({period_label})"))
        query.value_column = f"change_{m}"
        query.overlay_columns = [f"current_{m}", f"previous_{m}"]
        query.notes.append(f"Compares the {period_label}.")
        query.date_label = period_label
        return query

    def _render_growth_contribution(self) -> BuilderQuery:
        if not self.cat_dims:
            return self._render_period_compare()
        dim = self.cat_dims[0]
        where, joins, bucket, period_label = self._compared_periods()
        expr = _dimension_expression(dim)
        m_expr = self.metric.expression.format(alias=self.alias)
        m = self.metric.alias
        sql = f"""WITH bucketed AS (
  SELECT {expr} AS {dim.alias},
         {bucket} AS period_bucket,
         {m_expr} AS {m}
  FROM {self.physical} {self.alias}
  {chr(10).join("  " + j for j in joins).strip()}
  WHERE {" AND ".join(where)}
  GROUP BY {expr}, {bucket}
), compared AS (
  SELECT {dim.alias},
         COALESCE(MAX({m}) FILTER (WHERE period_bucket = 'current'), 0) AS current_{m},
         COALESCE(MAX({m}) FILTER (WHERE period_bucket = 'previous'), 0) AS previous_{m}
  FROM bucketed
  GROUP BY {dim.alias}
)
SELECT compared.*,
       current_{m} - previous_{m} AS change_{m},
       100.0 * (current_{m} - previous_{m}) / NULLIF(previous_{m}, 0) AS change_pct,
       100.0 * (current_{m} - previous_{m}) / NULLIF(SUM(current_{m} - previous_{m}) OVER (), 0)
         AS contribution_to_change_pct
FROM compared
ORDER BY change_{m} {"ASC" if self.spec.order_direction == "asc" else "DESC"}
LIMIT {self.spec.limit}"""
        query = self._query(
            sql, self._title(prefix="Growth contribution:", suffix=f"({period_label})")
        )
        query.value_column = f"change_{m}"
        query.overlay_columns = [f"current_{m}", f"previous_{m}"]
        query.notes.append(f"Compares the {period_label}.")
        query.date_label = period_label
        return query

    def _render_divergence(self) -> BuilderQuery:
        """Values where each metric moved in its stated direction ("revenue up, units down")."""
        dim = self.cat_dims[0]
        others = [m for m in self.sel.extra_metrics if m.fact == self.metric_def.fact]
        directions = list(self.spec.directions)
        if not others or len(directions) < 2:
            raise BuilderCompileError("Divergence needs two metrics from one table and a direction for each")
        second = _metric_spec(
            QuestionPlan(
                industry=self.industry,
                intent="aggregation",
                entity="metric_only",
                metric=others[0].plan_metric,  # type: ignore[arg-type]
            )
        )
        where, joins, bucket, period_label = self._compared_periods()
        expr = _dimension_expression(dim)
        metrics = [self.metric, second]
        selects = ",\n         ".join(
            f"{m.expression.format(alias=self.alias)} AS {m.alias}" for m in metrics
        )
        compared = ",\n         ".join(
            f"COALESCE(MAX({m.alias}) FILTER (WHERE period_bucket = '{b}'), 0) AS {b}_{m.alias}"
            for m in metrics
            for b in ("current", "previous")
        )
        changes = ",\n       ".join(
            f"100.0 * (current_{m.alias} - previous_{m.alias}) / NULLIF(previous_{m.alias}, 0) "
            f"AS {m.alias}_change_pct"
            for m in metrics
        )
        # Up / down: any move that way; flat: within +/-5% (documented band).
        test = {"up": "> 0", "down": "< 0", "flat": "BETWEEN -5 AND 5"}
        conditions = " AND ".join(
            f"100.0 * (current_{m.alias} - previous_{m.alias}) / NULLIF(previous_{m.alias}, 0) "
            f"{test[d]}"
            for m, d in zip(metrics, directions[:2], strict=False)
        )
        first = self.metric.alias
        sql = f"""WITH bucketed AS (
  SELECT {expr} AS {dim.alias},
         {bucket} AS period_bucket,
         {selects}
  FROM {self.physical} {self.alias}
  {chr(10).join("  " + j for j in joins).strip()}
  WHERE {" AND ".join(where)}
  GROUP BY {expr}, {bucket}
), compared AS (
  SELECT {dim.alias},
         {compared}
  FROM bucketed
  GROUP BY {dim.alias}
)
SELECT compared.*,
       {changes}
FROM compared
WHERE {conditions}
ORDER BY {first}_change_pct {"ASC" if directions[0] == "down" else "DESC"}
LIMIT {self.spec.limit}"""
        words = {"up": "rose", "down": "fell", "flat": "held steady"}
        title = (
            f"{self.catalog.metric_label(self.metric_def)} {words[directions[0]]} while "
            f"{self.catalog.metric_label(others[0]).lower()} {words[directions[1]]}, "
            f"by {self.sel.dimensions[0].label.lower()} ({period_label})"
        )
        query = self._query(sql, title)
        query.value_column = f"{first}_change_pct"
        query.overlay_columns = [f"{first}_change_pct", f"{second.alias}_change_pct"]
        query.notes.append(f"Compares the {period_label}.")
        if "flat" in directions[:2]:
            query.notes.append("Steady means within ±5% of the period before.")
        query.date_label = period_label
        return query

    def _render_above_average(self) -> BuilderQuery:
        aggregate, _ = self._aggregate()
        partition = self._share_partition()
        over = f"PARTITION BY {', '.join(partition)}" if partition else ""
        m = self.metric.alias
        sql = f"""WITH base AS (
  {_indent(aggregate)}
), compared AS (
  SELECT base.*,
         AVG({m}) OVER ({over}) AS average_{m}
  FROM base
)
SELECT compared.*,
       100.0 * ({m} - average_{m}) / NULLIF(average_{m}, 0) AS above_average_pct
FROM compared
WHERE {m} > average_{m}
ORDER BY {", ".join([*partition, f"{m} DESC"])}
LIMIT {MAX_ROWS if partition else self.spec.limit}"""
        query = self._query(sql, self._title(prefix="Above-average"))
        query.overlay_columns = [m, f"average_{m}"]
        return query

    def _render_pareto(self) -> BuilderQuery:
        """80/20: cumulative share in descending order; A = first 80%, B = next 15%, C = rest."""
        dim = self.cat_dims[0]
        m = self.metric.alias
        order = f"{m} DESC NULLS LAST, {dim.alias}"
        sql = f"""WITH base AS (
  {_indent(self._aggregate()[0])}
), shares AS (
  SELECT base.*,
         100.0 * {m} / NULLIF(SUM({m}) OVER (), 0) AS {m}_share_pct,
         100.0 * SUM({m}) OVER (ORDER BY {order} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
           / NULLIF(SUM({m}) OVER (), 0) AS cumulative_share_pct
  FROM base
)
SELECT shares.*,
       CASE WHEN cumulative_share_pct - {m}_share_pct < 80 THEN 'A'
            WHEN cumulative_share_pct - {m}_share_pct < 95 THEN 'B'
            ELSE 'C' END AS abc_class
FROM shares
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix="Pareto (ABC) of"))
        query.notes.append(
            "A = the values that make up the first 80% of the total, B = the next 15%, C = the rest."
        )
        return query

    def _render_quartiles(self) -> BuilderQuery:
        dim = self.cat_dims[0]
        m = self.metric.alias
        sql = f"""WITH base AS (
  {_indent(self._aggregate()[0])}
)
SELECT base.*,
       NTILE(4) OVER (ORDER BY {m} DESC NULLS LAST, {dim.alias}) AS quartile,
       100.0 * PERCENT_RANK() OVER (ORDER BY {m} NULLS FIRST) AS percentile_pct
FROM base
ORDER BY {m} DESC NULLS LAST, {dim.alias}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix="Quartiles of"))
        query.notes.append(
            "Quartile 1 is the top 25%. Percentile is the share of values below this one."
        )
        return query

    def _render_outliers(self) -> BuilderQuery:
        dim = self.cat_dims[0]
        m = self.metric.alias
        z = f"({m} - average_{m}) / NULLIF(stddev_{m}, 0)"
        sql = f"""WITH base AS (
  {_indent(self._aggregate()[0])}
), stats AS (
  SELECT base.*,
         AVG({m}) OVER () AS average_{m},
         STDDEV_SAMP({m}) OVER () AS stddev_{m}
  FROM base
)
SELECT stats.*,
       {z} AS z_score,
       CASE WHEN {z} >= 2 THEN 'High outlier'
            WHEN {z} <= -2 THEN 'Low outlier'
            ELSE 'Typical' END AS outlier_flag
FROM stats
ORDER BY ABS({z}) DESC NULLS LAST, {dim.alias}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix="Outliers in"))
        query.value_column = "z_score"
        query.metric_format = "number"
        query.notes.append(
            "z-score = how many standard deviations a value sits from the average; "
            "2 or more either way is flagged as an outlier."
        )
        return query

    def _render_indexed_trend(self) -> BuilderQuery:
        assert self.time_dim is not None
        m = self.metric.alias
        partition = [d.alias for d in self.cat_dims]
        over = (f"PARTITION BY {', '.join(partition)} " if partition else "") + (
            f"ORDER BY {self.time_dim.alias} ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING"
        )
        index = f"index_{m}"
        order = ", ".join([*partition, self.time_dim.alias])
        sql = f"""WITH base AS (
  {_indent(self._aggregate()[0])}
)
SELECT base.*,
       100.0 * {m} / NULLIF(FIRST_VALUE({m}) OVER ({over}), 0) AS {index}
FROM base
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        query = self._query(sql, self._title(prefix="Indexed growth of", suffix="(start = 100)"))
        query.value_column = index
        query.metric_format = "number"
        query.notes.append(
            "Each series is 100 in its first period; 120 means 20% above where it started."
        )
        return query

    # -- variance --

    def _render_actual_vs_target(self) -> BuilderQuery:
        if self.industry is not Industry.AUTOMOTIVE:
            raise BuilderCompileError("Targets are only available for automotive data")
        target_column = TARGET_METRICS[self.metric_def.id]
        tables = _model_tables(self.pack)
        target_physical = str(
            getattr(tables.get("dim_targets"), "physical_name", "automotive.dim_targets")
        )
        carline_physical = str(
            getattr(tables.get("dim_carline"), "physical_name", "automotive.dim_carline")
        )
        complete = f"date_trunc('month', {self.anchor} + INTERVAL '1 day')"

        actual_cols: list[str] = []
        target_cols: list[str] = []
        names: list[str] = []
        for dim in self.sel.dimensions:
            if dim.id == "make":
                actual_cols.append("v.make AS make")
                target_cols.append("t.make AS make")
                names.append("make")
            else:
                grain = dim.id
                if grain == "year":
                    actual_cols.append("EXTRACT(YEAR FROM f.sales_date)::int AS year")
                    target_cols.append("EXTRACT(YEAR FROM t.year_month)::int AS year")
                else:
                    actual_cols.append(f"date_trunc('{grain}', f.sales_date)::date AS {grain}")
                    target_cols.append(f"date_trunc('{grain}', t.year_month)::date AS {grain}")
                names.append(grain)

        actual_where = [f"f.sales_date < {complete}"]
        target_where = [f"t.year_month < {complete}"]
        if self.window is not None:
            if self.window.start:
                actual_where.append(f"f.sales_date >= {self.window.start}")
                target_where.append(f"t.year_month >= date_trunc('month', {self.window.start})")
            if self.window.end:
                actual_where.append(f"f.sales_date < {self.window.end}")
                target_where.append(f"t.year_month < {self.window.end}")
        for filt in self.plan.filters:
            actual_where.append(filter_predicate("v.make", filt))
            target_where.append(filter_predicate("t.make", filt))

        group_a = ", ".join(str(i + 1) for i in range(len(names)))
        actual_metric = (
            "SUM(f.total_sales)" if self.metric_def.id == "revenue" else "SUM(f.order_qty)"
        )
        time_name = next((n for n in names if n != "make"), None)
        order = (
            ", ".join(n for n in (time_name, "make") if n in names)
            if time_name
            else "achievement_pct DESC NULLS LAST"
        )
        sql = f"""WITH actual AS (
  SELECT {", ".join(actual_cols)}, {actual_metric} AS actual
  FROM {self.physical} f
  JOIN {carline_physical} v ON v.carline_id = f.carline_id
  WHERE {" AND ".join(actual_where)}
  GROUP BY {group_a}
), target AS (
  SELECT {", ".join(target_cols)}, SUM(t.{target_column}) AS target
  FROM {target_physical} t
  WHERE {" AND ".join(target_where)}
  GROUP BY {group_a}
)
SELECT {", ".join(names)},
       COALESCE(actual.actual, 0) AS actual,
       target.target AS target,
       COALESCE(actual.actual, 0) - target.target AS variance,
       100.0 * COALESCE(actual.actual, 0) / NULLIF(target.target, 0) AS achievement_pct
FROM actual
FULL OUTER JOIN target USING ({", ".join(names)})
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        metric_label = self.catalog.metric_label(self.metric_def)
        query = self._query(
            sql,
            f"{metric_label}: actual vs target by {' and '.join(d.label for d in self.sel.dimensions)}",
        )
        query.metric_column = "actual"
        query.value_column = "achievement_pct"
        query.overlay_columns = ["actual", "target"]
        query.time_column = time_name
        query.time_grain = time_name
        query.category_columns = ["make"] if "make" in names else []
        query.notes.append(
            "Complete months only, so a month in progress isn't compared with a full-month target."
        )
        return query

    def _render_actual_vs_forecast(self) -> BuilderQuery:
        """Actuals and the monthly forecast, each aggregated on its own before joining.

        Aggregating each fact separately prevents double counting. Actuals stop at the last
        complete month; forecast months after that show the plan with no actual yet.
        """
        if self.industry is not Industry.AUTOMOTIVE:
            raise BuilderCompileError("Forecasts are only available for automotive data")
        forecast_column = FORECAST_METRICS[self.metric_def.id]
        tables = _model_tables(self.pack)

        def physical(name: str) -> str:
            return str(getattr(tables.get(name), "physical_name", f"automotive.{name}"))

        forecast_physical = physical("fact_forecast_monthly")
        carline_physical = physical("dim_carline")
        region_physical = physical("dim_region")
        complete = f"date_trunc('month', {self.anchor} + INTERVAL '1 day')"
        columns = {
            "make": "v.make",
            "model": "v.model",
            "car_type": "v.car_type",
            "engine_type": "v.engine_type",
            "region": "r.region_name",
            "state": "r.state_code",
            "city": "r.city",
        }
        names: list[str] = []
        actual_cols: list[str] = []
        forecast_cols: list[str] = []
        for dim in self.sel.dimensions:
            if dim.id == "year":
                actual_cols.append("EXTRACT(YEAR FROM f.sales_date)::int AS year")
                forecast_cols.append("EXTRACT(YEAR FROM fc.sales_month)::int AS year")
            elif dim.id in {"month", "quarter"}:
                actual_cols.append(f"date_trunc('{dim.id}', f.sales_date)::date AS {dim.id}")
                forecast_cols.append(f"date_trunc('{dim.id}', fc.sales_month)::date AS {dim.id}")
            else:
                expression = columns.get(dim.id)
                if expression is None:
                    raise BuilderCompileError(f"The forecast can't be split by {dim.label}")
                actual_cols.append(f"{expression} AS {dim.id}")
                forecast_cols.append(f"{expression} AS {dim.id}")
            names.append(dim.id)

        actual_where = [f"f.sales_date < {complete}"]
        forecast_where: list[str] = []
        if self.window is not None:
            if self.window.start:
                actual_where.append(f"f.sales_date >= {self.window.start}")
                forecast_where.append(f"fc.sales_month >= date_trunc('month', {self.window.start})")
            if self.window.end:
                actual_where.append(f"f.sales_date < {self.window.end}")
                forecast_where.append(f"fc.sales_month < {self.window.end}")
        for filt in self.plan.filters:
            table, column = filt.column.rsplit(".", 2)[-2:]
            alias = {"dim_carline": "v", "dim_region": "r"}.get(table)
            if alias is None:
                raise BuilderCompileError("The forecast can only be filtered by vehicle or region")
            predicate = filter_predicate(f"{alias}.{column}", filt)
            actual_where.append(predicate)
            forecast_where.append(predicate)

        actual_metric = (
            "SUM(f.total_sales)" if self.metric_def.id == "revenue" else "SUM(f.order_qty)"
        )
        select_actual = ", ".join([*actual_cols, f"{actual_metric} AS actual"])
        select_forecast = ", ".join([*forecast_cols, f"SUM(fc.{forecast_column}) AS forecast"])
        group = f"\n  GROUP BY {', '.join(str(i + 1) for i in range(len(names)))}" if names else ""
        joined = (
            f"FULL OUTER JOIN forecast USING ({', '.join(names)})" if names else "CROSS JOIN forecast"
        )
        time_name = next((n for n in names if n in {"month", "quarter", "year"}), None)
        order = time_name or "forecast DESC NULLS LAST"
        output = ", ".join([*names, ""]) if names else ""
        sql = f"""WITH actual AS (
  SELECT {select_actual}
  FROM {self.physical} f
  JOIN {carline_physical} v ON v.carline_id = f.carline_id
  JOIN {region_physical} r ON r.region_id = f.region_id
  WHERE {" AND ".join(actual_where)}{group}
), forecast AS (
  SELECT {select_forecast}
  FROM {forecast_physical} fc
  JOIN {carline_physical} v ON v.carline_id = fc.carline_id
  JOIN {region_physical} r ON r.region_id = fc.region_id
  {"WHERE " + " AND ".join(forecast_where) if forecast_where else ""}{group}
)
SELECT {output}actual.actual AS actual,
       forecast.forecast AS forecast,
       actual.actual - forecast.forecast AS variance,
       100.0 * actual.actual / NULLIF(forecast.forecast, 0) AS forecast_achievement_pct
FROM actual
{joined}
ORDER BY {order}
LIMIT {MAX_ROWS}"""
        metric_label = self.catalog.metric_label(self.metric_def)
        by = " and ".join(d.label for d in self.sel.dimensions)
        query = self._query(
            sql, f"{metric_label}: actual vs forecast" + (f" by {by}" if by else "")
        )
        query.metric_column = "actual"
        query.value_column = "forecast_achievement_pct"
        query.overlay_columns = ["actual", "forecast"]
        query.time_column = time_name
        query.time_grain = time_name
        query.category_columns = [n for n in names if n != time_name]
        query.notes.append(
            "Actuals cover complete months only; later forecast months show the plan without an actual."
        )
        return query


def driver_sql(
    spec: AnalyticsSpec, catalog: Catalog, *, grain: str, dimension: str
) -> tuple[str, str] | None:
    """Latest complete period vs the one before, per ``dimension``: who moved the total."""
    probe = spec.model_copy(update={"dimensions": [dimension], "analysis": "basic"})
    selection = catalog.resolve(probe)
    if selection.metric is None or not selection.metric.supported or not selection.metric.additive:
        return None
    try:
        compiler = _Compiler(probe, selection, catalog)
    except BuilderCompileError:
        return None
    column = f"{compiler.alias}.{compiler.date_column}"
    end = f"({compiler.anchor} + INTERVAL '1 day')"
    if compiler.window is not None and compiler.window.end:
        end = f"LEAST({compiler.window.end}, {end})"
    current_start = f"(date_trunc('{grain}', {end}) - INTERVAL '1 {grain}')"
    current_end = f"date_trunc('{grain}', {end})"
    previous_start = f"({current_start} - INTERVAL '1 {grain}')"
    saved, compiler.window = compiler.window, None
    where, joins = compiler._where()
    compiler.window = saved
    dim = compiler.dims[0]
    expr = _dimension_expression(dim)
    m_expr = compiler.metric.expression.format(alias=compiler.alias)
    bucket = f"CASE WHEN {column} >= {current_start} THEN 'current' ELSE 'previous' END"
    where = [*where, f"{column} >= {previous_start}", f"{column} < {current_end}"]
    sql = f"""WITH bucketed AS (
  SELECT {expr} AS label, {bucket} AS period_bucket, {m_expr} AS value
  FROM {compiler.physical} {compiler.alias}
  {chr(10).join("  " + j for j in joins).strip()}
  WHERE {" AND ".join(where)}
  GROUP BY {expr}, {bucket}
)
SELECT label,
       COALESCE(MAX(value) FILTER (WHERE period_bucket = 'current'), 0) AS current_value,
       COALESCE(MAX(value) FILTER (WHERE period_bucket = 'previous'), 0) AS previous_value,
       ({current_start})::date AS period_start
FROM bucketed
GROUP BY label
ORDER BY current_value DESC
LIMIT 200"""
    return sql, dim.alias


def _indent(sql: str) -> str:
    return sql.replace("\n", "\n  ")
