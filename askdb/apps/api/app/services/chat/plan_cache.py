"""Plan cache: reuse the AI's earlier reading of the exact same question.

The answer cache keeps rows and is dropped when the data refreshes; a reading does not go
stale with the data ("revenue this month by region" means the same thing every day; periods
are stored relative, so they move with the date). So a question asked again on a later day
reruns its SQL on fresh data with the earlier plan, and no AI call.

Readings come from query history (shared by every API worker, kept across restarts, no new
table). One is reused only when it was:
- read by the AI (or reused from such a reading) and answered with governed SQL,
- a standalone question (not a follow-up), in one step, with nothing left unanswered,
- made under the same semantic pack and prompt version (``plan_stamp``),
- not rated thumbs-down, and newer than ``CHAT_PLAN_CACHE_DAYS``.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import APP_ROOT, Industry
from app.models import ChatRating, QueryHistory
from app.services.chat.ai_plan import AI_PLAN_VERSION
from app.services.chat.query_cache import normalize_question

logger = logging.getLogger(__name__)

_CANDIDATES = 20


def plan_stamp(industry: Industry, packs_dir: str | None = None) -> str:
    """Changes whenever the pack files or the AI prompt version change."""
    root = Path(packs_dir) if packs_dir else APP_ROOT / "semantic" / "packs"
    files = sorted((root / industry.value).glob("*.yaml"))
    stats: list[tuple[str, int, int]] = []
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        stats.append((str(path), stat.st_mtime_ns, stat.st_size))
    return _stamp(tuple(stats))


@lru_cache(maxsize=16)
def _stamp(files: tuple[tuple[str, int, int], ...]) -> str:
    digest = hashlib.sha256(AI_PLAN_VERSION.encode())
    for name, _mtime, _size in files:
        try:
            digest.update(Path(name).name.encode())
            digest.update(Path(name).read_bytes())
        except OSError:
            continue
    return digest.hexdigest()[:16]


async def cached_plan(
    session: AsyncSession,
    industry: Industry,
    question: str,
    *,
    stamp: str,
    days: int,
) -> dict[str, Any] | None:
    """The latest reusable plan for this exact question (case, spaces, end marks ignored)."""
    if days <= 0:
        return None
    wanted = normalize_question(question)
    if not wanted:
        return None
    since = datetime.now(UTC) - timedelta(days=days)
    prefix = wanted[:60]
    rows = (
        await session.execute(
            select(QueryHistory)
            .where(
                QueryHistory.industry == industry.value,
                QueryHistory.created_at >= since,
                QueryHistory.status == "completed",
                QueryHistory.sql_text.is_not(None),
                QueryHistory.question.ilike(f"%{_escape_like(prefix)}%", escape="\\"),
            )
            .order_by(QueryHistory.created_at.desc())
            .limit(_CANDIDATES)
        )
    ).scalars().all()
    for row in rows:
        if normalize_question(row.question) != wanted:
            continue
        breakdown = row.trust_breakdown or {}
        plan = breakdown.get("queryState")
        if (
            breakdown.get("planReusable")
            and breakdown.get("planStamp") == stamp
            and isinstance(plan, dict)
            and plan.get("metric")
        ):
            if await _rated_down(session, row.id):
                continue
            return plan
    return None


async def _rated_down(session: AsyncSession, response_id: Any) -> bool:
    rating = (
        await session.execute(
            select(ChatRating.response_id).where(
                ChatRating.response_id == response_id, ChatRating.rating == "down"
            ).limit(1)
        )
    ).first()
    return rating is not None


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
