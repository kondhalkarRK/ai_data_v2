"""SQL helpers for interactive NLQ safety and profiling."""

from __future__ import annotations

import re

# Only the statement's own (outermost, trailing) LIMIT counts. A LIMIT inside a CTE or
# subquery is part of the business logic ("top 50 dealers, then aggregate") and is never
# changed.
_TRAILING_LIMIT_RE = re.compile(
    r"\blimit\s+(\d+)(\s+offset\s+\d+)?\s*$",
    re.IGNORECASE,
)


def ensure_result_limit(sql: str, limit: int) -> str:
    """Cap result size; never remove an existing stricter LIMIT."""
    cleaned = (sql or "").strip().rstrip(";").rstrip()
    if not cleaned:
        return cleaned
    match = _TRAILING_LIMIT_RE.search(cleaned)
    if match:
        if int(match.group(1)) <= limit:
            return cleaned
        offset = match.group(2) or ""
        return f"{cleaned[: match.start()]}LIMIT {limit}{offset}"
    return f"{cleaned}\nLIMIT {limit}"


def has_stricter_limit(sql: str, limit: int) -> bool:
    """True when the statement keeps fewer rows than ``limit`` on purpose (a Top-N answer)."""
    kept = trailing_limit(sql)
    return kept is not None and kept < limit


def trailing_limit(sql: str) -> int | None:
    """The statement's own final LIMIT, if it has one."""
    match = _TRAILING_LIMIT_RE.search((sql or "").strip().rstrip(";").rstrip())
    return int(match.group(1)) if match else None
