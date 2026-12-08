"""Scheduled report email: schedule rules, recipient limits, the message and SMTP sending."""

from __future__ import annotations

import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import AnalyticsRunResponse
from app.schemas.analytics_workspace import WorkspaceSpec
from app.schemas.bi import BiPanel, BiPlan, ReportScheduleIn
from app.services.analytics.bi import delivery

UTC = ZoneInfo("UTC")
IST = "Asia/Kolkata"


def settings(**overrides: Any) -> Any:
    base = get_settings().model_copy(
        update={
            "scheduled_delivery_enabled": True,
            "smtp_host": "smtp.example.test",
            "smtp_from": "reports@example.com",
            "smtp_allowed_recipient_domains": "",
            **overrides,
        }
    )
    return base


# -- schedule rules -------------------------------------------------------------------------


def test_next_run_daily_weekly_monthly_in_local_time() -> None:
    after = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)  # 08:30 IST, Tuesday
    daily = delivery.next_run("daily", "09:00", IST, after=after)
    assert daily == datetime(2026, 12, 8, 3, 30, tzinfo=UTC)  # 09:00 IST same day
    later = delivery.next_run("daily", "08:00", IST, after=after)
    assert later.astimezone(ZoneInfo(IST)).date().isoformat() == "2026-12-09"
    weekly = delivery.next_run("weekly", "08:00", IST, weekday=0, after=after)
    assert weekly.astimezone(ZoneInfo(IST)).isoformat() == "2026-12-14T08:00:00+05:30"
    monthly = delivery.next_run("monthly", "07:15", IST, day_of_month=1, after=after)
    assert monthly.astimezone(ZoneInfo(IST)).isoformat() == "2027-01-01T07:15:00+05:30"


def test_next_run_is_strictly_after_and_rejects_bad_input() -> None:
    exact = datetime(2026, 12, 8, 3, 30, tzinfo=UTC)  # exactly 09:00 IST
    assert delivery.next_run("daily", "09:00", IST, after=exact) > exact
    with pytest.raises(ValidationError):
        delivery.next_run("daily", "9am", IST, after=exact)
    with pytest.raises(ValidationError):
        delivery.next_run("daily", "09:00", "Mars/Olympus", after=exact)
    with pytest.raises(ValidationError):
        delivery.check_schedule("weekly", None, None)
    with pytest.raises(ValidationError):
        delivery.check_schedule("monthly", None, 31)


def test_schedule_request_validates_time_and_day_ranges() -> None:
    with pytest.raises(ValueError):
        ReportScheduleIn(cadence="daily", time_of_day="24:00", timezone=IST, recipients=["a@x.com"])
    with pytest.raises(ValueError):
        ReportScheduleIn(
            cadence="monthly",
            day_of_month=30,
            time_of_day="08:00",
            timezone=IST,
            recipients=["a@x.com"],
        )


# -- recipients ------------------------------------------------------------------------------


def test_recipients_default_to_the_owner_domain() -> None:
    cfg = settings()
    assert delivery.check_recipients(
        [" CFO@Example.com ", "cfo@example.com"], "me@example.com", cfg
    ) == ["cfo@example.com"]
    with pytest.raises(ValidationError, match="outside the permitted domains"):
        delivery.check_recipients(["someone@gmail.com"], "me@example.com", cfg)
    with pytest.raises(ValidationError, match="valid email"):
        delivery.check_recipients(["not-an-address@"], "me@example.com", cfg)
    with pytest.raises(ValidationError, match="at least one"):
        delivery.check_recipients(["  "], "me@example.com", cfg)


def test_configured_domains_and_recipient_cap() -> None:
    cfg = settings(
        smtp_allowed_recipient_domains="example.com, @partner.in", delivery_max_recipients=2
    )
    assert delivery.allowed_domains(cfg, "me@other.org") == {"example.com", "partner.in"}
    assert delivery.check_recipients(["a@partner.in"], "me@other.org", cfg) == ["a@partner.in"]
    with pytest.raises(ValidationError, match="Up to 2"):
        delivery.check_recipients(
            ["a@example.com", "b@example.com", "c@example.com"], "me@other.org", cfg
        )


# -- the message -----------------------------------------------------------------------------


def _panel(panel_id: str, title: str, kind: str, dims: list[str]) -> BiPanel:
    spec = WorkspaceSpec(
        metrics=["revenue"],
        dimensions=dims,
        date_preset="custom",
        date_from="2026-11-01",
        date_to="2026-11-30",
        viz="kpi" if kind == "kpi" else "bar",
    )
    return BiPanel(id=panel_id, title=title, kind=kind, spec=spec)  # type: ignore[arg-type]


