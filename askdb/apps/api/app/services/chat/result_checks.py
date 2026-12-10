"""Checks on an answer's rows, said in the answer (never hidden, never "fixed").

The SQL comes from the governed compiler, so the numbers are right for the plan; these
checks catch results that read wrong anyway: a partial first or last period, shares that
add up to more than 100%, items with no earlier value (no % change), and a ranking that
found a single row. Each finding becomes one plain sentence with the answer.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.services.chat.question_understanding import QuestionPlan

_TIME_COLUMNS = ("quarter", "month", "year")
_LABEL = re.compile(r"^(\d{4})-(\d{2})")
_GRAIN_MONTHS = {"month": 1, "quarter": 3, "year": 12}


def _as_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _period_start(label: Any, grain: str) -> date | None:
    """'2026-10' (month/quarter start) or 2026 (year) -> the period's first day."""
    if grain == "year":
        try:
            return date(int(str(label)[:4]), 1, 1)
        except ValueError:
            return None
    match = _LABEL.match(str(label))
    return date(int(match.group(1)), int(match.group(2)), 1) if match else None


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def _partial_periods(
    plan: QuestionPlan | None, columns: list[str], rows: list[dict[str, Any]], as_of: date | None
) -> list[str]:
    grain = next((c for c in _TIME_COLUMNS if c in columns), None)
    if grain is None or as_of is None or not rows:
        return []
    starts = sorted({s for r in rows if (s := _period_start(r.get(grain), grain))})
    if not starts:
        return []
    notes: list[str] = []
    months = _GRAIN_MONTHS[grain]
    last = starts[-1]
    last_end = _add_months(last, months) - timedelta(days=1)
    if last <= as_of < last_end:
        notes.append(
            f"The latest {grain} ({_label(last, grain)}) has data only up to "
            f"{as_of:%d %b %Y}, so it is not complete."
        )
    period = plan.period if plan is not None else None
    if period is not None and period.relative == "last_n_months" and period.count and len(starts) > 1:
        window_start = _add_months(date(as_of.year, as_of.month, 1), -(period.count - 1))
        first = starts[0]
        if first < window_start:
            notes.append(
                f"The first {grain} ({_label(first, grain)}) is counted only from "
                f"{window_start:%d %b %Y}, where the window starts, so it is partial."
            )
    return notes


def _label(day: date, grain: str) -> str:
    if grain == "year":
        return str(day.year)
    if grain == "quarter":
        return f"Q{(day.month - 1) // 3 + 1} {day.year}"
    return f"{day:%b %Y}"


def _share_totals(columns: list[str], rows: list[dict[str, Any]]) -> list[str]:
    share = next((c for c in columns if c.endswith("_share_pct")), None)
    if share is None:
        return []
    grain = next((c for c in _TIME_COLUMNS if c in columns), None)
    totals: dict[Any, float] = defaultdict(float)
    for row in rows:
        value = _num(row.get(share))
        if value is not None:
            totals[row.get(grain) if grain else None] += value
    over = [t for t in totals.values() if t > 100.5]
    if not over:
        return []
    return [
        f"The shares add up to {max(over):.0f}%, more than 100%, so some values may be "
        "counted twice; please check how the question was read."
    ]


def _new_items(columns: list[str], rows: list[dict[str, Any]]) -> list[str]:
    previous = next((c for c in columns if c.startswith("previous_")), None)
    if previous is None:
        return []
    current = "current_" + previous.removeprefix("previous_")
    if current not in columns:
        return []
    new = sum(
        1
        for r in rows
        if (_num(r.get(previous)) or 0.0) == 0.0 and (_num(r.get(current)) or 0.0) > 0.0
    )
    if not new:
        return []
    if len(rows) == 1:
        return ["There was nothing in the earlier period, so there is no % change to show."]
    return [
        f"{new} of the {len(rows)} shown had nothing in the earlier period (new), so they have "
        "no % change."
    ]


def _single_ranking(plan: QuestionPlan | None, rows: list[dict[str, Any]]) -> list[str]:
    if plan is None or plan.intent != "ranking" or plan.limit <= 1 or len(rows) != 1:
        return []
    return ["Only one item matched, so there is nothing to rank it against."]


def result_checks(
    plan: QuestionPlan | None,
    columns: list[str],
    rows: list[dict[str, Any]],
    data_as_of: str | None,
) -> list[str]:
    """Plain-language notes about the result that the reader should know."""
    if not rows:
        return []
    as_of = _as_date(data_as_of)
    return [
        *_partial_periods(plan, columns, rows, as_of),
        *_share_totals(columns, rows),
        *_new_items(columns, rows),
        *_single_ranking(plan, rows),
    ]
