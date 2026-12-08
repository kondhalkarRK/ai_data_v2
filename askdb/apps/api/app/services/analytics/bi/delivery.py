"""Scheduled email delivery of saved AskBI reports over SMTP.

A delivery runs the report as its owner, with the owner's region access at send time,
through the same governed panel execution as the screen. Relative periods ("last month")
move forward each time. The email carries the panels' values and factual summaries
(no AI text) plus one CSV per panel. Nothing analytical is stored; the log keeps only who
was sent what report and the outcome.
"""

from __future__ import annotations

import asyncio
import contextlib
import csv
import html
import io
import logging
import re
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Industry, Settings
from app.core.exceptions import ValidationError
from app.models import BiReportRecord, ReportDelivery, ReportSchedule, User
from app.schemas.analytics import AnalyticsRunResponse
from app.schemas.bi import BiPanel, BiPlan, BiState
from app.services.analytics.bi.execution import execute_panel
from app.services.analytics.bi.planning import refresh_dates, validate
from app.services.analytics.bi.repository import scope_key
from app.services.analytics.runner import AnalyticsService, catalog_for
from app.services.security.region_scope import RegionScopedConnection, load_region_scope

logger = logging.getLogger(__name__)

_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_MAX_ROWS_IN_EMAIL = 10


# -- schedule rules ------------------------------------------------------------------------


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError(f"Unknown time zone '{name}'.") from exc


def next_run(
    cadence: str,
    time_of_day: str,
    timezone: str,
    *,
    weekday: int | None = None,
    day_of_month: int | None = None,
    after: datetime,
) -> datetime:
    """The first send time strictly after ``after`` (aware), in UTC-aware form."""
    match = _TIME.match(time_of_day)
    if not match:
        raise ValidationError("Use a time like 08:30.")
    tz = zone(timezone)
    at = time(int(match[1]), int(match[2]))
    local = after.astimezone(tz)
    day = local.date()
    for offset in range(0, 400):
        candidate_day = day + timedelta(days=offset)
        if cadence == "weekly" and candidate_day.weekday() != (
            weekday if weekday is not None else 0
        ):
            continue
        if cadence == "monthly" and candidate_day.day != (day_of_month or 1):
            continue
        candidate = datetime.combine(candidate_day, at, tzinfo=tz)
        if candidate > local:
            return candidate.astimezone(ZoneInfo("UTC"))
    raise ValidationError("Could not work out the next send time.")


def check_schedule(cadence: str, weekday: int | None, day_of_month: int | None) -> None:
    if cadence not in {"daily", "weekly", "monthly"}:
        raise ValidationError("Choose daily, weekly or monthly.")
    if cadence == "weekly" and (weekday is None or not 0 <= weekday <= 6):
        raise ValidationError("Choose a weekday.")
    if cadence == "monthly" and (day_of_month is None or not 1 <= day_of_month <= 28):
        raise ValidationError("Choose a day of the month from 1 to 28.")


def allowed_domains(settings: Settings, owner_email: str) -> set[str]:
    configured = {
        d.strip().lstrip("@").casefold()
        for d in settings.smtp_allowed_recipient_domains.split(",")
        if d.strip()
    }
    return configured or {owner_email.rpartition("@")[2].casefold()}


def check_recipients(recipients: list[str], owner_email: str, settings: Settings) -> list[str]:
    """Valid, de-duplicated addresses on permitted domains (data never leaves them)."""
    cleaned = list(dict.fromkeys(r.strip().casefold() for r in recipients if r.strip()))
    if not cleaned:
        raise ValidationError("Add at least one recipient.")
    if len(cleaned) > settings.delivery_max_recipients:
        raise ValidationError(f"Up to {settings.delivery_max_recipients} recipients per schedule.")
    domains = allowed_domains(settings, owner_email)
    for address in cleaned:
        if not _EMAIL.match(address):
            raise ValidationError(f"'{address}' isn't a valid email address.")
        if address.rpartition("@")[2] not in domains:
            raise ValidationError(
                f"'{address}' is outside the permitted domains ({', '.join(sorted(domains))})."
            )
    return cleaned


# -- the email ----------------------------------------------------------------------------