def _result(rows: list[dict[str, Any]], columns: list[str]) -> AnalyticsRunResponse:
    return AnalyticsRunResponse(
        title="x",
        columns=columns,
        rows=rows,
        sql="SELECT 1",
        recommended_viz="bar",
        meta={
            "metricFormat": "currency",
            "valueColumn": "revenue",
            "evidenceFacts": [{"id": "1", "text": "Highest is Tata."}],
        },
    )


def test_message_has_html_text_and_safe_csv_attachments() -> None:
    kpi = _panel("k", "Revenue", "kpi", [])
    chart = _panel("c", "Revenue by <make>", "chart", ["make"])
    plan = BiPlan(title="CEO weekly", panels=[kpi, chart])
    outcomes = [
        delivery.PanelOutcome(kpi, _result([{"revenue": 123456789.0}], ["revenue"])),
        delivery.PanelOutcome(
            chart, _result([{"make": "=HYPERLINK(1)", "revenue": 5.0}], ["make", "revenue"])
        ),
        delivery.PanelOutcome(_panel("f", "Broken", "chart", ["model"]), None, "query failed"),
    ]
    message = delivery.build_message(
        settings=settings(),
        plan=plan,
        outcomes=outcomes,
        recipients=["cfo@example.com"],
        subject="Scio · CEO weekly",
        owner="Admin",
        access="all regions",
        sent_on=datetime(2026, 12, 8).date(),
    )
    assert message["To"] == "cfo@example.com" and message["From"] == "reports@example.com"
    html_part = message.get_body(preferencelist=("html",)).get_content()
    assert "₹12.35 Cr" in html_part
    assert "Revenue by &lt;make&gt;" in html_part and "<make>" not in html_part
    assert (
        "Not available: query failed" in html_part and "1 panel(s) could not be loaded" in html_part
    )
    text = message.get_body(preferencelist=("plain",)).get_content()
    assert "Revenue: " not in text and "₹12.35 Cr" in text
    attachments = list(message.iter_attachments())
    assert [a.get_filename() for a in attachments] == ["Revenue.csv", "Revenue-by-make.csv"]
    csv_text = attachments[1].get_content()
    if isinstance(csv_text, bytes):
        csv_text = csv_text.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in csv_text  # formula neutralised


def test_value_formatting() -> None:
    assert delivery.format_value(2_500_000, "currency") == "₹25.00 L"
    assert delivery.format_value(1234567, "integer") == "12,34,567"
    assert delivery.format_value(12.345, None, "change_pct") == "12.3%"
    assert delivery.format_value(None, "currency") == "—"


def test_smtp_send_uses_starttls_and_login() -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    with patch.object(delivery.smtplib, "SMTP", return_value=client) as smtp:
        cfg = settings(
            smtp_username="user", smtp_password=SecretStr("secret"), smtp_security="starttls"
        )
        delivery.send_message(cfg, MagicMock())
    smtp.assert_called_once()
    client.starttls.assert_called_once()
    client.login.assert_called_once_with("user", "secret")
    client.send_message.assert_called_once()


# -- delivery outcomes -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unconfigured_server_records_a_failed_delivery() -> None:
    schedule = SimpleNamespace(
        id=uuid.uuid4(), report_id=uuid.uuid4(), user_id=uuid.uuid4(), recipients=["a@example.com"]
    )
    session = SimpleNamespace(add=MagicMock(), get=AsyncMock())
    record = await delivery.deliver(
        session=session,
        registry=None,
        semantic=None,
        settings=settings(scheduled_delivery_enabled=False),
        schedule=schedule,  # type: ignore[arg-type]
        trigger="manual",
        now=datetime(2026, 12, 8, tzinfo=UTC),
    )
    assert record.status == "failed" and "isn't configured" in (record.error or "")
    assert schedule.last_status == "failed"
    session.get.assert_not_called()


@pytest.mark.asyncio
async def test_unsaved_report_is_not_sent() -> None:
    owner = SimpleNamespace(id=uuid.uuid4(), is_active=True, email="me@example.com")
    report = SimpleNamespace(user_id=owner.id, saved=False, state={"plan": None})
    schedule = SimpleNamespace(
        id=uuid.uuid4(), report_id=uuid.uuid4(), user_id=owner.id, recipients=["a@example.com"]
    )
    session = SimpleNamespace(add=MagicMock(), get=AsyncMock(side_effect=[report, owner]))
    record = await delivery.deliver(
        session=session,
        registry=None,
        semantic=None,
        settings=settings(),
        schedule=schedule,
        trigger="schedule",
        now=datetime(2026, 12, 8, tzinfo=UTC),  # type: ignore[arg-type]
    )
    assert record.status == "failed" and "saved reports" in (record.error or "")
