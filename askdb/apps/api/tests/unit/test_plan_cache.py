"""Plan cache: an earlier AI reading of the exact same question is reused (no AI call)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Industry
from app.models import ChatRating, QueryHistory
from app.models.enums import Role
from app.models.user import User
from app.services.chat.plan_cache import cached_plan, plan_stamp

A = Industry.AUTOMOTIVE
PLAN = {"metric": "revenue", "dimensions": ["region"], "period": {"relative": "this_month"}}
Q = "Revenue this month by region"


async def _user(session: AsyncSession) -> User:
    user = User(
        id=uuid.uuid4(),
        username=str(uuid.uuid4()),
        email="plan@example.com",
        email_normalized="plan@example.com",
        full_name="Plan",
        password_hash="unused",
        role=Role.ADMIN,
        default_industry=A,
    )
    session.add(user)
    await session.flush()
    return user


async def _row(
    session: AsyncSession,
    user: User,
    *,
    question: str = Q,
    stamp: str = "s1",
    reusable: bool = True,
    days_ago: int = 1,
) -> QueryHistory:
    row = QueryHistory(
        id=uuid.uuid4(),
        user_id=user.id,
        industry=A.value,
        question=question,
        sql_text="SELECT 1",
        status="completed",
        trust_breakdown={"queryState": PLAN, "planStamp": stamp, "planReusable": reusable},
        created_at=datetime.now(UTC) - timedelta(days=days_ago),
    )
    session.add(row)
    await session.flush()
    return row


async def test_same_question_reuses_the_reading(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _row(db_session, user)
    # Case, spaces and the end mark don't matter.
    found = await cached_plan(
        db_session, A, "  revenue THIS month by region? ", stamp="s1", days=30
    )
    assert found == PLAN


async def test_not_reused_when_it_should_not_be(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    await _row(db_session, user, stamp="old")  # pack or prompt changed since
    await _row(db_session, user, question="Revenue last month by region")
    await _row(db_session, user, reusable=False)  # follow-up, two steps, AI SQL ...
    await _row(db_session, user, days_ago=40)  # too old
    assert await cached_plan(db_session, A, Q, stamp="s1", days=30) is None
    assert await cached_plan(db_session, A, Q, stamp="s1", days=0) is None  # switched off


async def test_thumbs_down_reading_is_not_reused(db_session: AsyncSession) -> None:
    user = await _user(db_session)
    row = await _row(db_session, user)
    db_session.add(
        ChatRating(user_id=user.id, response_id=row.id, rating="down")
    )
    await db_session.flush()
    assert await cached_plan(db_session, A, Q, stamp="s1", days=30) is None


def test_stamp_changes_with_the_pack(tmp_path: Path) -> None:
    pack = tmp_path / "automotive"
    pack.mkdir()
    (pack / "business_glossary.yaml").write_text("terms: {}\n", encoding="utf-8")
    first = plan_stamp(A, packs_dir=str(tmp_path))
    assert plan_stamp(A, packs_dir=str(tmp_path)) == first
    (pack / "business_glossary.yaml").write_text("terms: {Revenue: {}}\n", encoding="utf-8")
    assert plan_stamp(A, packs_dir=str(tmp_path)) != first
