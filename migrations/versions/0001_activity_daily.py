"""track_event, track_identity_link, crm_contact, member_daily_activity,
   company_daily_activity, aggregation_run_log

Revision ID: 0001_activity_daily
Revises:
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0001_activity_daily"
down_revision = None
branch_labels = None
depends_on = None

# Platform-wide business-table columns (verbatim from the ticket convention):
# id (UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at
# (soft delete). All business summary/crm tables below include all eight; id is
# written inline per table as the primary key.
BUSINESS_COLUMNS = (
    sa.Column("org_id", sa.String(64), nullable=False, server_default="org-demo-0000"),
    sa.Column("site_id", sa.String(64), nullable=False, server_default="site-demo-0000"),
    sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
    sa.Column("created_by", sa.String(64), nullable=False, server_default="system"),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
)


def upgrade() -> None:
    op.create_table(
        "track_event",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("anon_id", UUID(as_uuid=True), nullable=False),
        sa.Column("contact_id", UUID(as_uuid=True), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        *BUSINESS_COLUMNS,
    )
    op.create_index("ix_track_event_anon_id", "track_event", ["anon_id"])
    op.create_index("ix_track_event_contact_id", "track_event", ["contact_id"])
    op.create_index("ix_track_event_occurred_at", "track_event", ["occurred_at"])
    op.create_index(
        "ix_track_event_site_ts", "track_event", ["site_id", "occurred_at"]
    )

    op.create_table(
        "track_identity_link",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("anon_id", UUID(as_uuid=True), nullable=False),
        sa.Column("contact_id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("source", sa.String(64), nullable=False, server_default="auth"),
        *BUSINESS_COLUMNS,
        sa.UniqueConstraint("anon_id", name="uq_track_identity_link_anon_id"),
    )

    op.create_table(
        "crm_contact",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=False, server_default="fictional-contact"),
        *BUSINESS_COLUMNS,
    )
    op.create_index("ix_crm_contact_company_id", "crm_contact", ["company_id"])

    op.create_table(
        "member_daily_activity",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        # spec fields (verbatim): stat_date, site_id, contact_id, company_id,
        # active, launch_count, page_views, resource_views, resource_publishes,
        # connect_requests, event_views, event_registers, event_checkins,
        # faq_asks, shares. org_id/site_id are supplied via BUSINESS_COLUMNS.
        sa.Column("stat_date", sa.Date, nullable=False),
        sa.Column("contact_id", UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("launch_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("page_views", sa.Integer, nullable=False, server_default="0"),
        sa.Column("resource_views", sa.Integer, nullable=False, server_default="0"),
        sa.Column("resource_publishes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("connect_requests", sa.Integer, nullable=False, server_default="0"),
        sa.Column("event_views", sa.Integer, nullable=False, server_default="0"),
        sa.Column("event_registers", sa.Integer, nullable=False, server_default="0"),
        sa.Column("event_checkins", sa.Integer, nullable=False, server_default="0"),
        sa.Column("faq_asks", sa.Integer, nullable=False, server_default="0"),
        sa.Column("shares", sa.Integer, nullable=False, server_default="0"),
        *BUSINESS_COLUMNS,
        sa.UniqueConstraint(
            "stat_date", "site_id", "contact_id", name="uq_mda_date_site_contact"
        ),
    )
    op.create_index(
        "ix_mda_stat_date_site", "member_daily_activity", ["stat_date", "site_id"]
    )
    op.create_index(
        "ix_mda_company", "member_daily_activity", ["company_id", "stat_date"]
    )

    op.create_table(
        "company_daily_activity",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("stat_date", sa.Date, nullable=False),
        sa.Column("company_id", UUID(as_uuid=True), nullable=False),
        sa.Column("active_contacts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("member_rows", sa.Integer, nullable=False, server_default="0"),
        sa.Column("total_events", sa.Integer, nullable=False, server_default="0"),
        *BUSINESS_COLUMNS,
        sa.UniqueConstraint(
            "stat_date", "site_id", "company_id", name="uq_cda_date_site_company"
        ),
    )
    op.create_index(
        "ix_cda_stat_date_site", "company_daily_activity", ["stat_date", "site_id"]
    )

    op.create_table(
        "aggregation_run_log",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", UUID(as_uuid=True), nullable=False),
        sa.Column("stat_date", sa.Date, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("member_rows_written", sa.Integer, nullable=False, server_default="0"),
        sa.Column("company_rows_written", sa.Integer, nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("error_message", sa.String(1024), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        *BUSINESS_COLUMNS,
    )
    op.create_index(
        "ix_run_log_run_id", "aggregation_run_log", ["run_id"]
    )
    op.create_index(
        "ix_run_log_started_at", "aggregation_run_log", ["started_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_run_log_started_at", table_name="aggregation_run_log")
    op.drop_index("ix_run_log_run_id", table_name="aggregation_run_log")
    op.drop_table("aggregation_run_log")

    op.drop_index("ix_cda_stat_date_site", table_name="company_daily_activity")
    op.drop_table("company_daily_activity")

    op.drop_index("ix_mda_company", table_name="member_daily_activity")
    op.drop_index("ix_mda_stat_date_site", table_name="member_daily_activity")
    op.drop_table("member_daily_activity")

    op.drop_index("ix_crm_contact_company_id", table_name="crm_contact")
    op.drop_table("crm_contact")

    op.drop_table("track_identity_link")

    op.drop_index("ix_track_event_site_ts", table_name="track_event")
    op.drop_index("ix_track_event_occurred_at", table_name="track_event")
    op.drop_index("ix_track_event_contact_id", table_name="track_event")
    op.drop_index("ix_track_event_anon_id", table_name="track_event")
    op.drop_table("track_event")
