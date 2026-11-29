"""Actual HTTP/service/state/compiler tests with an in-memory warehouse.

Legacy routing uses the real planner. Typed provider replies are explicit fixtures;
this is not live provider/PostgreSQL or unseen English-language acceptance.
"""
# ruff: noqa: F811

import json
import uuid
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api import deps
from app.api.routes.chat import _sse_events_from_frames
from app.core.config import Industry
from app.models import Role
from app.services.chat import request_runtime
from app.services.chat import service as chat_service
from app.services.chat.request_context import RequestPrincipal, ScopedCatalog
from app.services.chat.value_dictionary import BusinessValue, ValueDictionarySnapshot
from app.services.security.region_scope import RegionScope
from tests.test_chat_request_preview import preview_api  # noqa: F401
from tests.unit.test_analytical_execution import adapted
from tests.unit.test_request_compiler import fixture  # noqa: F401


class Warehouse:
    def __init__(self, db):
        self.db, self.statements = db, []

    async def rollback(self):
        pass

    async def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        self.statements.append(sql)
        if sql.startswith("SET "):
            return None
        if sql == "SHOW transaction_read_only":
            return SimpleNamespace(scalar_one=lambda: "on")
        if sql.startswith("EXPLAIN "):
            return SimpleNamespace(fetchall=lambda: [("Fixture SQL plan",)])
        cursor = self.db.execute(adapted(sql))
        rows = [dict(r) for r in cursor]
        return SimpleNamespace(
            mappings=lambda: SimpleNamespace(all=lambda: rows),
            keys=lambda: [c[0] for c in cursor.description],
            fetchall=lambda: [tuple(r.values()) for r in rows],
            scalar=lambda: next(iter(rows[0].values())) if rows else None,
        )


