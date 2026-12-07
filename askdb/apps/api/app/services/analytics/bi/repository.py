"""Ownership, scope binding, optimistic revisions and legacy read adapters."""

import uuid
from typing import Any, cast

from sqlalchemy import select, text, update
from sqlalchemy.engine import CursorResult

from app.core.config import Industry
from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.models import AnalyticsWorkspace, AutoDashboard, SavedAnalysis
from app.models.bi_report import BiReportRecord
from app.schemas.analytics_workspace import WorkspaceSpec
from app.schemas.askwiz import BoardDefinition
from app.schemas.bi import BiCreate, BiPanel, BiPlan, BiReport, BiState
from app.services.analytics.bi.planning import validate
from app.services.analytics.catalog import Catalog
from app.services.analytics.compiler import BuilderCompileError, spec_window
from app.services.analytics.runner import AnalyticsService, catalog_for
from app.services.executive.dashboard import semantic_revision
from app.services.security.region_scope import RegionScope, load_region_scope


async def context(base: AnalyticsService) -> tuple[Catalog, RegionScope]:
    if base._industry != Industry.AUTOMOTIVE:
        raise AuthorizationError("AskBI is available for automotive only.")
    if not base._settings.ask_me_askbi_enabled:
        raise NotFoundError(
            "AskBI is disabled on the API. Enable ASK_ME_ASKBI_ENABLED and restart the API."
        )
    return await catalog_for(base._semantic, base._industry), await load_region_scope(
        base._app, base._user
    )


def scope_key(base: AnalyticsService, scope: RegionScope) -> str:
    return f"{base._user.role}:{scope.cache_key()}"


def view(row: BiReportRecord, base: AnalyticsService) -> BiReport:
    warning = (
        None
        if row.semantic_revision == semantic_revision(base._settings, Industry.AUTOMOTIVE)
        else "Semantic definitions changed; execution revalidates all queries. Refresh before interpreting results."
    )
    return BiReport(
        id=row.id,
        revision=row.revision,
        title=row.title,
        saved=row.saved,
        state=BiState.model_validate(row.state),
        warning=warning,
    )


