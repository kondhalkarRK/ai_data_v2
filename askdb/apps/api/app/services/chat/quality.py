"""Chat quality from real usage (learning loop, Phase 7).

One report per industry and window: how questions were handled (answered, clarified, AI-written
SQL, failed), what users rated, how fast answers were, and a review list of what went wrong.
Each review item carries a ready-to-paste entry for the pack's ``verified_questions.yaml``.
Computed from query history and ratings; nothing new is stored.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Industry
from app.models import ChatRating, QueryHistory
from app.services.chat.chat_vocabulary import normalize

_MAX_ROWS = 5000
_NON_DATA = frozenset(
    {
        "general_chat", "general_knowledge", "app_help", "out_of_bounds", "out_of_scope_live",
        "unsupported", "knowledge", "documents_disabled", "documents_unavailable", "denied",
    }
)


def _outcome(row: QueryHistory) -> str:
    path = str((row.trust_breakdown or {}).get("path") or "")
    if row.status == "cancelled":
        return "cancelled"
    if row.status not in {"completed", "cancelled"} or path in {"recovery", "error"}:
        return "failed"
    if path in _NON_DATA:
        return "non_data"
    if path == "clarification":
        return "clarified"
    if not row.sql_text:
        return "failed"
    return "ai_sql" if path == "semantic_llm" else "governed"


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(pct * (len(ordered) - 1))))]


def _share(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


def verified_entry(question: str) -> str:
    """A ``verified_questions.yaml`` entry to fill in with the correct reading."""
    text = " ".join(question.split()).replace('"', "'")
    return f'  - question: "{text}"\n    reads_as: ""  # how it should be read'


def locked_entry(question: str, plan: dict[str, Any]) -> str:
    """A ``verified_questions.yaml`` entry that locks a confirmed plan for this question."""
    text = " ".join(question.split()).replace('"', "'")
    keep = {k: v for k, v in plan.items() if k not in {"resultDimension", "resultValues"}}
    body = yaml.safe_dump({"plan": keep}, sort_keys=True, allow_unicode=True, width=120)
    indented = "\n".join(f"    {line}" for line in body.rstrip().splitlines())
    return f'  - question: "{text}"\n{indented}'


async def quality_report(session: AsyncSession, industry: Industry, *, days: int = 7) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = (
        await session.execute(
            select(QueryHistory, ChatRating)
            .outerjoin(ChatRating, ChatRating.response_id == QueryHistory.id)
            .where(QueryHistory.industry == industry.value, QueryHistory.created_at >= since)
            .order_by(QueryHistory.created_at.desc())
            .limit(_MAX_ROWS)
        )
    ).all()

    outcomes: Counter[str] = Counter()
    engines: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    ratings: Counter[str] = Counter()
    clarified: Counter[str] = Counter()
    examples: dict[str, str] = {}
    latencies: list[int] = []
    verified_used = 0
    review: list[dict[str, Any]] = []
    seen: set[Any] = set()
    lock_candidates: list[dict[str, Any]] = []
    lock_seen: set[str] = set()

    for history, rating in rows:
        if history.id not in seen:  # several users may rate one answer; count it once
            seen.add(history.id)
            outcome = _outcome(history)
            outcomes[outcome] += 1
            breakdown = history.trust_breakdown or {}
            if outcome in {"governed", "ai_sql"}:
                engines[str(breakdown.get("engine") or "not recorded")] += 1  # older rows
                if history.latency_ms is not None:
                    latencies.append(history.latency_ms)
            if breakdown.get("verified"):
                verified_used += 1
            if outcome == "clarified":
                key = normalize(history.question)
                clarified[key] += 1
                examples.setdefault(key, history.question)
        if rating is None:
            continue
        ratings[rating.rating] += 1
        if rating.rating == "up":
            # Confirmed answers that aren't locked yet: lock their plan so they never drift.
            breakdown = history.trust_breakdown or {}
            plan = breakdown.get("queryState")
            key = normalize(history.question)
            if (
                isinstance(plan, dict)
                and plan.get("metric")
                and history.sql_text
                and not breakdown.get("verified")
                and key not in lock_seen
                and len(lock_candidates) < 50
            ):
                lock_seen.add(key)
                lock_candidates.append(
                    {
                        "responseId": str(history.id),
                        "question": history.question,
                        "readAs": breakdown.get("readAs"),
                        "aiPlanned": bool((breakdown.get("aiPlan") or {}).get("status") == "planned"),
                        "plan": plan,
                        "lockedEntry": locked_entry(history.question, plan),
                    }
                )
            continue
        if rating.rating != "down":
            continue
        reasons[rating.reason or "unspecified"] += 1
        if len(review) < 50:
            breakdown = history.trust_breakdown or {}
            review.append(
                {
                    "responseId": str(history.id),
                    "askedAt": history.created_at.isoformat() if history.created_at else None,
                    "question": history.question,
                    "readAs": breakdown.get("readAs"),
                    "reason": rating.reason,
                    "note": rating.note,
                    "outcome": _outcome(history),
                    "engine": breakdown.get("engine"),
                    "plan": breakdown.get("queryState"),
                    "sql": (history.sql_text or "")[:2000] or None,
                    "verifiedEntry": verified_entry(history.question),
                }
            )

    data = outcomes["governed"] + outcomes["ai_sql"] + outcomes["clarified"] + outcomes["failed"]
    answered = outcomes["governed"] + outcomes["ai_sql"]
    rated = ratings["up"] + ratings["down"]
    repeated = [
        {
            "question": examples[key],
            "times": count,
            "verifiedEntry": verified_entry(examples[key]),
        }
        for key, count in clarified.most_common(10)
        if count >= 2
    ]
    return {
        "industry": industry.value,
        "days": days,
        "from": since.isoformat(),
        "questions": sum(outcomes.values()),
        "outcomes": dict(outcomes),
        "rates": {
            # Of data questions: answered from governed SQL, by AI-written SQL, asked back, failed.
            "answeredPct": _share(answered, data),
            "governedPct": _share(outcomes["governed"], data),
            "aiSqlPct": _share(outcomes["ai_sql"], data),
            "clarifiedPct": _share(outcomes["clarified"], data),
            "failedPct": _share(outcomes["failed"], data),
            # Of rated answers: thumbs up.
            "approvalPct": _share(ratings["up"], rated),
        },
        "engines": dict(engines),
        "verifiedUsed": verified_used,
        "ratings": {"up": ratings["up"], "down": ratings["down"], "downReasons": dict(reasons)},
        "latencyMs": {"p50": _percentile(latencies, 0.5), "p95": _percentile(latencies, 0.95)},
        "review": review,
        "repeatedClarifications": repeated,
        # Thumbs-up answers: paste the entry into verified_questions.yaml to lock the plan.
        "lockCandidates": lock_candidates,
        "truncated": len(rows) >= _MAX_ROWS,
    }
