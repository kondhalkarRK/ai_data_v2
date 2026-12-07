#!/usr/bin/env python
"""Live AI Chat accuracy check: golden questions graded on executed results.

Sends each question in ``apps/api/tests/golden/automotive_chat.yaml`` to a running API
(``/api/v1/chat/ask-sync``), runs the case's reference SQL on the read-only analytics
connection, and checks that the chat returned the same numbers.

Usage (API running locally with AUTH_BYPASS=true):
    apps/api/.venv/Scripts/python.exe scripts/chat_golden_eval.py
    ... --api http://127.0.0.1:8000 --only growth,variance --report out.json

Nothing is written to the database. The engine used for each answer (v1/v2) is reported,
so the same run under CHAT_ENGINE=v1, shadow and v2 can be compared.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "apps" / "api"
sys.path.insert(0, str(API_ROOT))

from app.core.config import get_settings  # noqa: E402

GOLDEN = API_ROOT / "tests" / "golden" / "automotive_chat.yaml"
TOLERANCE = 0.005  # 0.5% relative, absorbs float rounding only


@dataclass
class Outcome:
    id: str
    group: str
    question: str
    passed: bool
    reason: str
    engine: str = ""
    analysis: str = ""
    ms: int = 0
    rows: int = 0
    answer: str = ""
    sql: str = ""
    ai: bool = False
    details: dict[str, Any] = field(default_factory=dict)


# --- talking to the API ------------------------------------------------------------


def ask(client: httpx.Client, api: str, question: str, conversation: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {"question": question}
    if conversation:
        body["conversation_id"] = conversation
    started = time.perf_counter()
    response = client.post(f"{api}/api/v1/chat/ask-sync", json=body)
    ms = int((time.perf_counter() - started) * 1000)
    response.raise_for_status()
    out: dict[str, Any] = {
        "ms": ms, "rows": None, "sql": "", "answer": "", "engine": "", "ai": False
    }
    for event in response.json().get("events") or []:
        name = event.get("event") or event.get("type") or event.get("name")
        data = event.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                continue
        if not isinstance(data, dict):
            continue
        if name == "rows":
            out["rows"] = data.get("rows") or []
        if name == "sql" and isinstance(data.get("sql"), str):
            out["sql"] = data["sql"]
        if name == "stage" and data.get("stage") == "ai_plan":
            out["ai"] = True
        if name == "stage" and data.get("stage") == "engine":
            out["engine"] = str(data.get("used") or "")
            out["analysis"] = str(data.get("analysis") or "")
        if name == "meta":
            insights = data.get("insights") or {}
            if isinstance(insights, dict) and insights.get("executive"):
                out["answer"] = str(insights["executive"])
        if name in {"clarification", "error"} and not out["answer"]:
            out["answer"] = str(data.get("message") or data.get("question") or "")
            out["kind"] = name
        for key in ("conversationId", "conversation_id"):
            if data.get(key):
                out["conversation"] = str(data[key])
    return out


# --- grading ---------------------------------------------------------------------------


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip()):
        return float(value)
    return None


def _key(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}(-\d{2}.*)?", text):
        return text[:7]  # months and quarters compare as YYYY-MM
    return text.casefold()


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(abs(b) * TOLERANCE, 0.5)


def grade(
    truth: list[tuple[Any, ...]], rows: list[dict[str, Any]], ordered: bool
) -> tuple[bool, str]:
    if not rows:
        return False, "no rows returned"
    if len(truth) == 1 and len(truth[0]) == 1:
        expected = _number(truth[0][0])
        if expected is None:
            return False, "reference returned no value"
        candidates = [n for row in rows[:1] for v in row.values() if (n := _number(v)) is not None]
        if any(_close(n, expected) for n in candidates):
            return True, "total matches"
        return False, f"expected {expected:,.2f}; first row has {candidates[:4]}"

    def row_keys(row: dict[str, Any]) -> set[str]:
        return {_key(v) for v in row.values() if _number(v) is None and v is not None} | {
            _key(int(n)) for v in row.values() if (n := _number(v)) is not None and 1900 < n < 2100
        }

    found = 0
    missing: list[str] = []
    first_match_index: int | None = None
    for index, truth_row in enumerate(truth):
        *keys, value = truth_row
        expected = _number(value)
        wanted = {_key(k) for k in keys if k is not None}
        hit = None
        for position, row in enumerate(rows):
            if not wanted <= row_keys(row):
                continue
            numbers = [n for v in row.values() if (n := _number(v)) is not None]
            if expected is None or any(_close(n, expected) for n in numbers):
                hit = position
                break
        if hit is None:
            missing.append("/".join(str(k) for k in keys))
        else:
            found += 1
            if index == 0:
                first_match_index = hit
    share = found / len(truth)
    if ordered and first_match_index != 0:
        return (
            False,
            f"order: expected {truth[0][0]!r} first, found at position {first_match_index}",
        )
    if share >= 0.95:
        return True, f"{found}/{len(truth)} rows match"
    return False, f"{found}/{len(truth)} rows match; missing {missing[:4]}"


# --- run ---------------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--only", default="", help="comma-separated groups or case ids")
    parser.add_argument("--report", default="", help="write the full result as JSON here")
    parser.add_argument(
        "--cases", default=str(GOLDEN), help="case file (default: the golden set)"
    )
    parser.add_argument(
        "--pause", type=float, default=0.0, help="seconds between questions (LLM rate limits)"
    )
    args = parser.parse_args()

    cases = yaml.safe_load(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    only = {item.strip() for item in args.only.split(",") if item.strip()}
    if only:
        wanted = {c["id"] for c in cases if c["id"] in only or c["group"] in only}
        # keep the cases a follow-up depends on
        for c in cases:
            if c["id"] in wanted and c.get("after"):
                wanted.add(c["after"])
        cases = [c for c in cases if c["id"] in wanted]

    settings = get_settings()
    dsn = str(settings.automotive_database_url).replace("postgresql+psycopg://", "postgresql://")
    conversations: dict[str, str] = {}
    outcomes: list[Outcome] = []
    with psycopg.connect(dsn, connect_timeout=10) as db, httpx.Client(timeout=120) as client:
        db.read_only = True
        for case in cases:
            if args.pause and outcomes:
                time.sleep(args.pause)
            conversation =conversations.get(case["after"]) if case.get("after") else None
            try:
                result = ask(client, args.api, case["question"], conversation)
            except httpx.HTTPError as exc:
                outcomes.append(
                    Outcome(case["id"], case["group"], case["question"], False, f"API error: {exc}")
                )
                continue
            if result.get("conversation"):
                conversations[case["id"]] = result["conversation"]
            rows = result["rows"] or []
            outcome = Outcome(
                id=case["id"],
                group=case["group"],
                question=case["question"],
                passed=False,
                reason="",
                engine=result["engine"],
                analysis=result.get("analysis", ""),
                ms=result["ms"],
                rows=len(rows),
                answer=result["answer"][:300],
                sql=" ".join(result["sql"].split())[:600],
                ai=bool(result.get("ai")),
            )
            if case.get("expect") == "clarify":
                # Unknown names / unanswerable asks: asking back is right, a number is wrong.
                outcome.passed = result.get("kind") == "clarification" or (
                    not result["sql"] and bool(result["answer"])
                )
                outcome.reason = (
                    "asked back / declined" if outcome.passed else "answered with SQL instead"
                )
            elif case.get("no_sql"):
                # Small talk is answered, not asked back ("I found more than one way...").
                asked_back = result.get("kind") == "clarification"
                outcome.passed = not result["sql"] and bool(result["answer"]) and not asked_back
                outcome.reason = (
                    "answered without SQL"
                    if outcome.passed
                    else "asked back instead of answering"
                    if asked_back
                    else "ran SQL or gave no answer"
                )
            else:
                with db.cursor() as cur:
                    cur.execute(case["truth"])
                    truth = list(cur.fetchall())
                db.rollback()
                if result.get("kind") == "clarification":
                    outcome.reason = "asked for clarification"
                else:
                    outcome.passed, outcome.reason = grade(truth, rows, bool(case.get("ordered")))
                outcome.details = {
                    "truth_rows": len(truth),
                    "truth_first": [str(v) for v in truth[0]] if truth else [],
                }
            outcomes.append(outcome)
            mark = "PASS" if outcome.passed else "FAIL"
            engine = (outcome.engine or "-") + ("+ai" if outcome.ai else "")
            print(f"{mark}  {outcome.id:<28} {engine:<6} {outcome.ms:>6} ms  {outcome.reason}")
            if not outcome.passed and outcome.answer:
                print(f"      answer: {outcome.answer[:200]}")
            sys.stdout.flush()

    groups: dict[str, list[bool]] = {}
    for outcome in outcomes:
        groups.setdefault(outcome.group, []).append(outcome.passed)
    total = sum(o.passed for o in outcomes)
    print(f"\n{total}/{len(outcomes)} passed")
    timed = sorted(o.ms for o in outcomes if o.ms)
    if timed:
        p50, p95 = timed[len(timed) // 2], timed[int(len(timed) * 0.95) - 1]
        print(
            f"  latency p50 {p50} ms, p95 {p95} ms;"
            f" AI planner used on {sum(o.ai for o in outcomes)}"
        )
    for group, results in groups.items():
        print(f"  {group:<12} {sum(results)}/{len(results)}")
    if args.report:
        Path(args.report).write_text(
            json.dumps([asdict(o) for o in outcomes], indent=2, default=str), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