async def owned(base: AnalyticsService, report_id: uuid.UUID, scope: RegionScope) -> BiReportRecord:
    row = await base._app.scalar(
        select(BiReportRecord)
        .where(BiReportRecord.id == report_id, BiReportRecord.user_id == base._user.id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFoundError("Report not found.")
    if row.scope_key != scope_key(base, scope):
        raise AuthorizationError("Your access changed. Start a new report for your current scope.")
    return row


async def exact_dates(base: AnalyticsService, spec: WorkspaceSpec, catalog: Catalog) -> None:
    """Pin a relative range ("Last 12 months") to the dates it means today.

    Reports keep exact dates (Refresh moves them). The range is read from the warehouse
    through the user's scoped connection, the same anchor a Custom run uses.
    """
    if spec.date_preset == "custom":
        return
    if not spec.date_preset:
        raise ValidationError("Pick a date range in Custom Report before adding it to a report.")
    try:
        window = spec_window(spec, catalog)
    except BuilderCompileError as exc:
        raise ValidationError("Choose a supported metric before adding it to a report.") from exc
    if window is None or not window.start or not window.end:
        raise ValidationError("This date range can't be pinned to exact dates; pick another.")
    row = (
        await base._analytics.execute(
            text(f"SELECT ({window.start})::date, (({window.end})::date - 1)")
        )
    ).one()
    spec.date_preset, spec.date_from, spec.date_to = "custom", row[0].isoformat(), row[1].isoformat()


async def analysis_panels(
    base: AnalyticsService, analysis_id: uuid.UUID | str, catalog: Catalog, *, prefix: str
) -> tuple[str, list[BiPanel]]:
    """A saved Custom analysis as report panels: one per metric, exact dates, no comparison."""
    try:
        key = uuid.UUID(str(analysis_id))
    except ValueError as exc:
        raise ValidationError("Choose a saved analysis to add.") from exc
    analysis = await base._app.scalar(
        select(SavedAnalysis).where(
            SavedAnalysis.id == key,
            SavedAnalysis.user_id == base._user.id,
            SavedAnalysis.industry == "automotive",
        )
    )
    if not analysis:
        raise NotFoundError("Saved analysis not found.")
    raw = dict(analysis.spec)
    if any(str(f.get("operator", "=")).strip() not in {"=", "IN"} for f in raw.get("filters", [])):
        raise ValidationError(
            "Reports support 'is' filters only. Change 'is not' filters in Custom Report first."
        )
    raw.pop("compareTo", None)
    raw.pop("compare_to", None)
    spec = WorkspaceSpec.model_validate(raw)
    await exact_dates(base, spec, catalog)
    metrics = spec.metrics or []
    panels = []
    for index, metric in enumerate(metrics):
        metric_spec = spec.model_copy(deep=True, update={"metrics": [metric]})
        kind = "table" if spec.viz == "table" else "chart" if spec.dimensions else "kpi"
        title = analysis.title if len(metrics) == 1 else f"{analysis.title} · {metric.replace('_', ' ')}"
        panel = BiPanel(
            id=f"{prefix}-{index + 1}" if len(metrics) > 1 else prefix,
            title=title[:160],
            spec=metric_spec,
            kind=kind,
            rationale="Added from Custom Report.",
        )
        if panel.kind == "kpi":
            panel.spec.viz = "kpi"
        panels.append(panel)
    return analysis.title[:160], panels


async def imported(base: AnalyticsService, body: BiCreate, scope: RegionScope) -> BiPlan | None:
    if not body.source:
        return None
    if body.source == "analysis":
        assert body.source_id is not None
        catalog = await catalog_for(base._semantic, base._industry)
        title, panels = await analysis_panels(base, body.source_id, catalog, prefix="imported")
        return BiPlan(title=title, panels=panels[:6])
    if body.source == "workspace":
        workspace = await base._app.scalar(
            select(AnalyticsWorkspace).where(
                AnalyticsWorkspace.id == body.source_id, AnalyticsWorkspace.user_id == base._user.id
            )
        )
        if not workspace:
            raise NotFoundError("Workspace not found.")
        if workspace.scope_key != scope.cache_key():
            raise AuthorizationError("The workspace belongs to a different access scope.")
        data = {**workspace.definition, "version": 2}
        data.pop("clarification", None)
        return BiPlan.model_validate(data)
    board = await base._app.scalar(
        select(AutoDashboard).where(
            AutoDashboard.id == body.source_id, AutoDashboard.user_id == base._user.id
        )
    )
    if not board:
        raise NotFoundError("Board not found.")
    if board.scope_key != scope.cache_key():
        raise AuthorizationError("The board belongs to a different access scope.")
    definition = BoardDefinition.model_validate(board.definition)
    panels = []
    for chart in definition.charts:
        time = chart.dimension in {"day", "month"}
        panels.append(
            BiPanel(
                id=chart.id,
                title=chart.title,
                kind="table" if chart.viz == "table" else "chart",
                grain="day" if chart.dimension == "day" else None,
                spec=WorkspaceSpec(
                    metrics=[chart.metric],
                    dimensions=["month" if chart.dimension == "day" else chart.dimension],
                    analysis="trend" if time else "basic",
                    viz=chart.viz,
                    date_preset="custom",
                    date_from=definition.start,
                    date_to=definition.end,
                    filters=[
                        {"domain": k, "values": v, "operator": "IN"}
                        for k, v in definition.filters.items()
                    ],
                ),
            )
        )
    return BiPlan(title=board.title[:160], panels=panels, answer_kind="report")


async def create(base: AnalyticsService, body: BiCreate) -> BiReport:
    catalog, scope = await context(base)
    existing = await base._app.scalar(select(BiReportRecord).where(BiReportRecord.id == body.id))
    if existing:
        return view(await owned(base, body.id, scope), base)
    plan = await imported(base, body, scope)
    if plan:
        validate(plan, catalog, scope)
    row = BiReportRecord(
        id=body.id,
        user_id=base._user.id,
        title=plan.title if plan else "Untitled report",
        revision=1,
        saved=False,
        scope_key=scope_key(base, scope),
        semantic_revision=semantic_revision(base._settings, Industry.AUTOMOTIVE),
        state=BiState(plan=plan).model_dump(mode="json"),
        requests=[],
    )
    base._app.add(row)
    await base._app.flush()
    return view(row, base)


async def persist(
    base: AnalyticsService,
    row: BiReportRecord,
    state: BiState,
    saved: bool,
    receipts: list[dict[str, Any]],
) -> BiReport:
    revision = row.revision
    title = state.plan.title if state.plan else row.title
    changed = await base._app.execute(
        update(BiReportRecord)
        .where(
            BiReportRecord.id == row.id,
            BiReportRecord.user_id == base._user.id,
            BiReportRecord.revision == revision,
        )
        .values(
            revision=revision + 1,
            title=title,
            saved=saved,
            state=state.model_dump(mode="json"),
            requests=receipts[-12:],
            semantic_revision=semantic_revision(base._settings, Industry.AUTOMOTIVE),
        )
        .execution_options(synchronize_session=False)
    )
    if cast(CursorResult[Any], changed).rowcount != 1:
        raise ConflictError("This report changed in another request. Reload it before editing.")
    await base._app.refresh(row)
    return view(row, base)
