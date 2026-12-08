"""Owner-only management of scheduled report emails (see delivery.py for sending)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.core.exceptions import NotFoundError, ValidationError
from app.models import ReportDelivery, ReportSchedule
from app.schemas.bi import (
    DeliverySettingsView,
    ReportDeliveryView,
    ReportScheduleIn,
    ReportScheduleUpdate,
    ReportScheduleView,
)
from app.services.analytics.bi import delivery
from app.services.analytics.bi.repository import context, owned
from app.services.analytics.runner import AnalyticsService

MAX_SCHEDULES_PER_REPORT = 5
MANUAL_SEND_GAP = timedelta(minutes=1)


def _now() -> datetime:
    return datetime.now(ZoneInfo("UTC"))


def view(row: ReportSchedule) -> ReportScheduleView:
    return ReportScheduleView.model_validate(row, from_attributes=True)


def settings_view(base: AnalyticsService) -> DeliverySettingsView:
    settings = base._settings
    return DeliverySettingsView(
        configured=settings.delivery_configured,
        allowed_domains=sorted(delivery.allowed_domains(settings, base._user.email)),
        max_recipients=settings.delivery_max_recipients,
        timezone=settings.askwiz_timezone,
    )


async def _schedule(base: AnalyticsService, schedule_id: uuid.UUID) -> ReportSchedule:
    row = await base._app.get(ReportSchedule, schedule_id)
    if row is None or row.user_id != base._user.id:
        raise NotFoundError("Schedule not found.")
    return row


async def list_schedules(base: AnalyticsService, report_id: uuid.UUID) -> list[ReportScheduleView]:
    _, scope = await context(base)
    await owned(base, report_id, scope)
    rows = await base._app.scalars(
        select(ReportSchedule)
        .where(ReportSchedule.report_id == report_id, ReportSchedule.user_id == base._user.id)
        .order_by(ReportSchedule.created_at)
    )
    return [view(row) for row in rows]


async def create(
    base: AnalyticsService, report_id: uuid.UUID, body: ReportScheduleIn
) -> ReportScheduleView:
    _, scope = await context(base)
    report = await owned(base, report_id, scope)
    if not report.saved:
        raise ValidationError("Save the report before scheduling it.")
    count = await base._app.scalar(
        select(func.count()).where(ReportSchedule.report_id == report_id)
    )
    if (count or 0) >= MAX_SCHEDULES_PER_REPORT:
        raise ValidationError(f"A report can have up to {MAX_SCHEDULES_PER_REPORT} schedules.")
    delivery.check_schedule(body.cadence, body.weekday, body.day_of_month)
    recipients = delivery.check_recipients(body.recipients, base._user.email, base._settings)
    row = ReportSchedule(
        id=uuid.uuid4(),
        report_id=report.id,
        user_id=base._user.id,
        cadence=body.cadence,
        weekday=body.weekday if body.cadence == "weekly" else None,
        day_of_month=body.day_of_month if body.cadence == "monthly" else None,
        time_of_day=body.time_of_day,
        timezone=body.timezone,
        recipients=recipients,
        subject=(body.subject or "").strip() or f"Scio · {report.title}",
        enabled=body.enabled,
        next_run_at=delivery.next_run(
            body.cadence,
            body.time_of_day,
            body.timezone,
            weekday=body.weekday,
            day_of_month=body.day_of_month,
            after=_now(),
        ),
    )
    base._app.add(row)
    await base._app.flush()
    await base._app.refresh(row)
    return view(row)


async def update(
    base: AnalyticsService, schedule_id: uuid.UUID, body: ReportScheduleUpdate
) -> ReportScheduleView:
    row = await _schedule(base, schedule_id)
    if body.recipients is not None:
        row.recipients = delivery.check_recipients(
            body.recipients, base._user.email, base._settings
        )
    if body.enabled is not None:
        if body.enabled and not row.enabled:
            # Resuming never replays the sends that were skipped while paused.
            row.next_run_at = delivery.next_run(
                row.cadence,
                row.time_of_day,
                row.timezone,
                weekday=row.weekday,
                day_of_month=row.day_of_month,
                after=_now(),
            )
        row.enabled = body.enabled
    await base._app.flush()
    await base._app.refresh(row)
    return view(row)


async def remove(base: AnalyticsService, schedule_id: uuid.UUID) -> None:
    row = await _schedule(base, schedule_id)
    await base._app.delete(row)
    await base._app.flush()


async def deliveries(base: AnalyticsService, schedule_id: uuid.UUID) -> list[ReportDeliveryView]:
    await _schedule(base, schedule_id)
    rows = await base._app.scalars(
        select(ReportDelivery)
        .where(ReportDelivery.schedule_id == schedule_id)
        .order_by(ReportDelivery.created_at.desc())
        .limit(20)
    )
    return [ReportDeliveryView.model_validate(r, from_attributes=True) for r in rows]


async def send_now(
    base: AnalyticsService, schedule_id: uuid.UUID, registry: Any
) -> ReportDeliveryView:
    """Send immediately (a test), without moving the schedule's next run."""
    row = await _schedule(base, schedule_id)
    if not base._settings.delivery_configured:
        raise ValidationError("Email delivery isn't configured on this server.")
    if row.last_run_at and _now() - row.last_run_at < MANUAL_SEND_GAP:
        raise ValidationError("This schedule just sent. Wait a minute before sending again.")
    record = await delivery.deliver(
        session=base._app,
        registry=registry,
        semantic=base._semantic,
        settings=base._settings,
        schedule=row,
        trigger="manual",
        now=_now(),
    )
    await base._app.flush()
    await base._app.refresh(record)
    return ReportDeliveryView.model_validate(record, from_attributes=True)