@pytest.fixture
def connected(preview_api, fixture, monkeypatch):
    e = preview_api
    _pack, _, _, db = fixture
    warehouse = Warehouse(db)
    e.app.dependency_overrides[deps.get_optional_scoped_analytics] = lambda: warehouse
    snapshot = ValueDictionarySnapshot(
        Industry.AUTOMOTIVE,
        tuple(
            BusinessValue(domain, "automotive." + field, value)
            for domain, field, value in [
                ("Make", "dim_carline.make", "Toyota"),
                ("Make", "dim_carline.make", "Tata"),
                ("Model", "dim_carline.model", "A"),
                ("Model", "dim_carline.model", "B"),
                ("Region", "dim_region.region_name", "West"),
                ("Region", "dim_region.region_name", "South"),
            ]
        ),
    )
    principal = RequestPrincipal(e.user.id, RegionScope.all_regions(e.user), Industry.AUTOMOTIVE)
    catalog = ScopedCatalog(principal.binding, snapshot)
    monkeypatch.setattr(chat_service, "get_value_dictionary", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(
        request_runtime, "scoped_catalog", AsyncMock(return_value=(catalog, date(2026, 3, 5)))
    )
    monkeypatch.setattr(chat_service, "llm_configured", lambda _: False)
    e.settings.chat_router_enabled = True
    e.settings.chat_typed_execution_enabled = False
    return e, warehouse, db


async def ask(e, endpoint, question, conversation=None):
    response = await e.client.post(
        f"/api/v1/chat/{endpoint}", json={"question": question, "conversationId": conversation}
    )
    assert response.status_code == 200, response.text
    events = (
        response.json()["events"]
        if endpoint == "ask-sync"
        else _sse_events_from_frames(response.text.split("\n\n"))
    )
    text = "".join(x["data"].get("token", "") for x in events if x["event"] == "token")
    done = next(x["data"] for x in events if x["event"] == "done")
    # Legacy emits early provenance and then final result metadata. The browser
    # replaces metadata on each frame, so inspect the LAST frame here too.
    meta = [item["data"] for item in events if item["event"] == "meta"][-1]
    return events, text, done.get("conversationId", conversation), meta


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
async def test_legacy_unsupported_then_definition_then_real_data(connected, endpoint):
    e, warehouse, db = connected
    events, text, conversation, _ = await ask(e, endpoint, "Show net profit margin for 2026")
    assert "cost" in text.lower() and not any(x["event"] == "sql" for x in events)
    from app.models import Conversation

    stored = await e.session.get(Conversation, uuid.UUID(conversation))
    assert not stored.session_memory.get("pending")
    before = len(warehouse.statements)
    events, text, conversation, meta = await ask(
        e,
        endpoint,
        "Which month in the last 12 months had the lowest revenue, "
        "and which region and model contributed most to that dip?",
        conversation,
    )
    assert meta["responseKind"] == "unavailable"
    assert "linked analysis" in text and "profit" not in text.lower()
    assert not any(x["event"] == "sql" for x in events)
    for question in ["How is revenue defined?", "What does ASP mean?", "Define units sold"]:
        events, text, conversation, meta = await ask(e, endpoint, question, conversation)
        assert meta["responseKind"] == "definition"
        assert "approved" in text.lower() and not any(
            x["event"] in {"sql", "rows", "chart"} for x in events
        )
    assert len(warehouse.statements) == before
    events, text, _, meta = await ask(e, endpoint, "Total revenue in January 2026", conversation)
    assert not any(x["event"] == "error" for x in events), events
    assert meta["responseKind"] == "data", (meta, text)
    rows = next(x["data"]["rows"] for x in events if x["event"] == "rows")
    reference = dict(
        db.execute(
            "SELECT strftime('%Y-%m',sales_date) month, SUM(total_sales) revenue, "
            "SUM(order_qty) units_sold FROM automotive.fact_sales "
            "WHERE sales_date>='2026-01-01' AND sales_date<'2026-02-01' GROUP BY 1"
        ).fetchone()
    )
    assert rows == [reference]
    assert "profit" not in text.lower()


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
async def test_typed_data_definition_and_period_followup(connected, endpoint):
    e, _, db = connected
    e.settings.chat_typed_execution_enabled = True
    decision = {
        "outcome": "analytics",
        "summary": "Revenue and units January",
        "measures": [{"id": "revenue"}, {"id": "units_sold"}],
        "period": {"label": "January 2026", "start": "2026-01-01", "end_exclusive": "2026-02-01"},
    }
    e.llm.return_value.content = json.dumps(decision)
    events, _, conversation, meta = await ask(e, endpoint, "Total revenue and units January 2026")
    assert meta["responseKind"] == "data"
    # Intentionally incorrect model proposal: it tries to reuse the analysis.
    # The server must still return the approved definition with no analytical SQL.
    e.llm.return_value.content = json.dumps(decision)
    events, text, conversation, meta = await ask(
        e, endpoint, "How is revenue defined?", conversation
    )
    assert meta["responseKind"] == "definition" and "revenue" in text.lower()
    assert not any(x["event"] in {"sql", "rows", "chart"} for x in events)
    e.llm.return_value.content = json.dumps(
        {
            "outcome": "analytics",
            "summary": "Same measures February",
            "followup": True,
            "changed_fields": ["period"],
            "period": {
                "label": "February 2026",
                "start": "2026-02-01",
                "end_exclusive": "2026-03-01",
            },
        }
    )
    events, text, _, meta = await ask(e, endpoint, "Now February 2026", conversation)
    assert meta["responseKind"] == "data", (meta, text)
    rows = next(x["data"]["rows"] for x in events if x["event"] == "rows")
    reference = dict(
        db.execute(
            "SELECT SUM(total_sales) revenue,SUM(order_qty) units_sold "
            "FROM automotive.fact_sales WHERE sales_date>='2026-02-01' AND sales_date<'2026-03-01'"
        ).fetchone()
    )
    assert rows == [reference]
    assert e.llm.await_count == 2  # The approved definition is local, not a model call.


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
@pytest.mark.parametrize("shape", ["multi_join", "exclusion", "zero", "empty"])
async def test_typed_full_request_matches_executed_reference(connected, endpoint, shape):
    """Check semantics through the HTTP boundary, not just a compiler unit test."""
    e, _, db = connected
    e.settings.chat_typed_execution_enabled = True
    decision = {
        "outcome": "analytics",
        "summary": "Verified fixture request",
        "measures": [{"id": "revenue"}, {"id": "units_sold"}],
        "period": {"label": "January 2026", "start": "2026-01-01", "end_exclusive": "2026-02-01"},
    }
    if shape == "multi_join":
        question = "Revenue and units by dealer, region and model in January 2026"
        decision["group_by"] = [
            "dim_dealer.dealer_name", "dim_region.region_name", "dim_carline.model"
        ]
        reference_sql = (
            "SELECT d.dealer_name,r.region_name,c.model,SUM(f.total_sales) revenue,"
            "SUM(f.order_qty) units_sold FROM automotive.fact_sales f "
            "JOIN automotive.dim_dealer d ON d.dealer_id=f.dealer_id "
            "JOIN automotive.dim_region r ON r.region_id=f.region_id "
            "JOIN automotive.dim_carline c ON c.carline_id=f.carline_id "
            "WHERE f.sales_date>='2026-01-01' AND f.sales_date<'2026-02-01' "
            "GROUP BY d.dealer_name,r.region_name,c.model"
        )
    elif shape == "exclusion":
        question = "Revenue and units excluding Tata in January 2026"
        decision["filters"] = [{"field": "dim_carline.make", "operator": "ne", "values": ["Tata"]}]
        reference_sql = (
            "SELECT SUM(f.total_sales) revenue,SUM(f.order_qty) units_sold "
            "FROM automotive.fact_sales f "
            "JOIN automotive.dim_carline c ON c.carline_id=f.carline_id "
            "WHERE c.make<>'Tata' AND f.sales_date>='2026-01-01' AND f.sales_date<'2026-02-01'"
        )
    else:
        start, end = (
            ("2026-03-01", "2026-04-01") if shape == "zero" else ("2027-01-01", "2027-02-01")
        )
        question = "Revenue and units in " + ("March 2026" if shape == "zero" else "January 2027")
        decision["period"] = {"label": question, "start": start, "end_exclusive": end}
        reference_sql = (
            "SELECT SUM(total_sales) revenue,SUM(order_qty) units_sold "
            "FROM automotive.fact_sales WHERE sales_date>=? AND sales_date<? HAVING COUNT(*)>0"
        )
    expected = [
        dict(row) for row in db.execute(
            reference_sql, (start, end) if shape in {"zero", "empty"} else ()
        )
    ]
    e.llm.return_value.content = json.dumps(decision)
    events, text, _, meta = await ask(e, endpoint, question)
    assert not any(x["event"] == "error" for x in events), events
    sql = next(x["data"]["sql"] for x in events if x["event"] == "sql")
    rows = next(x["data"]["rows"] for x in events if x["event"] == "rows")
    assert sorted(rows, key=lambda row: json.dumps(row, sort_keys=True)) == sorted(
        expected, key=lambda row: json.dumps(row, sort_keys=True)
    )
    assert "SUM(f.total_sales)" in sql and "SUM(f.order_qty)" in sql
    assert meta["executionMode"] == "typed"
    assert meta["responseKind"] == ("empty" if shape == "empty" else "data")
    assert e.llm.await_count == 1
    if shape == "empty":
        assert "no matching records" in text.lower() and "not a verified zero" in text.lower()
    elif shape == "zero":
        assert rows == [{"revenue": 0, "units_sold": 0}]
        assert "no matching records" not in text.lower()


async def test_runtime_status_is_admin_only_and_does_not_probe_connections(preview_api):
    e = preview_api
    e.settings.chat_typed_execution_enabled = False
    e.settings.chat_dependent_analysis_enabled = True
    response = await e.client.get("/api/v1/chat/runtime-status")
    assert response.status_code == 200
    body = response.json()
    assert body["executionMode"] == "legacy" and not body["dependentExecutorActive"]
    assert not body["providerConnectivityTested"] and not body["warehouseConnectivityTested"]
    assert "api_key" not in response.text.lower() and "postgresql://" not in response.text
    e.forbidden.assert_not_called()
    e.llm.assert_not_called()
    e.settings.chat_typed_execution_enabled = True
    e.settings.environment = "development"
    automatic_status = (await e.client.get("/api/v1/chat/runtime-status")).json()
    assert automatic_status["periodPolicy"] == "automatic_previous_month"
    e.settings.environment = "production"
    strict_status = (await e.client.get("/api/v1/chat/runtime-status")).json()
    assert strict_status["periodPolicy"] == "verified_loads"
    e.user.role = Role.USER
    response = await e.client.get("/api/v1/chat/runtime-status")
    assert response.status_code == 403


async def test_definition_clears_persisted_pending_after_engine_switch(connected):
    from app.models import Conversation
    from app.services.chat.conversation_memory import (
        empty_memory,
        set_pending_clarification,
    )

    e, warehouse, _ = connected
    conversation = Conversation(
        id=uuid.uuid4(), user_id=e.user.id, industry="automotive", title="Engine switch"
    )
    memory = empty_memory(user_id=e.user.id, conversation_id=conversation.id)
    set_pending_clarification(
        memory, original_question="Revenue by make", clarifies="Which period?"
    )
    conversation.session_memory = memory.to_dict()
    e.session.add(conversation)
    await e.session.commit()
    e.settings.chat_typed_execution_enabled = True
    before = len(warehouse.statements)
    events, text, _, meta = await ask(
        e, "ask-sync", "How is revenue defined?", str(conversation.id)
    )
    assert meta["responseKind"] == "definition" and "revenue" in text.lower()
    await e.session.refresh(conversation)
    assert conversation.session_memory["pending"] is None
    assert len(warehouse.statements) == before
    assert not any(x["event"] in {"sql", "rows", "chart"} for x in events)


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
@pytest.mark.parametrize("question", [
    "What is revenue?", "what i revenue", "How is ASP calculated?", "Define units sold",
])
async def test_definitions_work_with_broken_catalog_and_no_provider(
    connected, monkeypatch, endpoint, question
):
    e, warehouse, _ = connected
    e.settings.chat_typed_execution_enabled = True
    broken = AsyncMock(side_effect=TimeoutError("PRIVATE warehouse details"))
    monkeypatch.setattr(request_runtime, "scoped_catalog", broken)
    e.llm.side_effect = AssertionError("Provider must not be required for definitions")
    events, text, conversation, meta = await ask(e, endpoint, question)
    assert meta["responseKind"] == "definition" and text
    assert not any(x["event"] in {"sql", "rows", "chart"} for x in events)
    broken.assert_not_called()
    e.llm.assert_not_called()
    assert warehouse.statements == []
    # The local fast path must not poison the next new analytical question.
    events, text, _, meta = await ask(
        e, endpoint, "Revenue by region in January 2026", conversation
    )
    assert meta["responseKind"] == "unavailable" and "catalog timed out" in text
    assert broken.await_count == 1 and not any(x["event"] == "sql" for x in events)


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
@pytest.mark.parametrize("failure", [TimeoutError, RuntimeError])
async def test_catalog_failure_reports_safe_phase_without_leaking_details(
    connected, monkeypatch, caplog, endpoint, failure
):
    e, _, _ = connected
    e.settings.chat_typed_execution_enabled = True
    monkeypatch.setattr(request_runtime, "scoped_catalog", AsyncMock(
        side_effect=failure("PRIVATE_PASSWORD postgresql://private SELECT confidential")
    ))
    events, text, _, meta = await ask(e, endpoint, "Revenue by region in January 2026")
    assert meta["responseKind"] == "unavailable"
    assert "entity catalog" in text
    assert "stage=entity_catalog" in caplog.text
    category = "timeout" if failure is TimeoutError else "unexpected_error"
    assert "category=" + category in caplog.text
    assert "PRIVATE_PASSWORD" not in text + caplog.text
    assert "postgresql://private" not in text + caplog.text
    assert not any(x["event"] in {"sql", "rows"} for x in events)
    e.llm.assert_not_called()


async def test_driver_code_is_logged_without_sql_or_parameters(connected, monkeypatch, caplog):
    from psycopg.errors import UndefinedTable
    from sqlalchemy.exc import ProgrammingError

    e, _, _ = connected
    e.settings.chat_typed_execution_enabled = True
    error = ProgrammingError("PRIVATE_SQL", {"password": "PRIVATE_PASSWORD"},
                             UndefinedTable("PRIVATE_DRIVER_MESSAGE"))
    monkeypatch.setattr(request_runtime, "scoped_catalog", AsyncMock(side_effect=error))
    events, text, _, _ = await ask(e, "ask-sync", "Revenue by region in January 2026")
    assert "category=database_error" in caplog.text and "sqlstate=42P01" in caplog.text
    assert "PRIVATE_" not in text + caplog.text
    assert not any(x["event"] in {"sql", "rows"} for x in events)


@pytest.mark.parametrize("endpoint", ["ask", "ask-sync"])
@pytest.mark.parametrize(
    "approval", [
        "active", "missing", "revoked_during_query", "automatic", "automatic_missing_month",
        "automatic_missing_baseline",
    ]
)
async def test_lowest_month_http_uses_real_load_approval_and_checked_dependencies(
    connected, monkeypatch, endpoint, approval
):
    from datetime import UTC, datetime

    from app.services.chat import load_completeness as loads
    from app.services.chat import request_dates
    from tests.unit.test_dependent_chat import reply, verdict

    e, warehouse, db = connected
    monkeypatch.setattr(loads, "now_utc", lambda: datetime(2026, 11, 27, tzinfo=UTC))
    monkeypatch.setattr(request_runtime, "business_today", lambda _: date(2026, 4, 1))
    monkeypatch.setattr(request_dates, "business_today", lambda _: date(2026, 4, 1))
    e.settings.chat_typed_execution_enabled = True
    e.settings.chat_dependent_analysis_enabled = True
    e.settings.sql_max_result_rows = 1000
    automatic = approval.startswith("automatic")
    e.settings.environment = "development" if automatic else "production"
    if automatic:
        async def no_manual_approval(*args, **kwargs):
            raise AssertionError("Demo must not read manual load approvals")
        monkeypatch.setattr(loads, "approved_sources", no_manual_approval)
    db.execute("DELETE FROM automotive.fact_sales")
    facts = []
    for index in range(13):
        month = request_dates.add_months(date(2025, 3, 1), index).isoformat()
        for car in (1, 2):
            revenue = 500 if month == "2026-02-01" else car * 1000
            facts.append((index * 2 + car, car, car, car, month, 10, revenue))
    db.executemany(
        "INSERT INTO automotive.fact_sales(order_id,carline_id,region_id,dealer_id,"
        "sales_date,order_qty,total_sales) VALUES (?,?,?,?,?,?,?)", facts,
    )
    if approval == "automatic_missing_month":
        db.execute("DELETE FROM automotive.fact_sales WHERE sales_date='2026-02-01'")
    if approval == "automatic_missing_baseline":
        db.execute("DELETE FROM automotive.fact_sales WHERE sales_date='2025-03-01'")
        db.execute("UPDATE automotive.fact_sales SET total_sales=100 WHERE sales_date='2025-04-01'")
    e.client.cookies.set("nql_csrf", "load-test-csrf")
    e.client.headers["x-csrf-token"] = "load-test-csrf"
    path = "/api/v1/admin/chat/load-completeness"
    if approval in {"active", "revoked_during_query"}:
        response = await e.client.put(path, json={
            "start": "2025-03-01", "endExclusive": "2026-04-01",
            "evidenceRef": "Synthetic complete monthly fixture; test evidence only",
            "confirmAllRegions": True,
        })
        assert response.status_code == 200, response.text
    decision = {
        "outcome": "investigation", "summary": "Lowest month then contributors",
        "measures": [{"id": "revenue"}],
        "group_by": ["dim_region.region_name", "dim_carline.model"],
        "period": {"label": "last 12 months", "relative": "last_n_months", "count": 12},
        "analysis_tasks": [
            {"id": "month_totals", "operation": "aggregate", "time_grain": "month"},
            {"id": "lowest_month", "operation": "select_extreme", "source": "month_totals",
             "ranking": {"measure_id": "revenue", "basis": "value", "direction": "asc",
                         "limit": 1, "ties": "include"}},
            {"id": "headline", "operation": "compare", "source": "lowest_month",
             "binding_kind": "period", "binding_field": "fact_sales.sales_date"},
            {"id": "contributors", "operation": "contributors", "source": "lowest_month",
             "binding_kind": "period", "binding_field": "fact_sales.sales_date",
             "group_by": ["dim_region.region_name", "dim_carline.model"],
             "ranking": {"measure_id": "revenue", "basis": "absolute_change", "direction": "asc",
                         "limit": 50, "ties": "include"}},
        ],
    }
    e.llm.side_effect = [reply(decision), reply(verdict(
        task_ids=[t["id"] for t in decision["analysis_tasks"]], requires_dependencies=True
    ))]
    if approval == "revoked_during_query":
        original_execute = warehouse.execute

        async def execute_and_revoke(statement, *args, **kwargs):
            result = await original_execute(statement, *args, **kwargs)
            if str(statement).startswith("WITH "):
                await loads.revoke(
                    e.session, actor=e.user, scope=RegionScope.all_regions(e.user),
                    industry=Industry.AUTOMOTIVE,
                )
            return result

        monkeypatch.setattr(warehouse, "execute", execute_and_revoke)
    before = len(warehouse.statements)
    events, text, _, meta = await ask(
        e, endpoint, "Which month in the last 12 months had the lowest revenue, "
        "and which region and model contributed most to that dip?"
    )
    assert e.llm.await_count == 2, (text, meta)
    if approval == "missing":
        assert "completeness" in text.lower()
        assert len(warehouse.statements) == before
        assert not any(x["event"] == "sql" for x in events)
    elif approval == "revoked_during_query":
        assert meta["analyticalExecution"]["status"] == "denied", (meta, text)
        assert not meta["analyticalPresentation"]["steps"]
        assert not any(x["event"] in {"sql", "rows"} for x in events)
    elif approval == "automatic_missing_month":
        result = meta["analyticalExecution"]
        steps = {s["id"]: s for s in result["steps"]}
        assert result["status"] == "partial"
        assert steps["lowest_month"]["status"] == "skipped"
        assert not steps["lowest_month"]["rows"]
        assert steps["contributors"]["status"] == "skipped"
        assert "Missing observations are not verified zeroes" in text
        assert "Data confirmed complete" not in text
    elif approval == "automatic_missing_baseline":
        result = meta["analyticalExecution"]
        steps = {s["id"]: s for s in result["steps"]}
        assert result["status"] == "partial" and not result["checks"][0]["passed"]
        assert steps["lowest_month"]["verified"]
        assert not steps["contributors"]["verified"]
        assert all(r["revenue_baseline"] is None for r in steps["contributors"]["rows"])
        assert "Contributing factors could not be verified" in text
    else:
        result = meta["analyticalExecution"]
        expected_status = "partial" if automatic else "completed"
        assert result["status"] == expected_status, (result, text)
        steps = {s["id"]: s for s in result["steps"]}
        assert len(steps) == 4 and all(s["verified"] for s in steps.values())
        minimum = db.execute(
            "SELECT sales_date,SUM(total_sales) revenue FROM automotive.fact_sales "
            "WHERE sales_date>='2025-04-01' AND sales_date<'2026-04-01' "
            "GROUP BY sales_date ORDER BY revenue ASC LIMIT 1"
        ).fetchone()
        assert steps["lowest_month"]["rows"][0]["period_start"] == minimum["sales_date"]
        assert steps["lowest_month"]["rows"][0]["revenue_value"] == minimum["revenue"]
        assert steps["headline"]["rows"][0]["revenue_change"] == -2000
        expected = [dict(r) for r in db.execute(
            "SELECT r.region_name,c.model,"
            "SUM(CASE WHEN f.sales_date='2026-02-01' THEN f.total_sales "
            "ELSE -f.total_sales END) delta "
            "FROM automotive.fact_sales f JOIN automotive.dim_region r ON r.region_id=f.region_id "
            "JOIN automotive.dim_carline c ON c.carline_id=f.carline_id "
            "WHERE f.sales_date IN ('2026-01-01','2026-02-01') "
            "GROUP BY r.region_name,c.model ORDER BY delta"
        )]
        assert [(r["dim_region_region_name"], r["dim_carline_model"], r["revenue_change"])
                for r in steps["contributors"]["rows"]] == [
            (r["region_name"], r["model"], r["delta"]) for r in expected
        ]
        assert sum(r["revenue_change"] for r in steps["contributors"]["rows"]) == -2000
        assert result["checks"][0]["passed"] and result["analytical_queries"] == 1
        assert any(x["event"] == "sql" and "WITH" in x["data"]["sql"] for x in events)
        assert "2026-02-01" in text and "2026-01-01" in text and "South" in text
        if approval == "automatic":
            assert "Reporting cutoff: 31 March 2026" in text
            assert "Data confirmed complete" not in text
            assert meta["analyticalPresentation"]["loadedDataCoverage"] is None
            assert meta["analyticalPresentation"]["reportingCutoff"] == "2026-03-31"
            assert steps["contributors"]["completeness_verified"] is False
        else:
            assert "Data confirmed complete through 31 March 2026" in text
            assert meta["analyticalPresentation"]["loadedDataCoverage"]["through"] == "2026-03-31"