def _indian(whole: int) -> str:
    text = str(abs(whole))
    if len(text) <= 3:
        return text
    head, tail = text[:-3], text[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*groups, tail])


def format_value(value: Any, metric_format: str | None, column: str = "") -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, bool) or not isinstance(value, int | float):
        return str(value)
    sign = "-" if value < 0 else ""
    if column.endswith("_pct") or metric_format == "percent":
        return f"{value:.1f}%"
    if metric_format == "currency":
        amount = abs(float(value))
        if amount >= 1e7:
            return f"{sign}₹{amount / 1e7:,.2f} Cr"
        if amount >= 1e5:
            return f"{sign}₹{amount / 1e5:,.2f} L"
        return f"{sign}₹{_indian(round(amount))}"
    if float(value).is_integer():
        return f"{sign}{_indian(int(abs(value)))}"
    return f"{value:,.2f}"


@dataclass
class PanelOutcome:
    panel: BiPanel
    result: AnalyticsRunResponse | None
    error: str | None = None


def _panel_html(outcome: PanelOutcome) -> str:
    panel, result = outcome.panel, outcome.result
    title = html.escape(panel.title)
    dates = html.escape(f"{panel.spec.date_from} to {panel.spec.date_to}")
    head = (
        f'<h3 style="margin:0 0 2px;font-size:15px;color:#101828">{title}</h3>'
        f'<p style="margin:0 0 10px;font-size:12px;color:#667085">{dates}</p>'
    )
    if outcome.error or result is None:
        return head + (
            f'<p style="color:#b42318;font-size:13px">Not available: '
            f"{html.escape(outcome.error or 'no result')}</p>"
        )
    fmt = str(result.meta.get("metricFormat") or "")
    value_column = str(
        result.meta.get("valueColumn") or (result.columns[-1] if result.columns else "")
    )
    if not result.rows:
        return head + '<p style="font-size:13px;color:#667085">No data for this period.</p>'
    if panel.kind == "kpi":
        value = format_value(result.rows[0].get(value_column), fmt, value_column)
        return (
            head
            + f'<p style="margin:0;font-size:28px;font-weight:600;color:#101828">{html.escape(value)}</p>'
        )
    rows = result.rows[:_MAX_ROWS_IN_EMAIL]
    header = "".join(
        f'<th style="text-align:left;padding:6px 8px;border-bottom:1px solid #eaecf0;'
        f'font-size:12px;color:#475467">{html.escape(c.replace("_", " ").title())}</th>'
        for c in result.columns
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td style="padding:6px 8px;border-bottom:1px solid #f2f4f7;font-size:13px">'
            f"{html.escape(format_value(row.get(c), fmt if c == value_column else None, c))}</td>"
            for c in result.columns
        )
        + "</tr>"
        for row in rows
    )
    more = (
        f'<p style="font-size:12px;color:#667085">Top {len(rows)} of {len(result.rows)} rows; '
        "all rows are in the attached CSV.</p>"
        if len(result.rows) > len(rows)
        else ""
    )
    facts = "".join(
        f'<li style="font-size:12px;color:#475467">{html.escape(str(f.get("text", "")))}</li>'
        for f in result.meta.get("evidenceFacts", [])[:2]
    )
    return (
        head
        + f'<table style="border-collapse:collapse;width:100%"><thead><tr>{header}</tr></thead>'
        + f"<tbody>{body}</tbody></table>{more}"
        + (f'<ul style="margin:8px 0 0;padding-left:18px">{facts}</ul>' if facts else "")
    )


def _panel_text(outcome: PanelOutcome) -> str:
    panel, result = outcome.panel, outcome.result
    lines = [f"{panel.title} ({panel.spec.date_from} to {panel.spec.date_to})"]
    if outcome.error or result is None:
        lines.append(f"  Not available: {outcome.error or 'no result'}")
    elif not result.rows:
        lines.append("  No data for this period.")
    else:
        fmt = str(result.meta.get("metricFormat") or "")
        value_column = str(result.meta.get("valueColumn") or result.columns[-1])
        for row in result.rows[: 1 if panel.kind == "kpi" else _MAX_ROWS_IN_EMAIL]:
            labels = [
                str(row[c])
                for c in result.columns
                if c != value_column and isinstance(row.get(c), str)
            ]
            value = format_value(row.get(value_column), fmt, value_column)
            lines.append(f"  {' / '.join(labels) + ': ' if labels else ''}{value}")
    return "\n".join(lines)


