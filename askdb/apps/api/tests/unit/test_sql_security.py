"""SQL security hardening: rollup leak, fail-closed parsing, system catalogs, row-level security."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.analytics.sql_guardrails import sql_is_safe
from app.core.config import Industry, get_settings
from app.schemas.analytics import AnalyticsSpec
from app.semantic.service import SemanticService
from app.services.analytics.catalog import Catalog
from app.services.analytics.compiler import compile_builder_query
from app.services.security.region_scope import (
    RegionAccessDeniedError,
    RegionScope,
    RegionScopedConnection,
    apply_region_sql,
    unscoped_tables,
)

AUTO = Industry.AUTOMOTIVE
MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "migrations/automotive/versions/0004_automotive_region_rls.py"
)


def _north() -> RegionScope:
    return RegionScope(unrestricted=False, zones=("North",))


# --- region rewrite --------------------------------------------------------------


def test_monthly_rollup_is_limited_to_the_users_zones() -> None:
    sql = "SELECT month, SUM(revenue) FROM automotive.mv_sales_monthly GROUP BY 1"
    out = apply_region_sql(sql, AUTO, _north())
    assert "region IN (SELECT region_name FROM automotive.dim_region WHERE" in out
    assert unscoped_tables(out, _north()) == []


def test_unparseable_sql_on_a_region_table_is_denied() -> None:
    with pytest.raises(RegionAccessDeniedError):
        apply_region_sql("SELECT ((( FROM automotive.fact_sales", AUTO, _north())


def test_unparseable_sql_without_region_tables_is_left_alone() -> None:
    assert unscoped_tables("SELECT ((( FROM somewhere_else", _north()) == []


# --- guardrails ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT set_config('askdb.region_zones', 'all', true)",
        "SELECT pg_terminate_backend(123)",
        "SELECT pg_reload_conf()",
        "SELECT query_to_xml('select * from automotive.fact_sales', true, true, '')",
        "SELECT * FROM information_schema.tables",
        "SELECT rolname FROM pg_catalog.pg_roles",
        'SELECT * FROM "pg_catalog"."pg_settings"',
        "SELECT * FROM pg_stat_activity",
    ],
)
def test_system_access_is_blocked(sql: str) -> None:
    ok, reason = sql_is_safe(sql)
    assert ok is False and reason


def test_compiled_business_sql_still_passes() -> None:
    catalog = Catalog(AUTO, SemanticService(get_settings())._load_pack(AUTO))
    specs = [
        dict(metrics=["revenue"], dimensions=["month"], analysis="period_growth"),
        dict(metrics=["revenue"], dimensions=["make"], analysis="growth_contribution"),
        dict(metrics=["revenue", "units_sold"], dimensions=["model"], analysis="divergence",
             directions=["up", "down"]),
        dict(metrics=["revenue"], dimensions=["year"], years=[2024, 2025], month_range=[1, 3]),
        dict(metrics=["units_sold"], dimensions=["make"], analysis="actual_vs_target"),
    ]
    for spec in specs:
        sql = compile_builder_query(AnalyticsSpec(**spec), catalog).sql
        assert sql_is_safe(sql) == (True, ""), spec


# --- session setting for row-level security --------------------------------------------


class _Recorder:
    def __init__(self) -> None:
        self.statements: list[tuple[str, object]] = []

    async def execute(self, statement, parameters=None, **_):
        self.statements.append((getattr(statement, "text", str(statement)), parameters))
        return SimpleNamespace()


@pytest.mark.asyncio
async def test_restricted_queries_carry_the_zone_setting() -> None:
    inner = _Recorder()
    conn = RegionScopedConnection(inner, AUTO, RegionScope(unrestricted=False, zones=("North", "West")))
    await conn.execute(text("SELECT 1"))
    assert inner.statements[0] == (
        "SELECT set_config('askdb.region_zones', :zones, true)",
        {"zones": "North,West"},
    )
    assert inner.statements[1][0] == "SELECT 1"


@pytest.mark.asyncio
async def test_set_transaction_stays_first_and_unrestricted_is_untouched() -> None:
    inner = _Recorder()
    conn = RegionScopedConnection(inner, AUTO, _north())
    await conn.execute(text("SET TRANSACTION READ ONLY"))
    assert [s for s, _ in inner.statements] == ["SET TRANSACTION READ ONLY"]
    open_inner = _Recorder()
    await RegionScopedConnection(open_inner, AUTO, RegionScope.all_regions()).execute(text("SELECT 1"))
    assert [s for s, _ in open_inner.statements] == ["SELECT 1"]


# --- the migration --------------------------------------------------------------------


def test_row_level_security_migration() -> None:
    spec = importlib.util.spec_from_file_location("rls_migration", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    executed: list[str] = []
    module.op = SimpleNamespace(execute=lambda sql: executed.append(" ".join(str(sql).split())))
    module.upgrade()
    joined = "\n".join(executed)
    for table in ("dim_region", "fact_sales", "fact_forecast_monthly", "dim_dealer"):
        assert f"ALTER TABLE automotive.{table} ENABLE ROW LEVEL SECURITY" in joined
        assert f"CREATE POLICY region_scope_read ON automotive.{table} FOR SELECT TO askdb_reader" in joined
    assert "current_setting('askdb.region_zones', true)" in joined
    executed.clear()
    module.downgrade()
    assert any("DISABLE ROW LEVEL SECURITY" in s for s in executed)
