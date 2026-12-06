"""Row-level security for region-restricted users (defence in depth).

The app limits restricted users with a SQL rewrite (``region_scope.apply_region_sql``). This
adds the same rule inside PostgreSQL, so a query the rewrite missed still can't read other
zones. For each statement of a restricted user the app sets, transaction-local,
``askdb.region_zones`` = 'North,West'. When it is not set (admins, unrestricted users,
background jobs), all rows stay visible, so this is a backstop and not the only check.

- ``dim_region`` rows are visible when their state's zone is in the setting.
- ``fact_sales``, ``fact_forecast_monthly`` and ``dim_dealer`` rows are visible when their
  region is visible.
- Policies apply to ``askdb_reader`` only. The owner (ETL, migrations) is not subject to them.
- Materialized views can't carry policies: ``mv_sales_monthly`` stays covered by the rewrite.

The zone mapping matches ``region_scope.zone_sql_expression`` as of this revision.

Revision ID: 0004_auto_region_rls
Revises: 0003_auto_forecast_grants
"""

from __future__ import annotations

from alembic import op

revision = "0004_auto_region_rls"
down_revision = "0003_auto_forecast_grants"
branch_labels = None
depends_on = None

_ZONE = (
    "CASE "
    "WHEN state_code IN ('CH', 'DL', 'HP', 'HR', 'JK', 'LA', 'PB', 'RJ', 'UK', 'UP', 'UT') "
    "THEN 'North' "
    "WHEN state_code IN ('AP', 'KA', 'KL', 'PY', 'TG', 'TN', 'TS') THEN 'South' "
    "WHEN state_code IN ('AR', 'AS', 'BR', 'JH', 'ML', 'MN', 'MZ', 'NL', 'OD', 'SK', 'TR', "
    "'WB') THEN 'East' "
    "ELSE 'West' END"
)
_BY_REGION = ("fact_sales", "fact_forecast_monthly", "dim_dealer")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION automotive.askdb_zone(state_code TEXT)
        RETURNS TEXT LANGUAGE sql IMMUTABLE PARALLEL SAFE
        AS $$ SELECT {_ZONE} $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION automotive.askdb_zone_allowed(state_code TEXT)
        RETURNS BOOLEAN LANGUAGE sql STABLE PARALLEL SAFE
        AS $$
          SELECT CASE
            WHEN COALESCE(current_setting('askdb.region_zones', true), '') IN ('', 'all')
              THEN true
            ELSE automotive.askdb_zone(state_code)
                 = ANY (string_to_array(current_setting('askdb.region_zones', true), ','))
          END
        $$
        """
    )
    op.execute("GRANT EXECUTE ON FUNCTION automotive.askdb_zone(TEXT) TO askdb_reader")
    op.execute("GRANT EXECUTE ON FUNCTION automotive.askdb_zone_allowed(TEXT) TO askdb_reader")

    op.execute("ALTER TABLE automotive.dim_region ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY region_scope_read ON automotive.dim_region
        FOR SELECT TO askdb_reader
        USING (automotive.askdb_zone_allowed(state_code))
        """
    )
    for table in _BY_REGION:
        op.execute(f"ALTER TABLE automotive.{table} ENABLE ROW LEVEL SECURITY")
        # dim_region is itself filtered for askdb_reader, so this follows the same zones.
        op.execute(
            f"""
            CREATE POLICY region_scope_read ON automotive.{table}
            FOR SELECT TO askdb_reader
            USING (region_id IN (SELECT region_id FROM automotive.dim_region))
            """
        )


def downgrade() -> None:
    for table in (*_BY_REGION, "dim_region"):
        op.execute(f"DROP POLICY IF EXISTS region_scope_read ON automotive.{table}")
        op.execute(f"ALTER TABLE automotive.{table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS automotive.askdb_zone_allowed(TEXT)")
    op.execute("DROP FUNCTION IF EXISTS automotive.askdb_zone(TEXT)")