def _csv(result: AnalyticsRunResponse) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(result.columns)
    for row in result.rows:
        # A leading =,+,-,@ would run as a formula in a spreadsheet: neutralise it.
        writer.writerow(
            [
                "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v
                for v in (row.get(c) for c in result.columns)
            ]
        )
    return buffer.getvalue().encode("utf-8-sig")


def _file_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60] or "panel"


def build_message(
    *,
    settings: Settings,
    plan: BiPlan,
    outcomes: list[PanelOutcome],
    recipients: list[str],
    subject: str,
    owner: str,
    access: str,
    sent_on: date,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    failed = sum(1 for o in outcomes if o.error)
    note = f"{failed} panel(s) could not be loaded and are marked below." if failed else ""
    footer = (
        f"Sent by Scio for {owner} on {sent_on.isoformat()}. Figures use governed metric "
        f"definitions and {access}. Recipients must be authorised to see this data."
    )
    message.set_content(
        "\n\n".join(
            [plan.title, *([note] if note else []), *(_panel_text(o) for o in outcomes), footer]
        )
    )
    panels = "".join(
        f'<div style="background:#ffffff;border:1px solid #eaecf0;border-radius:10px;'
        f'padding:16px;margin:0 0 12px">{_panel_html(o)}</div>'
        for o in outcomes
    )
    message.add_alternative(
        f"""<!doctype html><html><body style="margin:0;background:#f5f7fa;font-family:Segoe UI,Arial,sans-serif">
<div style="max-width:680px;margin:0 auto;padding:24px">
<p style="margin:0;font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:#2563eb;font-weight:600">Scio · Scheduled report</p>
<h2 style="margin:6px 0 4px;font-size:22px;color:#101828">{html.escape(plan.title)}</h2>
<p style="margin:0 0 16px;font-size:12px;color:#667085">{html.escape(access)}</p>
{f'<p style="font-size:13px;color:#b54708">{html.escape(note)}</p>' if note else ""}
{panels}
<p style="font-size:11px;color:#98a2b3">{html.escape(footer)}</p>
</div></body></html>""",
        subtype="html",
    )
    for outcome in outcomes:
        if outcome.result is not None and outcome.result.rows:
            message.add_attachment(
                _csv(outcome.result),
                maintype="text",
                subtype="csv",
                filename=f"{_file_name(outcome.panel.title)}.csv",
            )
    return message


def send_message(settings: Settings, message: EmailMessage) -> None:
    """Blocking SMTP send (run in a thread)."""
    context = ssl.create_default_context()
    timeout = settings.smtp_timeout_seconds
    if settings.smtp_security == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=timeout, context=context
        )
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
    with client:
        if settings.smtp_security == "starttls":
            client.starttls(context=context)
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        client.send_message(message)


# -- one delivery ---------------------------------------------------------------------------


