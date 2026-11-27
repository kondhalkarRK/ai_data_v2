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
    assert e.llm.await_count == 3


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
