"""Phase 1: parsed-SQL checks for read-only safety and region scoping."""

from __future__ import annotations

import pytest

from app.analytics.sql_guardrails import sql_is_safe
from app.core.config import Industry
from app.services.security.region_scope import (
    RegionAccessDeniedError,
    RegionScope,
    apply_region_sql,
    unscoped_tables,
)


def _north() -> RegionScope:
    return RegionScope(unrestricted=False, zones=("North",))


def test_ast_blocks_writes_hidden_inside_a_cte() -> None:
    ok, reason = sql_is_safe("WITH x AS (DELETE FROM t RETURNING *) SELECT 1")
    assert ok is False and reason


def test_ast_blocks_select_for_update_and_chained() -> None:
    assert sql_is_safe("SELECT * FROM t FOR UPDATE")[0] is False
    assert sql_is_safe("SELECT 1; SELECT 2")[0] is False


def test_ast_allows_normal_analytics_sql() -> None:
    sql = (
        "WITH m AS (SELECT date_trunc('month', sales_date)::date AS month, SUM(total_sales) AS v "
        "FROM automotive.fact_sales GROUP BY 1) SELECT month, v, "
        "LAG(v) OVER (ORDER BY month) AS prev FROM m ORDER BY month LIMIT 201"
    )
    assert sql_is_safe(sql) == (True, "")


def test_forecast_table_is_region_scoped() -> None:
    sql = (
        "SELECT SUM(fc.forecast_revenue) FROM automotive.fact_forecast_monthly fc "
        "JOIN automotive.dim_region r ON r.region_id = fc.region_id"
    )
    out = apply_region_sql(sql, Industry.AUTOMOTIVE, _north())
    assert out.count("/*rls*/") == 2
    assert unscoped_tables(out, _north()) == []


def test_comma_join_that_regex_misses_fails_closed() -> None:
    sql = (
        "SELECT SUM(f.total_sales) FROM automotive.dim_dealer d, automotive.fact_sales f "
        "WHERE d.dealer_id = f.dealer_id"
    )
    with pytest.raises(RegionAccessDeniedError):
        apply_region_sql(sql, Industry.AUTOMOTIVE, _north())


def test_unrestricted_users_are_untouched() -> None:
    sql = "SELECT 1 FROM automotive.dim_dealer d, automotive.fact_sales f"
    assert apply_region_sql(sql, Industry.AUTOMOTIVE, RegionScope.all_regions()) == sql


def test_cte_named_like_a_table_is_not_flagged() -> None:
    sql = (
        "WITH fact_sales AS (SELECT * FROM automotive.fact_sales) "
        "SELECT COUNT(*) FROM fact_sales"
    )
    out = apply_region_sql(sql, Industry.AUTOMOTIVE, _north())
    assert "/*rls*/" in out