async def deliver(
    *,
    session: AsyncSession,
    registry: Any,
    semantic: Any,
    settings: Settings,
    schedule: ReportSchedule,
    trigger: str,
    now: datetime,
) -> ReportDelivery:
    """Run the report as its owner and email it; always records the outcome."""
    detail: dict[str, Any] = {}
    status, error = "sent", None
    try:
        if not settings.delivery_configured:
            raise ValidationError("Email delivery isn't configured on this server.")
        report = await session.get(BiReportRecord, schedule.report_id)
        owner = await session.get(User, schedule.user_id)
        if report is None or owner is None or report.user_id != owner.id:
            raise ValidationError("The report no longer exists.")
        if not owner.is_active:
            raise ValidationError("The report owner's account is inactive.")
        state = BiState.model_validate(report.state)
        if not report.saved or not state.plan:
            raise ValidationError("Only saved reports with panels can be sent.")
        recipients = check_recipients(schedule.recipients, owner.email, settings)
        scope = await load_region_scope(session, owner)
        catalog = await catalog_for(semantic, Industry.AUTOMOTIVE)
        async with registry.analytics_connection(Industry.AUTOMOTIVE) as connection:
            base = AnalyticsService(
                app_session=session,
                analytics=RegionScopedConnection(connection, Industry.AUTOMOTIVE, scope),  # type: ignore[arg-type]
                settings=settings,
                user=owner,
                industry=Industry.AUTOMOTIVE,
                semantic_service=semantic,
            )
            if report.scope_key != scope_key(base, scope):
                raise ValidationError(
                    "The owner's data access changed since the report was saved; open and re-save it."
                )
            plan = refresh_dates(state.plan, now.astimezone(zone(settings.askwiz_timezone)))
            validate(plan, catalog, scope)
            outcomes: list[PanelOutcome] = []
            for panel in plan.panels:
                try:
                    result = await execute_panel(base, catalog, scope, panel, state.advanced_sql)
                    outcomes.append(PanelOutcome(panel, result))
                except Exception as exc:  # one failing panel still sends the rest
                    message = exc.message if isinstance(exc, ValidationError) else "query failed"
                    logger.warning("Scheduled panel %s failed", panel.id, exc_info=True)
                    outcomes.append(PanelOutcome(panel, None, message))
        if all(o.error for o in outcomes):
            raise ValidationError("No panel could be loaded; nothing was sent.")
        access = "all regions" if scope.unrestricted else f"region access of {owner.username}"
        email = build_message(
            settings=settings,
            plan=plan,
            outcomes=outcomes,
            recipients=recipients,
            subject=schedule.subject,
            owner=owner.full_name or owner.username,
            access=access,
            sent_on=now.astimezone(zone(schedule.timezone)).date(),
        )
        await asyncio.to_thread(send_message, settings, email)
        detail = {
            "reportTitle": plan.title,
            "panels": len(outcomes),
            "failedPanels": sum(1 for o in outcomes if o.error),
        }
    except ValidationError as exc:
        status, error = "failed", exc.message
    except (smtplib.SMTPException, OSError) as exc:
        status, error = "failed", f"Mail server error: {type(exc).__name__}"
        logger.warning("SMTP delivery failed for schedule %s", schedule.id, exc_info=True)
    except Exception:
        status, error = "failed", "Unexpected error while preparing the report."
        logger.exception("Scheduled delivery failed for schedule %s", schedule.id)
    record = ReportDelivery(
        id=uuid.uuid4(),
        schedule_id=schedule.id,
        trigger=trigger,
        status=status,
        recipients=list(schedule.recipients),
        detail=detail,
        error=error,
    )
    session.add(record)
    schedule.last_run_at = now
    schedule.last_status = status
    schedule.last_error = error
    return record


# -- the background loop --------------------------------------------------------------------


class DeliveryScheduler:
    """Polls for due schedules; each is claimed (next run moved forward) before it runs,
    so a crash or a second API process never sends the same slot twice."""

    def __init__(self, settings: Settings, registry: Any, semantic: Any) -> None:
        self._settings = settings
        self._registry = registry
        self._semantic = semantic
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="report-delivery")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Report delivery loop error")
            await asyncio.sleep(self._settings.delivery_poll_seconds)

    async def run_due(self, now: datetime | None = None) -> int:
        moment = now or datetime.now(ZoneInfo("UTC"))
        claimed: list[uuid.UUID] = []
        async with self._registry.app_session() as session:
            due = (
                await session.scalars(
                    select(ReportSchedule)
                    .where(ReportSchedule.enabled.is_(True), ReportSchedule.next_run_at <= moment)
                    .order_by(ReportSchedule.next_run_at)
                    .limit(10)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for schedule in due:
                schedule.next_run_at = next_run(
                    schedule.cadence,
                    schedule.time_of_day,
                    schedule.timezone,
                    weekday=schedule.weekday,
                    day_of_month=schedule.day_of_month,
                    after=moment,
                )
                claimed.append(schedule.id)
            await session.commit()
        for schedule_id in claimed:
            async with self._registry.app_session() as session:
                schedule = await session.get(ReportSchedule, schedule_id)
                if schedule is None:
                    continue
                await deliver(
                    session=session,
                    registry=self._registry,
                    semantic=self._semantic,
                    settings=self._settings,
                    schedule=schedule,
                    trigger="schedule",
                    now=moment,
                )
                await session.commit()
        return len(claimed)
