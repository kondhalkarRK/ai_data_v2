"""Scheduled email delivery of AskBI reports and a send log. Additive; nothing existing changes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_report_schedules"
down_revision = "0015_chat_response_ratings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bi_report_schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("bi_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("auth_users.user_id"),
            nullable=False,
        ),
        sa.Column("cadence", sa.String(10), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=True),
        sa.Column("day_of_month", sa.Integer(), nullable=True),
        sa.Column("time_of_day", sa.String(5), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("recipients", postgresql.JSONB(), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(20), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("cadence IN ('daily', 'weekly', 'monthly')", name="schedule_cadence"),
        sa.CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="schedule_weekday"),
        sa.CheckConstraint(
            "day_of_month IS NULL OR day_of_month BETWEEN 1 AND 28", name="schedule_day_of_month"
        ),
    )
    op.create_index("ix_bi_report_schedules_report_id", "bi_report_schedules", ["report_id"])
    op.create_index("ix_bi_report_schedules_user_id", "bi_report_schedules", ["user_id"])
    op.create_index("ix_bi_report_schedules_due", "bi_report_schedules", ["enabled", "next_run_at"])
    op.create_table(
        "bi_report_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "schedule_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("bi_report_schedules.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trigger", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("recipients", postgresql.JSONB(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_bi_report_deliveries_schedule_id", "bi_report_deliveries", ["schedule_id"])


def downgrade() -> None:
    op.drop_table("bi_report_deliveries")
    op.drop_table("bi_report_schedules")
